import json
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

BASE_URL = "http://127.0.0.1:28108"

env_file = Path.home() / ".config/capstone-lab/.env"

config = {}

for line in env_file.read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        key, value = line.split("=", 1)
        config[key.strip()] = value.strip()

master_key = config["LITELLM_MASTER_KEY"]

assert master_key, "Master key missing"


def request(path, api_key=None):
    headers = {}

    if api_key is not None:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        BASE_URL + path,
        headers=headers,
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read()

    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


print()
print("========================================")
print("CP1.6 - LITELLM AUTHENTICATION")
print("========================================")
print(datetime.now(timezone.utc).isoformat())

# 1. Missing API key
status, _ = request("/v1/models")

print("Missing API key: HTTP", status)

assert status == 401, "Missing API key was not rejected"

print("PASS: Missing API key rejected")

# 2. Invalid API key
status, _ = request(
    "/v1/models",
    "sk-invalid-cp1-test",
)

print("Invalid API key: HTTP", status)

assert status == 401, "Invalid API key was not rejected"

print("PASS: Invalid API key rejected")

# 3. Valid master key
status, body = request(
    "/v1/models",
    master_key,
)

print("Valid master key: HTTP", status)

assert status == 200, "Master key authentication failed"

result = json.loads(body)

models = {
    item["id"]
    for item in result["data"]
}

print("Available model aliases:", sorted(models))

assert {"llm", "embed"}.issubset(models)

print("PASS: Master key authentication")
print("PASS: Both required model aliases available")

print("===== LITELLM AUTHENTICATION PASSED =====")
