BEGIN;

CREATE TABLE IF NOT EXISTS serving.account_features (
    account_id text PRIMARY KEY,
    display_name text NOT NULL,
    region text NOT NULL,
    segment text NOT NULL,
    status text NOT NULL,
    credit_vnd bigint NOT NULL,
    confirmed_order_count bigint NOT NULL,
    confirmed_total_vnd bigint NOT NULL,
    open_credit_request_count bigint NOT NULL,
    gold_version bigint NOT NULL
);

GRANT TEMPORARY ON DATABASE capstone TO ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON serving.account_features TO ingest;
GRANT SELECT ON serving.account_features TO agent_app;

COMMIT;
