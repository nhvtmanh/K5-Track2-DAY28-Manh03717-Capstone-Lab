import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from live_client import read_env


BASE = "http://127.0.0.1:28108"


def proxy(path, credential, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(
        BASE + path, data=body,
        headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        return response.read()


def can_scrape(key):
    try:
        return b"# HELP" in proxy("/metrics/", key)
    except HTTPError as exc:
        if exc.code not in {401, 403}:
            raise
        return False


def write_secret(path, value):
    if path.exists():
        if path.read_text(encoding="utf-8") == value:
            return
        path.chmod(0o600)
    path.write_text(value, encoding="utf-8")
    # The private parent directory protects the host file. The read-only
    # per-file Compose mount lets the unprivileged Prometheus user read it.
    path.chmod(0o444)


def main():
    env = read_env(os.environ["CAPSTONE_ENV_FILE"])
    directory = Path(os.environ["OBS_CREDENTIAL_DIR"])
    os.umask(0o077)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    path = directory / "litellm_metrics_key"
    key = path.read_text(encoding="utf-8").strip() if path.exists() else None
    if not key or not can_scrape(key):
        response = proxy("/key/generate", env["LITELLM_MASTER_KEY"], {
            "key_alias": "prometheus-metrics", "models": ["no-default-models"],
            "allowed_routes": ["/metrics", "/metrics/"],
        })
        key = json.loads(response)["key"]
        if not can_scrape(key):
            raise SystemExit("LiteLLM refused the dedicated metrics key")
    write_secret(path, key)
    write_secret(directory / "lab_metrics_token", env["METRICS_TOKEN"])
    write_secret(directory / "qdrant_metrics_key", env["QDRANT_METRICS_KEY"])
    print("PASS: scrape credentials prepared outside Git")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise SystemExit(f"LiteLLM returned HTTP {exc.code} while preparing scrape credentials") from None
