import os

import httpx
import psycopg
from psycopg.rows import dict_row


async def db_connect():
    return await psycopg.AsyncConnection.connect(
        host="postgres", dbname="capstone", user="agent_app", password=os.environ["APP_DB_PASSWORD"],
        connect_timeout=5, row_factory=dict_row, options="-c statement_timeout=10000",
    )


async def pipeline(path, params=None):
    async with httpx.AsyncClient(base_url=os.environ["PIPELINE_URL"], timeout=15) as client:
        result = await client.get(
            path, params=params, headers={"Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"}
        )
    if result.status_code == 404:
        return {"error": {"status": 404, "message": "Không tìm thấy dữ liệu Gold đã công bố."}}
    return result.raise_for_status().json()


async def embeddings(client, query):
    result = await client.post(
        f"{os.environ['LITELLM_URL']}/v1/embeddings",
        headers={"Authorization": f"Bearer {os.environ['KNOWLEDGE_EMBED_KEY']}"},
        json={"model": "embed", "input": query},
    )
    vector = result.raise_for_status().json()["data"][0]["embedding"]
    if len(vector) != 384:
        raise ValueError("Invalid embedding dimension")
    return vector
