-- ============================================================
-- XERA DISCOUNT — MARGIN GUARD (the discount can never sell a bundle below the agent base price)
-- ============================================================
-- Problem: the discount was a % of the selling price with no idea what the bundle costs. MTN 25GB sells for
-- GH₵ 104.50 and DataMart charges ~GH₵ 96.00, but a ~9% discount (GH₵ 9.41) takes the sale to GH₵ 95.09, below
-- cost before Paystack's fee. Every such order loses money.
--
-- Fix: the backend now caps each discount so that, after Paystack's fee, the sale is still at least
--     base_prices.cost_price (the agent base price) + min_profit_ghs
-- No new price table: base_prices is the one you already maintain. A bundle with no base price on file is held to
-- no_cost_max_pct (default 2%).
-- Safe to re-run.
-- ============================================================
ALTER TABLE xera_discount_config ADD COLUMN IF NOT EXISTS paystack_fee_pct NUMERIC(5,2) NOT NULL DEFAULT 1.95;
ALTER TABLE xera_discount_config ADD COLUMN IF NOT EXISTS min_profit_ghs   NUMERIC(10,2) NOT NULL DEFAULT 0.30;
ALTER TABLE xera_discount_config ADD COLUMN IF NOT EXISTS no_cost_max_pct  NUMERIC(5,2) NOT NULL DEFAULT 2;

-- ------------------------------------------------------------
-- HARD CAP IN CEDIS, enforced inside the database
-- ------------------------------------------------------------
-- No order can ever hold a discount bigger than max_discount_ghs, whatever the backend asks for. This works even
-- before the new backend is deployed: the old backend just shows "The XERA discount is unavailable right now"
-- for an order over the cap, and no payment is started. Change it any time:
--   UPDATE xera_discount_config SET max_discount_ghs = 10 WHERE id = 1;
ALTER TABLE xera_discount_config ADD COLUMN IF NOT EXISTS max_discount_ghs NUMERIC(10,2) NOT NULL DEFAULT 5
    CHECK (max_discount_ghs >= 0);

CREATE OR REPLACE FUNCTION xera_discount_hold(
    p_user_id      BIGINT,
    p_order_ref    TEXT,
    p_xera         NUMERIC,
    p_discount_ghs NUMERIC,
    p_minutes      INTEGER
) RETURNS xera_discount_holds
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_wallet xera_wallets;
    v_held   NUMERIC;
    v_row    xera_discount_holds;
    v_cap    NUMERIC;
BEGIN
    IF p_xera IS NULL OR p_xera <= 0 OR p_discount_ghs IS NULL OR p_discount_ghs <= 0 THEN
        RAISE EXCEPTION 'invalid_amount' USING ERRCODE = 'P0109';
    END IF;

    SELECT max_discount_ghs INTO v_cap FROM xera_discount_config WHERE id = 1;
    IF v_cap IS NOT NULL AND p_discount_ghs > v_cap THEN
        RAISE EXCEPTION 'discount_over_cap' USING ERRCODE = 'P0150';
    END IF;

    SELECT * INTO v_wallet FROM xera_wallets WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'wallet_not_found' USING ERRCODE = 'P0007';
    END IF;
    IF v_wallet.status <> 'ACTIVE' THEN
        RAISE EXCEPTION 'wallet_not_active' USING ERRCODE = 'P0001';
    END IF;

    -- Old unpaid holds stop counting.
    UPDATE xera_discount_holds
       SET status = 'EXPIRED', settled_at = now()
     WHERE user_id = p_user_id AND status = 'HELD' AND expires_at <= now();

    SELECT COALESCE(SUM(xera_amount), 0) INTO v_held
      FROM xera_discount_holds WHERE user_id = p_user_id AND status = 'HELD';

    IF v_wallet.cached_balance - v_held < p_xera THEN
        RAISE EXCEPTION 'insufficient_balance' USING ERRCODE = 'P0010';
    END IF;

    INSERT INTO xera_discount_holds (user_id, order_ref, xera_amount, discount_ghs, expires_at)
    VALUES (p_user_id, p_order_ref, p_xera, p_discount_ghs, now() + make_interval(mins => p_minutes))
    RETURNING * INTO v_row;
    RETURN v_row;
END;
$$;

-- To stop the discount at once (before the backend change is live):
--   UPDATE xera_discount_config SET enabled = false WHERE id = 1;
-- To check what the discount is set to:
--   SELECT enabled, discount_pct, max_pct FROM xera_discount_config;
