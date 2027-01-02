"""Sweeper for orders left at 'paid'.

An order becomes 'paid' the moment the payment is confirmed and becomes 'processing' when the provider answers. If the
server restarts in between, or the answer is lost, the order would sit at 'paid' for ever because the retry job only
looks at 'processing'. This sweeper finds those leftovers, confirms the payment is real, and moves them to
'processing' so the normal retry job delivers them (with all its timeout and double-send protection).

It never sends anything to a provider itself."""
import logging
import re
import time
from typing import Callable, Dict, Iterable

logger = logging.getLogger(__name__)

WALLET_PREFIXES = ("EVOS-WLT-", "EVOS-AGT-")
SETTLE_SECONDS = 300            # an order must be seen at 'paid' this long before we touch it
_first_seen: Dict[int, float] = {}


def candidate_refs(ref: str) -> list:
    """A re-opened order keeps the paid reference as the older part: 'REF-R1234' was paid as 'REF'."""
    out, cur = [], str(ref or "")
    while cur:
        out.append(cur)
        m = re.match(r"^(.*)-R[A-Za-z0-9]+$", cur)
        cur = m.group(1) if m else ""
    return out


def payment_confirmed(ref: str, paystack_confirms: Callable[[str], bool]):
    """True / False, or None when it could not be checked. Wallet orders are paid by construction: the wallet debit
    and the order are created in one database step, so an order with a wallet reference IS paid."""
    if str(ref or "").startswith(WALLET_PREFIXES):
        return True
    for r in candidate_refs(ref):
        if paystack_confirms(r):
            return True
    return False


def sweep(db, paystack_confirms: Callable[[str], bool], now: float = None, settle: int = SETTLE_SECONDS,
          limit: int = 40) -> dict:
    """One pass. Returns counts, e.g. {"seen": 3, "moved": 1, "waiting": 2, "unpaid": 0}."""
    now = time.time() if now is None else now
    out = {"seen": 0, "moved": 0, "waiting": 0, "unpaid": 0}
    rows = (db.table("orders").select("id,paystack_ref,status,datamart_ref")
            .eq("status", "paid").is_("datamart_ref", None).not_.is_("paystack_ref", None)
            .order("id", desc=True).limit(limit).execute().data or [])
    live = {int(r["id"]) for r in rows}
    for gone in [i for i in _first_seen if i not in live]:
        _first_seen.pop(gone, None)                      # it moved on by itself: forget it
    for r in rows:
        oid = int(r["id"])
        out["seen"] += 1
        first = _first_seen.setdefault(oid, now)
        if now - first < settle:
            out["waiting"] += 1
            continue
        ok = payment_confirmed(r["paystack_ref"], paystack_confirms)
        if ok is not True:
            out["unpaid"] += 1
            logger.warning("PAID SWEEP: order %s is 'paid' but the payment could not be confirmed, left alone", oid)
            continue
        # One atomic step: only a row that is STILL paid with no provider reference moves, so two sweeps (or a sweep
        # and a late dispatch) can never both act on it.
        moved = (db.table("orders").update({"status": "processing"})
                 .eq("id", oid).eq("status", "paid").is_("datamart_ref", None).execute().data)
        if moved:
            out["moved"] += 1
            _first_seen.pop(oid, None)
            logger.warning("PAID SWEEP: order %s was stuck at 'paid', payment confirmed, moved to processing", oid)
    return out
