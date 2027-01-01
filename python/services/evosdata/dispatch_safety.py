"""
A purchase request that times out is NOT a failed purchase: the provider may already have taken the order.
Such an order is moved to "processing" and held with a marker in datamart_ref, so that no retry job and no
Reprocess button can buy the same bundle a second time. An admin then links the provider's reference, or
confirms the provider never received it.
"""
import logging
from typing import Any

logger = logging.getLogger(__name__)

UNCONFIRMED_PREFIX = "UNCONFIRMED-"

# The request never left, or it failed before the purchase call: safe to send again.
_NEVER_SENT = ("connect timeout", "connecttimeout", "newconnectionerror", "failed to establish",
               "nameresolution", "fetch failed")
# The request may have arrived and we simply never got a readable answer.
_NO_ANSWER = ("read timed out", "readtimeout", "timed out", "remotedisconnected", "remote end closed",
              "connection aborted", "connection reset", "server disconnected", "expecting value")


def marker(order_id: Any) -> str:
    return f"{UNCONFIRMED_PREFIX}{order_id}"


def is_unconfirmed(ref: Any) -> bool:
    return str(ref or "").startswith(UNCONFIRMED_PREFIX)


def outcome_unknown(error: Any) -> bool:
    """True when we cannot tell whether the provider received the purchase."""
    text = f"{type(error).__name__} {error}".lower()
    if any(s in text for s in _NEVER_SENT):
        return False
    return any(s in text for s in _NO_ANSWER)


def hold_if_unknown(db, order_id: Any, provider: str, error: Any) -> bool:
    """Hold the order if the outcome is unknown. Returns True if it was held."""
    if not outcome_unknown(error):
        return False
    db.table("orders").update({
        "status": "processing",
        "datamart_ref": marker(order_id),
        "dispatch_provider": provider,
        "last_error": f"No answer from {provider}, it may have received the order: {error}"[:500],
    }).eq("id", order_id).is_("datamart_ref", None).execute()
    logger.warning("DISPATCH: order %s held, no answer from %s (%s)", order_id, provider, error)
    return True
