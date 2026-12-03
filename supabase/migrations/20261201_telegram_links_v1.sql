-- ============================================================
-- TELEGRAM MINI APP — link a Telegram account to an EVOS account
-- ============================================================
-- One Telegram account <-> one EVOS account. The EVOS account is the same `users` row used on the website,
-- so signing in from Telegram or from Chrome reaches the same account, balance and claims.
-- Written only by the backend (service role). Safe to re-run.
-- ============================================================
CREATE TABLE IF NOT EXISTS telegram_links (
    telegram_id       BIGINT PRIMARY KEY,
    user_id           BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    telegram_username TEXT,
    linked_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at     TIMESTAMPTZ
);

ALTER TABLE telegram_links ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON telegram_links FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON telegram_links TO service_role;
