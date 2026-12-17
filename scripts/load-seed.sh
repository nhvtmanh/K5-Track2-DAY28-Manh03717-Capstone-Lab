#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR"

export CAPSTONE_ENV_FILE="${CAPSTONE_ENV_FILE:-$HOME/.config/capstone-lab/.env}"
export LLM_ENV_FILE="${LLM_ENV_FILE:-$HOME/.config/capstone-lab/.llm.env}"

DATA_DIR="${1:-.work/cp2-a}"

dc() {
    docker compose --env-file "$CAPSTONE_ENV_FILE" "$@"
}

echo "===== VALIDATING SEED DATA ====="

python3 scripts/verify-seed-data.py "$DATA_DIR"

echo "===== LOADING POSTGRESQL SOURCE DATA ====="

{
    cat <<'SQL'
BEGIN;

SELECT pg_advisory_xact_lock(280021);

SELECT EXISTS (
    SELECT 1
    FROM lab_meta.seed_state
    WHERE dataset = 'capstone-source'
) AS seed_initialized
\gset

CREATE TEMP TABLE seed_accounts
    (LIKE crm.accounts)
    ON COMMIT DROP;

CREATE TEMP TABLE seed_orders
    (LIKE erp.orders)
    ON COMMIT DROP;

CREATE TEMP TABLE seed_credit_requests
    (LIKE erp.credit_requests)
    ON COMMIT DROP;

COPY seed_accounts (
    id, display_name, region, segment,
    status, credit_vnd, updated_at
)
FROM STDIN WITH (FORMAT csv, HEADER true);
SQL

    cat "$DATA_DIR/accounts.csv"
    printf '\\.\n'

    cat <<'SQL'
COPY seed_orders (
    id, account_id, amount_vnd,
    status, updated_at
)
FROM STDIN WITH (FORMAT csv, HEADER true);
SQL

    cat "$DATA_DIR/orders.csv"
    printf '\\.\n'

    cat <<'SQL'
COPY seed_credit_requests (
    id, account_id, requested_vnd, reason,
    status, idempotency_key, updated_at
)
FROM STDIN WITH (FORMAT csv, HEADER true);
SQL

    cat "$DATA_DIR/credit_requests.csv"
    printf '\\.\n'

    cat <<'SQL'

\if :seed_initialized
    \echo 'SKIP: Source dataset already initialized'
\else

INSERT INTO crm.accounts (
    id, display_name, region, segment,
    status, credit_vnd, updated_at
)
SELECT
    id, display_name, region, segment,
    status, credit_vnd, updated_at
FROM seed_accounts
ON CONFLICT (id) DO NOTHING;

INSERT INTO erp.orders (
    id, account_id, amount_vnd,
    status, updated_at
)
SELECT
    id, account_id, amount_vnd,
    status, updated_at
FROM seed_orders
ON CONFLICT (id) DO NOTHING;

INSERT INTO erp.credit_requests (
    id, account_id, requested_vnd, reason,
    status, idempotency_key, updated_at
)
SELECT
    id, account_id, requested_vnd, reason,
    status, idempotency_key, updated_at
FROM seed_credit_requests
ON CONFLICT (id) DO NOTHING;

INSERT INTO lab_meta.seed_state (dataset)
VALUES ('capstone-source');

\endif

COMMIT;

SQL

} | dc exec -T postgres \
    psql -X -U postgres -d capstone \
    -v ON_ERROR_STOP=1

echo "===== SEED DATA LOAD COMPLETED ====="
