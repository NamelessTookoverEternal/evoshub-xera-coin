-- XERA exchange: pricing engine, read functions, admin permissions and audited admin changes. Additive.
BEGIN;
ALTER TABLE xera_exchange_config
    ADD COLUMN IF NOT EXISTS test_provider TEXT NOT NULL DEFAULT 'simulated' CHECK (test_provider IN ('simulated','paystack_test')),
    ADD COLUMN IF NOT EXISTS price_min_traders INTEGER NOT NULL DEFAULT 3 CHECK (price_min_traders >= 1),
    ADD COLUMN IF NOT EXISTS price_min_volume NUMERIC(20,4) NOT NULL DEFAULT 500 CHECK (price_min_volume >= 0),
    ADD COLUMN IF NOT EXISTS target_inventory NUMERIC(20,4) NOT NULL DEFAULT 100000 CHECK (target_inventory > 0),
    ADD COLUMN IF NOT EXISTS target_liquidity_ghs NUMERIC(20,2) NOT NULL DEFAULT 1000 CHECK (target_liquidity_ghs > 0),
    ADD COLUMN IF NOT EXISTS price_changed_at TIMESTAMPTZ;

-- Runs when a completed trade writes its history row. Buy/sell imbalance over 24h sets the direction;
-- low inventory and low cedi liquidity only weigh it. Pending requests are never counted.
CREATE OR REPLACE FUNCTION xera_exchange_reprice() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    c xera_exchange_config; y xera_exchange_treasury;
    b NUMERIC; s NUMERIC; n INTEGER; imb NUMERIC; inv NUMERIC; liq NUMERIC; score NUMERIC := 0; p NUMERIC; why TEXT := 'trade';
BEGIN
    IF NEW.reason <> 'trade' THEN RETURN NEW; END IF;
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    SELECT * INTO y FROM xera_exchange_treasury WHERE mode = NEW.mode;
    SELECT COALESCE(SUM(xera_amount) FILTER (WHERE side='buy'),0), COALESCE(SUM(xera_amount) FILTER (WHERE side='sell'),0),
           COUNT(DISTINCT user_id)
      INTO b, s, n FROM xera_exchange_trades
     WHERE mode = NEW.mode AND status = 'COMPLETED' AND settled_at > now() - interval '24 hours';
    imb := CASE WHEN b + s > 0 THEN (b - s) / (b + s) ELSE 0 END;
    inv := LEAST(1, GREATEST(-1, 1 - y.xera_inventory / c.target_inventory));
    liq := LEAST(0, GREATEST(-1, (y.ghs_reserve - y.withdrawal_liabilities_ghs) / c.target_liquidity_ghs - 1));
    p := c.current_price_ghs;
    IF n >= c.price_min_traders AND b + s >= c.price_min_volume
       AND (c.price_changed_at IS NULL OR c.price_changed_at <= now() - make_interval(secs => c.cooldown_seconds)) THEN
        score := LEAST(1, GREATEST(-1, 0.7 * imb + 0.15 * inv + 0.15 * liq));
        IF sign(score) <> sign(imb) THEN score := 0; END IF;
        p := LEAST(c.max_price_ghs, GREATEST(c.min_price_ghs,
                 round(c.current_price_ghs * (1 + c.max_move_pct * score / 100), 8)));
    END IF;
    IF p <> c.current_price_ghs THEN
        why := 'engine';
        UPDATE xera_exchange_config SET current_price_ghs = p, price_changed_at = now(), updated_at = now() WHERE id = 1;
    END IF;
    NEW.old_price := c.current_price_ghs; NEW.new_price := p; NEW.reason := why;
    NEW.inputs := jsonb_build_object('buy_volume', b, 'sell_volume', s, 'traders', n, 'imbalance', imb,
        'inventory', y.xera_inventory, 'inventory_signal', inv, 'ghs_reserve', y.ghs_reserve,
        'liabilities', y.withdrawal_liabilities_ghs, 'liquidity_signal', liq, 'score', score);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS xera_exchange_reprice ON xera_exchange_price_history;
