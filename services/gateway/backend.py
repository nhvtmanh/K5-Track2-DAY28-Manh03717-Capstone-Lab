import logging
import os
import time
from uuid import uuid4

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from auth import TOOL_ROLES, allowed, equal, issue, verify
from auth import READERS, WRITERS
from chat import CHAT_SECONDS, CHATS, ChatAgent, latest_turn, resume_value, runtime, text_of, thread_config, thread_lock
from clients import MCPGateway, ask_research_agent, sandbox
from tracing import AgentTrace


app = FastAPI(lifespan=runtime)
gateway = MCPGateway()
log = logging.getLogger(__name__)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ToolCall(BaseModel):
    tool: str = Field(min_length=1, max_length=80)
    args: dict = Field(default_factory=dict)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")


class ResumeRequest(BaseModel):
    thread_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    approve: bool = Field(strict=True)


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
    if body.tool == "create_credit_request":
        raise HTTPException(403, "Dùng /chat và /chat/resume để duyệt yêu cầu ghi ERP")
    code = body.args.get("code")
    if body.tool == "run_python" and (not isinstance(code, str) or not 1 <= len(code) <= 8000):
        raise HTTPException(422, "code phải có 1–8000 ký tự")
    question = body.args.get("question")
    if body.tool == "ask_research_agent" and (not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000):
        raise HTTPException(422, "question phải có 1–1000 ký tự")
    try:
        if body.tool == "ask_research_agent":
            result = await ask_research_agent(question)
        elif body.tool == "run_python":
            result = await sandbox("/run", code)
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


@app.get("/sandbox/probe")
async def sandbox_probe(claims=Depends(authenticate)):
    if not allowed("run_python", claims):
        raise HTTPException(403, "Vai trò không có quyền sử dụng sandbox")
    result = await sandbox("/probe")
    if "error" in result:
        raise HTTPException(result["error"]["status"], result["error"]["message"])
    return result


def chat_agent(request, claims, config, question, trace):
    return ChatAgent(
        request.app, gateway, claims, request.headers["authorization"],
        request.headers.get("traceparent"), config, question, trace,
    )


@app.post("/chat")
async def chat(body: ChatRequest, request: Request, claims=Depends(authenticate)):
    if claims.role not in READERS:
        raise HTTPException(403, "Vai trò không có quyền chat")
    if not body.message.strip():
        raise HTTPException(422, "Tin nhắn rỗng")
    thread_id = body.thread_id or str(uuid4())
    return await run_chat(request, claims, thread_id, message=body.message)


@app.post("/chat/resume")
async def resume(body: ResumeRequest, request: Request, claims=Depends(authenticate)):
    if claims.role not in WRITERS:
        raise HTTPException(403, "Vai trò không có quyền phê duyệt")
    return await run_chat(request, claims, body.thread_id, approval=body.approve)


async def run_chat(request, claims, thread_id, message=None, approval=None):
    started = time.monotonic()
    config = thread_config(claims.sub, thread_id)
    outcome = "error"
    trace = AgentTrace(claims.sub, config["configurable"]["thread_id"])
    try:
        async with thread_lock(config):
            if message is None:
                checkpoint = await request.app.state.checkpointer.aget_tuple(config)
                if checkpoint is None:
                    raise HTTPException(404, "Không tìm thấy hội thoại")
                history = latest_turn(checkpoint.checkpoint["channel_values"].get("messages", []))
                if not history:
                    raise HTTPException(409, "Hội thoại chưa có yêu cầu duyệt")
                question = text_of(history[0])
            else:
                question = message
            agent = chat_agent(request, claims, config, question, trace)
            graph = await agent.graph()
            state = await graph.aget_state(config)
            pending = any(task.interrupts for task in state.tasks)
            if pending != (message is None):
                raise HTTPException(409, "Hội thoại đang chờ duyệt" if pending else "Không có yêu cầu chờ duyệt")
            value = resume_value(approval, claims.sub) if pending else {"messages": [{"role": "user", "content": message}]}
            await agent.invoke(graph, value)
            response = await agent.response(graph, thread_id)
            outcome = response["status"]
            return response
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("Chat failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Trợ lý không hoàn thành được lượt hỏi") from None
    finally:
        CHATS.labels(outcome).inc()
        CHAT_SECONDS.observe(time.monotonic() - started)
        await trace.flush(outcome)


@app.get("/threads/{thread_id}")
async def thread(thread_id: str, request: Request, claims=Depends(authenticate)):
    checkpoint = await request.app.state.checkpointer.aget_tuple(thread_config(claims.sub, thread_id))
    if checkpoint is None:
        raise HTTPException(404, "Không tìm thấy hội thoại")
    history = checkpoint.checkpoint["channel_values"].get("messages", [])
    return {
        "thread_id": thread_id, "messages": len(history), "checkpoint_id": checkpoint.checkpoint["id"],
        "last": [{"role": item.type, "content": text_of(item)} for item in history[-6:]],
    }


@app.get("/metrics")
def metrics(authorization: str = Header(default="")):
    token = os.environ.get("METRICS_TOKEN", "")
    if not token or not equal(authorization, f"Bearer {token}"):
        authenticate(authorization)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
