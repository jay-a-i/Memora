-- ============================================================
-- Extensions
-- ============================================================
CREATE EXTENSION IF NOT EXISTS vector;


-- ============================================================
-- users
-- ============================================================
CREATE TABLE IF NOT EXISTS users (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username            VARCHAR(128) NOT NULL UNIQUE,
    email               VARCHAR(255) NOT NULL UNIQUE,
    hashed_password     TEXT NOT NULL,
    email_verified_at   TIMESTAMPTZ,
    role                TEXT NOT NULL DEFAULT 'user',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT chk_users_role
        CHECK (role IN ('user', 'admin'))
);


-- ============================================================
-- user_sessions
-- ============================================================
CREATE TABLE IF NOT EXISTS user_sessions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash          TEXT NOT NULL UNIQUE,
    expires_at          TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at          TIMESTAMPTZ
);

-- ============================================================
-- auth_tokens
-- ============================================================

CREATE TABLE IF NOT EXISTS auth_tokens (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose             VARCHAR(50) NOT NULL,
    token_hash          TEXT NOT NULL UNIQUE,
    expires_at          TIMESTAMPTZ NOT NULL,
    used_at             TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ============================================================
-- chat_sessions
-- ============================================================
CREATE TABLE IF NOT EXISTS chat_sessions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       VARCHAR(255) NOT NULL DEFAULT 'New Chat',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ============================================================
-- chat_messages
-- ============================================================
CREATE TABLE IF NOT EXISTS chat_messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id  UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role        VARCHAR(50) NOT NULL,
    content     TEXT NOT NULL,
    turn_id     VARCHAR(64) NOT NULL,
    sources     JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    seq         BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,

    CONSTRAINT uq_chat_messages_session_turn_role
        UNIQUE (session_id, turn_id, role),

    CONSTRAINT chk_chat_messages_role
        CHECK (role IN ('system', 'user', 'assistant', 'tool'))
);


-- ============================================================
-- documents
-- ============================================================
CREATE TABLE IF NOT EXISTS documents (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename      VARCHAR(255) NOT NULL,
    file_type     VARCHAR(50) NOT NULL,
    status        VARCHAR(50) NOT NULL DEFAULT 'PROCESSING',
    error_message TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    ingestion_attempt_id UUID,
    ingestion_lease_expires_at TIMESTAMPTZ,

    CONSTRAINT chk_documents_status
        CHECK (status IN ('PROCESSING', 'COMPLETED', 'FAILED')),

    CONSTRAINT chk_documents_file_type
        CHECK (file_type IN ('pdf', 'txt', 'md', 'docx'))
);


-- ============================================================
-- document_chunks
-- ============================================================
CREATE TABLE IF NOT EXISTS document_chunks (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id  UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    content      TEXT NOT NULL,
    chunk_index  INT NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding    vector(1536),  -- must match settings.EMBEDDING_DIMENSIONS
    fts_content  TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('english', content)
    ) STORED,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT uq_chunk_position
        UNIQUE (document_id, chunk_index)
);


-- ============================================================
-- credit_accounts
-- ============================================================

CREATE TABLE IF NOT EXISTS credit_accounts (
    user_id     UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    balance     BIGINT NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT chk_credit_accounts_balance
        CHECK (balance >= 0)
);


-- ============================================================
-- credit_ledger
-- ============================================================

CREATE TABLE IF NOT EXISTS credit_ledger (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,
    amount         BIGINT NOT NULL,
    balance_after  BIGINT NOT NULL,
    ref            TEXT NOT NULL,
    meta           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT uq_credit_ledger_kind_ref
        UNIQUE (kind, ref),

    CONSTRAINT chk_credit_ledger_kind
        CHECK (kind IN ('grant', 'purchase', 'usage', 'refund', 'adjustment', 'reversal')),

    CONSTRAINT chk_credit_ledger_amount_sign
        CHECK ((kind IN ('usage', 'reversal') AND amount <= 0)
               OR (kind IN ('grant', 'purchase', 'refund') AND amount >= 0)
               OR kind = 'adjustment')
);


-- ============================================================
-- payment_orders
-- ============================================================

