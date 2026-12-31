-- Owner stock switches: the owner turns a whole network (bundle = '') or one bundle OFF by hand from the DashXera
-- "Stock Switches" tab. Works together with the automatic DataMart wallet check. Row present with out = true => out of stock.
-- Turning a switch back ON deletes its row.
CREATE TABLE IF NOT EXISTS stock_overrides (
  network     TEXT        NOT NULL,                 -- normalised, e.g. MTN
  bundle      TEXT        NOT NULL DEFAULT '',      -- normalised, e.g. 5gb ; '' = the whole network
  out         BOOLEAN     NOT NULL DEFAULT TRUE,
  updated_by  TEXT,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (network, bundle)
);

-- Only the backend (service role) may read or change it.
ALTER TABLE stock_overrides ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON stock_overrides FROM anon, authenticated;
