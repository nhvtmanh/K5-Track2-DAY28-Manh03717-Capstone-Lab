import base64
import hashlib
import hmac
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def read_env(path):
    return dict(
        line.split("=", 1) for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line and "=" in line and not line.startswith("#")
    )


def request(port, path, payload=None, headers=None, expected=200):
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        response = urlopen(req, timeout=95)
    except HTTPError as exc:
        if exc.code != expected:
            raise
        response = exc
    with response:
        assert response.status == expected, (path, response.status, expected)
        raw = response.read().decode()
        if response.headers.get_content_type() == "text/event-stream":
            value = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: ")]
        else:
            value = json.loads(raw) if raw else None
        return value, response.headers


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class MCP:
    def __init__(self, port, headers):
        self.port = port
        self.headers = {"Accept": "application/json, text/event-stream", **headers}

    def send(self, method, params=None, expected=200):
        rpc_id = str(uuid4())
        result, headers = request(self.port, "/mcp", {
            "jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {},
        }, self.headers, expected=expected)
        if session := headers.get("Mcp-Session-Id"):
            self.headers["Mcp-Session-Id"] = session
        if isinstance(result, list):
            result = next(item for item in result if item.get("id") == rpc_id)
        if expected == 200:
            assert "result" in result, result
            return result["result"]
        return result

    def initialize(self):
        response = self.send("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "verify-cp4", "version": "1.0.0"},
        })
        self.headers["MCP-Protocol-Version"] = response["protocolVersion"]
        request(self.port, "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.headers, 202)
        return self

    def tool(self, name, args):
        result = self.send("tools/call", {"name": name, "arguments": args})
        if "structuredContent" in result:
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])


