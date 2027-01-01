-- Pi edition: link a Pi account to an EVOS account, and record Pi payments.
-- One Pi account <-> one EVOS account, enforced by the two UNIQUE constraints.

CREATE TABLE IF NOT EXISTS pi_accounts (
  id         BIGSERIAL PRIMARY KEY,
  user_id    BIGINT NOT NULL UNIQUE,
  pi_uid     TEXT   NOT NULL UNIQUE,
  pi_username TEXT,
  linked_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every unlink is kept, so a new link can be blocked for 24 hours afterwards.
CREATE TABLE IF NOT EXISTS pi_unlink_log (
  id         BIGSERIAL PRIMARY KEY,
  user_id    BIGINT NOT NULL,
  pi_uid     TEXT   NOT NULL,
  at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pi_unlink_log_user_idx ON pi_unlink_log (user_id, at DESC);

CREATE TABLE IF NOT EXISTS pi_payments (
  id            BIGSERIAL PRIMARY KEY,
  payment_id    TEXT NOT NULL UNIQUE,            -- Pi's id
  user_id       BIGINT NOT NULL,
  pi_uid        TEXT NOT NULL,
  purpose       TEXT NOT NULL,
  amount        NUMERIC NOT NULL,
  memo          TEXT,
  status        TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('approved','completed','cancelled')),
  txid          TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS pi_payments_user_idx ON pi_payments (user_id, created_at DESC);

ALTER TABLE pi_accounts   ENABLE ROW LEVEL SECURITY;
ALTER TABLE pi_unlink_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE pi_payments   ENABLE ROW LEVEL SECURITY;
