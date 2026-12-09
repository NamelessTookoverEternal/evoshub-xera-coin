-- XERA discount choice, saved on the customer's account (so it follows them across logins and devices).
--   mode        'always' = apply the XERA discount to every order while there is enough XERA, 'off' = no discount.
--               NULL = the customer has not chosen yet. ("Just this one" is never saved.)
--   hide_popup  true = do not show the "Use your XERA discount?" offer when they tap Pay.
-- Only the backend (service role) reads and writes this table.

CREATE TABLE IF NOT EXISTS customer_xera_prefs (
  user_id    BIGINT PRIMARY KEY,
  mode       TEXT CHECK (mode IN ('always','off')),
  hide_popup BOOLEAN NOT NULL DEFAULT false,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE customer_xera_prefs ENABLE ROW LEVEL SECURITY;
