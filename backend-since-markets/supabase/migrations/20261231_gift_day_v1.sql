-- Free gift day (weekend gifts).
-- A gift day is the default weekday (Saturday) or an extra day the Owner picks. On a gift day the Owner generates a set of
-- gift codes in the Owner console and pastes them in the channel. A customer who has an account and made 2 or more paid data
-- purchases that day can enter ONE code and gets a hidden random gift: 1GB data, XERA or wallet money.
-- One code = one person. One win per person per day (enforced here by a unique index, not only in code).
-- Everything is owner-only from the console. Re-running this file never overwrites values already changed.

-- ---------------------------------------------------------------- config (one row)
CREATE TABLE IF NOT EXISTS gift_day_config (
    id                  INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enabled             BOOLEAN       NOT NULL DEFAULT true,
    default_weekday     INT           NOT NULL DEFAULT 5 CHECK (default_weekday BETWEEN 0 AND 6),  -- 0 = Monday ... 5 = Saturday, 6 = Sunday
    min_purchases       INT           NOT NULL DEFAULT 2 CHECK (min_purchases BETWEEN 1 AND 20),
    -- gifts and their chances (percent, must add up to 100; the server rejects a bad edit)
    pool                JSONB         NOT NULL DEFAULT '[
        {"kind":"DATA","amount":1,"pct":40},
        {"kind":"XERA","amount":20,"pct":35},
        {"kind":"CEDI","amount":1,"pct":18},
        {"kind":"CEDI","amount":5,"pct":7}]'::jsonb,
    budget_cap_cedi     NUMERIC(10,2) NOT NULL DEFAULT 300 CHECK (budget_cap_cedi >= 0),   -- most GH₵ value given per day (data counted at data_gift_cost_cedi per gift)
    data_gift_cost_cedi NUMERIC(8,2)  NOT NULL DEFAULT 5   CHECK (data_gift_cost_cedi >= 0),
    xera_cap            NUMERIC(14,2) NOT NULL DEFAULT 2000 CHECK (xera_cap >= 0),         -- most XERA given per day
    updated_at          TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_by          BIGINT
);
INSERT INTO gift_day_config (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

-- ---------------------------------------------------------------- extra days / days switched off
CREATE TABLE IF NOT EXISTS gift_days (
    gift_date   DATE PRIMARY KEY,
    kind        TEXT        NOT NULL CHECK (kind IN ('extra', 'off')),   -- extra = a gift day on top of the default; off = no gifts on that default day
    created_by  BIGINT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- codes (also the record of who won what)
CREATE TABLE IF NOT EXISTS gift_codes (
    id            BIGSERIAL PRIMARY KEY,
    gift_date     DATE        NOT NULL,
    code          TEXT        NOT NULL UNIQUE,
    status        TEXT        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'used', 'void')),
    created_by    BIGINT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    used_by       BIGINT,
    used_at       TIMESTAMPTZ,
    reward_kind   TEXT CHECK (reward_kind IN ('DATA', 'XERA', 'CEDI')),
    reward_amount NUMERIC(14,4),
    -- DATA: pick_number -> claimed (an order was created).  XERA / CEDI: pending -> paid.  expired = data never claimed.
    payout        TEXT CHECK (payout IN ('pick_number', 'claimed', 'pending', 'paid', 'expired')),
    claim_phone   TEXT,
    claim_network TEXT,
    claimed_at    TIMESTAMPTZ,
    order_id      BIGINT
);
CREATE INDEX IF NOT EXISTS gift_codes_date_idx ON gift_codes (gift_date, status);
-- One win per person per gift day: a second code by the same person on the same day cannot be saved.
CREATE UNIQUE INDEX IF NOT EXISTS gift_codes_one_win_per_day
    ON gift_codes (gift_date, used_by) WHERE used_by IS NOT NULL;

-- ---------------------------------------------------------------- audit (what the Owner changed)
CREATE TABLE IF NOT EXISTS gift_day_audit (
    id     BIGSERIAL PRIMARY KEY,
    at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor  BIGINT,
    action TEXT        NOT NULL,
    detail JSONB
);

ALTER TABLE gift_day_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE gift_days       ENABLE ROW LEVEL SECURITY;
ALTER TABLE gift_codes      ENABLE ROW LEVEL SECURITY;
ALTER TABLE gift_day_audit  ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON gift_day_config, gift_days, gift_codes, gift_day_audit FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE gift_codes_id_seq, gift_day_audit_id_seq FROM PUBLIC, anon, authenticated;

-- ---------------------------------------------------------------- paying a XERA gift
-- One BONUS credit per code (reference 'gift-day:<code id>'); calling it again pays nothing more.
-- Returns the new balance, or NULL when the XERA wallet is not ACTIVE (the server then pays wallet money instead).
-- Like the Spin gift, it is spendable (data discount) but never claimable on-chain.
CREATE UNIQUE INDEX IF NOT EXISTS xera_tx_gift_day_unique
    ON xera_transactions (reference_id)
    WHERE type = 'BONUS' AND reference_id LIKE 'gift-day:%';

CREATE OR REPLACE FUNCTION gift_day_credit_xera(p_user_id BIGINT, p_amount NUMERIC, p_reference TEXT)
RETURNS NUMERIC
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_wallet xera_wallets;
    v_bal    NUMERIC;
BEGIN
    IF p_amount IS NULL OR p_amount <= 0 OR p_amount > 1000 THEN
        RAISE EXCEPTION 'invalid_amount';
    END IF;
    IF p_reference IS NULL OR p_reference NOT LIKE 'gift-day:%' THEN
        RAISE EXCEPTION 'invalid_reference';
    END IF;

    SELECT * INTO v_wallet FROM xera_wallets WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN
        INSERT INTO xera_wallets (user_id) VALUES (p_user_id) RETURNING * INTO v_wallet;
    END IF;
    IF v_wallet.status <> 'ACTIVE' THEN
        RETURN NULL;
    END IF;

    IF EXISTS (SELECT 1 FROM xera_transactions WHERE type = 'BONUS' AND reference_id = p_reference) THEN
        RETURN v_wallet.cached_balance;       -- already paid
    END IF;

    INSERT INTO xera_transactions (wallet_id, user_id, type, amount, direction, reference_id, metadata)
    VALUES (v_wallet.id, p_user_id, 'BONUS', p_amount, 'CREDIT', p_reference,
            jsonb_build_object('source', 'gift_day'));

    UPDATE xera_wallets
       SET cached_balance = cached_balance + p_amount, updated_at = now()
     WHERE id = v_wallet.id
     RETURNING cached_balance INTO v_bal;

    RETURN v_bal;
END;
$$;

REVOKE EXECUTE ON FUNCTION gift_day_credit_xera(BIGINT, NUMERIC, TEXT) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION gift_day_credit_xera(BIGINT, NUMERIC, TEXT) TO service_role;
