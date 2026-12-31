-- Agent wallet: change the balance in ONE safe step.
-- Before, the API read the balance, did the maths, and saved it back. Two requests at the same moment could both read the
-- same balance (double spend, lost refunds). This function locks the wallet, checks, and changes it in one transaction.
-- The API (services/evosdata/wallet_ops.py) uses it when it exists, and falls back to a compare-and-swap loop when it does not,
-- so running this file is safe at any time and makes the protection complete.

CREATE OR REPLACE FUNCTION agent_wallet_adjust(p_agent_id BIGINT, p_delta NUMERIC, p_allow_negative BOOLEAN DEFAULT FALSE)
RETURNS NUMERIC LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_bal NUMERIC;
BEGIN
  IF p_delta IS NULL THEN RAISE EXCEPTION 'invalid_amount'; END IF;
  PERFORM pg_advisory_xact_lock(7003, p_agent_id::int);
  SELECT balance INTO v_bal FROM agent_wallets WHERE agent_id = p_agent_id FOR UPDATE;
  IF NOT FOUND THEN
    IF p_delta < 0 AND NOT p_allow_negative THEN RAISE EXCEPTION 'insufficient_balance' USING ERRCODE = 'P0010'; END IF;
    INSERT INTO agent_wallets (agent_id, balance) VALUES (p_agent_id, p_delta) RETURNING balance INTO v_bal;
    RETURN v_bal;
  END IF;
  v_bal := COALESCE(v_bal, 0);
  IF v_bal + p_delta < 0 AND NOT p_allow_negative THEN RAISE EXCEPTION 'insufficient_balance' USING ERRCODE = 'P0010'; END IF;
  UPDATE agent_wallets SET balance = v_bal + p_delta WHERE agent_id = p_agent_id RETURNING balance INTO v_bal;
  RETURN v_bal;
END $$;

REVOKE ALL ON FUNCTION agent_wallet_adjust(BIGINT, NUMERIC, BOOLEAN) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION agent_wallet_adjust(BIGINT, NUMERIC, BOOLEAN) TO service_role;
