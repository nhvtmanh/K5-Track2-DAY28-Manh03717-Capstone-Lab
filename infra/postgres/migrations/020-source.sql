BEGIN;

-- ==========================================
-- 1. CRM accounts
-- ==========================================

CREATE TABLE IF NOT EXISTS crm.accounts (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    region TEXT NOT NULL,
    segment TEXT NOT NULL
        CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status TEXT NOT NULL
        CHECK (status IN ('active', 'paused', 'pending')),
    credit_vnd BIGINT NOT NULL
        CHECK (credit_vnd >= 0),
    updated_at TIMESTAMPTZ NOT NULL
        DEFAULT CURRENT_TIMESTAMP
);

-- ==========================================
-- 2. ERP orders
-- ==========================================

CREATE TABLE IF NOT EXISTS erp.orders (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL
        REFERENCES crm.accounts(id) ON DELETE RESTRICT,
    amount_vnd BIGINT NOT NULL
        CHECK (amount_vnd >= 0),
    status TEXT NOT NULL
        CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at TIMESTAMPTZ NOT NULL
        DEFAULT CURRENT_TIMESTAMP
);

-- ==========================================
-- 3. ERP credit requests
-- ==========================================

CREATE TABLE IF NOT EXISTS erp.credit_requests (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL
        REFERENCES crm.accounts(id) ON DELETE RESTRICT,
    requested_vnd BIGINT NOT NULL
        CHECK (requested_vnd > 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key TEXT NOT NULL UNIQUE,
    updated_at TIMESTAMPTZ NOT NULL
        DEFAULT CURRENT_TIMESTAMP
);

-- ==========================================
-- 4. Foreign key indexes
-- ==========================================

CREATE INDEX IF NOT EXISTS idx_orders_account_id
    ON erp.orders(account_id);

CREATE INDEX IF NOT EXISTS idx_credit_requests_account_id
    ON erp.credit_requests(account_id);

-- ==========================================
-- 5. Table-level access control
-- ==========================================

REVOKE ALL ON TABLE
    crm.accounts,
    erp.orders,
    erp.credit_requests
FROM PUBLIC;

GRANT SELECT ON TABLE
    crm.accounts,
    erp.orders,
    erp.credit_requests
TO cdc, agent_app;

GRANT INSERT ON TABLE erp.credit_requests
TO agent_app;

-- ==========================================
-- 6. CDC publication
-- ==========================================

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_publication
        WHERE pubname = 'day28_publication'
    ) THEN
        CREATE PUBLICATION day28_publication
        FOR TABLE
            crm.accounts,
            erp.orders,
            erp.credit_requests;
    END IF;
END
$$;

COMMIT;
