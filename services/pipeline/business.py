import json
import os

import duckdb
import psycopg
import pyarrow as pa

from cdc import BRONZE, SOURCES


def schema(strings, integers):
    return pa.schema([(name, pa.string()) for name in strings] + [(name, pa.int64()) for name in integers])


SCHEMAS = {
    "accounts": schema(("id", "display_name", "region", "segment", "status", "updated_at"), ("credit_vnd",)),
    "orders": schema(("id", "account_id", "status", "updated_at"), ("amount_vnd",)),
    "credit_requests": schema(
        ("id", "account_id", "reason", "status", "idempotency_key", "updated_at"), ("requested_vnd",)
    ),
}

FACTS = "gold/account_facts"
REGIONS = "gold/region_summary"


def silver(lake, version):
    bronze = lake.table(BRONZE, version).to_pyarrow_table()
    with duckdb.connect(config={"threads": 2}) as db:
        db.register("bronze", bronze)
        events = db.execute("""
            WITH latest AS (
                SELECT *, row_number() OVER (
                    PARTITION BY topic, key_id ORDER BY partition_id DESC, offset_id DESC
                ) AS row_num
                FROM bronze
            )
            SELECT topic, after_json FROM latest
            WHERE row_num = 1 AND op <> 'd' ORDER BY topic, key_id
        """).fetchall()
    grouped = {name: [] for name in SCHEMAS}
    for topic, payload in events:
        name = SOURCES[topic][0]
        source = json.loads(payload)
        row = {}
        for field in SCHEMAS[name]:
            value = source.get(field.name)
            if pa.types.is_int64(field.type):
                valid = type(value) is int and -(2**63) <= value < 2**63
            else:
                valid = isinstance(value, str)
            row[field.name] = value if valid else None
        grouped[name].append(row)
    return {
        name: pa.Table.from_pylist(grouped[name], schema=table_schema)
        for name, table_schema in SCHEMAS.items()
    }


def gold(tables):
    with duckdb.connect(config={"threads": 2}) as db:
        for name, table in tables.items():
            db.register(name, table)
        facts = db.execute("""
            WITH revenue AS (
                SELECT account_id, COUNT(*) AS order_count, SUM(amount_vnd) AS total
                FROM orders WHERE status IN ('confirmed', 'paid') GROUP BY account_id
            ), requests AS (
                SELECT account_id, COUNT(*) AS request_count
                FROM credit_requests WHERE status = 'submitted' GROUP BY account_id
            )
            SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status,
                a.credit_vnd, COALESCE(r.order_count, 0) AS confirmed_order_count,
                COALESCE(r.total, 0)::BIGINT AS confirmed_total_vnd,
                COALESCE(q.request_count, 0) AS open_credit_request_count
            FROM accounts a LEFT JOIN revenue r ON r.account_id = a.id
            LEFT JOIN requests q ON q.account_id = a.id ORDER BY a.id
        """).fetch_arrow_table()
        db.register("facts", facts)
        regions = db.execute("""
            SELECT region, COUNT(*) AS account_count,
                SUM(credit_vnd)::BIGINT AS credit_vnd,
                SUM(confirmed_order_count)::BIGINT AS confirmed_order_count,
                SUM(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
                SUM(open_credit_request_count)::BIGINT AS open_credit_request_count
            FROM facts GROUP BY region ORDER BY region
        """).fetch_arrow_table()
    return {FACTS: facts, REGIONS: regions}


def publish(facts, version):
    with psycopg.connect(
        host="postgres", dbname="capstone", user="ingest",
        password=os.environ["INGEST_DB_PASSWORD"], connect_timeout=5,
    ) as db:
        with db.cursor() as cursor:
            cursor.execute("""
                CREATE TEMP TABLE cp3_features (LIKE serving.account_features INCLUDING DEFAULTS)
                ON COMMIT DROP
            """)
            columns = (*facts.column_names, "gold_version")
            names = ", ".join(columns)
            with cursor.copy(f"COPY cp3_features ({names}) FROM STDIN") as copy:
                for row in facts.to_pylist():
                    copy.write_row([*row.values(), version])
            updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns[1:])
            cursor.execute(f"""
                INSERT INTO serving.account_features ({names})
                SELECT {names} FROM cp3_features
                ON CONFLICT (account_id) DO UPDATE SET {updates}
            """)
            cursor.execute("""
                DELETE FROM serving.account_features AS live
                WHERE NOT EXISTS (SELECT 1 FROM cp3_features AS fresh WHERE fresh.account_id = live.account_id)
            """)
