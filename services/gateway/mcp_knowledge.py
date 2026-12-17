import os
from typing import Annotated, Literal

import httpx
from mcp.server.fastmcp import Context
from pydantic import Field

from auth import DOCUMENT_ROLES, verify
from mcp_common import app_for, guarded, server
from storage import embeddings


mcp = server("mcp-knowledge")
Category = Literal["credit", "order", "data", "ops", "privacy", "agent", "vendor"]
PAYLOAD_FIELDS = ["doc_id", "title", "category", "min_role", "content"]


def role_filter(ctx):
    claims = verify(ctx.request_context.request.headers.get("authorization", ""))
    return {"key": "min_role", "match": {"any": DOCUMENT_ROLES[claims.role]}}


def client():
    return httpx.AsyncClient(
        base_url=os.environ["QDRANT_URL"], timeout=25, headers={"api-key": os.environ["QDRANT_API_KEY"]}
    )


@mcp.tool()
@guarded("search_documents")
async def search_documents(
    ctx: Context, query: Annotated[str, Field(min_length=1, max_length=1000)],
    top_k: Annotated[int, Field(ge=1, le=15)] = 4, category: Category | None = None,
) -> dict:
    """Tìm tài liệu theo ngữ nghĩa, có thể lọc nhóm. Mọi vai trò được tìm trong phạm vi min_role của mình."""
    filters = [role_filter(ctx)]
    if category is not None:
        filters.append({"key": "category", "match": {"value": category}})
    async with client() as qdrant, httpx.AsyncClient(timeout=30) as litellm:
        vector = await embeddings(litellm, query)
        response = await qdrant.post("/collections/docs/points/query", json={
            "query": vector, "filter": {"must": filters}, "limit": top_k,
            "with_payload": PAYLOAD_FIELDS, "with_vector": False,
        })
    points = response.raise_for_status().json()["result"]["points"]
    return {"documents": [{**point["payload"], "score": point["score"]} for point in points]}


@mcp.tool()
@guarded("get_document")
async def get_document(
    ctx: Context, doc_id: Annotated[str, Field(pattern=r"^DOC-[A-Z]+-[0-9]{2,}$", max_length=64)],
) -> dict:
    """Đọc một tài liệu theo mã DOC. Qdrant chỉ trả tài liệu thuộc phạm vi quyền người gọi."""
    filters = [role_filter(ctx), {"key": "doc_id", "match": {"value": doc_id}}]
    async with client() as qdrant:
        response = await qdrant.post("/collections/docs/points/scroll", json={
            "filter": {"must": filters}, "limit": 1, "with_payload": PAYLOAD_FIELDS, "with_vector": False,
        })
    points = response.raise_for_status().json()["result"]["points"]
    if not points:
        return {"error": {"status": 404, "message": "Không tìm thấy tài liệu trong phạm vi truy cập."}}
    return {"document": points[0]["payload"]}


app = app_for(mcp)
