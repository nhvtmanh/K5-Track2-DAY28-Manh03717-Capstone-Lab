import logging
import os
from contextlib import asynccontextmanager
from hmac import compare_digest
from threading import Lock
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel, Field

import business
import cdc
import documents
from lake import Lake, now
from workflow import MANIFEST, ContractFailure, StepConflict, Workflow


log = logging.getLogger(__name__)
write_lock = Lock()
steps = Counter("day28_pipeline_steps_total", "Pipeline step outcomes", ["step", "outcome"])
gold_version = Gauge("day28_pipeline_gold_version", "Published Gold version")
published_seconds = Gauge("day28_pipeline_published_seconds", "Unix timestamp of latest Gold publication")
cdc_delay = Gauge("day28_pipeline_cdc_delay_seconds", "CDC delay at publication")
rejected = Counter("day28_pipeline_rejected_events_total", "Quarantined CDC events")
SOURCE_SILVER = tuple(f"silver/{name}" for name in business.SCHEMAS)
DATASETS = {
    "bronze": (tuple(cdc.SOURCES), (cdc.BRONZE,)),
    "silver": ((cdc.BRONZE,), SOURCE_SILVER),
    "contract": (SOURCE_SILVER, ("contracts/cdc",)),
    "gold": (SOURCE_SILVER, (business.FACTS, business.REGIONS)),
    "publish": ((business.FACTS, business.REGIONS), ("serving.account_features", MANIFEST)),
    "docs_bronze": (("documents.json",), (documents.BRONZE,)),
    "docs_silver": ((documents.BRONZE,), (documents.SILVER,)),
    "docs_contract": ((documents.SILVER,), ("contracts/documents",)),
    "docs_embed": ((documents.SILVER,), ("qdrant.docs",)),
}
DELTA_TABLES = (
    cdc.BRONZE, documents.BRONZE, *SOURCE_SILVER, documents.SILVER, business.FACTS, business.REGIONS,
)
LINEAGE_SCHEMA = "https://openlineage.io/spec/2-0-2/OpenLineage.json"
LINEAGE_PRODUCER = "urn:vin-day28:pipeline"


class StepRequest(BaseModel):
    airflow_run_id: str = Field(min_length=1, max_length=250)


@asynccontextmanager
async def lifespan(app):
    app.state.lake = Lake()
    app.state.workflow = Workflow(app.state.lake)
    yield


app = FastAPI(lifespan=lifespan)


def authorize(authorization: str = Header(default="")):
    expected = f"Bearer {os.environ['PIPELINE_TOKEN']}".encode()
    if not compare_digest(authorization.encode(), expected):
        raise HTTPException(401, "Invalid pipeline credentials", headers={"WWW-Authenticate": "Bearer"})


def dataset(name):
    if name.startswith("vin."):
        namespace = "kafka://kafka:9092"
    elif name.startswith("serving."):
        namespace = "postgres://postgres:5432/capstone"
    elif name.startswith("qdrant."):
        namespace = "http://qdrant:6333"
    elif name == "documents.json":
        namespace = "file:///data"
    else:
        namespace = "s3://lake"
    return {"namespace": namespace, "name": name}


