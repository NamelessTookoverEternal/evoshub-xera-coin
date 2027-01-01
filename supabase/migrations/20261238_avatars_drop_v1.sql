-- v26: profile pictures + scheduled free data drops.

-- One small (256px JPEG) picture per user, served by GET /api/hub/avatar/{user_id}.
CREATE TABLE IF NOT EXISTS user_avatars (
  user_id    BIGINT PRIMARY KEY,
  data_b64   TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE user_avatars ENABLE ROW LEVEL SECURITY;

-- A scheduled free data drop the owner announces to everyone. Separate from the normal free data claim.
CREATE TABLE IF NOT EXISTS free_data_drops (
  id            BIGSERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  prize         TEXT NOT NULL DEFAULT '',
  announce_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  window_start  TIMESTAMPTZ NOT NULL,
  window_end    TIMESTAMPTZ NOT NULL,
  orders_needed INT NOT NULL DEFAULT 3,
  drop_at       TIMESTAMPTZ NOT NULL,
  channel_url   TEXT NOT NULL DEFAULT '/hub/chat.html#updates',
  note          TEXT NOT NULL DEFAULT '',
  active        BOOLEAN NOT NULL DEFAULT TRUE,
  created_by    TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE free_data_drops ENABLE ROW LEVEL SECURITY;
