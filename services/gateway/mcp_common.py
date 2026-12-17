import os
from functools import wraps

import jwt
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from auth import allowed, equal, verify


CALLS = Counter("day28_mcp_tool_calls_total", "MCP tool calls", ("tool", "outcome"))
DISCOVERY_METHODS = {"initialize", "notifications/initialized", "tools/list", "ping"}


class AuthenticateMCP(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path != "/mcp":
            return await call_next(request)
        try:
            verify(request.headers.get("authorization", ""))
        except jwt.InvalidTokenError:
            discovery = request.headers.get("x-mcp-discovery", "")
            if request.method == "POST" and discovery and equal(discovery, os.environ["MCP_DISCOVERY_TOKEN"]):
                try:
                    envelope = await request.json()
                except (ValueError, UnicodeError):
                    envelope = None
                method = envelope.get("method") if isinstance(envelope, dict) else None
                if isinstance(method, str) and method in DISCOVERY_METHODS:
                    return await call_next(request)
            return JSONResponse({"error": "Missing or invalid JWT"}, status_code=401)
        return await call_next(request)


def server(name):
    mcp = FastMCP(
        name, stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"{name}:*", name, "127.0.0.1:*", "localhost:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
        ),
    )

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request):
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/metrics", methods=["GET"])
    async def metrics(request):
        try:
            verify(request.headers.get("authorization", ""))
        except jwt.InvalidTokenError:
            token = os.environ.get("METRICS_TOKEN", "")
            if not token or not equal(request.headers.get("authorization", ""), f"Bearer {token}"):
                return JSONResponse({"error": "Invalid credentials"}, status_code=401)
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return mcp


def app_for(mcp):
    app = mcp.streamable_http_app()
    app.add_middleware(AuthenticateMCP)
    return app


def guarded(tool):
    def decorator(function):
        @wraps(function)
        async def run(*args, **kwargs):
            ctx = kwargs.get("ctx") or next((arg for arg in args if isinstance(arg, Context)), None)
            claims = verify(ctx.request_context.request.headers.get("authorization", ""))
            if not allowed(tool, claims):
                CALLS.labels(tool, "denied").inc()
                return {"error": {"status": 403, "message": "Vai trò không có quyền gọi công cụ này."}}
            try:
                result = await function(*args, **kwargs)
            except Exception:
                CALLS.labels(tool, "error").inc()
                raise
            CALLS.labels(tool, "ok").inc()
            return result
        return run
    return decorator
