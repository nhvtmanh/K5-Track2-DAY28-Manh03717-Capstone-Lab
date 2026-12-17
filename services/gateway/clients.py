import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from auth import TOOL_ROLES


MCP_ALIASES = {
    "describe_dataset": "mcp_data", "read_crm": "mcp_data", "read_erp": "mcp_data",
    "query_gold": "mcp_data", "get_lineage": "mcp_data",
    "search_documents": "mcp_knowledge", "get_document": "mcp_knowledge",
    "create_credit_request": "mcp_actions",
}


@asynccontextmanager
async def mcp_session(url, headers):
    async with asyncio.timeout(45):
        async with streamablehttp_client(url, headers, timeout=10, sse_read_timeout=35) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def result_object(result):
    if result.isError:
        return {"error": {"status": 422, "message": "Công cụ từ chối tham số hoặc không thực hiện được."}}
    if result.structuredContent is not None:
        return result.structuredContent
    for part in result.content:
        if part.type == "text":
            try:
                value = json.loads(part.text)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    raise ValueError("MCP returned no structured tool result")


class MCPGateway:
    def __init__(self):
        self.cache = {}
        self.lock = asyncio.Lock()

    def connect(self, authorization, traceparent=None, approval=None):
        headers = {
            "x-litellm-api-key": f"Bearer {os.environ['AGENT_LITELLM_KEY']}",
            **{f"x-mcp-{alias}-authorization": authorization for alias in set(MCP_ALIASES.values())},
        }
        if traceparent:
            headers["traceparent"] = traceparent
        if approval:
            headers["x-mcp-mcp_actions-x-credit-approval"] = approval
        return mcp_session(f"{os.environ['LITELLM_URL']}/mcp", headers)

    async def discover(self, session, role):
        async with self.lock:
            expires, tools = self.cache.get(role, (0, {}))
            if expires > time.monotonic():
                return tools
            response = await session.list_tools()
            listed = {tool.name: tool for tool in response.tools}
            tools = {
                short: listed[f"{alias}-{short}"] for short, alias in MCP_ALIASES.items()
                if role in TOOL_ROLES[short] and f"{alias}-{short}" in listed
            }
            expected = {tool for tool in MCP_ALIASES if role in TOOL_ROLES[tool]}
            if tools.keys() == expected:
                self.cache[role] = (time.monotonic() + 300, tools)
            return tools

    async def call(self, tool, args, authorization, role, traceparent=None, approval=None):
        async with self.connect(authorization, traceparent, approval) as session:
            tools = await self.discover(session, role)
            if tool not in tools:
                return {"error": {"status": 503, "message": "Công cụ chưa có trong MCP gateway."}}
            return result_object(await session.call_tool(tools[tool].name, args))


async def ask_research_agent(question):
    async with httpx.AsyncClient(timeout=80) as client:
        result = await client.post(
            os.environ["A2A_URL"], headers={"Authorization": f"Bearer {os.environ['A2A_TOKEN']}"},
            json={
                "jsonrpc": "2.0", "id": str(uuid4()), "method": "message/send",
                "params": {"message": {
                    "kind": "message", "role": "user", "messageId": str(uuid4()),
                    "parts": [{"kind": "text", "text": question}],
                }},
            },
        )
    payload = result.raise_for_status().json()
    task = payload.get("result", {})
    if task.get("status", {}).get("state") != "completed":
        return {"error": {"status": 502, "message": "Research agent không hoàn thành tác vụ."}}
    artifacts = {item["name"]: item["parts"] for item in task["artifacts"]}
    return {
        "answer": artifacts["answer"][0]["text"], "sources": artifacts["sources"][0]["data"]["doc_ids"],
        "task_id": task["id"],
    }


async def sandbox(path, code=None):
    async with httpx.AsyncClient(
        base_url=os.environ["SANDBOX_URL"], timeout=28,
        headers={"Authorization": f"Bearer {os.environ['SANDBOX_TOKEN']}"},
    ) as client:
        if code is None:
            result = await client.get(path)
        else:
            result = await client.post(path, json={"code": code})
    if result.status_code != 200:
        return {"error": {"status": result.status_code, "message": "Sandbox không thực thi được."}}
    return result.json()
