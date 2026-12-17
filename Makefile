SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.RECIPEPREFIX := >
.DEFAULT_GOAL := help

CAPSTONE_ENV_FILE ?= $(HOME)/.config/capstone-lab/.env
LLM_ENV_FILE ?= $(HOME)/.config/capstone-lab/.llm.env
PIPELINE_ENV_FILE ?= $(dir $(CAPSTONE_ENV_FILE)).pipeline.env
AGENT_ENV_FILE ?= $(dir $(CAPSTONE_ENV_FILE)).agent.env
KNOWLEDGE_ENV_FILE ?= $(dir $(CAPSTONE_ENV_FILE)).knowledge.env
RESEARCH_ENV_FILE ?= $(dir $(CAPSTONE_ENV_FILE)).research.env
OBS_CREDENTIAL_DIR ?= $(dir $(CAPSTONE_ENV_FILE))observability

export CAPSTONE_ENV_FILE
export LLM_ENV_FILE
export PIPELINE_ENV_FILE
export AGENT_ENV_FILE KNOWLEDGE_ENV_FILE RESEARCH_ENV_FILE
export OBS_CREDENTIAL_DIR

COMPOSE := docker compose --env-file "$(CAPSTONE_ENV_FILE)"

CORE_SERVICES := postgres minio qdrant vllm-embedding litellm

SEED ?= 28
SEED_DIR ?= .work/seed
export SEED_DIR
CDC_SERVICES := kafka connect
SANDBOX_IMAGE := python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
CP5_CASES ?=

.PHONY: help env models up up-cp2 up-cp3 up-cp4 up-cp5 up-cp6 test test-cp1 verify verify-cp3 verify-cp4 verify-cp6 stop status

help:
> @echo "Capstone Lab - Available commands"
> @echo ""
> @echo "make models  Download local embedding model"
> @echo "make up      Start CP1 through CP6"
> @echo "make up-cp2  Start source database and CDC"
> @echo "make up-cp3  Start the lakehouse and Airflow after CP1 and CP2"
> @echo "make up-cp4  Start the MCP gateway, tool API and research agent"
> @echo "make up-cp5  Start the checkpointed agent and isolated sandbox after CP4"
> @echo "make up-cp6  Start Prometheus and Grafana after CP5"
> @echo "make test    Run the ten agent acceptance cases"
> @echo "make demo    Demonstrate CRM, Gold, approval and Langfuse on lab data"
> @echo "make test-cp1  Run LiteLLM smoke tests"
> @echo "make verify  Verify core infrastructure"
> @echo "make verify-cp3  Check live lakehouse, contract failures and recovery"
> @echo "make verify-cp4  Check JWT, tool permissions, idempotency and A2A"
> @echo "make verify-cp6  Check scrape targets, panels, traces and pipeline alert recovery"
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
> $(MAKE) up-cp4
> $(MAKE) up-cp5
> $(MAKE) up-cp6
> @echo "PASS: CP1 through CP6 infrastructure ready"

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
> python3 scripts/init-service-keys.py pipeline
> $(COMPOSE) build pipeline
> $(COMPOSE) up -d --wait --wait-timeout 300 pipeline airflow airflow-scheduler
> @echo "PASS: Pipeline and Airflow ready"

up-cp4: env
> $(COMPOSE) up -d --wait --wait-timeout 180 litellm
> python3 scripts/init-service-keys.py cp4
> $(COMPOSE) build agent-api
> $(COMPOSE) up -d --wait --wait-timeout 180 agent-api
> @echo "PASS: CP4 gateway, MCP servers and A2A ready"

up-cp5: env
> docker image inspect "$(SANDBOX_IMAGE)" >/dev/null 2>&1 || docker pull "$(SANDBOX_IMAGE)"
> $(COMPOSE) build agent-api sandbox-runner
> $(COMPOSE) up -d --wait --wait-timeout 240 agent-api sandbox-runner langfuse-web langfuse-worker
> python3 scripts/verify-cp5.py --ready
> @echo "PASS: CP5 agent and sandbox ready"

up-cp6: env
> $(COMPOSE) build pipeline
> $(COMPOSE) up -d --wait --wait-timeout 180 pipeline litellm qdrant langfuse-web langfuse-worker
> python3 scripts/prepare-observability.py
> $(COMPOSE) up -d --wait --wait-timeout 120 prometheus grafana
> @echo "PASS: Prometheus and Grafana ready"

test:
> python3 scripts/verify-cp5.py $(CP5_CASES)

.PHONY: demo
demo:
> python3 -u scripts/demo-cp7.py

test-cp1:
> python3 scripts/verify-litellm-auth.py
> @if [[ ! -s "$(HOME)/.config/capstone-lab/.cp1-litellm.env" ]]; then python3 scripts/create-cp1-virtual-key.py; fi
> python3 scripts/verify-litellm-inference.py

verify:
> bash scripts/verify-core.sh

verify-cp3:
> python3 scripts/verify-cp3.py

verify-cp4:
> python3 scripts/verify-cp4.py

verify-cp6:
> $(COMPOSE) exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
> $(COMPOSE) run --rm --no-deps --volume "$(CURDIR)/infra/prometheus/slo.test.yml:/etc/prometheus/slo.test.yml:ro" --entrypoint promtool prometheus test rules /etc/prometheus/slo.test.yml
> python3 scripts/verify-cp6.py

stop:
> $(COMPOSE) stop
> @echo "PASS: Services stopped; persistent data retained"

status:
> $(COMPOSE) ps -a