CREATE TRIGGER xera_exchange_reprice BEFORE INSERT ON xera_exchange_price_history
    FOR EACH ROW EXECUTE FUNCTION xera_exchange_reprice();

CREATE OR REPLACE FUNCTION xera_exchange_status(p_user_id BIGINT) RETURNS JSONB
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE c xera_exchange_config; y xera_exchange_treasury; tester BOOLEAN; st TEXT; used NUMERIC := 0;
        hi NUMERIC; lo NUMERIC; vol NUMERIC := 0; first_p NUMERIC; free NUMERIC;
BEGIN
    SELECT * INTO c FROM xera_exchange_config WHERE id = 1;
    SELECT * INTO y FROM xera_exchange_treasury WHERE mode = c.payment_mode;
    tester := EXISTS (SELECT 1 FROM xera_exchange_testers WHERE user_id = p_user_id);
    st := CASE WHEN c.emergency_suspend THEN 'maintenance'
               WHEN NOT EXISTS (SELECT 1 FROM xera_config WHERE id = 1 AND system_enabled) THEN 'closed'
               WHEN c.payment_mode = 'live' OR NOT tester THEN 'closed'
               ELSE c.status END;
    IF tester OR c.payment_mode = 'live' THEN
        SELECT max(applied_price), min(applied_price), COALESCE(sum(xera_amount),0),
               (array_agg(applied_price ORDER BY settled_at, id))[1]
          INTO hi, lo, vol, first_p FROM xera_exchange_trades
         WHERE mode = c.payment_mode AND status = 'COMPLETED' AND settled_at > now() - interval '24 hours';
    END IF;
    SELECT COALESCE(sum(xera_amount),0) INTO used FROM xera_exchange_trades
     WHERE user_id = p_user_id AND side = 'buy' AND mode = c.payment_mode AND created_at > now() - interval '24 hours'
       AND (status = 'COMPLETED' OR (status = 'PENDING' AND expires_at > now()));
    free := y.ghs_reserve - y.withdrawal_liabilities_ghs - c.min_liquidity_ghs;
    RETURN jsonb_build_object(
        'status', st, 'buy_enabled', st = 'open' AND c.buy_enabled, 'sell_enabled', st = 'open' AND c.sell_enabled,
        'message', CASE WHEN st = 'open' THEN 'TEST MODE: no real money. XERA here is an in-app balance, not an on-chain token.'
                        WHEN st = 'maintenance' THEN 'The exchange is under maintenance.' ELSE 'The exchange is not open yet.' END,
        'price', jsonb_build_object('ghs_per_xera', c.current_price_ghs,
            'change_24h_pct', CASE WHEN first_p IS NULL THEN 0 ELSE round((c.current_price_ghs - first_p) / first_p * 100, 2) END,
            'high_24h', hi, 'low_24h', lo, 'volume_24h_xera', vol),
        'daily', jsonb_build_object('limit_xera', c.daily_buy_limit, 'used_xera', used,
            'remaining_xera', GREATEST(0, c.daily_buy_limit - used)),
        'liquidity', jsonb_build_object('sell', CASE WHEN st <> 'open' OR free <= 0 THEN 'unavailable'
            WHEN free < c.target_liquidity_ghs * 0.25 THEN 'limited' ELSE 'available' END));
END $$;

