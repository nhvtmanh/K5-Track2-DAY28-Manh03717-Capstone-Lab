import logging
import os

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from auth import TOOL_ROLES, allowed, equal, issue, verify
from clients import MCPGateway, ask_research_agent


app = FastAPI()
gateway = MCPGateway()
log = logging.getLogger(__name__)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ToolCall(BaseModel):
    tool: str = Field(min_length=1, max_length=80)
    args: dict = Field(default_factory=dict)


def authenticate(authorization: str = Header(default="")):
    try:
        return verify(authorization)
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Token thiếu hoặc không hợp lệ", headers={"WWW-Authenticate": "Bearer"}) from None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/auth/login")
def login(body: Login):
    accounts = {"viewer": os.environ["VIEWER_PASSWORD"], "analyst": os.environ["ANALYST_PASSWORD"]}
    stored = accounts.get(body.username)
    if not equal(body.password, stored or accounts["viewer"]) or stored is None:
        raise HTTPException(401, "Sai thông tin đăng nhập")
    return {"access_token": issue(body.username, body.username), "token_type": "bearer", "role": body.username}


@app.post("/tools/call")
async def call_tool(body: ToolCall, request: Request, claims=Depends(authenticate)):
    if body.tool not in TOOL_ROLES:
        raise HTTPException(404, "Công cụ không tồn tại")
    if not allowed(body.tool, claims):
        raise HTTPException(403, "Vai trò không có quyền gọi công cụ này")
    if body.tool == "run_python":
        raise HTTPException(503, "Sandbox chưa được cấu hình")
    question = body.args.get("question")
    if body.tool == "ask_research_agent" and (not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000):
        raise HTTPException(422, "question phải có 1–1000 ký tự")
    try:
        if body.tool == "ask_research_agent":
            result = await ask_research_agent(question)
        else:
            result = await gateway.call(
                body.tool, body.args, request.headers["authorization"], claims.role, request.headers.get("traceparent")
            )
    except Exception as exc:
        log.warning("Tool %s request failed (%s)", body.tool, type(exc).__name__)
        raise HTTPException(502, "Không thể gọi công cụ") from None
    if "error" in result:
        raise HTTPException(result["error"]["status"], result["error"]["message"])
    return {"tool": body.tool, "result": result}


@app.get("/metrics")
def metrics(authorization: str = Header(default="")):
    token = os.environ.get("METRICS_TOKEN", "")
    if not token or not equal(authorization, f"Bearer {token}"):
        authenticate(authorization)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
