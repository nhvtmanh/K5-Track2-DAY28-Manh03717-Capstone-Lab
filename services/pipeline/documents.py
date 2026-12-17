import hashlib
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
import pyarrow as pa

from lake import encode


FIELDS = ("id", "title", "category", "min_role", "content")
DOC_SCHEMA = pa.schema([(name, pa.string()) for name in FIELDS])
BRONZE_SCHEMA = pa.schema([("revision", pa.string()), ("documents_json", pa.string())])
BRONZE = "bronze/documents"
SILVER = "silver/documents"


def ingest(lake):
    source = json.loads(Path(os.environ["DOCUMENTS_PATH"]).read_text(encoding="utf-8"))
    if not isinstance(source, list):
        raise ValueError("Documents must be an array")
    content = encode(source)
    revision = hashlib.sha256(content.encode()).hexdigest()
    table = lake.table(BRONZE)
    if table is not None:
        known = table.to_pyarrow_table(columns=["revision"]).column("revision").to_pylist()
        if revision in known:
            return table.version(), revision, False
    data = pa.Table.from_pylist(
        [{"revision": revision, "documents_json": content}], schema=BRONZE_SCHEMA
    )
    return lake.write(BRONZE, data, "append"), revision, True


def silver(lake, version, revision):
    rows = lake.table(BRONZE, version).to_pyarrow_table().to_pylist()
    raw = next(row["documents_json"] for row in rows if row["revision"] == revision)
    source = json.loads(raw)
    rows = []
    for doc in source:
        doc = doc if isinstance(doc, dict) else {}
        rows.append({key: doc.get(key) if isinstance(doc.get(key), str) else None for key in FIELDS})
    rows.sort(key=lambda row: row["id"] or "")
    return pa.Table.from_pylist(rows, schema=DOC_SCHEMA)


def embed(texts):
    response = httpx.post(
        f"{os.environ['LITELLM_URL']}/v1/embeddings",
        headers={"Authorization": f"Bearer {os.environ['PIPELINE_EMBED_KEY']}"},
        json={"model": "embed", "input": texts},
        timeout=90,
    )
    response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    vectors = [item["embedding"] for item in data]
    if [item["index"] for item in data] != list(range(len(texts))) or any(
        len(vector) != 384 for vector in vectors
    ):
        raise ValueError("Expected one 384-dimensional embedding per document")
    return vectors


def index(lake, version):
    rows = lake.table(SILVER, version).to_pyarrow_table().to_pylist()
    desired = {}
    for row in rows:
        point_id = str(uuid5(NAMESPACE_URL, f"vin-day28/docs/{row['id']}"))
        desired[point_id] = {**row, "revision": hashlib.sha256(encode(row).encode()).hexdigest()}
    with httpx.Client(
        base_url=os.environ["QDRANT_URL"], headers={"api-key": os.environ["QDRANT_API_KEY"]},
        timeout=20,
    ) as client:
        collection = "/collections/docs"
        info = client.get(collection)
        if info.status_code == 404:
            client.put(collection, json={"vectors": {"size": 384, "distance": "Cosine"}}).raise_for_status()
            indexes = {}
        else:
            info.raise_for_status()
            result = info.json()["result"]
            vectors = result["config"]["params"]["vectors"]
            if vectors["size"] != 384 or vectors["distance"] != "Cosine":
                raise ValueError("Qdrant docs collection requires 384-dimensional cosine vectors")
            indexes = result.get("payload_schema", {})
        for field in ("id", "doc_id", "category", "min_role"):
            if field not in indexes:
                client.put(f"{collection}/index?wait=true", json={
                    "field_name": field, "field_schema": "keyword",
                }).raise_for_status()
        existing = {}
        offset = None
        while True:
            body = {"limit": 128, "with_payload": ["revision"], "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            page = client.post(f"{collection}/points/scroll", json=body).raise_for_status().json()["result"]
            existing.update({point["id"]: point["payload"].get("revision") for point in page["points"]})
            offset = page["next_page_offset"]
            if offset is None:
                break
        changed = [point for point in desired if desired[point]["revision"] != existing.get(point)]
        for start in range(0, len(changed), 16):
            batch = changed[start:start + 16]
            texts = [f"{desired[point]['title']}\n{desired[point]['content']}" for point in batch]
            vectors = embed(texts)
            points = [
                {"id": point, "vector": vector, "payload": {**desired[point], "doc_id": desired[point]["id"]}}
                for point, vector in zip(batch, vectors, strict=True)
            ]
            client.put(f"{collection}/points?wait=true", json={"points": points}).raise_for_status()
        stale = list(existing.keys() - desired.keys())
        for start in range(0, len(stale), 128):
            client.post(f"{collection}/points/delete?wait=true", json={
                "points": stale[start:start + 128],
            }).raise_for_status()
    return len(rows), bool(changed or stale)
