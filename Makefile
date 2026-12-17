SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.RECIPEPREFIX := >
.DEFAULT_GOAL := help

CAPSTONE_ENV_FILE ?= $(HOME)/.config/capstone-lab/.env
LLM_ENV_FILE ?= $(HOME)/.config/capstone-lab/.llm.env

export CAPSTONE_ENV_FILE
export LLM_ENV_FILE

COMPOSE := docker compose --env-file "$(CAPSTONE_ENV_FILE)"

CORE_SERVICES := postgres minio qdrant vllm-embedding litellm

.PHONY: help env models up test verify stop status

help:
> @echo "Capstone Lab - Available commands"
> @echo ""
> @echo "make models  Download local embedding model"
> @echo "make up      Start core infrastructure"
> @echo "make test    Run functional smoke tests"
> @echo "make verify  Verify core infrastructure"
> @echo "make stop    Stop services without deleting data"
> @echo "make status  Show service status"

env:
> bash scripts/init-env.sh
> @test -s "$(LLM_ENV_FILE)" || { echo "ERROR: LLM environment file missing"; exit 1; }
> @test "$$(stat -c '%a' "$(CAPSTONE_ENV_FILE)")" = "600"
> @test "$$(stat -c '%a' "$(LLM_ENV_FILE)")" = "600"

models:
> bash scripts/download-models.sh

up: env models
> $(COMPOSE) config --quiet
> $(COMPOSE) up -d --wait --wait-timeout 300 $(CORE_SERVICES)
> $(COMPOSE) run --rm minio-init
> @echo "PASS: Core infrastructure ready"

test:
> python3 scripts/verify-litellm-auth.py
> @if [[ ! -s "$(HOME)/.config/capstone-lab/.cp1-litellm.env" ]]; then python3 scripts/create-cp1-virtual-key.py; fi
> python3 scripts/verify-litellm-inference.py

verify:
> bash scripts/verify-core.sh

stop:
> $(COMPOSE) stop
> @echo "PASS: Services stopped; persistent data retained"

status:
> $(COMPOSE) ps -a
