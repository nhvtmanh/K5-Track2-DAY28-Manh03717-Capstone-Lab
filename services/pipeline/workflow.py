import hashlib
import os
from pathlib import Path

import duckdb
import yaml

import business
import cdc
import documents
from lake import now


MANIFEST = "manifests/latest.json"


class ContractFailure(Exception):
    def __init__(self, report):
        self.report = report


class StepConflict(Exception):
    pass


class Workflow:
    def __init__(self, lake):
        self.lake = lake
        self.contract_config = yaml.safe_load(Path(os.environ["CONTRACT_PATH"]).read_text(encoding="utf-8"))

    def run(self, step, run_id):
        fingerprint = hashlib.sha256(run_id.encode()).hexdigest()
        group = "documents" if step.startswith("docs_") else "cdc"
        key = f"state/runs/{group}/{fingerprint}.json"
        state = self.lake.get(key, {})
        output = getattr(self, step)(state, fingerprint, run_id)
        self.lake.put(key, state)
        return output

    def require(self, state, field):
        if field not in state:
            raise StepConflict(f"Missing prerequisite: {field}")
        return state[field]

    def versions(self, state, field):
        versions = self.require(state, field)
        return {
            name.rsplit("/", 1)[-1]: self.lake.table(name, version).to_pyarrow_table()
            for name, version in versions.items()
        }

    def bronze(self, state, fingerprint, run_id):
        current, rows, rejected = cdc.ingest(self.lake)
        published = self.lake.get(MANIFEST, {})
        pending = current is not None and current > published.get("bronze_version", -1)
        # An Airflow retry must keep the input pinned to its first successful call.
        if "bronze" not in state and pending:
            state["bronze"] = current
        pending = state.get("bronze", -1) > published.get("bronze_version", -1)
        return {
            "changed": rows > 0, "pending": pending, "rows": rows,
            "rejected_rows": rejected, "bronze_version": current,
        }

    def silver(self, state, fingerprint, run_id):
        materialized = business.silver(self.lake, self.require(state, "bronze"))
        state["silver"] = {
            f"silver/{name}": self.lake.replace(f"silver/{name}", table)
            for name, table in materialized.items()
        }
        counts = {f"silver/{name}": table.num_rows for name, table in materialized.items()}
        return {"changed": True, "rows": sum(counts.values()), "output_rows": counts}

    def validate(self, tables, versions, fingerprint, run_id, group):
        results = []
        with duckdb.connect(config={"threads": 2}) as db:
            for name, table in tables.items():
                db.register(name, table)
            for name in tables:
                checks = self.contract_config["checks"][name]
                for check, definition in checks.items():
                    spec = {"sql": definition} if isinstance(definition, str) else definition
                    count = db.execute(spec["sql"]).fetchone()[0]
                    result = {"dataset": name, "check": check, "violations": count}
                    if count and spec.get("sample"):
                        result["sample"] = db.execute(spec["sample"]).fetch_arrow_table().to_pylist()
                    results.append(result)
        failed = [result for result in results if result["violations"]]
        report_key = f"{group}/{now():%Y%m%d}/{fingerprint}.json"
        report = {
            "airflow_run_id": run_id, "contract": self.contract_config["name"],
            "contract_version": self.contract_config["version"], "silver_versions": versions,
            "checks": results, "failed": failed, "checked_at": now().isoformat(),
        }
        self.lake.put(f"contracts/{report_key}", report)
        if failed:
            quarantine = f"quarantine/contracts/{report_key}"
            self.lake.put(quarantine, report)
            raise ContractFailure({
                "message": "Silver contract violation", "failed": failed, "quarantine": quarantine,
            })
        return len(results)

    def contract(self, state, fingerprint, run_id):
        tables = self.versions(state, "silver")
        checks = self.validate(tables, state["silver"], fingerprint, run_id, "cdc")
        state["checked_silver"] = state["silver"]
        return {"changed": False, "checks": checks, "rows": sum(table.num_rows for table in tables.values())}

    def gold(self, state, fingerprint, run_id):
        source = self.require(state, "bronze")
        published = self.lake.get(MANIFEST, {})
        if source <= published.get("bronze_version", -1):
            return {"changed": False, "rows": 0}
        tables = business.gold(self.versions(state, "checked_silver"))
        state["gold"] = {
            name: self.lake.gold(name, table, source) for name, table in tables.items()
        }
        counts = {name: table.num_rows for name, table in tables.items()}
        return {"changed": True, "rows": sum(counts.values()), "output_rows": counts}

    def publish(self, state, fingerprint, run_id):
        source = self.require(state, "bronze")
        previous = self.lake.get(MANIFEST, {})
        if source <= previous.get("bronze_version", -1):
            return {"changed": False, **previous}
        gold = self.require(state, "gold")
        if any(self.lake.table(name).version() != version for name, version in gold.items()):
            raise StepConflict("A newer Gold candidate superseded this run")
        version = gold[business.FACTS]
        facts = self.lake.table(business.FACTS, version).to_pyarrow_table()
        business.publish(facts, version)
        stamps = self.lake.table(cdc.BRONZE, source).to_pyarrow_table(columns=["source_ms"])
        most_recent = max(stamps.column("source_ms").to_pylist())
        instant = now()
        manifest = {
            "gold_version": version, "region_version": gold[business.REGIONS],
            "bronze_version": source, "published_at": instant.isoformat(),
            "published_seconds": instant.timestamp(),
            "cdc_delay_seconds": max(0, instant.timestamp() - most_recent / 1000),
            "rows": facts.num_rows, "airflow_run_id": run_id,
        }
        self.lake.put(MANIFEST, manifest)
        return {
            "changed": True, **manifest,
            "output_rows": {"serving.account_features": facts.num_rows, MANIFEST: 1},
        }

    def docs_bronze(self, state, fingerprint, run_id):
        if "revision" in state:
            return {"changed": False, "rows": 0}
        state["bronze"], state["revision"], changed = documents.ingest(self.lake)
        return {"changed": changed, "rows": int(changed)}

    def docs_silver(self, state, fingerprint, run_id):
        table = documents.silver(
            self.lake, self.require(state, "bronze"), self.require(state, "revision")
        )
        current = self.lake.table(documents.SILVER)
        previous = current.version() if current is not None else None
        version = self.lake.replace(documents.SILVER, table)
        state["silver"] = {documents.SILVER: version}
        return {"changed": version != previous, "rows": table.num_rows}

    def docs_contract(self, state, fingerprint, run_id):
        tables = self.versions(state, "silver")
        checks = self.validate(tables, state["silver"], fingerprint, run_id, "documents")
        state["checked_silver"] = state["silver"]
        return {"changed": False, "checks": checks, "rows": tables["documents"].num_rows}

    def docs_embed(self, state, fingerprint, run_id):
        version = self.require(state, "checked_silver")[documents.SILVER]
        if self.lake.table(documents.SILVER).version() != version:
            raise StepConflict("A newer document revision superseded this run")
        rows, changed = documents.index(self.lake, version)
        return {"changed": changed, "rows": rows}
