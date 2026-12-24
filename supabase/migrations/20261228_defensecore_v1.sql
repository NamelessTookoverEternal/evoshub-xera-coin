-- DefenseCore v1: a security log the admin portal can read.
-- Additive. Logs never hold passwords, keys or tokens, and never a full IP address (only a short one-way hash).
-- Safe to run again. No unconditional DELETE or UPDATE anywhere (Supabase's API refuses them).
BEGIN;

CREATE TABLE IF NOT EXISTS security_events (
    id            BIGSERIAL PRIMARY KEY,
    at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    level         TEXT NOT NULL CHECK (level IN ('info','notice','warning','high','critical')),
    area          TEXT NOT NULL CHECK (area IN ('identity','admin_activity','api','incident','integrity','infrastructure')),
    event         TEXT NOT NULL CHECK (char_length(event) BETWEEN 1 AND 120),
    detail        TEXT NOT NULL DEFAULT '' CHECK (char_length(detail) <= 300),
    actor_user_id BIGINT,                 -- the account involved, when it is known
    ip_hash       TEXT,                   -- first 12 hex of a salted SHA-256. Lets us see "same source" without keeping the address
    meta          JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS security_events_at ON security_events (at DESC);
CREATE INDEX IF NOT EXISTS security_events_level_at ON security_events (level, at DESC);
ALTER TABLE security_events ENABLE ROW LEVEL SECURITY;   -- no policies: only the server's service role can read or write

-- Append only: nobody edits or removes a security record.
CREATE OR REPLACE FUNCTION security_events_immutable() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'security_events is append only'; END $$;
DROP TRIGGER IF EXISTS security_events_no_change ON security_events;
CREATE TRIGGER security_events_no_change BEFORE UPDATE OR DELETE ON security_events FOR EACH ROW EXECUTE FUNCTION security_events_immutable();
DROP TRIGGER IF EXISTS security_events_no_truncate ON security_events;
CREATE TRIGGER security_events_no_truncate BEFORE TRUNCATE ON security_events FOR EACH STATEMENT EXECUTE FUNCTION security_events_immutable();

-- DefenseCore is an area of the central admin portal. Viewing is the owner's by default.
INSERT INTO admin_products (id, name) VALUES ('defensecore', 'DefenseCore') ON CONFLICT DO NOTHING;
INSERT INTO admin_permissions (id, product, kind, critical, description) VALUES
 ('security:events:view', 'defensecore', 'view', false, 'Read the security log in DefenseCore')
ON CONFLICT DO NOTHING;
-- Deliberately not added to any role here: only the owner (who has everything) can open DefenseCore until the owner grants it.

REVOKE ALL ON TABLE security_events FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON TABLE security_events TO service_role;
GRANT USAGE, SELECT ON SEQUENCE security_events_id_seq TO service_role;
COMMIT;