class Checkpoint:
    def __init__(self):
        self.path = os.environ["CAPSTONE_ENV_FILE"]
        self.env = read_env(self.path)
        self.agent_key = read_env(os.environ["AGENT_ENV_FILE"])["AGENT_LITELLM_KEY"]
        self.viewer = self.login("viewer")
        self.analyst = self.login("analyst")

    def sql(self, code):
        return subprocess.check_output([
            "docker", "compose", "--env-file", self.path, "exec", "-T", "postgres",
            "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "capstone", "-c", code,
        ], text=True).strip()

    def login(self, role):
        result, _ = request(28101, "/auth/login", {
            "username": role, "password": self.env[f"{role.upper()}_PASSWORD"],
        })
        assert result["role"] == role and result["token_type"] == "bearer"
        return result["access_token"]

    def mint(self, role, *, ttl=120, issuer="vin-day28"):
        def encode(raw):
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        now = int(time.time())
        parts = ".".join([
            encode(b'{"alg":"HS256","typ":"JWT"}'),
            encode(json.dumps({
                "iss": issuer, "sub": "cp4-test", "role": role, "iat": now - 120, "exp": now + ttl,
            }).encode()),
        ])
        signature = hmac.new(self.env["JWT_SECRET"].encode(), parts.encode(), hashlib.sha256)
        return f"{parts}.{encode(signature.digest())}"

    def backend(self, tool, args, token, expected=200):
        body, _ = request(28101, "/tools/call", {"tool": tool, "args": args}, bearer(token), expected)
        return body["result"] if expected == 200 else body

    def through_gateway(self, token):
        headers = {
            "x-litellm-api-key": f"Bearer {self.agent_key}",
            **{f"x-mcp-{name}-authorization": f"Bearer {token}" for name in (
                "mcp_data", "mcp_knowledge", "mcp_actions"
            )},
        }
        return MCP(28108, headers).initialize()

    def access(self):
        request(28101, "/auth/login", {"username": "viewer", "password": "invalid"}, expected=401)
        for invalid in (self.mint("viewer", ttl=-1), self.mint("viewer", issuer="wrong"), self.mint("unknown")):
            self.backend("describe_dataset", {}, invalid, 401)
            MCP(28112, bearer(invalid)).send("tools/list", expected=401)
        for port in (28112, 28113, 28114):
            MCP(port, {}).send("tools/list", expected=401)
        print("PASS JWT login; expired JWT, wrong issuer, unknown role and missing credentials rejected", flush=True)

        gateway = self.through_gateway(self.analyst)
        tools = {tool["name"] for tool in gateway.send("tools/list")["tools"]}
        expected = {
            "mcp_data-describe_dataset", "mcp_data-read_crm", "mcp_data-read_erp",
            "mcp_data-query_gold", "mcp_data-get_lineage", "mcp_knowledge-search_documents",
            "mcp_knowledge-get_document", "mcp_actions-create_credit_request",
        }
        assert expected <= tools, tools
        print(f"PASS LiteLLM /mcp tools/list ({len(expected)}): " + ", ".join(sorted(expected)), flush=True)
        research_key = read_env(os.environ["RESEARCH_ENV_FILE"])["RESEARCH_LITELLM_KEY"]
        try:
            research_mcp = MCP(28108, {
                "x-litellm-api-key": f"Bearer {research_key}",
                "x-mcp-mcp_data-authorization": f"Bearer {self.analyst}",
            }).initialize()
            assert not research_mcp.send("tools/list")["tools"]
        except HTTPError as exc:
            assert exc.code in {401, 403}, exc.code
        print("PASS research virtual key does not grant access to the LiteLLM MCP tools", flush=True)
        for token, budget in ((self.agent_key, 1.0), (research_key, 0.5)):
            key_info, _ = request(28108, "/key/info", headers=bearer(token))
            assert float(key_info["info"]["max_budget"]) == budget
        print("PASS LiteLLM virtual key budgets: agent-api=1.0 USD, research-agent=0.5 USD", flush=True)
        account = self.sql("SELECT account_id FROM erp.orders ORDER BY id LIMIT 1")
        args = {"account_id": account, "kind": "orders"}
        self.backend("read_erp", args, self.viewer, 403)
        viewer = MCP(28112, bearer(self.viewer)).initialize()
        assert viewer.tool("read_erp", args)["error"]["status"] == 403
        denied = self.through_gateway(self.viewer).tool("mcp_data-read_erp", args)
        assert denied["error"]["status"] == 403
        assert self.backend("read_erp", args, self.analyst)["rows"]
        crm = self.backend("read_crm", {"account_id": account}, self.viewer)["rows"][0]
        assert crm["id"] == account
        assert crm["credit_vnd"] == int(self.sql(f"SELECT credit_vnd FROM crm.accounts WHERE id='{account}'"))
        gold = self.backend("query_gold", {"account_id": account}, self.viewer)
        published, _ = request(28116, "/publication", headers=bearer(self.env["PIPELINE_TOKEN"]))
        assert gold["account_id"] == account and gold["gold_version"] == published["gold_version"]
        assert self.backend("get_lineage", {"limit": 1}, self.viewer)["events"]
        print("PASS viewer read_erp denied by backend, direct MCP and LiteLLM; analyst can read ERP; CRM, Gold and lineage match", flush=True)
        return account

    def visibility(self):
        fixtures = json.loads((Path(os.environ["SEED_DIR"]) / "documents.json").read_text(encoding="utf-8"))
        restricted = next(doc for doc in fixtures if doc["min_role"] == "analyst")
        args = {"doc_id": restricted["id"]}
        self.backend("get_document", args, self.viewer, 404)
        assert self.backend("get_document", args, self.analyst)["document"]["doc_id"] == restricted["id"]
        research = MCP(28113, bearer(self.mint("research"))).initialize()
        assert research.tool("get_document", args)["error"]["status"] == 404
        research_data = MCP(28112, bearer(self.mint("research"))).initialize()
        assert research_data.tool("read_crm", {})["error"]["status"] == 403
        results = self.backend("search_documents", {"query": restricted["title"], "top_k": 10}, self.viewer)
        assert results["documents"] and all(doc["min_role"] == "viewer" for doc in results["documents"])
        print(f"PASS Qdrant role filters for search and direct lookup; {restricted['id']} visible to analyst only among checked roles", flush=True)

    def idempotency(self, account):
        key = f"cp4-check-{uuid4()}"
        args = {
            "account_id": account, "requested_vnd": 12000000,
            "reason": "Xác minh idempotency CP4", "idempotency_key": key,
        }
        try:
            self.backend("create_credit_request", args, self.viewer, 403)
            denied = MCP(28114, bearer(self.viewer)).initialize().tool("create_credit_request", args)
            assert denied["error"]["status"] == 403
            assert self.sql(f"SELECT count(*) FROM erp.credit_requests WHERE idempotency_key='{key}'") == "0"
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(self.backend, "create_credit_request", args, self.analyst) for _ in range(2)]
                first, second = [future.result() for future in futures]
            assert first["request_id"] == second["request_id"]
            assert {first["created"], second["created"]} == {True, False}
            assert {first["idempotent_replay"], second["idempotent_replay"]} == {True, False}
            assert self.sql(
                f"SELECT count(*), min(status) FROM erp.credit_requests WHERE idempotency_key='{key}'"
            ) == "1|submitted"
            self.backend("create_credit_request", {**args, "requested_vnd": 13000000}, self.analyst, 409)
            print("PASS two concurrent calls, one submitted ERP row, same request ID, changed payload rejected", flush=True)
        finally:
            self.sql(f"DELETE FROM erp.credit_requests WHERE idempotency_key='{key}'")

    def a2a(self):
        credit_rows = self.sql("SELECT count(*) FROM erp.credit_requests")
        card, _ = request(28111, "/.well-known/agent-card.json")
        assert card["name"] and card["url"] and card["skills"][0]["id"] == "policy-research"
        print("PASS public A2A agent card with policy-research skill", flush=True)
        question = "Trần hạn mức tín dụng theo phân khúc SME, Mid và Enterprise là bao nhiêu?"
        params = {"message": {
            "kind": "message", "role": "user", "messageId": str(uuid4()),
            "parts": [{"kind": "text", "text": question}],
        }}
        rpc = {"jsonrpc": "2.0", "id": str(uuid4()), "method": "message/stream", "params": params}
        request(28111, "/", rpc, expected=401)
        response, _ = request(28111, "/", rpc, bearer(self.env["A2A_TOKEN"]))
        events = [message["result"] for message in response]
        states = [event["status"]["state"] for event in events if "status" in event]
        assert "working" in states and states[-1] == "completed", states
        artifacts = {event["artifact"]["name"]: event["artifact"]["parts"] for event in events if "artifact" in event}
        answer = artifacts["answer"][0]["text"]
        sources = artifacts["sources"][0]["data"]["doc_ids"]
        fixture = json.loads((Path(os.environ["SEED_DIR"]) / "documents.json").read_text(encoding="utf-8"))
        cap = next(doc for doc in fixture if doc["title"] == "Trần hạn mức theo phân khúc")
        assert cap["id"] in sources and f"[{cap['id']}]" in answer, (answer, sources)
        for short, number in (("400 triệu", "400000000"), ("2 tỷ", "2000000000"), ("10 tỷ", "10000000000")):
            assert short in answer.lower() or number in answer.replace(".", "").replace(",", "").replace(" ", ""), answer
        bad = {"jsonrpc": "2.0", "id": str(uuid4()), "method": "message/send", "params": {"message": {
            "kind": "message", "role": "user", "messageId": str(uuid4()),
            "parts": [{"kind": "text", "text": "x" * 1001}],
        }}}
        failed, _ = request(28111, "/", bad, bearer(self.env["A2A_TOKEN"]))
        assert failed["result"]["status"]["state"] == "failed"
        assert failed["result"]["status"]["message"]["parts"][0]["text"]
        self.backend("ask_research_agent", {"question": question}, self.viewer, 403)
        via_backend = self.backend("ask_research_agent", {"question": question}, self.analyst)
        assert cap["id"] in via_backend["sources"] and via_backend["task_id"]
        assert credit_rows == self.sql("SELECT count(*) FROM erp.credit_requests")
        print(f"PASS A2A POST 401 without token; stream working -> completed, sources={sources}; invalid input -> failed", flush=True)
        print("  " + answer.replace("\n", " "), flush=True)
        print("PASS backend A2A tool denies viewer, completes for analyst and leaves ERP row count unchanged", flush=True)


if __name__ == "__main__":
    print(f"CP4 live verification started {datetime.now(timezone.utc).isoformat()}", flush=True)
    check = Checkpoint()
    selected = check.access()
    check.visibility()
    check.idempotency(selected)
    check.a2a()
    print(f"CP4 verified {datetime.now(timezone.utc).isoformat()}", flush=True)
