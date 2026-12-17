#!/usr/bin/env bash
set -euo pipefail

airflow db migrate
users=$(airflow users list --output json)
if ! python -c 'import json,sys; sys.exit(not any(u["username"] == "admin" for u in json.load(sys.stdin)))' <<< "$users"; then
    args=(--role Admin --username admin --firstname Lab --lastname Admin)
    airflow users create "${args[@]}" --email airflow@lab.local --password "$AIRFLOW_UI_PASSWORD"
fi
