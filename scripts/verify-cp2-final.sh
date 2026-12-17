#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR"

export CAPSTONE_ENV_FILE="${CAPSTONE_ENV_FILE:-$HOME/.config/capstone-lab/.env}"
export LLM_ENV_FILE="${LLM_ENV_FILE:-$HOME/.config/capstone-lab/.llm.env}"

WORK_DIR=".work/cp2-automation"

mkdir -p "$WORK_DIR"

dc() {
    docker compose --env-file "$CAPSTONE_ENV_FILE" "$@"
}

sql() {
    dc exec -T postgres \
        psql -X -U postgres -d capstone \
        -v ON_ERROR_STOP=1 -At "$@"
}

capture_state() {
    local output="$1"

    {
        echo "===== DATABASE FINGERPRINT ====="

        for table in \
            crm.accounts \
            erp.orders \
            erp.credit_requests
        do
            sql -c "
                SELECT
                    '$table',
                    count(*),
                    md5(
                        COALESCE(
                            string_agg(
                                to_jsonb(t)::text,
                                E'\n' ORDER BY id
                            ),
                            ''
                        )
                    )
                FROM $table AS t;
            "
        done

        echo "===== CP2 LIVE CDC ACCOUNT ====="

        sql -c "
            SELECT id, credit_vnd
            FROM crm.accounts
            WHERE id = 'C-1001';
        "

        echo "===== SEED INITIALIZATION MARKER ====="

        sql -c "
            SELECT dataset, initialized_at
            FROM lab_meta.seed_state
            ORDER BY dataset;
        "

        echo "===== KAFKA END OFFSETS ====="

        for topic in \
            vin.crm.accounts \
            vin.erp.orders \
            vin.erp.credit_requests
        do
            dc exec -T kafka \
                /opt/kafka/bin/kafka-get-offsets.sh \
                --bootstrap-server kafka:9092 \
                --topic "$topic" \
                --time -1
        done

        echo "===== REPLICATION SLOT IDENTITY ====="

        sql -c "
            SELECT
                slot_name,
                plugin,
                slot_type,
                database,
                active
            FROM pg_replication_slots
            WHERE slot_name = 'day28_slot';
        "

        echo "===== CONNECTOR IDENTITY ====="

        curl -fsS \
            http://127.0.0.1:28115/connectors \
            | jq -cS 'sort'

        echo "===== CONNECTOR STATUS ====="

        curl -fsS \
            http://127.0.0.1:28115/connectors/vin-postgres/status \
            | jq -ceS '{
                name,
                connector: .connector.state,
                tasks: [.tasks[] | {id, state}]
            }'

        echo "===== PERSISTENT VOLUMES ====="

        docker volume ls \
            --filter label=com.docker.compose.project=vin-day28 \
            --format '{{.Name}}' \
            | LC_ALL=C sort

    } > "$output"

    cat "$output"
}

assert_state() {
    local output="$1"

    grep -Fxq 'C-1001|130000000' "$output"

    grep -Fxq 'vin.crm.accounts:0:201' "$output"
    grep -Fxq 'vin.erp.orders:0:2000' "$output"
    grep -Fxq 'vin.erp.credit_requests:0:300' "$output"

    grep -Fxq \
        'day28_slot|pgoutput|logical|capstone|t' \
        "$output"

    grep -Fxq '["vin-postgres"]' "$output"

    curl -fsS \
        http://127.0.0.1:28115/connectors/vin-postgres/status \
        | jq -e '
            .connector.state == "RUNNING"
            and (.tasks | length == 1)
            and all(.tasks[]; .state == "RUNNING")
        '

    echo "PASS: Expected CP2 state verified"
}

verify_health() {
    echo "===== SERVICE HEALTH ====="

    for service in \
        postgres \
        minio \
        qdrant \
        vllm-embedding \
        litellm \
        kafka \
        connect
    do
        container="$(dc ps -q "$service")"

        [[ -n "$container" ]]

        health="$(docker inspect \
            --format '{{.State.Health.Status}}' \
            "$container")"

        oom="$(docker inspect \
            --format '{{.State.OOMKilled}}' \
            "$container")"

        echo "$service: health=$health oom=$oom"

        [[ "$health" == "healthy" ]]
        [[ "$oom" == "false" ]]
    done

    echo "PASS: All seven services healthy"
}

echo "===== CP2.8.4 STARTUP AND PERSISTENCE ====="

date -u '+%Y-%m-%dT%H:%M:%SZ'

echo "===== BASELINE STATE ====="

capture_state "$WORK_DIR/baseline.txt"

assert_state "$WORK_DIR/baseline.txt"

echo "===== REPEATED MAKE UP ====="

make up

echo "===== STATE AFTER REPEATED STARTUP ====="

capture_state "$WORK_DIR/after-up.txt"

assert_state "$WORK_DIR/after-up.txt"

diff -u \
    "$WORK_DIR/baseline.txt" \
    "$WORK_DIR/after-up.txt"

echo "PASS: Repeated startup preserves persistent state"

verify_health

echo "===== STOP SERVICES ====="

make stop

echo "===== STOPPED SERVICE STATUS ====="

dc ps -a

echo "===== RESTART SERVICES ====="

make up

echo "===== STATE AFTER STOP AND START ====="

capture_state "$WORK_DIR/after-restart.txt"

assert_state "$WORK_DIR/after-restart.txt"

diff -u \
    "$WORK_DIR/baseline.txt" \
    "$WORK_DIR/after-restart.txt"

echo "PASS: Stop/start preserves persistent state"

verify_health

echo "===== FINAL RESOURCE USAGE ====="

free -h

docker stats --no-stream \
    --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'

echo "===== CP2.8.4 ACCEPTANCE PASSED ====="
