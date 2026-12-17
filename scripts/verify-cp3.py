import base64
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4


def env(path):
    return dict(
        line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#") and "=" in line
    )


class HTTP:
    def __init__(self, port, headers):
        self.url = f"http://127.0.0.1:{port}"
        self.headers = headers

    def request(self, path, payload=None, expected=200):
        request = Request(
            self.url + path, headers={**self.headers, "Content-Type": "application/json"},
            data=json.dumps(payload).encode() if payload is not None else None,
        )
        try:
            with urlopen(request, timeout=32) as response:
                assert response.status == expected, (path, response.status, expected)
                return json.load(response)
        except HTTPError as exc:
            if exc.code != expected:
                raise
            return json.load(exc)


def until(label, check, timeout=150):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            result = check()
            if result:
                elapsed = time.monotonic() - start
                print(f"PASS {label} ({elapsed:.1f}s)", flush=True)
                return result
        except HTTPError as exc:
            if exc.code not in {404, 502, 503}:
                raise
        except (URLError, TimeoutError):
            pass
        time.sleep(3)
    raise AssertionError(f"Timed out: {label}")


class Checkpoint:
    def __init__(self):
        self.env_file = Path(os.environ["CAPSTONE_ENV_FILE"])
        self.config = env(self.env_file)
        embed_key = env(Path(os.environ["PIPELINE_ENV_FILE"]))["PIPELINE_EMBED_KEY"]
        admin = base64.b64encode(f"admin:{self.config['AIRFLOW_UI_PASSWORD']}".encode()).decode()
        self.pipeline = HTTP(28116, {"Authorization": f"Bearer {self.config['PIPELINE_TOKEN']}"})
        self.airflow = HTTP(28102, {"Authorization": f"Basic {admin}"})
        self.qdrant = HTTP(28107, {"api-key": self.config["QDRANT_API_KEY"]})
        self.litellm = HTTP(28108, {"Authorization": f"Bearer {embed_key}"})
        self.account = f"C-{uuid4().int}"
        self.path = f"/facts/{self.account}"

    def compose(self, *args):
        return subprocess.check_output(
            ["docker", "compose", "--env-file", str(self.env_file), "exec", "-T", *args], text=True
        ).strip()

    def sql(self, sql):
        return self.compose("postgres", "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres",
                            "-d", "capstone", "-c", sql)

    def publication(self):
        return self.pipeline.request("/publication")

    def facts(self, credit, newer_than):
        result = self.pipeline.request(self.path)
        if result["credit_vnd"] == credit and result["gold_version"] > newer_than:
            return result
        return None

    def task(self, run, task):
        return self.airflow.request(
            f"/api/v1/dags/lakehouse_cdc/dagRuns/{quote(run, safe='')}/taskInstances/{task}"
        )

    def lineage(self):
        return self.pipeline.request("/lineage/events?limit=100")["events"]

    def failed_run(self, after):
        for event in self.lineage():
            if event["job"]["name"] != "contract" or event["eventType"] != "FAIL":
                continue
            if datetime.fromisoformat(event["eventTime"]) < after:
                continue
            run = event["run"]["facets"]["airflow"]["dagRunId"]
            contract = self.task(run, "contract_check")
            gold = self.task(run, "silver_to_gold")
            if contract["state"] == "failed" and gold["state"] == "upstream_failed":
                return run, contract["try_number"]
        return None

    def check_business(self):
        before = until("initial Gold publication", self.publication)
        self.check_gold_against_source(before)
        self.sql(f"""
            INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd)
            VALUES ('{self.account}', 'Kiểm chứng CP3', 'Hà Nội', 'sme', 'active', 10000000)
        """)
        try:
            first = until("fixture published", lambda: self.facts(10000000, before["gold_version"]))
            self.sql(f"UPDATE crm.accounts SET credit_vnd=11000000, updated_at=now() WHERE id='{self.account}'")
            updated = until("source UPDATE changed facts and Gold version", lambda: self.facts(11000000, first["gold_version"]))
            print(f"  gold_version {first['gold_version']} -> {updated['gold_version']}; credit_vnd={updated['credit_vnd']}", flush=True)
            expected = f"11000000|{updated['gold_version']}"
            actual = self.sql(
                f"SELECT credit_vnd, gold_version FROM serving.account_features WHERE account_id='{self.account}'"
            )
            assert actual == expected, (actual, expected)

            after = datetime.now(timezone.utc)
            good_publication = self.publication()
            good_tables = self.pipeline.request("/tables")
            self.sql(f"UPDATE crm.accounts SET credit_vnd=401000000, updated_at=now() WHERE id='{self.account}'")
            run, tries = until("Airflow contract failed and Gold task upstream_failed", lambda: self.failed_run(after))
            assert tries == 1, tries
            assert self.publication() == good_publication
            table_status = self.pipeline.request("/tables")
            assert all(table_status[name] == good_tables[name] for name in ("gold/account_facts", "gold/region_summary"))
            assert self.pipeline.request(self.path)["credit_vnd"] == 11000000
            self.check_quarantine(run)
            print(f"PASS quarantine present; contract attempts={tries}; Gold stayed at {good_publication['gold_version']}", flush=True)

            self.sql(f"UPDATE crm.accounts SET credit_vnd=12000000, updated_at=now() WHERE id='{self.account}'")
            fixed = until("corrected source published", lambda: self.facts(12000000, updated["gold_version"]))
            self.sql(f"DELETE FROM crm.accounts WHERE id='{self.account}'")
            until("delete removed account from published Gold", lambda: (
                self.publication()["gold_version"] > fixed["gold_version"]
                and "not present" in self.pipeline.request(self.path, expected=404)["detail"]
            ))
            assert self.sql(
                f"SELECT count(*) FROM serving.account_features WHERE account_id='{self.account}'"
            ) == "0"
            self.check_replay()
        finally:
            self.sql(f"DELETE FROM crm.accounts WHERE id='{self.account}'")

    def check_gold_against_source(self, publication):
        raw = self.sql("""
            SELECT a.id, count(o.id), coalesce(sum(o.amount_vnd), 0)
            FROM crm.accounts a JOIN erp.orders o ON o.account_id = a.id
            WHERE o.status IN ('confirmed', 'paid')
            GROUP BY a.id ORDER BY a.id LIMIT 1
        """)
        account, count, total = raw.split("|")
        gold = self.pipeline.request(f"/facts/{account}")
        assert gold["gold_version"] == publication["gold_version"]
        assert (gold["confirmed_order_count"], gold["confirmed_total_vnd"]) == (int(count), int(total))
        serving = self.sql(f"""
            SELECT confirmed_order_count, confirmed_total_vnd, gold_version
            FROM serving.account_features WHERE account_id = '{account}'
        """)
        assert serving == f"{count}|{total}|{gold['gold_version']}", serving
        print(f"PASS confirmed revenue matches Postgres source, published Gold and serving ({account})", flush=True)

    def check_replay(self):
        replay_run = {"airflow_run_id": f"cp3-replay-{uuid4()}"}
        start = self.pipeline.request("/tables")["bronze/cdc"]
        for _ in range(2):
            response = self.pipeline.request("/steps/bronze", replay_run)
            assert not response["changed"] and response["rows"] == 0, response
            assert self.pipeline.request("/tables")["bronze/cdc"] == start
        print(f"PASS Bronze replay twice: version={start['version']} rows={start['rows']}", flush=True)
        events = [
            event for event in self.lineage()
            if event["run"]["facets"]["airflow"]["dagRunId"] == replay_run["airflow_run_id"]
        ]
        assert sum(event["eventType"] == "START" for event in events) == 2
        assert sum(event["eventType"] == "COMPLETE" for event in events) == 2
        assert all(event["outputs"][0]["outputFacets"]["outputStatistics"]["rowCount"] == 0
                   for event in events if event["eventType"] == "COMPLETE")
        print("PASS OpenLineage START/COMPLETE and rowCount; contract FAIL observed", flush=True)

    def check_quarantine(self, run):
        fingerprint = hashlib.sha256(run.encode()).hexdigest()
        failed = next(event for event in self.lineage()
                      if event["eventType"] == "FAIL" and event["job"]["name"] == "contract"
                      and event["run"]["facets"]["airflow"]["dagRunId"] == run)
        stamp = datetime.fromisoformat(failed["eventTime"])
        key = f"lake/quarantine/contracts/cdc/{stamp:%Y%m%d}/{fingerprint}.json"
        report = json.loads(self.compose(
            "minio", "sh", "-ec",
            'export MC_HOST_cp3="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000"; mc cat "cp3/$1"',
            "sh", key,
        ))
        check = next(item for item in report["failed"] if item["check"] == "credit_segment_cap")
        assert any(row["id"] == self.account and row["credit_vnd"] == 401000000 for row in check["sample"]), check

    def check_documents(self):
        fixture = json.loads((Path(os.environ["SEED_DIR"]) / "documents.json").read_text(encoding="utf-8"))
        target = next(doc["id"] for doc in fixture if doc["title"] == "Thẩm quyền phê duyệt hạn mức tín dụng")
        runs = "/api/v1/dags/lakehouse_documents/dagRuns"
        run = f"cp3-verification-{uuid4()}"
        self.airflow.request(runs, {"dag_run_id": run})
        until("document DAG published current revision", lambda: (
            self.airflow.request(f"{runs}/{run}")["state"] == "success"
        ))
        info = until("Qdrant indexed all Silver documents", lambda: (
            result if (result := self.qdrant.request("/collections/docs")["result"])["points_count"] == len(fixture)
            else None
        ), timeout=180)
        assert info["config"]["params"]["vectors"] == {"size": 384, "distance": "Cosine"}
        assert {"doc_id", "category", "min_role"} <= info["payload_schema"].keys()
        vector = self.litellm.request("/v1/embeddings", {
            "model": "embed", "input": "Ai được phê duyệt hạn mức tín dụng?",
        })["data"][0]["embedding"]
        assert len(vector) == 384
        results = self.qdrant.request("/collections/docs/points/query", {
            "query": vector, "limit": 5, "with_payload": True,
            "filter": {"must": [{"key": "min_role", "match": {"value": "viewer"}}]},
        })["result"]["points"]
        ids = [point["payload"]["doc_id"] for point in results]
        assert target in ids and all(point["payload"]["min_role"] == "viewer" for point in results), ids
        print(f"PASS semantic search: expected={target}, rank={ids.index(target) + 1}, points={len(fixture)}", flush=True)


if __name__ == "__main__":
    print(f"CP3 live verification started {datetime.now(timezone.utc).isoformat()}", flush=True)
    checkpoint = Checkpoint()
    checkpoint.check_documents()
    checkpoint.check_business()
    print(f"CP3 verified {datetime.now(timezone.utc).isoformat()}", flush=True)
