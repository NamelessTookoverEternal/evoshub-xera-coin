-- Hub "Friends" referral rewards: a friend joins with your code and makes a first paid EVOS Data order, you claim a random prize.
-- Prizes: EVOS Data wallet cedis, XERA, or a short EVOSGPT Pro/Core trial. Owner edits the prize list in the Control centre.

CREATE TABLE IF NOT EXISTS hub_referral_config (
  id             INT PRIMARY KEY CHECK (id = 1),
  enabled        BOOLEAN     NOT NULL DEFAULT TRUE,
  monthly_cap    INT         NOT NULL DEFAULT 20,        -- max claims per person per calendar month
  min_order_cedi NUMERIC     NOT NULL DEFAULT 3,         -- a friend's first paid order must be at least this much
  starts_at      TIMESTAMPTZ NOT NULL DEFAULT now(),     -- only friends who joined after this count
  prizes         JSONB       NOT NULL DEFAULT '[
    {"kind":"WALLET","amount":0.5,"weight":40},
    {"kind":"WALLET","amount":1,"weight":25},
    {"kind":"XERA","amount":50,"weight":18},
    {"kind":"WALLET","amount":2,"weight":10},
    {"kind":"GPT","tier":"Pro","days":3,"weight":5},
    {"kind":"GPT","tier":"Core","days":3,"weight":2}
  ]'::jsonb,
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO hub_referral_config (id) VALUES (1) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS hub_referral_claims (
  id          BIGSERIAL PRIMARY KEY,
  referrer_id BIGINT      NOT NULL,
  friend_id   BIGINT      NOT NULL UNIQUE,                -- a friend can be claimed once, ever
  kind        TEXT        NOT NULL,                       -- WALLET | XERA | GPT
  amount      NUMERIC,
  tier        TEXT,
  days        INT,
  label       TEXT        NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_hub_ref_claims_referrer ON hub_referral_claims (referrer_id, created_at);

-- A short EVOSGPT trial remembers the tier to go back to. users.evosgpt_tier is set to the trial tier meanwhile.
CREATE TABLE IF NOT EXISTS evosgpt_trials (
  user_id       BIGINT PRIMARY KEY,
  tier          TEXT        NOT NULL,
  previous_tier TEXT        NOT NULL DEFAULT 'Basic',
  expires_at    TIMESTAMPTZ NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Claim + pay in ONE transaction: if the payout fails, the claim rolls back too and the friend stays claimable.
-- Returns {"ok":true,...} or {"ok":false,"reason":"cap"|"already"}; raises 'gpt_not_applicable' / 'wallet_not_active'.
CREATE OR REPLACE FUNCTION hub_referral_grant(
  p_referrer BIGINT, p_friend BIGINT, p_kind TEXT, p_amount NUMERIC, p_tier TEXT, p_days INT, p_label TEXT, p_cap INT
) RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_n INT; v_id BIGINT; v_wallet xera_wallets; v_tier TEXT;
BEGIN
  PERFORM pg_advisory_xact_lock(7003, p_referrer::int);
  SELECT count(*) INTO v_n FROM hub_referral_claims
   WHERE referrer_id = p_referrer AND created_at >= date_trunc('month', now());
  IF v_n >= p_cap THEN RETURN jsonb_build_object('ok', false, 'reason', 'cap'); END IF;

  INSERT INTO hub_referral_claims (referrer_id, friend_id, kind, amount, tier, days, label)
  VALUES (p_referrer, p_friend, p_kind, p_amount, p_tier, p_days, p_label)
  ON CONFLICT (friend_id) DO NOTHING RETURNING id INTO v_id;
  IF v_id IS NULL THEN RETURN jsonb_build_object('ok', false, 'reason', 'already'); END IF;

  IF p_kind = 'WALLET' THEN
    PERFORM customer_wallet_credit(p_referrer, p_amount, 'hubref:' || p_friend, 'Referral reward');
  ELSIF p_kind = 'XERA' THEN
    SELECT * INTO v_wallet FROM xera_wallets WHERE user_id = p_referrer FOR UPDATE;
    IF NOT FOUND THEN INSERT INTO xera_wallets (user_id) VALUES (p_referrer) RETURNING * INTO v_wallet; END IF;
    IF v_wallet.status <> 'ACTIVE' THEN RAISE EXCEPTION 'wallet_not_active'; END IF;
    INSERT INTO xera_transactions (wallet_id, user_id, type, amount, direction, reference_id, metadata)
    VALUES (v_wallet.id, p_referrer, 'REFERRAL_REWARD', p_amount, 'CREDIT', 'hubref:' || p_friend,
            jsonb_build_object('source', 'hub_friends', 'friend_id', p_friend));
    UPDATE xera_wallets SET cached_balance = cached_balance + p_amount, updated_at = now() WHERE id = v_wallet.id;
  ELSIF p_kind = 'GPT' THEN
    SELECT COALESCE(evosgpt_tier, 'Basic') INTO v_tier FROM users WHERE id = p_referrer FOR UPDATE;
    IF v_tier <> 'Basic' OR EXISTS (SELECT 1 FROM evosgpt_trials WHERE user_id = p_referrer) THEN
      RAISE EXCEPTION 'gpt_not_applicable';
    END IF;
    INSERT INTO evosgpt_trials (user_id, tier, previous_tier, expires_at)
    VALUES (p_referrer, p_tier, v_tier, now() + make_interval(days => p_days));
    UPDATE users SET evosgpt_tier = p_tier WHERE id = p_referrer;
  ELSE
    RAISE EXCEPTION 'unknown_kind';
  END IF;
  RETURN jsonb_build_object('ok', true, 'id', v_id);
END $$;

-- service_role only (the API).
ALTER TABLE hub_referral_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE hub_referral_claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE evosgpt_trials      ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON hub_referral_config, hub_referral_claims, evosgpt_trials FROM anon, authenticated;
REVOKE ALL ON FUNCTION hub_referral_grant(BIGINT,BIGINT,TEXT,NUMERIC,TEXT,INT,TEXT,INT) FROM PUBLIC, anon, authenticated;
