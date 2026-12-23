-- Developer Integrations: project submissions waiting for review. Additive. Nothing here grants any access.
-- Approval, whitelist and permissions come later; until then every row stays pending_review.
BEGIN;
CREATE TABLE IF NOT EXISTS developer_submissions (
    id                    BIGSERIAL PRIMARY KEY,
    user_id               BIGINT NOT NULL,
    developer_name        TEXT NOT NULL CHECK (char_length(developer_name) BETWEEN 2 AND 120),
    contact_email         TEXT NOT NULL CHECK (char_length(contact_email) BETWEEN 5 AND 200),
    project_name          TEXT NOT NULL CHECK (char_length(project_name) BETWEEN 2 AND 120),
    description           TEXT NOT NULL CHECK (char_length(description) BETWEEN 20 AND 2000),
    website_url           TEXT NOT NULL,
    domain                TEXT NOT NULL,
    requested_permissions TEXT[] NOT NULL DEFAULT '{}',
    status                TEXT NOT NULL DEFAULT 'pending_review'
                          CHECK (status IN ('pending_review','approved','rejected','suspended','revoked')),
    review_note           TEXT,
    reviewed_by           BIGINT,
    reviewed_at           TIMESTAMPTZ,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS developer_submissions_user_idx   ON developer_submissions (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS developer_submissions_status_idx ON developer_submissions (status, created_at DESC);
-- Only the backend (service role) reads or writes this table.
ALTER TABLE developer_submissions ENABLE ROW LEVEL SECURITY;
COMMIT;
