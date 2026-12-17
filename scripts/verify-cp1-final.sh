#!/usr/bin/env bash

set -euo pipefail

export CAPSTONE_ENV_FILE="${CAPSTONE_ENV_FILE:-$HOME/.config/capstone-lab/.env}"
export LLM_ENV_FILE="${LLM_ENV_FILE:-$HOME/.config/capstone-lab/.llm.env}"

services=(
    postgres
    minio
    qdrant
    vllm-embedding
    litellm
)

volume_snapshot() {
    for volume in postgres-data minio-data qdrant-data
    do
        docker volume inspect "vin-day28_${volume}" \
          --format '{{.Name}} {{.CreatedAt}}'
    done
}

spend_log_count() {
    docker exec vin-day28-postgres-1 \
      psql -X -U postgres -d litellm \
      -v ON_ERROR_STOP=1 -Atc \
      'SELECT COUNT(*) FROM "LiteLLM_SpendLogs";'
}

echo
echo "========================================"
echo "CP1 - FINAL ACCEPTANCE"
echo "========================================"
date -Iseconds

echo
echo "===== PERSISTENT STATE BEFORE STOP ====="

before_volumes="$(volume_snapshot)"
before_spend_logs="$(spend_log_count)"

echo "$before_volumes"
echo "Spend log count: $before_spend_logs"

[[ "$before_spend_logs" =~ ^[0-9]+$ ]]
[[ "$before_spend_logs" -gt 0 ]]

echo
echo "===== MAKE STOP ====="

make stop

for service in "${services[@]}"
do
    running=$(docker inspect "vin-day28-${service}-1" \
      --format '{{.State.Running}}')

    echo "$service: Running=$running"

    [[ "$running" == "false" ]]
done

echo "PASS: All core services stopped"

stopped_volumes="$(volume_snapshot)"

[[ "$before_volumes" == "$stopped_volumes" ]]

echo "PASS: Persistent volumes retained after stop"

echo
echo "===== MAKE UP AFTER STOP ====="

make up

echo
echo "===== PERSISTENCE AFTER RESTART ====="

after_volumes="$(volume_snapshot)"
after_spend_logs="$(spend_log_count)"

echo "$after_volumes"
echo "Spend logs before stop: $before_spend_logs"
echo "Spend logs after restart: $after_spend_logs"

[[ "$before_volumes" == "$after_volumes" ]]
[[ "$after_spend_logs" -ge "$before_spend_logs" ]]

echo "PASS: Persistent volume identities retained"
echo "PASS: Spend log count retained"

echo
echo "===== PREVIOUS INFERENCE RECORDS ====="

docker exec -i vin-day28-postgres-1 \
  psql -X -U postgres -d litellm \
  -v ON_ERROR_STOP=1 <<'SQL'

SELECT
    "request_id",
    "model",
    "total_tokens",
    "spend"
FROM "LiteLLM_SpendLogs"
WHERE "request_id" IN (
    'p1Qja9__Dcyh9tMP-_eV6A4',
    'qFQja4_OBqL92roPkc-4uAY',
    '937c0d7a-2fd8-4772-bce1-16bd93f9def0'
)
ORDER BY "request_id";

DO $$
BEGIN
    IF (
        SELECT COUNT(*)
        FROM "LiteLLM_SpendLogs"
        WHERE "request_id" IN (
            'p1Qja9__Dcyh9tMP-_eV6A4',
            'qFQja4_OBqL92roPkc-4uAY',
            '937c0d7a-2fd8-4772-bce1-16bd93f9def0'
        )
    ) <> 3 THEN
        RAISE EXCEPTION 'Previous inference records missing';
    END IF;
END $$;

SQL

echo "PASS: Previous inference records survived restart"

echo
echo "===== MINIO BUCKET PERSISTENCE ====="

docker exec vin-day28-minio-1 sh -ec '
    export MC_HOST_capstone="http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000"

    mc ls capstone

    for bucket in lake artifacts langfuse
    do
        mc stat "capstone/$bucket" >/dev/null
        echo "PASS: Bucket $bucket exists"
    done
'

echo
echo "===== MAKE TEST ====="

make test

echo
echo "===== MAKE STATUS ====="

make status

echo
echo "===== CP1 FINAL ACCEPTANCE PASSED ====="
