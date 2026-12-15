-- Spin to Win: the "Random gift" slice and the daily opening hours.
-- Everything here is editable in Supabase (table spin_settings, row id = 1) with no deploy; the server re-reads it every ~30 seconds.
--
--   open_hour / close_hour    the wheel is open from open_hour:00 to close_hour:00 every day (UTC = Ghana time).
--                             7 and 20 = 7:00 AM to 8:00 PM. 0 and 24 = always open.
--   gift_normal_pct           chance (%) of landing on the Random gift slice on a normal spin. 0 = no gift slice.
--   gift_boosted_pct          the same, for a spin after a 3GB+ purchase.
--                             (data prize chances + gift chance may not pass 100%: the server ignores a bad edit)
--   gift_xera_share_pct       chance (%) that a gift is XERA; the rest are wallet money.
--   gift_xera_min / _max      the XERA amount is a whole number in this range (1 to 20).
--   gift_cedi_min / _max      the wallet money is in GH₵0.10 steps in this range (0.10 to 1.00). Set _max to 2.00 for up to GH₵2.
--   gift_cedi_daily_cap       most wallet money given as gifts per day. Once it is reached a gift is XERA instead.
--   gift_needs_purchase       true = only customers with a past paid order can win a gift.
--
-- A gift is paid straight to the account (nothing to claim). XERA gifts are spendable (the data discount) but do NOT
-- count as claimable on-chain (only mining, daily claim, referral and early-miner rewards do).
-- Re-running this file never overwrites values you have already changed.

-- ---------------------------------------------------------------- spins: what the gift was
ALTER TABLE spins ADD COLUMN IF NOT EXISTS gift_type   TEXT CHECK (gift_type IN ('XERA', 'CEDI'));
ALTER TABLE spins ADD COLUMN IF NOT EXISTS gift_amount NUMERIC(14,4);
-- spins.status gets two new values: 'gift_pending' (won, payout being retried) and 'gifted' (paid). No constraint to change.

-- ---------------------------------------------------------------- settings
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS open_hour  INT NOT NULL DEFAULT 7  CHECK (open_hour  BETWEEN 0 AND 23);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS close_hour INT NOT NULL DEFAULT 20 CHECK (close_hour BETWEEN 1 AND 24);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_normal_pct      NUMERIC(6,3) NOT NULL DEFAULT 4  CHECK (gift_normal_pct  BETWEEN 0 AND 100);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_boosted_pct     NUMERIC(6,3) NOT NULL DEFAULT 4  CHECK (gift_boosted_pct BETWEEN 0 AND 100);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_xera_share_pct  NUMERIC(6,3) NOT NULL DEFAULT 50 CHECK (gift_xera_share_pct BETWEEN 0 AND 100);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_xera_min        INT          NOT NULL DEFAULT 1  CHECK (gift_xera_min >= 1);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_xera_max        INT          NOT NULL DEFAULT 20 CHECK (gift_xera_max >= 1);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_cedi_min        NUMERIC(6,2) NOT NULL DEFAULT 0.10 CHECK (gift_cedi_min >= 0.10);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_cedi_max        NUMERIC(6,2) NOT NULL DEFAULT 1.00 CHECK (gift_cedi_max >= 0.10);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_cedi_daily_cap  NUMERIC(8,2) NOT NULL DEFAULT 20   CHECK (gift_cedi_daily_cap >= 0);
ALTER TABLE spin_settings ADD COLUMN IF NOT EXISTS gift_needs_purchase  BOOLEAN      NOT NULL DEFAULT true;

INSERT INTO spin_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

-- ---------------------------------------------------------------- paying a XERA gift
-- One BONUS credit per spin (reference 'spin-gift:<spin id>'); calling it again for the same spin pays nothing more.
-- Returns the new balance, or NULL when the XERA wallet is not ACTIVE (the server then pays wallet money instead).
CREATE UNIQUE INDEX IF NOT EXISTS xera_tx_spin_gift_unique
    ON xera_transactions (reference_id)
    WHERE type = 'BONUS' AND reference_id LIKE 'spin-gift:%';

CREATE OR REPLACE FUNCTION spin_gift_credit_xera(p_user_id BIGINT, p_amount NUMERIC, p_reference TEXT)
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
    IF p_reference IS NULL OR p_reference NOT LIKE 'spin-gift:%' THEN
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
            jsonb_build_object('source', 'spin_gift'));

    UPDATE xera_wallets
       SET cached_balance = cached_balance + p_amount, updated_at = now()
     WHERE id = v_wallet.id
     RETURNING cached_balance INTO v_bal;

    RETURN v_bal;
END;
$$;

REVOKE EXECUTE ON FUNCTION spin_gift_credit_xera(BIGINT, NUMERIC, TEXT) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION spin_gift_credit_xera(BIGINT, NUMERIC, TEXT) TO service_role;
