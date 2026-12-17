#!/usr/bin/env bash

set -euo pipefail

export CAPSTONE_ENV_FILE="${CAPSTONE_ENV_FILE:-$HOME/.config/capstone-lab/.env}"
export LLM_ENV_FILE="${LLM_ENV_FILE:-$HOME/.config/capstone-lab/.llm.env}"

dc() {
    docker compose --env-file "$CAPSTONE_ENV_FILE" "$@"
}

echo
echo "========================================"
echo "CP1 - CORE INTEGRATION VERIFICATION"
echo "========================================"
date -Iseconds

echo
echo "===== COMPOSE CONFIGURATION ====="

dc config --quiet

echo "PASS: Compose configuration valid"

echo
echo "===== CORE SERVICE HEALTH ====="

for service in postgres minio qdrant vllm-embedding litellm
do
    container="vin-day28-${service}-1"

    health=$(docker inspect "$container" \
      --format '{{.State.Health.Status}}')

    oom=$(docker inspect "$container" \
      --format '{{.State.OOMKilled}}')

    restarts=$(docker inspect "$container" \
      --format '{{.RestartCount}}')

    printf '%s: Health=%s OOMKilled=%s Restarts=%s\n' \
      "$service" "$health" "$oom" "$restarts"

    [[ "$health" == "healthy" ]]
    [[ "$oom" == "false" ]]
done

echo "PASS: All five core services healthy"

echo
echo "===== NETWORK TOPOLOGY ====="

python3 - <<'PY'
import json
import subprocess

expected = {
    "postgres": {"vin-day28_core-net"},
    "minio": {"vin-day28_core-net"},
    "qdrant": {"vin-day28_core-net"},
    "vllm-embedding": {"vin-day28_models"},
    "litellm": {
        "vin-day28_core-net",
        "vin-day28_models",
    },
}

for service, expected_networks in expected.items():
    container = f"vin-day28-{service}-1"

    result = subprocess.check_output(
        [
            "docker", "inspect",
            "--format",
            "{{json .NetworkSettings.Networks}}",
            container,
        ],
        text=True,
    )

    networks = set(json.loads(result))

    print(f"{service}: {sorted(networks)}")

    assert networks == expected_networks, \
        f"Unexpected networks for {service}"

internal = subprocess.check_output(
    [
        "docker", "network", "inspect",
        "vin-day28_models",
        "--format", "{{.Internal}}",
    ],
    text=True,
).strip()

assert internal == "true"

print("PASS: Network topology correct")
print("PASS: Models network is internal")
PY

echo
echo "===== HOST PORT EXPOSURE ====="

for service in postgres vllm-embedding
do
    ports=$(docker port "vin-day28-${service}-1")

    [[ -z "$ports" ]]

    echo "PASS: $service has no published host ports"
done

for service in minio qdrant litellm
do
    ports=$(docker port "vin-day28-${service}-1")

    [[ -n "$ports" ]]

    echo "$service:"
    echo "$ports"

    while IFS= read -r line
    do
        [[ "$line" == *"-> 127.0.0.1:"* ]]
    done <<< "$ports"
done

echo "PASS: Published ports restricted to localhost"

echo
echo "===== SERVICE ENDPOINTS ====="

curl -fsS --max-time 10 \
  http://127.0.0.1:28103/minio/health/ready \
  -o /dev/null

echo "PASS: MinIO readiness"

curl -fsS --max-time 10 \
  http://127.0.0.1:28107/readyz \
  -o /dev/null

echo "PASS: Qdrant readiness"

curl -fsS --max-time 10 \
  http://127.0.0.1:28108/health/liveliness \
  -o /dev/null

echo "PASS: LiteLLM liveness"

echo
echo "===== LITELLM AUTHENTICATION ====="

python3 scripts/verify-litellm-auth.py

echo
echo "===== SECRET FILE PERMISSIONS ====="

for file in "$CAPSTONE_ENV_FILE" "$LLM_ENV_FILE"
do
    stat -c '%a %n' "$file"

    [[ "$(stat -c '%a' "$file")" == "600" ]]
done

echo "PASS: Secret file permissions"

echo
echo "===== RESOURCE USAGE ====="

docker stats --no-stream \
  vin-day28-postgres-1 \
  vin-day28-minio-1 \
  vin-day28-qdrant-1 \
  vin-day28-vllm-embedding-1 \
  vin-day28-litellm-1

free -h

echo
echo "===== CORE INTEGRATION VERIFICATION PASSED ====="
