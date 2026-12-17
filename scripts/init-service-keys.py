import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE = "http://127.0.0.1:28108"


def load(path):
    return dict(
        line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
        if line and "=" in line and not line.startswith("#")
    )


def call(path, key, payload=None):
    request = Request(
        BASE + path, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    with urlopen(request, timeout=20) as result:
        return json.load(result)


def provision(path, variable, alias, models, budget, master_key):
    permission = {"mcp_servers": ["mcp_data", "mcp_knowledge", "mcp_actions"]} if alias == "agent-api" else {}
    if path.exists():
        key = load(path).get(variable)
        if key:
            try:
                aliases = call("/v1/models", key)["data"]
                if {entry["id"] for entry in aliases} == set(models):
                    if permission:
                        info = call("/key/info", key).get("info") or {}
                        current = info.get("object_permission") or {}
                        if set(current.get("mcp_servers") or []) != set(permission["mcp_servers"]):
                            call("/key/update", master_key, {"key": key, "object_permission": permission})
                    print(f"PASS: existing {alias} key")
                    return
            except HTTPError as exc:
                if exc.code not in {401, 403}:
                    raise
    payload = {"key_alias": alias, "models": models, "max_budget": budget}
    if permission:
        payload["object_permission"] = permission
    result = call("/key/generate", master_key, payload)
    os.umask(0o077)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(f"{variable}={result['key']}\n", encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(path)
    print(f"PASS: created {alias} key")


def main():
    import sys

    groups = {
        "pipeline": [("PIPELINE_ENV_FILE", "PIPELINE_EMBED_KEY", "pipeline-embed", ["embed"], 0.25)],
        "cp4": [
            ("KNOWLEDGE_ENV_FILE", "KNOWLEDGE_EMBED_KEY", "knowledge-embed", ["embed"], 0.25),
            ("AGENT_ENV_FILE", "AGENT_LITELLM_KEY", "agent-api", ["llm", "embed"], 1.0),
            ("RESEARCH_ENV_FILE", "RESEARCH_LITELLM_KEY", "research-agent", ["llm"], 0.5),
        ],
    }
    if len(sys.argv) != 2 or sys.argv[1] not in groups:
        raise SystemExit("Usage: init-service-keys.py {pipeline|cp4}")
    env = load(Path(os.environ["CAPSTONE_ENV_FILE"]))
    for filename, variable, alias, models, budget in groups[sys.argv[1]]:
        provision(Path(os.environ[filename]), variable, alias, models, budget, env["LITELLM_MASTER_KEY"])


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise SystemExit(f"LiteLLM returned HTTP {exc.code} while provisioning a service key") from None
