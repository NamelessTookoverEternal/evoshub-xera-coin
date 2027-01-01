-- Hub Chat: a General room for everyone and a Friends room per referrer (the referrer plus the friends they referred).
-- Text only. Members are worked out from users.referred_by, so nothing here stores who is a member.

CREATE TABLE IF NOT EXISTS chat_rooms (
  id            TEXT PRIMARY KEY,                -- 'general' or 'friends:<owner user id>'
  kind          TEXT NOT NULL CHECK (kind IN ('general','friends')),
  owner_id      BIGINT,                          -- the referrer, for friends rooms
  pinned        TEXT NOT NULL DEFAULT '',
  links_allowed BOOLEAN NOT NULL DEFAULT FALSE,
  frozen        BOOLEAN NOT NULL DEFAULT FALSE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO chat_rooms (id, kind) VALUES ('general', 'general') ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS chat_messages (
  id          BIGSERIAL PRIMARY KEY,
  room_id     TEXT   NOT NULL REFERENCES chat_rooms(id),
  user_id     BIGINT NOT NULL,
  body        TEXT   NOT NULL,
  deleted     BOOLEAN NOT NULL DEFAULT FALSE,
  deleted_by  BIGINT,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_messages_room_idx ON chat_messages (room_id, id DESC);
CREATE INDEX IF NOT EXISTS chat_messages_user_idx ON chat_messages (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS chat_mutes (
  room_id  TEXT   NOT NULL,
  user_id  BIGINT NOT NULL,
  until    TIMESTAMPTZ NOT NULL,
  by_user  BIGINT,
  PRIMARY KEY (room_id, user_id)
);

CREATE TABLE IF NOT EXISTS chat_reports (
  id          BIGSERIAL PRIMARY KEY,
  message_id  BIGINT NOT NULL,
  room_id     TEXT   NOT NULL,
  reporter_id BIGINT NOT NULL,
  reason      TEXT NOT NULL DEFAULT '',
  status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (message_id, reporter_id)
);

-- The API reads and writes with the service role only.
ALTER TABLE chat_rooms    ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_mutes    ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_reports  ENABLE ROW LEVEL SECURITY;
