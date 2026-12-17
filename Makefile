SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.RECIPEPREFIX := >
.DEFAULT_GOAL := help

CAPSTONE_ENV_FILE ?= $(HOME)/.config/capstone-lab/.env
LLM_ENV_FILE ?= $(HOME)/.config/capstone-lab/.llm.env
PIPELINE_ENV_FILE ?= $(dir $(CAPSTONE_ENV_FILE)).pipeline.env

export CAPSTONE_ENV_FILE
export LLM_ENV_FILE
export PIPELINE_ENV_FILE

COMPOSE := docker compose --env-file "$(CAPSTONE_ENV_FILE)"

CORE_SERVICES := postgres minio qdrant vllm-embedding litellm

SEED ?= 28
SEED_DIR ?= .work/seed
export SEED_DIR
CDC_SERVICES := kafka connect

.PHONY: help env models up up-cp2 up-cp3 test verify verify-cp3 stop status

help:
> @echo "Capstone Lab - Available commands"
> @echo ""
> @echo "make models  Download local embedding model"
> @echo "make up      Start CP1 through CP3"
> @echo "make up-cp2  Start source database and CDC"
> @echo "make up-cp3  Start the lakehouse and Airflow after CP1 and CP2"
> @echo "make test    Run functional smoke tests"
> @echo "make verify  Verify core infrastructure"
> @echo "make verify-cp3  Check live lakehouse, contract failures and recovery"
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
> $(MAKE) up-cp2
> $(MAKE) up-cp3
> @echo "PASS: CP1 through CP3 infrastructure ready"

up-cp2: env
> $(COMPOSE) config --quiet
> $(COMPOSE) up -d --wait --wait-timeout 120 postgres
> $(COMPOSE) exec -T postgres psql -X -U postgres -d capstone -v ON_ERROR_STOP=1 < infra/postgres/migrations/020-source.sql
> $(COMPOSE) exec -T postgres psql -X -U postgres -d capstone -v ON_ERROR_STOP=1 < infra/postgres/migrations/021-seed-state.sql
> python3 scripts/generate-data.py --seed "$(SEED)" --output-dir "$(SEED_DIR)"
> bash scripts/load-seed.sh "$(SEED_DIR)"
> $(COMPOSE) up -d --wait --wait-timeout 300 $(CDC_SERVICES)
> $(COMPOSE) run --rm --no-deps register-cdc
> curl -fsS http://127.0.0.1:28115/connectors/vin-postgres/config | jq -e --slurpfile expected infra/debezium/postgres.json '. as $$actual | $$expected[0] | to_entries | all(.[]; $$actual[.key] == .value)'
> curl -fsS http://127.0.0.1:28115/connectors/vin-postgres/status | jq -e '.connector.state == "RUNNING" and (.tasks | length == 1) and all(.tasks[]; .state == "RUNNING")'
> @echo "PASS: Source database and CDC ready"

up-cp3: env
> test -s "$(SEED_DIR)/documents.json"
> $(COMPOSE) exec -T postgres psql -X -U postgres -d capstone -v ON_ERROR_STOP=1 < infra/postgres/migrations/030-serving.sql
> python3 scripts/init-pipeline-key.py
> $(COMPOSE) build pipeline
> $(COMPOSE) up -d --wait --wait-timeout 300 pipeline airflow airflow-scheduler
> @echo "PASS: Pipeline and Airflow ready"

test:
> python3 scripts/verify-litellm-auth.py
> @if [[ ! -s "$(HOME)/.config/capstone-lab/.cp1-litellm.env" ]]; then python3 scripts/create-cp1-virtual-key.py; fi
> python3 scripts/verify-litellm-inference.py

verify:
> bash scripts/verify-core.sh

verify-cp3:
> python3 scripts/verify-cp3.py

stop:
> $(COMPOSE) stop
> @echo "PASS: Services stopped; persistent data retained"

status:
> $(COMPOSE) ps -a
