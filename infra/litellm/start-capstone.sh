#!/bin/sh
set -eu

: "${LLM_MODEL:?Set LLM_MODEL in the local provider environment file}"
case "$LLM_MODEL" in
    gemini-*) LLM_MODEL="gemini/$LLM_MODEL" ;;
    claude-*) LLM_MODEL="anthropic/$LLM_MODEL" ;;
esac
if [ -z "${LLM_API_KEY:-}" ]; then
    case "$LLM_MODEL" in
        gemini/*) LLM_API_KEY=${GEMINI_API_KEY:-} ;;
        openai/*) LLM_API_KEY=${OPENAI_API_KEY:-} ;;
        openrouter/*) LLM_API_KEY=${OPENROUTER_API_KEY:-} ;;
        anthropic/*) LLM_API_KEY=${ANTHROPIC_API_KEY:-} ;;
        *) LLM_API_KEY=${OPENAI_API_KEY:-} ;;
    esac
fi
: "${LLM_API_KEY:?Set LLM_API_KEY or the provider-specific API key}"
export LLM_MODEL LLM_API_KEY
exec /app/docker-entrypoint.sh "$@"
