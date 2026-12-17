from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

from mcp.server.fastmcp import Context
from pydantic import Field
from psycopg.errors import ForeignKeyViolation

from approval import approved
from auth import verify
from mcp_common import app_for, guarded, server
from storage import db_connect


mcp = server("mcp-actions")


@mcp.tool()
@guarded("create_credit_request")
async def create_credit_request(
    ctx: Context,
    account_id: Annotated[str, Field(pattern=r"^C-[0-9]+$", max_length=64)],
    requested_vnd: Annotated[int, Field(gt=0, le=5_000_000_000, strict=True)],
    reason: Annotated[str, Field(min_length=1, max_length=1000)],
    idempotency_key: Annotated[str, Field(min_length=8, max_length=80)],
) -> dict:
    """Tạo yêu cầu đã được duyệt. Chỉ analyst/admin với xác nhận nội bộ khớp nội dung yêu cầu."""
    reason = reason.strip()
    if not reason or not idempotency_key.strip():
        return {"error": {"status": 422, "message": "Thiếu lý do hoặc khóa idempotency."}}
    headers = ctx.request_context.request.headers
    claims = verify(headers.get("authorization", ""))
    if not approved(headers.get("x-credit-approval", ""), claims.sub, account_id, requested_vnd, reason, idempotency_key):
        return {"error": {"status": 403, "message": "Thiếu phê duyệt nội bộ cho yêu cầu này."}}
    request_id = f"R-{uuid5(NAMESPACE_URL, 'vin-day28/credit-request/' + idempotency_key).int}"
    try:
        async with await db_connect() as db:
            inserted = await db.execute(
                """
                INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key)
                VALUES (%s, %s, %s, %s, 'submitted', %s)
                ON CONFLICT (idempotency_key) DO NOTHING RETURNING id, status
                """, (request_id, account_id, requested_vnd, reason, idempotency_key),
            )
            row = await inserted.fetchone()
            created = row is not None
            if not created:
                existing = await db.execute(
                    """
                    SELECT id, status, account_id, requested_vnd, reason
                    FROM erp.credit_requests WHERE idempotency_key = %s
                    """, (idempotency_key,),
                )
                row = await existing.fetchone()
                if row is None or (row["account_id"], row["requested_vnd"], row["reason"]) != (
                    account_id, requested_vnd, reason,
                ):
                    return {"error": {"status": 409, "message": "Khóa idempotency đã dùng cho nội dung khác."}}
    except ForeignKeyViolation:
        return {"error": {"status": 404, "message": "Tài khoản không tồn tại."}}
    return {"request_id": row["id"], "status": row["status"], "created": created, "idempotent_replay": not created}


app = app_for(mcp)
