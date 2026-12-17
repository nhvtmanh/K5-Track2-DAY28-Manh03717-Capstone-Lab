#!/usr/bin/env bash

set -euo pipefail

CONNECT_URL="${CONNECT_URL:-http://connect:8083}"
CONFIG_FILE="${1:-/config/postgres.json}"
CONNECTOR_NAME="vin-postgres"

echo "===== WAITING FOR KAFKA CONNECT ====="

ready=false

for attempt in $(seq 1 30)
do
    if curl -fsS --max-time 5 \
        "$CONNECT_URL/connectors" >/dev/null 2>&1
    then
        ready=true
        break
    fi

    sleep 2
done

if [[ "$ready" != "true" ]]; then
    echo "ERROR: Kafka Connect unavailable"
    exit 1
fi

echo "===== REGISTER CDC CONNECTOR ====="

http_status="$(curl -sS \
    --max-time 10 \
    -o /dev/null \
    -w '%{http_code}' \
    "$CONNECT_URL/connectors/$CONNECTOR_NAME/config")"

case "$http_status" in
    200)
        echo "PASS: Connector already exists"
        echo "Existing configuration retained"
        ;;

    404)
        curl -fsS \
            --max-time 60 \
            -X PUT \
            -H "Content-Type: application/json" \
            --data-binary "@$CONFIG_FILE" \
            -o /dev/null \
            -w 'Registration HTTP status: %{http_code}\n' \
            "$CONNECT_URL/connectors/$CONNECTOR_NAME/config"

        echo "PASS: Connector registered"
        ;;

    *)
        echo "ERROR: Unexpected HTTP status $http_status"
        exit 1
        ;;
esac

echo "===== WAITING FOR CONNECTOR TASK ====="

ready=false

for attempt in $(seq 1 30)
do
    status="$(curl -fsS --max-time 5 \
        "$CONNECT_URL/connectors/$CONNECTOR_NAME/status" \
        2>/dev/null || true)"

    compact="$(printf '%s' "$status" | tr -d '[:space:]')"

    if [[ "$compact" == *'"connector":{"state":"RUNNING"'* ]] \
        && [[ "$compact" == *'"tasks":[{"id":0,"state":"RUNNING"'* ]]
    then
        ready=true
        break
    fi

    sleep 2
done

if [[ "$ready" != "true" ]]; then
    echo "ERROR: Connector or task not RUNNING"
    exit 1
fi

echo "PASS: Connector and task RUNNING"

echo "===== CDC REGISTRATION COMPLETED ====="
