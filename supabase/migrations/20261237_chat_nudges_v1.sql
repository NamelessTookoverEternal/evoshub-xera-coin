-- Friendly nudges between referral friends, and a switch to turn them off.
CREATE TABLE IF NOT EXISTS chat_nudges (
  id        BIGSERIAL PRIMARY KEY,
  from_user BIGINT NOT NULL,
  to_user   BIGINT NOT NULL,
  at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_nudges_pair_idx ON chat_nudges (from_user, to_user, at DESC);

CREATE TABLE IF NOT EXISTS chat_nudge_optout (
  user_id BIGINT PRIMARY KEY,
  at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE chat_nudges        ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_nudge_optout  ENABLE ROW LEVEL SECURITY;