CREATE OR REPLACE FUNCTION xera_exchange_candles(p_user_id BIGINT, p_seconds INTEGER, p_limit INTEGER) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    WITH done AS (
        SELECT t.id, t.applied_price AS px, t.xera_amount AS amt, t.settled_at,
               -- weekly buckets start on Monday (1970-01-05)
               (floor((extract(epoch FROM t.settled_at) - o.off) / p_seconds) * p_seconds + o.off)::bigint AS b
          FROM xera_exchange_trades t, xera_exchange_config c,
               (SELECT CASE WHEN p_seconds = 604800 THEN 345600 ELSE 0 END AS off) o
         WHERE t.status = 'COMPLETED' AND t.mode = c.payment_mode
           AND (c.payment_mode = 'live' OR EXISTS (SELECT 1 FROM xera_exchange_testers x WHERE x.user_id = p_user_id))
    ), agg AS (
        SELECT b, (array_agg(px ORDER BY settled_at, id))[1] AS o, max(px) AS h, min(px) AS l,
               (array_agg(px ORDER BY settled_at DESC, id DESC))[1] AS c, sum(amt) AS v, count(*) AS n
          FROM done GROUP BY b ORDER BY b DESC LIMIT LEAST(GREATEST(p_limit, 1), 1000)
    )
    SELECT jsonb_build_object('candles', COALESCE(jsonb_agg(jsonb_build_object('t',b,'o',o,'h',h,'l',l,'c',c,'v',v) ORDER BY b), '[]'),
                              'trades_count', COALESCE(sum(n), 0)) FROM agg
$$;

CREATE OR REPLACE FUNCTION xera_exchange_my_trades(p_user_id BIGINT, p_limit INTEGER) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT COALESCE(jsonb_agg(jsonb_build_object('id', id, 'type', side, 'xera', xera_amount, 'ghs', ghs_amount,
               'price', applied_price, 'status', lower(status), 'created_at', created_at) ORDER BY id DESC), '[]')
      FROM (SELECT * FROM xera_exchange_trades WHERE user_id = p_user_id ORDER BY id DESC
             LIMIT LEAST(GREATEST(p_limit, 1), 100)) t
$$;

-- Permissions: 'manage' = switches and pricing, 'treasury' = funds and testers. Granted by the owner in SQL only.
CREATE TABLE IF NOT EXISTS xera_exchange_permissions (
    admin_id   BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission TEXT NOT NULL CHECK (permission IN ('manage','treasury')),
    PRIMARY KEY (admin_id, permission)
);

CREATE OR REPLACE FUNCTION xera_exchange_admin_update(p_admin BIGINT, p_changes JSONB, p_reason TEXT) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old xera_exchange_config; new xera_exchange_config;
    allowed TEXT[] := ARRAY['status','buy_enabled','sell_enabled','emergency_suspend','daily_buy_limit','min_trade_xera',
        'min_price_ghs','max_price_ghs','max_move_pct','cooldown_seconds','min_liquidity_ghs','sell_spread_pct',
        'price_min_traders','price_min_volume','target_inventory','target_liquidity_ghs','test_provider'];
BEGIN
    IF NOT EXISTS (SELECT 1 FROM xera_exchange_permissions WHERE admin_id = p_admin AND permission = 'manage') THEN
        RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF p_changes = '{}'::jsonb OR EXISTS (SELECT 1 FROM jsonb_object_keys(p_changes) k WHERE NOT k = ANY(allowed))
       OR EXISTS (SELECT 1 FROM jsonb_each(p_changes) e WHERE e.value = 'null'::jsonb) THEN
        RETURN jsonb_build_object('ok', false, 'error', 'invalid_change'); END IF;
    SELECT * INTO old FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    new := jsonb_populate_record(old, p_changes);
    BEGIN
        UPDATE xera_exchange_config SET (status,buy_enabled,sell_enabled,emergency_suspend,daily_buy_limit,min_trade_xera,
            min_price_ghs,max_price_ghs,max_move_pct,cooldown_seconds,min_liquidity_ghs,sell_spread_pct,
            price_min_traders,price_min_volume,target_inventory,target_liquidity_ghs,test_provider,updated_at)
          = (new.status,new.buy_enabled,new.sell_enabled,new.emergency_suspend,new.daily_buy_limit,new.min_trade_xera,
            new.min_price_ghs,new.max_price_ghs,new.max_move_pct,new.cooldown_seconds,new.min_liquidity_ghs,new.sell_spread_pct,
            new.price_min_traders,new.price_min_volume,new.target_inventory,new.target_liquidity_ghs,new.test_provider,now())
         WHERE id = 1 RETURNING * INTO new;
    EXCEPTION WHEN check_violation THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_change');
    END;
    INSERT INTO xera_admin_actions (admin_id, action, old_value, new_value, reason)
    VALUES (p_admin, 'EXCHANGE_CONFIG', to_jsonb(old), to_jsonb(new), p_reason);
    RETURN jsonb_build_object('ok', true, 'config', to_jsonb(new));
