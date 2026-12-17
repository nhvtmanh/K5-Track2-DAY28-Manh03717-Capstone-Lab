#!/usr/bin/env bash

set -euo pipefail

echo "===== INITIALIZING CAPSTONE DATABASES ====="

psql \
    -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" <<'SQL'

-- Read passwords from the process environment.
\getenv cdc_password CDC_PASSWORD
\getenv ingest_password INGEST_DB_PASSWORD
\getenv app_password APP_DB_PASSWORD
\getenv airflow_password AIRFLOW_DB_PASSWORD
\getenv litellm_password LITELLM_DB_PASSWORD
\getenv langfuse_password LANGFUSE_DB_PASSWORD
\getenv agent_password AGENT_DB_PASSWORD

-- ==========================================
-- 1. Application roles
-- ==========================================

CREATE ROLE cdc
    LOGIN REPLICATION
    PASSWORD :'cdc_password';

CREATE ROLE ingest
    LOGIN
    PASSWORD :'ingest_password';

CREATE ROLE agent_app
    LOGIN
    PASSWORD :'app_password';

CREATE ROLE airflow
    LOGIN
    PASSWORD :'airflow_password';

CREATE ROLE litellm
    LOGIN
    PASSWORD :'litellm_password';

CREATE ROLE langfuse
    LOGIN
    PASSWORD :'langfuse_password';

CREATE ROLE agent_state
    LOGIN
    PASSWORD :'agent_password';

-- ==========================================
-- 2. Application databases
-- ==========================================

CREATE DATABASE airflow OWNER airflow;
CREATE DATABASE litellm OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent OWNER agent_state;

-- ==========================================
-- 3. Database-level access control
-- ==========================================

REVOKE ALL ON DATABASE capstone FROM PUBLIC;
REVOKE ALL ON DATABASE airflow FROM PUBLIC;
REVOKE ALL ON DATABASE litellm FROM PUBLIC;
REVOKE ALL ON DATABASE langfuse FROM PUBLIC;
REVOKE ALL ON DATABASE agent FROM PUBLIC;

GRANT CONNECT ON DATABASE capstone
    TO cdc, ingest, agent_app;

GRANT CONNECT ON DATABASE airflow TO airflow;
GRANT CONNECT ON DATABASE litellm TO litellm;
GRANT CONNECT ON DATABASE langfuse TO langfuse;
GRANT CONNECT ON DATABASE agent TO agent_state;

-- ==========================================
-- 4. Extensions
-- ==========================================

CREATE EXTENSION IF NOT EXISTS vector;

-- ==========================================
-- 5. Business schemas
-- ==========================================

CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;

-- ==========================================
-- 6. Schema-level access control
-- ==========================================

REVOKE ALL ON SCHEMA crm FROM PUBLIC;
REVOKE ALL ON SCHEMA erp FROM PUBLIC;
REVOKE ALL ON SCHEMA serving FROM PUBLIC;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;

GRANT USAGE ON SCHEMA crm, erp TO cdc;

GRANT USAGE ON SCHEMA serving TO ingest;

GRANT USAGE ON SCHEMA crm, erp, serving
    TO agent_app;

-- Table-level grants will be applied in CP2
-- after the business tables are created.

SQL

echo "===== CAPSTONE DATABASE INITIALIZATION COMPLETED ====="
