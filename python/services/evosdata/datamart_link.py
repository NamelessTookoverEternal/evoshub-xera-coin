"""
Recover a missing DataMart reference from DataMart's webhook, which carries the
phone, network and capacity of the purchase. The reference is attached only when
exactly one order without a reference fits. Anything ambiguous is left for an
admin to link by hand.
"""
import logging
from datetime import datetime, timedelta, timezone

from services.evosdata.dispatch_safety import is_unconfirmed

logger = logging.getLogger(__name__)

NETWORKS = {"YELLO": ("MTN",), "TELECEL": ("TELECEL",), "AT_PREMIUM": ("AIRTELTIGO", "AT")}
MAX_ORDER_AGE = timedelta(days=7)
CLOCK_SLACK = timedelta(minutes=5)


def _phone(raw) -> str:
    digits = "".join(c for c in str(raw or "") if c.isdigit())
    return digits[-9:] if len(digits) >= 9 else ""


def _capacity(raw):
    try:
        return float(str(raw).upper().replace("GB", "").strip())
    except ValueError:
        return None


def _time(raw):
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def find_unlinked_order(db, data: dict):
    """The single order this DataMart purchase belongs to, or None."""
    phone = _phone(data.get("phone") or data.get("phoneNumber"))
    capacity = _capacity(data.get("capacity"))
    networks = NETWORKS.get(str(data.get("network") or "").upper())
    bought_at = _time(data.get("createdAt"))
    if not (phone and capacity and networks and bought_at):
        return None

    since = (datetime.now(timezone.utc) - MAX_ORDER_AGE).isoformat()
    # "failed" and "pending_payment" are left out: payment may never have arrived.
    rows = db.table("orders").select("*").in_("status", ["paid", "processing"]) \
        .gte("created_at", since).limit(1000).execute().data or []

    matches = []
    for o in rows:
        ref = o.get("datamart_ref")
        if ref and not is_unconfirmed(ref):
            continue
        created = _time(o.get("created_at"))
        if (_phone(o.get("phone_number")) == phone
                and str(o.get("network") or "").upper() in networks
                and _capacity(o.get("bundle")) == capacity
                and created and bought_at >= created - CLOCK_SLACK):
            matches.append(o)

    if len(matches) > 1:
        logger.warning("DATAMART LINK: %s fits orders %s, not linking", data.get("orderReference"),
                       [m["id"] for m in matches])
    return matches[0] if len(matches) == 1 else None


def link_from_webhook(db, data: dict, status: str):
    """Attach the reference and status to the matching order. Returns the order as it was, or None."""
    ref = data.get("orderReference") or data.get("reference")
    order = find_unlinked_order(db, data) if ref else None
    if not order:
        return None
    query = db.table("orders").update({
        "status": status,
        "datamart_ref": ref,
        "datamart_order_id": str(data["orderId"]) if data.get("orderId") else None,
        "dispatch_provider": "DATAMART",
        "last_error": None,
    }).eq("id", order["id"])
    # Only if nothing else linked it in the meantime
    current = order.get("datamart_ref")
    query = query.eq("datamart_ref", current) if current else query.is_("datamart_ref", None)
    if not query.execute().data:
        return None
    logger.info("DATAMART LINK: order %s linked to %s -> %s", order["id"], ref, status)
    return order
