-- Gift day budget that follows profit (Control centre, owner only).
-- budget_mode 'fixed' keeps today's behaviour (budget_cap_cedi). 'auto' = profit_pct % of the profit of the last
-- profit_days days, kept between pool_min and pool_max (pool_max 0 = no maximum). pool_override replaces the number for one day.
ALTER TABLE gift_day_config
  ADD COLUMN IF NOT EXISTS budget_mode        TEXT    NOT NULL DEFAULT 'fixed',
  ADD COLUMN IF NOT EXISTS profit_pct         NUMERIC NOT NULL DEFAULT 30,
  ADD COLUMN IF NOT EXISTS profit_days        INT     NOT NULL DEFAULT 3,
  ADD COLUMN IF NOT EXISTS pool_min           NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS pool_max           NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS pool_override      NUMERIC,
  ADD COLUMN IF NOT EXISTS pool_override_date DATE;
