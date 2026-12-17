import json
import os
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

BASE_URL = "http://127.0.0.1:28108"

secret_dir = Path.home() / ".config/capstone-lab"
env_file = secret_dir / ".env"
key_file = secret_dir / ".cp1-litellm.env"

config = {}

for line in env_file.read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        key, value = line.split("=", 1)
        config[key.strip()] = value.strip()

master_key = config["LITELLM_MASTER_KEY"]

assert master_key, "Master key missing"

print()
print("========================================")
print("CP1.6 - VIRTUAL KEY CREATION")
print("========================================")
print(datetime.now(timezone.utc).isoformat())

if key_file.exists():
    raise SystemExit(
        "STOP: Virtual key file already exists. "
        "Reuse or verify the existing key."
    )

payload = {
    "key_alias": "cp1-integration",
    "models": ["llm", "embed"],
    "max_budget": 1.0,
}

req = urllib.request.Request(
    BASE_URL + "/key/generate",
    data=json.dumps(payload).encode(),
    headers={
        "Authorization": f"Bearer {master_key}",
        "Content-Type": "application/json",
    },
    method="POST",
)

try:
    with urllib.request.urlopen(req, timeout=30) as response:
        status = response.status
        result = json.loads(response.read())

except urllib.error.HTTPError as exc:
    print("FAIL: Key generation HTTP", exc.code)
    raise SystemExit(1)

virtual_key = result.get("key")

assert virtual_key, "Virtual key missing from response"

os.umask(0o077)

with key_file.open("x") as file:
    file.write(f"LITELLM_VIRTUAL_KEY={virtual_key}\n")

key_file.chmod(0o600)

print("HTTP status:", status)
print("Key alias:", result.get("key_alias"))
print("Allowed models:", result.get("models"))
print("Max budget:", result.get("max_budget"))

assert result.get("key_alias") == "cp1-integration"
assert set(result.get("models") or []) == {"llm", "embed"}
assert float(result.get("max_budget")) == 1.0

print("PASS: Virtual key created")
print("PASS: Allowed models configured")
print("PASS: Max budget configured")
print("PASS: Secret saved outside repository")
print("Secret file permission:",
      oct(key_file.stat().st_mode & 0o777))

assert key_file.stat().st_mode & 0o777 == 0o600

print("===== VIRTUAL KEY CREATION PASSED =====")