CREATE TABLE IF NOT EXISTS payment_orders (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                  UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider                 TEXT NOT NULL,
    provider_order_id        TEXT NOT NULL,
    pack_id                  TEXT NOT NULL,
    amount_paise             BIGINT NOT NULL,
    currency                 TEXT NOT NULL DEFAULT 'INR',
    credit_units             BIGINT NOT NULL,
    status                   TEXT NOT NULL DEFAULT 'created',
    provider_payment_id      TEXT,
    refunded_paise           BIGINT NOT NULL DEFAULT 0,
    reversal_shortfall_units BIGINT NOT NULL DEFAULT 0,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    paid_at                  TIMESTAMPTZ,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    meta                     JSONB NOT NULL DEFAULT '{}'::jsonb,

    CONSTRAINT uq_payment_orders_provider_order
        UNIQUE (provider, provider_order_id),

    CONSTRAINT chk_payment_orders_currency
        CHECK (currency = 'INR'),

    CONSTRAINT chk_payment_orders_status
        CHECK (status IN ('created', 'paid', 'failed', 'refunded', 'partially_refunded')),

    CONSTRAINT chk_payment_orders_amount_paise
        CHECK (amount_paise > 0),

    CONSTRAINT chk_payment_orders_credit_units
        CHECK (credit_units > 0),

    CONSTRAINT chk_payment_orders_refunded_paise
        CHECK (refunded_paise >= 0),

    CONSTRAINT chk_payment_orders_reversal_shortfall
        CHECK (reversal_shortfall_units >= 0)
);


-- ============================================================
-- payment_events
-- ============================================================

CREATE TABLE IF NOT EXISTS payment_events (
    provider      TEXT NOT NULL,
    event_id      TEXT NOT NULL,
    event_type    TEXT NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at  TIMESTAMPTZ,

    CONSTRAINT pk_payment_events
        PRIMARY KEY (provider, event_id)
);


-- Every user has an account; existing users are backfilled at install time.
INSERT INTO credit_accounts (user_id, balance)
SELECT id, 0 FROM users
ON CONFLICT (user_id) DO NOTHING;


-- ============================================================
-- Indexes
-- ============================================================

-- User sessions
CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id
    ON user_sessions(user_id);


-- Auth Tokens
CREATE UNIQUE INDEX IF NOT EXISTS uq_auth_tokens_live
    ON auth_tokens (user_id, purpose)
    WHERE used_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_auth_tokens_expires
    ON auth_tokens (expires_at);

CREATE INDEX IF NOT EXISTS idx_auth_tokens_user_id
    ON auth_tokens (user_id);


-- Chat sessions
CREATE INDEX IF NOT EXISTS idx_chat_sessions_user_updated
    ON chat_sessions(user_id, updated_at DESC);


-- Chat messages
CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages(session_id, seq);


-- Documents
CREATE INDEX IF NOT EXISTS idx_documents_user_created
    ON documents(user_id, created_at DESC);

-- Stale PROCESSING recovery: partial index for expired-lease scans.
CREATE INDEX IF NOT EXISTS idx_documents_processing_lease
    ON documents(status, ingestion_lease_expires_at)
    WHERE status = 'PROCESSING';

    
-- Document chunks
CREATE INDEX IF NOT EXISTS idx_chunks_document
    ON document_chunks(document_id);


-- Vector similarity search
CREATE INDEX IF NOT EXISTS idx_chunks_embedding
    ON document_chunks
    USING hnsw (embedding vector_cosine_ops);


-- Full-text search
CREATE INDEX IF NOT EXISTS idx_chunks_fts
    ON document_chunks
    USING gin (fts_content);


-- Credit ledger (newest first per user)
CREATE INDEX IF NOT EXISTS idx_credit_ledger_user_id_desc
    ON credit_ledger(user_id, id DESC);


-- Payment orders: one provider payment id per provider, when present.
CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_orders_provider_payment_id
    ON payment_orders (provider, provider_payment_id)
    WHERE provider_payment_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_payment_orders_user_created
    ON payment_orders (user_id, created_at DESC);
