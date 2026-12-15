-- Spin to Win settings, editable in Supabase with no deploy (the server re-reads them every ~30 seconds).
--   spin_prizes   one row per prize on the wheel. normal_pct = chance (%) for an ordinary spin,
--                 boosted_pct = chance (%) right after a 3GB+ purchase. Each column must add up to 100 or less.
--                 Set active = false to take a prize off the wheel. Telecel prizes only work from 10GB.
--   spin_settings one row (id = 1): daily_cap_gb = most GB given away per day, boost_min_gb / boost_window_hours =
--                 the purchase size and time window that boost a spin.
-- Defaults: a normal spin wins 2 in 100 (1GB 1%, 2GB 0.5%, 3GB 0.25%, 4GB 0.15%, 5GB 0.10%);
--           a spin after a 3GB+ purchase wins about 26 in 100 (1GB 25%).
-- Re-running this file never overwrites values you have already changed.

CREATE TABLE IF NOT EXISTS spin_prizes (
  gb          INT PRIMARY KEY CHECK (gb > 0),
  normal_pct  NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (normal_pct  >= 0 AND normal_pct  <= 100),
  boosted_pct NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (boosted_pct >= 0 AND boosted_pct <= 100),
  active      BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS spin_settings (
  id                 INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  daily_cap_gb       INT NOT NULL DEFAULT 50 CHECK (daily_cap_gb >= 0),
  boost_min_gb       INT NOT NULL DEFAULT 3  CHECK (boost_min_gb >= 1),
  boost_window_hours INT NOT NULL DEFAULT 48 CHECK (boost_window_hours >= 1)
);

INSERT INTO spin_prizes (gb, normal_pct, boosted_pct) VALUES
  (1, 1.00, 25.00),
  (2, 0.50,  0.50),
  (3, 0.25,  0.25),
  (4, 0.15,  0.15),
  (5, 0.10,  0.10)
ON CONFLICT (gb) DO NOTHING;

INSERT INTO spin_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

ALTER TABLE spin_prizes   ENABLE ROW LEVEL SECURITY;
ALTER TABLE spin_settings ENABLE ROW LEVEL SECURITY;
