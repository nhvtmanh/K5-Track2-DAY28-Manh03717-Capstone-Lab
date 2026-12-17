import base64
import json
import math
import os
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from uuid import uuid4

from live_client import bearer, read_env, request


JOBS = {
    "agent-api", "litellm", "mcp-data", "mcp-knowledge", "mcp-actions",
    "pipeline", "research-agent", "sandbox-runner", "qdrant", "prometheus",
}
RULES = {"AgentAvailabilityLow", "AgentLatencyHigh", "PipelineStalled", "PipelineErrors", "ScrapeDown"}
DATA_SOURCE = "day28-prometheus"


def basic(username, password):
    encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def wait_for(description, probe, timeout=100):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            if result := probe():
                print(f"PASS {description} ({time.monotonic() - start:.1f}s)", flush=True)
                return result
        except HTTPError as exc:
            if exc.code not in {404, 502, 503}:
                raise
        except OSError:
            pass
        time.sleep(3)
    raise AssertionError(f"Timed out waiting for {description}")


class Checkpoint:
    def __init__(self):
        self.env_file = os.environ["CAPSTONE_ENV_FILE"]
        self.config = read_env(self.env_file)
        self.agent_key = read_env(os.environ["AGENT_ENV_FILE"])["AGENT_LITELLM_KEY"]
        self.grafana = basic("admin", self.config["GRAFANA_ADMIN_PASSWORD"])
        self.langfuse = basic(
            self.config["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"], self.config["LANGFUSE_INIT_PROJECT_SECRET_KEY"]
        )
        self.thread = str(uuid4())
        self.lite_session = f"cp6-lite-{uuid4()}"

    def compose(self, *args):
        subprocess.run(["docker", "compose", "--env-file", self.env_file, *args], check=True)

    def prom(self, path):
        response, _ = request(28106, path, timeout=10)
        assert response["status"] == "success", response
        return response["data"]

    def targets(self):
        return self.prom("/api/v1/targets?state=active")["activeTargets"]

    def all_up(self):
        targets = self.targets()
        assert len(targets) == len(JOBS), [target["labels"]["job"] for target in targets]
        return {target["labels"]["job"] for target in targets if target["health"] == "up"} == JOBS

    def check_scrape(self):
        wait_for("Prometheus 10/10 targets UP", self.all_up)
        for target in sorted(self.targets(), key=lambda item: item["labels"]["job"]):
            print(f"  {target['labels']['job']}: {target['scrapeUrl']}", flush=True)
        rules = self.prom("/api/v1/rules")
        loaded = {rule["name"] for group in rules["groups"] for rule in group["rules"] if rule["type"] == "alerting"}
        assert RULES <= loaded, loaded
        print("PASS SLO rules loaded: " + ", ".join(sorted(RULES)), flush=True)

    def login(self, role):
        result, _ = request(28101, "/auth/login", {
            "username": role, "password": self.config[f"{role.upper()}_PASSWORD"],
        })
        return bearer(result["access_token"])

    def exercise(self):
        analyst = self.login("analyst")
        viewer = self.login("viewer")
        gold, _ = request(28116, "/gold/account_facts", headers=bearer(self.config["PIPELINE_TOKEN"]))
        account = gold["rows"][0]["account_id"]
        result, _ = request(28101, "/chat", {
            "thread_id": self.thread,
            "message": f"Hạn mức tín dụng hiện tại của {account} là bao nhiêu? Gọi CRM để đối chiếu.",
        }, analyst, timeout=150)
        assert result["status"] == "done" and "read_crm" in result["tool_calls"], result
        request(28101, "/tools/call", {"tool": "read_erp", "args": {"account_id": account}}, viewer, expected=403)
        run, _ = request(28101, "/tools/call", {"tool": "run_python", "args": {"code": "print(sum(range(1, 11)))"}}, analyst)
        assert run["result"]["exit_code"] == 0 and run["result"]["stdout"].strip() == "55", run
        research, _ = request(28101, "/tools/call", {
            "tool": "ask_research_agent", "args": {"question": "Trần hạn mức SME, Mid và Enterprise là bao nhiêu?"},
        }, analyst)
        assert research["result"]["sources"], research
        llm, _ = request(28108, "/v1/chat/completions", {
            "model": "llm", "messages": [{"role": "user", "content": "Trả lời ngắn bằng một từ: OK."}],
            "metadata": {"session_id": self.lite_session, "trace_name": "litellm-acompletion"},
        }, bearer(self.agent_key))
        assert llm["choices"][0]["message"]["content"], llm
        print("PASS generated live chat, MCP authorization, sandbox, A2A and LiteLLM traffic", flush=True)

    def grafana_query(self, expression):
        query = urlencode({"query": expression})
        body, _ = request(
            28105, f"/api/datasources/proxy/uid/{DATA_SOURCE}/api/v1/query?{query}", headers=self.grafana, timeout=10,
        )
        assert body["status"] == "success", body
        return [float(item["value"][1]) for item in body["data"]["result"] if math.isfinite(float(item["value"][1]))]

    def panels(self):
        data, _ = request(28105, "/api/dashboards/uid/day28-platform", headers=self.grafana)
        assert data["meta"]["provisioned"]
        panels = data["dashboard"]["panels"]
        assert len(panels) >= 12

        def sampled():
            values = {}
            for pane in panels:
                assert pane["datasource"]["uid"] == DATA_SOURCE
                values[pane["title"]] = [self.grafana_query(query["expr"]) for query in pane["targets"]]
            return values if sum(all(series) for series in values.values()) == len(panels) else None

        values = wait_for(f"Grafana {len(panels)}/{len(panels)} provisioned panels have live finite data", sampled, timeout=90)
        for title, series in values.items():
            print(f"  {title}: " + " | ".join(f"{len(samples)} series, first={samples[0]:.6g}" for samples in series), flush=True)

    def traces(self):
        def find(session, name, matches):
            params = urlencode({"sessionId": session, "name": name, "limit": 20})
            result, _ = request(28109, "/api/public/traces?" + params, headers=self.langfuse, timeout=10)
            for candidate in result["data"]:
                detail, _ = request(28109, f"/api/public/traces/{candidate['id']}", headers=self.langfuse, timeout=10)
                if matches(detail["observations"]):
                    return detail
            return None

        agent = wait_for("Langfuse agent-chat trace with CHAT and read_crm spans",
                         lambda: find(f"analyst:{self.thread}", "agent-chat", lambda spans: (
                             {"CHAT", "read_crm"} <= {span["name"] for span in spans}
                         )))
        lite = wait_for("Langfuse LiteLLM completion trace with a generation",
                        lambda: find(self.lite_session, "litellm-acompletion", lambda spans: any(
                            span["type"] == "GENERATION" for span in spans
                        )))
        assert agent["id"] != lite["id"]
        secrets = [
            value for name, value in self.config.items()
            if len(value) >= 16 and any(word in name for word in ("PASSWORD", "SECRET", "TOKEN", "KEY"))
        ]
        secrets.append(self.agent_key)
        combined = json.dumps([agent, lite], ensure_ascii=False)
        assert not any(secret in combined for secret in secrets), "Trace contains credentials"
        print(f"  agent-chat trace ID: {agent['id']}", flush=True)
        print(f"  litellm-acompletion trace ID: {lite['id']}", flush=True)
        print("PASS inspected traces contain no configured credentials", flush=True)

    def alert_state(self):
        matches = [
            alert for alert in self.prom("/api/v1/alerts")["alerts"]
            if alert["labels"].get("alertname") == "ScrapeDown" and alert["labels"].get("job") == "pipeline"
        ]
        return matches[0]["state"] if matches else None

    def alert_recovery(self):
        assert self.all_up() and self.alert_state() is None
        try:
            self.compose("stop", "pipeline")
            wait_for("pipeline ScrapeDown becomes pending", lambda: self.alert_state() == "pending", timeout=50)
            wait_for("pipeline ScrapeDown fires after its one-minute hold", lambda: self.alert_state() == "firing")
        finally:
            self.compose("start", "pipeline")
        wait_for("pipeline scrape recovers and ScrapeDown clears", lambda: self.all_up() and self.alert_state() is None)


if __name__ == "__main__":
    check = Checkpoint()
    check.check_scrape()
    check.exercise()
    check.panels()
    check.traces()
    check.alert_recovery()
    print("CP6 verified", flush=True)
