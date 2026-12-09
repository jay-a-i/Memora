-- ============================================================
-- Add ingestion leases and attempt ownership to documents.
--
-- Apply this migration once to an existing database. It is additive and
-- idempotent; it does not delete or rewrite document content. Prefer applying
-- it while the backend is stopped. If a rolling deployment is unavoidable,
-- existing PROCESSING rows receive a five-minute grace period instead of
-- being reclaimed immediately.
--
--   psql "$DATABASE_URL" -f db/migrations/001_add_ingestion_lease.sql
--
-- The application does not run this automatically. Fresh databases can keep
-- using db/schema.sql, which already contains these columns.
-- ============================================================

BEGIN;

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS ingestion_attempt_id UUID,
    ADD COLUMN IF NOT EXISTS ingestion_lease_expires_at TIMESTAMPTZ;

-- Rows left PROCESSING before this migration have no lease. Do not let a
-- recovery worker steal work from an old process that is still running during
-- a rolling deploy.
UPDATE documents
SET ingestion_lease_expires_at = now() + interval '5 minutes'
WHERE status = 'PROCESSING'
  AND ingestion_lease_expires_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_documents_processing_lease
    ON documents(status, ingestion_lease_expires_at)
    WHERE status = 'PROCESSING';

COMMIT;