END $$;

CREATE OR REPLACE FUNCTION xera_exchange_admin_treasury(p_admin BIGINT, p_mode TEXT, p_xera NUMERIC, p_ghs NUMERIC, p_reason TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE old xera_exchange_treasury; new xera_exchange_treasury;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM xera_exchange_permissions WHERE admin_id = p_admin AND permission = 'treasury') THEN
        RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    PERFORM 1 FROM xera_exchange_config WHERE id = 1 FOR UPDATE;
    SELECT * INTO old FROM xera_exchange_treasury WHERE mode = p_mode FOR UPDATE;
    IF NOT FOUND OR old.xera_inventory + p_xera < 0 OR old.ghs_reserve + p_ghs < 0 THEN
        RETURN jsonb_build_object('ok', false, 'error', 'invalid_change'); END IF;
    UPDATE xera_exchange_treasury SET xera_inventory = xera_inventory + p_xera, ghs_reserve = ghs_reserve + p_ghs,
           updated_at = now() WHERE mode = p_mode RETURNING * INTO new;
    INSERT INTO xera_admin_actions (admin_id, action, old_value, new_value, reason)
    VALUES (p_admin, 'EXCHANGE_TREASURY', to_jsonb(old), to_jsonb(new), p_reason);
    RETURN jsonb_build_object('ok', true, 'treasury', to_jsonb(new));
END $$;

CREATE OR REPLACE FUNCTION xera_exchange_admin_tester(p_admin BIGINT, p_user_id BIGINT, p_allow BOOLEAN, p_reason TEXT)
RETURNS JSONB LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM xera_exchange_permissions WHERE admin_id = p_admin AND permission = 'treasury') THEN
        RETURN jsonb_build_object('ok', false, 'error', 'permission_denied'); END IF;
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_user_id) THEN RETURN jsonb_build_object('ok', false, 'error', 'invalid_change'); END IF;
    IF p_allow THEN INSERT INTO xera_exchange_testers (user_id) VALUES (p_user_id) ON CONFLICT DO NOTHING;
    ELSE DELETE FROM xera_exchange_testers WHERE user_id = p_user_id; END IF;
    INSERT INTO xera_admin_actions (admin_id, action, old_value, new_value, reason)
    VALUES (p_admin, 'EXCHANGE_TESTER', NULL, jsonb_build_object('user_id', p_user_id, 'allowed', p_allow), p_reason);
    RETURN jsonb_build_object('ok', true);
END $$;

ALTER TABLE xera_exchange_permissions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON xera_exchange_permissions FROM anon, authenticated;
GRANT ALL ON xera_exchange_permissions TO service_role;
DO $$
DECLARE r TEXT;
BEGIN
    FOREACH r IN ARRAY ARRAY['reprice()','status(bigint)','candles(bigint,integer,integer)','my_trades(bigint,integer)',
        'admin_update(bigint,jsonb,text)','admin_treasury(bigint,text,numeric,numeric,text)','admin_tester(bigint,bigint,boolean,text)'] LOOP
        EXECUTE 'REVOKE ALL ON FUNCTION xera_exchange_' || r || ' FROM PUBLIC, anon, authenticated';
        EXECUTE 'GRANT EXECUTE ON FUNCTION xera_exchange_' || r || ' TO service_role';
    END LOOP;
END $$;
COMMIT;
