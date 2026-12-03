-- ============================================================
-- Evoxera Technology notifications (in-app bell + web push). Additive, safe to re-run.
-- RUN: Supabase dashboard -> SQL Editor -> paste -> Run.
-- Both tables are closed to the browser: only the backend (service_role) reads/writes them.
-- ============================================================
CREATE TABLE IF NOT EXISTS notifications (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT   NOT NULL,                 -- order | claim | mining | update | tip
    title       TEXT   NOT NULL CHECK (char_length(title) <= 120),
    body        TEXT   NOT NULL DEFAULT '' CHECK (char_length(body) <= 400),
    url         TEXT   NOT NULL DEFAULT '/hub/',
    dedupe_key  TEXT,                            -- same event never notifies twice
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    read_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedupe ON notifications (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications (user_id, id DESC);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint    TEXT   NOT NULL UNIQUE,
    p256dh      TEXT   NOT NULL,
    auth        TEXT   NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_push_subs_user ON push_subscriptions (user_id);

ALTER TABLE notifications      ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_subscriptions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON notifications, push_subscriptions FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON notifications, push_subscriptions TO service_role;
GRANT USAGE, SELECT ON SEQUENCE notifications_id_seq, push_subscriptions_id_seq TO service_role;
