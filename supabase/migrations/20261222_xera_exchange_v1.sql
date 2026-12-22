-- XERA internal exchange: foundation. Additive only. Ships CLOSED and in TEST payment mode.
-- Internal XERA is a database balance, not an on-chain token.
-- Live settlement is refused by every money function in this version.
BEGIN;

CREATE TABLE IF NOT EXISTS xera_exchange_config (
    id                  SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    status              TEXT NOT NULL DEFAULT 'closed' CHECK (status IN ('open','maintenance','closed')),
    buy_enabled         BOOLEAN NOT NULL DEFAULT false,
    sell_enabled        BOOLEAN NOT NULL DEFAULT false,
    emergency_suspend   BOOLEAN NOT NULL DEFAULT false,
    payment_mode        TEXT NOT NULL DEFAULT 'test' CHECK (payment_mode IN ('test','live')),
    daily_buy_limit     NUMERIC(20,4) NOT NULL DEFAULT 1000 CHECK (daily_buy_limit >= 0),
    min_trade_xera      NUMERIC(20,4) NOT NULL DEFAULT 100 CHECK (min_trade_xera > 0),
    pending_minutes     INTEGER NOT NULL DEFAULT 30 CHECK (pending_minutes BETWEEN 5 AND 1440),
    current_price_ghs   NUMERIC(20,8) NOT NULL DEFAULT 0.01 CHECK (current_price_ghs > 0),
    min_price_ghs       NUMERIC(20,8) NOT NULL DEFAULT 0.005 CHECK (min_price_ghs > 0),
    max_price_ghs       NUMERIC(20,8) NOT NULL DEFAULT 0.02,
    max_move_pct        NUMERIC(6,3) NOT NULL DEFAULT 1 CHECK (max_move_pct >= 0),
    cooldown_seconds    INTEGER NOT NULL DEFAULT 300 CHECK (cooldown_seconds >= 0),
    min_liquidity_ghs   NUMERIC(20,2) NOT NULL DEFAULT 0 CHECK (min_liquidity_ghs >= 0),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (min_price_ghs <= current_price_ghs AND current_price_ghs <= max_price_ghs)
);
INSERT INTO xera_exchange_config (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
ALTER TABLE xera_exchange_config ADD COLUMN IF NOT EXISTS sell_spread_pct NUMERIC(6,3) NOT NULL DEFAULT 2 CHECK (sell_spread_pct BETWEEN 0 AND 50);

-- One treasury per payment mode, so test money never mixes with live. Starts at zero: nothing invented.
CREATE TABLE IF NOT EXISTS xera_exchange_treasury (
    mode                        TEXT PRIMARY KEY CHECK (mode IN ('test','live')),
    xera_inventory              NUMERIC(20,4) NOT NULL DEFAULT 0 CHECK (xera_inventory >= 0),
    ghs_reserve                 NUMERIC(20,2) NOT NULL DEFAULT 0 CHECK (ghs_reserve >= 0),
    withdrawal_liabilities_ghs  NUMERIC(20,2) NOT NULL DEFAULT 0 CHECK (withdrawal_liabilities_ghs >= 0),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO xera_exchange_treasury (mode) VALUES ('test'), ('live') ON CONFLICT (mode) DO NOTHING;

-- Only these accounts can trade while payment_mode = 'test' (test buys credit real wallets).
CREATE TABLE IF NOT EXISTS xera_exchange_testers (
    user_id    BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    added_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS xera_exchange_trades (
    id                 BIGSERIAL PRIMARY KEY,
    user_id            BIGINT NOT NULL REFERENCES users(id),
    side               TEXT NOT NULL CHECK (side IN ('buy','sell')),
    mode               TEXT NOT NULL CHECK (mode IN ('test','live')),
    xera_amount        NUMERIC(20,4) NOT NULL CHECK (xera_amount > 0),
    ghs_amount         NUMERIC(20,2) NOT NULL CHECK (ghs_amount > 0),
    applied_price      NUMERIC(20,8) NOT NULL CHECK (applied_price > 0),
    status             TEXT NOT NULL CHECK (status IN ('PENDING','COMPLETED','FAILED','NEEDS_REFUND')),
    status_reason      TEXT,
    payment_reference  TEXT UNIQUE,
    idempotency_key    TEXT NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at         TIMESTAMPTZ,
    settled_at         TIMESTAMPTZ,
    audit              JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_xera_ex_trades_user ON xera_exchange_trades (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_xera_ex_trades_done ON xera_exchange_trades (mode, settled_at) WHERE status = 'COMPLETED';

CREATE TABLE IF NOT EXISTS xera_exchange_price_history (
    id          BIGSERIAL PRIMARY KEY,
    mode        TEXT NOT NULL CHECK (mode IN ('test','live')),
    old_price   NUMERIC(20,8),
    new_price   NUMERIC(20,8) NOT NULL,
    reason      TEXT NOT NULL,
    trade_id    BIGINT REFERENCES xera_exchange_trades(id),
    inputs      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS xera_exchange_rejections (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL,
    side        TEXT NOT NULL,
    xera_amount NUMERIC,
    reason      TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE xera_transactions DROP CONSTRAINT IF EXISTS xera_transactions_type_check;
ALTER TABLE xera_transactions ADD CONSTRAINT xera_transactions_type_check CHECK (type IN (
    'MINING_REWARD','XERA_PURCHASE','REFERRAL_REWARD','BONUS','DAILY_CLAIM',
    'ADMIN_CREDIT','ADMIN_DEBIT','REVERSAL','MIGRATION','ONCHAIN_CLAIM','DISCOUNT_SPEND',
    'P2P_SEND','P2P_RECEIVE','P2P_FEE','NAME_CHANGE_FEE','ACCOUNT_DELETION',
    'EXCHANGE_BUY','EXCHANGE_SELL','EXCHANGE_REVERSAL'
));

-- Shared gate. Returns NULL when the trade may proceed, else an error code.
CREATE OR REPLACE FUNCTION xera_exchange_gate(p_user_id BIGINT, p_side TEXT)
RETURNS TEXT LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE c xera_exchange_config;
BEGIN
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    IF c.emergency_suspend THEN RETURN 'exchange_suspended'; END IF;
    IF c.status = 'maintenance' THEN RETURN 'exchange_maintenance'; END IF;
    IF c.status <> 'open' THEN RETURN 'exchange_closed'; END IF;
    IF NOT EXISTS (SELECT 1 FROM xera_config WHERE id = 1 AND system_enabled) THEN RETURN 'exchange_closed'; END IF;
    IF (p_side = 'buy' AND NOT c.buy_enabled) OR (p_side = 'sell' AND NOT c.sell_enabled) THEN RETURN 'side_disabled'; END IF;
    IF c.payment_mode <> 'test' THEN RETURN 'live_settlement_disabled'; END IF;
    IF NOT EXISTS (SELECT 1 FROM xera_exchange_testers WHERE user_id = p_user_id) THEN RETURN 'not_a_tester'; END IF;
    IF EXISTS (SELECT 1 FROM xera_money_locks WHERE user_id = p_user_id AND locked) THEN RETURN 'account_locked'; END IF;
    IF EXISTS (SELECT 1 FROM xera_wallets WHERE user_id = p_user_id AND status = 'SUSPENDED') THEN RETURN 'account_locked'; END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION xera_exchange_reject(p_user_id BIGINT, p_side TEXT, p_amount NUMERIC, p_reason TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    INSERT INTO xera_exchange_rejections (user_id, side, xera_amount, reason) VALUES (p_user_id, p_side, p_amount, p_reason);
    RETURN jsonb_build_object('ok', false, 'error', p_reason);
END $$;

-- Step 1 of a buy: reserve allowance and inventory, return the payment reference. Credits nothing.
CREATE OR REPLACE FUNCTION xera_exchange_create_buy(p_user_id BIGINT, p_amount NUMERIC, p_key TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    c xera_exchange_config; t xera_exchange_trades; v_err TEXT; v_inv NUMERIC; v_used NUMERIC; v_held NUMERIC;
BEGIN
    IF p_key IS NULL OR length(p_key) NOT BETWEEN 8 AND 100 THEN RETURN jsonb_build_object('ok', false, 'error', 'bad_idempotency_key'); END IF;
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    -- The treasury row lock serialises every exchange money movement, so limits cannot be raced.
    SELECT xera_inventory INTO v_inv FROM xera_exchange_treasury WHERE mode = c.payment_mode FOR UPDATE;

    SELECT * INTO t FROM xera_exchange_trades WHERE user_id = p_user_id AND idempotency_key = p_key;
    IF FOUND THEN
        IF t.side <> 'buy' OR t.xera_amount <> p_amount THEN RETURN jsonb_build_object('ok', false, 'error', 'idempotency_conflict'); END IF;
        RETURN jsonb_build_object('ok', true, 'duplicate', true, 'trade', to_jsonb(t));
    END IF;

    v_err := xera_exchange_gate(p_user_id, 'buy');
    IF v_err IS NOT NULL THEN RETURN xera_exchange_reject(p_user_id, 'buy', p_amount, v_err); END IF;
    IF p_amount IS NULL OR p_amount <> round(p_amount, 4) OR p_amount < c.min_trade_xera OR p_amount > 1000000000 THEN
        RETURN xera_exchange_reject(p_user_id, 'buy', p_amount, 'invalid_amount');
    END IF;

    SELECT COALESCE(SUM(xera_amount), 0) INTO v_used FROM xera_exchange_trades
     WHERE user_id = p_user_id AND side = 'buy' AND mode = c.payment_mode
       AND created_at > now() - interval '24 hours'
       AND (status = 'COMPLETED' OR (status = 'PENDING' AND expires_at > now()));
    IF v_used + p_amount > c.daily_buy_limit THEN RETURN xera_exchange_reject(p_user_id, 'buy', p_amount, 'daily_limit_reached'); END IF;

    SELECT COALESCE(SUM(xera_amount), 0) INTO v_held FROM xera_exchange_trades
     WHERE side = 'buy' AND mode = c.payment_mode AND status = 'PENDING' AND expires_at > now();
    IF v_held + p_amount > v_inv THEN RETURN xera_exchange_reject(p_user_id, 'buy', p_amount, 'insufficient_liquidity'); END IF;

    INSERT INTO xera_exchange_trades (user_id, side, mode, xera_amount, ghs_amount, applied_price, status,
                                      payment_reference, idempotency_key, expires_at)
    VALUES (p_user_id, 'buy', c.payment_mode, p_amount, ceil(p_amount * c.current_price_ghs * 100) / 100,
            c.current_price_ghs, 'PENDING', 'xera-ex-' || replace(gen_random_uuid()::text, '-', ''), p_key,
            now() + make_interval(mins => c.pending_minutes))
    RETURNING * INTO t;
    RETURN jsonb_build_object('ok', true, 'duplicate', false, 'trade', to_jsonb(t));
END $$;

-- Step 2 of a buy: call ONLY after the server has verified the payment with the provider.
CREATE OR REPLACE FUNCTION xera_exchange_settle_buy(p_reference TEXT, p_amount_minor BIGINT, p_currency TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    t xera_exchange_trades; w xera_wallets; c xera_exchange_config; v_inv NUMERIC; v_err TEXT; v_used NUMERIC;
BEGIN
    SELECT * INTO t FROM xera_exchange_trades WHERE payment_reference = p_reference;
    IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'error', 'unknown_reference'); END IF;
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    SELECT xera_inventory INTO v_inv FROM xera_exchange_treasury WHERE mode = t.mode FOR UPDATE;
    SELECT * INTO t FROM xera_exchange_trades WHERE id = t.id FOR UPDATE;

    IF t.status = 'COMPLETED' THEN RETURN jsonb_build_object('ok', true, 'duplicate', true, 'trade', to_jsonb(t)); END IF;
    IF t.status <> 'PENDING' THEN RETURN jsonb_build_object('ok', false, 'error', lower(t.status), 'trade', to_jsonb(t)); END IF;

    v_err := xera_exchange_gate(t.user_id, 'buy');
    IF v_err IS NULL AND t.mode <> c.payment_mode THEN v_err := 'mode_changed'; END IF;
    IF v_err IS NULL AND (p_currency IS DISTINCT FROM 'GHS' OR p_amount_minor IS DISTINCT FROM (t.ghs_amount * 100)::bigint) THEN
        v_err := 'payment_mismatch';
    END IF;
    IF v_err IS NULL AND t.xera_amount > v_inv THEN v_err := 'insufficient_liquidity'; END IF;
    IF v_err IS NULL AND t.expires_at <= now() THEN
        SELECT COALESCE(SUM(xera_amount), 0) INTO v_used FROM xera_exchange_trades
         WHERE user_id = t.user_id AND side = 'buy' AND mode = t.mode AND id <> t.id
           AND created_at > now() - interval '24 hours'
           AND (status = 'COMPLETED' OR (status = 'PENDING' AND expires_at > now()));
        IF v_used + t.xera_amount > c.daily_buy_limit THEN v_err := 'daily_limit_reached'; END IF;
    END IF;
    IF v_err IS NOT NULL THEN
        -- The customer has paid: keep the record so an admin can refund it.
        UPDATE xera_exchange_trades SET status = 'NEEDS_REFUND', status_reason = v_err,
               audit = audit || jsonb_build_object('paid_minor', p_amount_minor, 'paid_currency', p_currency)
         WHERE id = t.id RETURNING * INTO t;
        RETURN jsonb_build_object('ok', false, 'error', v_err, 'trade', to_jsonb(t));
    END IF;

    INSERT INTO xera_wallets (user_id) VALUES (t.user_id) ON CONFLICT (user_id) DO NOTHING;
    SELECT * INTO w FROM xera_wallets WHERE user_id = t.user_id FOR UPDATE;
    INSERT INTO xera_transactions (wallet_id, user_id, type, amount, direction, reference_id, metadata)
    VALUES (w.id, t.user_id, 'EXCHANGE_BUY', t.xera_amount, 'CREDIT', p_reference,
            jsonb_build_object('source', 'bought', 'mode', t.mode, 'trade_id', t.id, 'internal', true));
    UPDATE xera_wallets SET cached_balance = cached_balance + t.xera_amount, updated_at = now() WHERE id = w.id;
    UPDATE xera_exchange_treasury SET xera_inventory = xera_inventory - t.xera_amount,
           ghs_reserve = ghs_reserve + t.ghs_amount, updated_at = now() WHERE mode = t.mode;
    UPDATE xera_exchange_trades SET status = 'COMPLETED', settled_at = now() WHERE id = t.id RETURNING * INTO t;
    INSERT INTO xera_exchange_price_history (mode, old_price, new_price, reason, trade_id)
    VALUES (t.mode, c.current_price_ghs, c.current_price_ghs, 'trade', t.id);
    RETURN jsonb_build_object('ok', true, 'duplicate', false, 'trade', to_jsonb(t));
END $$;

-- Sell: one step. The GHS owed is recorded as a liability; no payout happens (withdrawals are not built).
CREATE OR REPLACE FUNCTION xera_exchange_sell(p_user_id BIGINT, p_amount NUMERIC, p_key TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    c xera_exchange_config; t xera_exchange_trades; w xera_wallets; y xera_exchange_treasury; v_err TEXT; v_ghs NUMERIC;
BEGIN
    IF p_key IS NULL OR length(p_key) NOT BETWEEN 8 AND 100 THEN RETURN jsonb_build_object('ok', false, 'error', 'bad_idempotency_key'); END IF;
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    SELECT * INTO y FROM xera_exchange_treasury WHERE mode = c.payment_mode FOR UPDATE;

    SELECT * INTO t FROM xera_exchange_trades WHERE user_id = p_user_id AND idempotency_key = p_key;
    IF FOUND THEN
        IF t.side <> 'sell' OR t.xera_amount <> p_amount THEN RETURN jsonb_build_object('ok', false, 'error', 'idempotency_conflict'); END IF;
        RETURN jsonb_build_object('ok', true, 'duplicate', true, 'trade', to_jsonb(t));
    END IF;

    v_err := xera_exchange_gate(p_user_id, 'sell');
    IF v_err IS NOT NULL THEN RETURN xera_exchange_reject(p_user_id, 'sell', p_amount, v_err); END IF;
    IF p_amount IS NULL OR p_amount <> round(p_amount, 4) OR p_amount < c.min_trade_xera OR p_amount > 1000000000 THEN
        RETURN xera_exchange_reject(p_user_id, 'sell', p_amount, 'invalid_amount');
    END IF;

    SELECT * INTO w FROM xera_wallets WHERE user_id = p_user_id FOR UPDATE;
    IF NOT FOUND OR w.cached_balance < p_amount THEN RETURN xera_exchange_reject(p_user_id, 'sell', p_amount, 'insufficient_balance'); END IF;
    v_ghs := floor(p_amount * c.current_price_ghs * (1 - c.sell_spread_pct / 100) * 100) / 100;
    IF v_ghs <= 0 THEN RETURN xera_exchange_reject(p_user_id, 'sell', p_amount, 'invalid_amount'); END IF;
    IF y.ghs_reserve - y.withdrawal_liabilities_ghs - c.min_liquidity_ghs < v_ghs THEN
        RETURN xera_exchange_reject(p_user_id, 'sell', p_amount, 'insufficient_liquidity');
    END IF;

    INSERT INTO xera_exchange_trades (user_id, side, mode, xera_amount, ghs_amount, applied_price, status, idempotency_key, settled_at)
    VALUES (p_user_id, 'sell', c.payment_mode, p_amount, v_ghs, c.current_price_ghs, 'COMPLETED', p_key, now())
    RETURNING * INTO t;
    INSERT INTO xera_transactions (wallet_id, user_id, type, amount, direction, reference_id, metadata)
    VALUES (w.id, p_user_id, 'EXCHANGE_SELL', p_amount, 'DEBIT', 'xera-ex-sell-' || t.id,
            jsonb_build_object('mode', c.payment_mode, 'trade_id', t.id, 'internal', true));
    UPDATE xera_wallets SET cached_balance = cached_balance - p_amount, updated_at = now() WHERE id = w.id;
    UPDATE xera_exchange_treasury SET xera_inventory = xera_inventory + p_amount,
           withdrawal_liabilities_ghs = withdrawal_liabilities_ghs + v_ghs, updated_at = now() WHERE mode = c.payment_mode;
    INSERT INTO xera_exchange_price_history (mode, old_price, new_price, reason, trade_id)
    VALUES (c.payment_mode, c.current_price_ghs, c.current_price_ghs, 'trade', t.id);
    RETURN jsonb_build_object('ok', true, 'duplicate', false, 'trade', to_jsonb(t));
END $$;

DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['config','treasury','testers','trades','price_history','rejections'] LOOP
        EXECUTE format('ALTER TABLE xera_exchange_%s ENABLE ROW LEVEL SECURITY', r);
        EXECUTE format('REVOKE ALL ON xera_exchange_%s FROM anon, authenticated', r);
        EXECUTE format('GRANT ALL ON xera_exchange_%s TO service_role', r);
    END LOOP;
    GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO service_role;
    FOREACH r IN ARRAY ARRAY['gate(bigint,text)','reject(bigint,text,numeric,text)','create_buy(bigint,numeric,text)',
                             'settle_buy(text,bigint,text)','sell(bigint,numeric,text)'] LOOP
        EXECUTE 'REVOKE ALL ON FUNCTION xera_exchange_' || r || ' FROM PUBLIC, anon, authenticated';
        EXECUTE 'GRANT EXECUTE ON FUNCTION xera_exchange_' || r || ' TO service_role';
    END LOOP;
END $$;
COMMIT;
