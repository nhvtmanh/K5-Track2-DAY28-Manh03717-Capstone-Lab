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


def main():
    env = load(Path(os.environ["CAPSTONE_ENV_FILE"]))
    path = Path(os.environ["PIPELINE_ENV_FILE"])
    if path.exists():
        key = load(path).get("PIPELINE_EMBED_KEY")
        if key:
            try:
                aliases = call("/v1/models", key)["data"]
                if {entry["id"] for entry in aliases} == {"embed"}:
                    print("PASS: existing pipeline embedding key")
                    return
            except HTTPError as exc:
                if exc.code not in {401, 403}:
                    raise
    result = call("/key/generate", env["LITELLM_MASTER_KEY"], {
        "key_alias": "pipeline-embed", "models": ["embed"], "max_budget": 0.25,
    })
    os.umask(0o077)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(f"PIPELINE_EMBED_KEY={result['key']}\n", encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(path)
    print("PASS: created pipeline embedding key")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise SystemExit(f"LiteLLM returned HTTP {exc.code} while provisioning pipeline key") from None
