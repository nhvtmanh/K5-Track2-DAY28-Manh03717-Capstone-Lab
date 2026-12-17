#!/usr/bin/env bash

set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_TEMPLATE="$ROOT_DIR/.env.example"
ENV_FILE="${CAPSTONE_ENV_FILE:-$HOME/.config/capstone-lab/.env}"

mkdir -p "$(dirname "$ENV_FILE")"

if [[ ! -f "$ENV_TEMPLATE" ]]; then
    echo "ERROR: .env.example not found" >&2
    exit 1
fi

if ! command -v openssl >/dev/null 2>&1; then
    echo "ERROR: openssl is required" >&2
    exit 1
fi

touch "$ENV_FILE"
chmod 600 "$ENV_FILE"

generated=0
preserved=0
skipped=0

while IFS= read -r line || [[ -n "$line" ]]; do

    # Handle CRLF line endings.
    line="${line%$'\r'}"

    # Ignore comments and blank lines.
    [[ "$line" =~ ^[A-Z][A-Z0-9_]*= ]] || continue

    key="${line%%=*}"

    # LLM configuration is managed separately.
    case "$key" in
        LLM_API_KEY|LLM_MODEL)
            echo "SKIP: $key (managed separately)"
            skipped=$((skipped + 1))
            continue
            ;;
    esac

    # Preserve an existing non-empty value.
    if grep -qE "^${key}=.+$" "$ENV_FILE"; then
        echo "KEEP: $key"
        preserved=$((preserved + 1))
        continue
    fi

    # Remove an existing empty assignment.
    sed -i "/^${key}=$/d" "$ENV_FILE"

    # Generate a cryptographically random secret.
    value="$(openssl rand -hex 16)"

    if [[ "$key" == "LITELLM_MASTER_KEY" ]]; then
        value="sk-${value}"
    fi
    case "$key" in
        LANGFUSE_ENCRYPTION_KEY) value="$(openssl rand -hex 32)" ;;
        LANGFUSE_INIT_PROJECT_PUBLIC_KEY) value="pk-lf-${value}" ;;
        LANGFUSE_INIT_PROJECT_SECRET_KEY) value="sk-lf-${value}" ;;
    esac

    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"

    echo "GENERATED: $key"
    generated=$((generated + 1))

done < "$ENV_TEMPLATE"

chmod 600 "$ENV_FILE"

echo
echo "===== ENVIRONMENT INITIALIZATION ====="
echo "Generated: $generated"
echo "Preserved: $preserved"
echo "Skipped:   $skipped"
echo "Completed successfully."