def lineage(lake, step, airflow_run_id, attempt, event, result=None):
    stamp = now()
    inputs, outputs = DATASETS[step]
    outputs = [dataset(name) for name in outputs]
    counts = (result or {}).get("output_rows", {})
    if result is not None and len(outputs) == 1 and "rows" in result:
        counts = {outputs[0]["name"]: result["rows"]}
    for output in outputs:
        if output["name"] not in counts:
            continue
        output["outputFacets"] = {"outputStatistics": {
            "_producer": LINEAGE_PRODUCER,
            "_schemaURL": (
                "https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json"
                "#/$defs/OutputStatisticsOutputDatasetFacet"
            ),
            "rowCount": counts[output["name"]],
        }}
    lake.put(f"lineage/{stamp:%Y%m%d}/{stamp:%H%M%S%f}-{attempt}-{event}.json", {
        "eventType": event, "eventTime": stamp.isoformat(),
        "run": {"runId": attempt, "facets": {"airflow": {
            "_producer": LINEAGE_PRODUCER,
            "_schemaURL": f"{LINEAGE_SCHEMA}#/$defs/RunFacet",
            "dagRunId": airflow_run_id,
            "workflowRunId": str(uuid5(NAMESPACE_URL, f"vin-day28/{airflow_run_id}")),
        }}},
        "job": {"namespace": "vin-day28", "name": step},
        "inputs": [dataset(name) for name in inputs], "outputs": outputs,
        "producer": LINEAGE_PRODUCER,
        "schemaURL": f"{LINEAGE_SCHEMA}#/$defs/RunEvent",
    })


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/steps/{step}", dependencies=[Depends(authorize)])
def execute(step: str, body: StepRequest, request: Request):
    if step not in DATASETS:
        raise HTTPException(404, "Unknown pipeline step")
    lake = request.app.state.lake
    attempt = str(uuid4())
    with write_lock:
        lineage(lake, step, body.airflow_run_id, attempt, "START")
        try:
            result = request.app.state.workflow.run(step, body.airflow_run_id)
        except ContractFailure as exc:
            steps.labels(step, "failed").inc()
            lineage(lake, step, body.airflow_run_id, attempt, "FAIL")
            return JSONResponse(exc.report, status_code=422)
        except StepConflict as exc:
            steps.labels(step, "error").inc()
            lineage(lake, step, body.airflow_run_id, attempt, "FAIL")
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            steps.labels(step, "error").inc()
            lineage(lake, step, body.airflow_run_id, attempt, "FAIL")
            log.error("Step %s failed (%s)", step, type(exc).__name__)
            raise HTTPException(500, f"{step} failed ({type(exc).__name__})") from exc
        lineage(lake, step, body.airflow_run_id, attempt, "COMPLETE", result)
        steps.labels(step, "ok").inc()
        if result.get("rejected_rows"):
            rejected.inc(result["rejected_rows"])
        return result


@app.get("/publication", dependencies=[Depends(authorize)])
def publication(request: Request):
    manifest = request.app.state.lake.get(MANIFEST)
    if manifest is None:
        raise HTTPException(404, "Gold has not been published")
    return manifest


def published_rows(request, name, version_field):
    manifest = publication(request)
    table = request.app.state.lake.table(name, manifest[version_field])
    return manifest["gold_version"], table.to_pyarrow_table().to_pylist()


@app.get("/facts/{account_id}", dependencies=[Depends(authorize)])
def facts(account_id: str, request: Request):
    version, rows = published_rows(request, business.FACTS, "gold_version")
    for row in rows:
        if row["account_id"] == account_id:
            return {"gold_version": version, **row}
    raise HTTPException(404, "Account not present in published Gold")


@app.get("/gold/account_facts", dependencies=[Depends(authorize)])
def all_facts(request: Request):
    version, rows = published_rows(request, business.FACTS, "gold_version")
    return {"gold_version": version, "rows": rows}


@app.get("/gold/region_summary", dependencies=[Depends(authorize)])
def regions(request: Request):
    version, rows = published_rows(request, business.REGIONS, "region_version")
    return {"gold_version": version, "rows": rows}


@app.get("/tables", dependencies=[Depends(authorize)])
def tables(request: Request):
    lake = request.app.state.lake
    result = {}
    for name in DELTA_TABLES:
        table = lake.table(name)
        if table is not None:
            result[name] = {"version": table.version(), "rows": table.to_pyarrow_table().num_rows}
    return result


@app.get("/lineage/events", dependencies=[Depends(authorize)])
def events(request: Request, limit: int = Query(20, ge=1, le=200)):
    lake = request.app.state.lake
    keys = sorted(lake.keys("lineage/"), reverse=True)[:limit]
    return {"events": [lake.get(key) for key in keys]}


@app.get("/metrics")
def metrics(request: Request, authorization: str = Header(default="")):
    token = os.environ.get("METRICS_TOKEN", "")
    if not token or not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        authorize(authorization)
    manifest = request.app.state.lake.get(MANIFEST, {})
    gold_version.set(manifest.get("gold_version", -1))
    published_seconds.set(manifest.get("published_seconds", 0))
    cdc_delay.set(manifest.get("cdc_delay_seconds", 0))
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
