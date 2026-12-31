"""Safe agent-wallet changes.

Every change to an agent's wallet goes through adjust_agent_wallet(). It never reads a balance, does maths in Python and
writes it back (two requests at the same moment would both read the same balance: double spend, lost refund).

  1. If the database function `agent_wallet_adjust` exists (supabase/migrations/20261231_agent_wallet_atomic_v1.sql), it
     locks the wallet and changes it in one transaction.
  2. If it does not exist yet, a compare-and-swap loop does the same job: the save only succeeds when the balance is still
     exactly what we read, otherwise we read again and retry. Nothing is lost either way.

A debit that would take the balance below zero raises InsufficientWallet and changes nothing.
"""
import time
from decimal import Decimal, ROUND_HALF_UP

_CENT = Decimal("0.01")
_RPC_RETRY_AFTER = 120          # seconds to skip the RPC after finding it missing (so running the SQL is picked up soon)
_rpc_missing_until = 0.0


class InsufficientWallet(Exception):
    """The wallet does not hold enough for this debit."""


def _money(v) -> Decimal:
    return Decimal(str(v if v is not None else 0)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _is_missing_rpc(exc) -> bool:
    s = str(exc)
    return "PGRST202" in s or "Could not find the function" in s or ("does not exist" in s and "agent_wallet_adjust" in s)


def _is_insufficient(exc) -> bool:
    s = str(exc)
    return "insufficient_balance" in s or "P0010" in s


def adjust_agent_wallet(db, agent_id, delta, *, allow_negative: bool = False, attempts: int = 12) -> float:
    """Add `delta` (negative to debit) to the agent's wallet. Returns the new balance."""
    global _rpc_missing_until
    d = _money(delta)
    agent_id = int(agent_id)

    if time.time() >= _rpc_missing_until:
        try:
            res = db.rpc("agent_wallet_adjust", {"p_agent_id": agent_id, "p_delta": str(d), "p_allow_negative": bool(allow_negative)}).execute()
            data = res.data
            if isinstance(data, list):
                data = data[0] if data else None
            if isinstance(data, dict):
                data = next(iter(data.values()), None)
            return float(_money(data))
        except Exception as exc:                      # noqa: BLE001 - classify below
            if _is_insufficient(exc):
                raise InsufficientWallet() from exc
            if not _is_missing_rpc(exc):
                raise
            _rpc_missing_until = time.time() + _RPC_RETRY_AFTER

    # Fallback: compare-and-swap.
    for _ in range(max(1, attempts)):
        rows = db.table("agent_wallets").select("balance").eq("agent_id", agent_id).limit(1).execute().data or []
        if not rows:
            if d < 0 and not allow_negative:
                raise InsufficientWallet()
            try:
                ins = db.table("agent_wallets").insert({"agent_id": agent_id, "balance": float(d)}).execute()
                if ins.data:
                    return float(d)
            except Exception:                          # noqa: BLE001 - someone created it first: read again
                pass
            continue
        raw = rows[0]["balance"]
        new = _money(raw) + d
        if new < 0 and not allow_negative:
            raise InsufficientWallet()
        upd = db.table("agent_wallets").update({"balance": float(new)}).eq("agent_id", agent_id).eq("balance", raw).execute()
        if upd.data:
            return float(new)
        # balance moved under us: loop and read again
    raise RuntimeError("agent wallet is busy, please retry")
