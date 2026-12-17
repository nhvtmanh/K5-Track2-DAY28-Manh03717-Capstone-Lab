from typing import Annotated, Literal

from mcp.server.fastmcp import Context
from pydantic import Field
from psycopg import sql

from mcp_common import app_for, guarded, server
from storage import db_connect, pipeline


mcp = server("mcp-data")
AccountId = Annotated[str, Field(pattern=r"^C-[0-9]+$", max_length=64)]
Limit = Annotated[int, Field(ge=1, le=200)]
Segment = Literal["sme", "mid", "enterprise"]
DATASETS = {
    "crm.accounts": {"source": "CRM", "description": "Khách hàng, vùng, phân khúc, trạng thái và hạn mức (VND)."},
    "erp.orders": {"source": "ERP", "description": "Đơn hàng, số tiền (VND) và trạng thái."},
    "erp.credit_requests": {"source": "ERP", "description": "Yêu cầu nâng hạn mức và trạng thái xử lý."},
    "gold.account_facts": {"source": "Gold", "description": "Số liệu theo khách, doanh thu gồm confirmed và paid."},
    "gold.region_summary": {"source": "Gold", "description": "Tổng hợp số liệu theo vùng."},
    "docs": {"source": "Qdrant", "description": "Tài liệu chính sách, phân quyền theo min_role."},
}


@mcp.tool()
@guarded("describe_dataset")
async def describe_dataset(ctx: Context, name: str | None = None) -> dict:
    """Mô tả nguồn dữ liệu. Bỏ trống name để liệt kê. Mọi vai trò được phép xem mô tả."""
    if name is None:
        return {"datasets": DATASETS}
    if name not in DATASETS:
        return {"error": {"status": 404, "message": "Không tìm thấy dataset."}}
    return {"name": name, **DATASETS[name]}


async def read_table(schema, table, columns, filters, limit):
    conditions = [(column, value) for column, value in filters.items() if value is not None]
    where = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(
        sql.SQL("{} = %s").format(sql.Identifier(column)) for column, _ in conditions
    ) if conditions else sql.SQL("")
    query = sql.SQL("SELECT {} FROM {}{} ORDER BY id LIMIT %s").format(
        sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(schema, table), where,
    )
    async with await db_connect() as db:
        result = await db.execute(query, [*(value for _, value in conditions), limit])
        rows = await result.fetchall()
    for row in rows:
        row["updated_at"] = row["updated_at"].isoformat()
    return {"rows": rows}


@mcp.tool()
@guarded("read_crm")
async def read_crm(
    ctx: Context, account_id: AccountId | None = None,
    region: Annotated[str, Field(min_length=1, max_length=100)] | None = None,
    segment: Segment | None = None, limit: Limit = 20,
) -> dict:
    """Đọc tên, vùng và hạn mức CRM theo mã khách C-<số>, vùng hoặc phân khúc. Viewer trở lên."""
    return await read_table(
        "crm", "accounts", ("id", "display_name", "region", "segment", "status", "credit_vnd", "updated_at"),
        {"id": account_id, "region": region, "segment": segment}, limit,
    )


@mcp.tool()
@guarded("read_erp")
async def read_erp(
    ctx: Context, account_id: AccountId | None = None,
    kind: Literal["orders", "credit_requests"] = "orders",
    status: Annotated[str, Field(min_length=1, max_length=16)] | None = None, limit: Limit = 20,
) -> dict:
    """Đọc đơn hàng hoặc yêu cầu nâng hạn mức của khách. Chỉ analyst/admin được dùng."""
    if kind == "orders":
        columns = ("id", "account_id", "amount_vnd", "status", "updated_at")
        statuses = {"draft", "confirmed", "paid"}
    else:
        columns = ("id", "account_id", "requested_vnd", "reason", "status", "updated_at")
        statuses = {"submitted", "approved", "rejected"}
    if status is not None and status not in statuses:
        return {"error": {"status": 422, "message": "Trạng thái không hợp lệ cho loại bản ghi."}}
    return await read_table("erp", kind, columns, {"account_id": account_id, "status": status}, limit)


@mcp.tool()
@guarded("query_gold")
async def query_gold(
    ctx: Context, view: Literal["account_facts", "region_summary"] = "account_facts",
    account_id: AccountId | None = None,
) -> dict:
    """Đọc Gold đã công bố theo khách hoặc vùng. Trả gold_version và doanh thu confirmed + paid. Viewer trở lên."""
    if view == "region_summary" and account_id is not None:
        return {"error": {"status": 422, "message": "account_id chỉ dùng với account_facts."}}
    return await pipeline(f"/facts/{account_id}" if account_id else f"/gold/{view}")


@mcp.tool()
@guarded("get_lineage")
async def get_lineage(ctx: Context, limit: Limit = 10) -> dict:
    """Đọc dòng dõi pipeline gần nhất để giải thích nguồn gốc và phiên bản dữ liệu. Viewer trở lên."""
    return await pipeline("/lineage/events", {"limit": limit})


app = app_for(mcp)
