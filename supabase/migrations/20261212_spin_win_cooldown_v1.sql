-- One win per person per N days (0 = no limit). Heavy buyers get a boosted spin every day, so without this they
-- could win again and again. A person inside the cooldown can still spin, but the wheel lands on "Try again"
-- and their purchase boost is kept for later. Edit the number in Supabase any time, no deploy needed.
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS win_cooldown_days INT NOT NULL DEFAULT 7 CHECK (win_cooldown_days >= 0);
