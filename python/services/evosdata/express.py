"""
MTN Express (the "Evos lane"): an instant MTN lane sold at a higher price than normal MTN.

It is its own network, "MTN_EXPRESS", kept apart from normal MTN and from MashUp:
  * Prices come from DataMart's /express-prices (what we pay) + a fixed cedi markup, and are written into the
    `prices` table so checkout, wallet and Paystack work exactly like any other bundle. Agent stores read
    `base_prices`, which never gets Express rows, so Express stays customers-only.
  * The number is checked for free (/express-check) BEFORE payment, so nobody pays for a number Express can't serve.
  * Dispatch is the normal DataMart /purchase with "express": true and OUR order reference as `ref`, so a retry can
    never double-buy (DataMart answers DUPLICATE_REFERENCE) and status can always be asked by our own reference.
  * If Express can't deliver after payment the order is marked failed and the money goes back: wallet orders by the
    database trigger, Paystack orders by a Paystack refund (see refund_paystack).
"""

import importlib
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Optional

import requests

from services.evosdata.lane_prices import LANE_TABLE

logger = logging.getLogger("express")

EXPRESS_NETWORK = "MTN_EXPRESS"
DISPLAY_NAME = "MTN Express"
DATAMART_NETWORK = "YELLO"


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except Exception:
        return default


MARKUP_GHS = _float_env("EXPRESS_MARKUP_GHS", 1.50)        # flat cedis added to DataMart's price, per bundle
PRICES_TTL = 300
CHECK_TTL_OK = 12 * 3600                                    # DataMart keeps an approved number approved for 12 h
CHECK_TTL_NO = 60

_lock = threading.Lock()
_prices = {"at": 0.0, "data": None}
_checks: dict = {}


def is_express(network) -> bool:
    return re.sub(r"[\s_\-]+", "", str(network or "").upper()) == "MTNEXPRESS"


def is_mashup(network) -> bool:
    return re.sub(r"[\s_\-]+", "", str(network or "").upper()) in ("MASHUP", "MTNMASHUP")


def is_lane(network) -> bool:
    """Networks that are sent to DataMart through their own path (Express or MashUp), customers only."""
    return is_express(network) or is_mashup(network)


def _m():
    return sys.modules.get("services.evosdata.core") or importlib.import_module("services.evosdata.core")


def _headers() -> dict:
    return {"X-API-Key": _m().DATAMART_API_KEY or ""}


def _base() -> str:
    return _m().DATAMART_BASE


def capacity_of(bundle) -> str:
    return re.sub(r"[^0-9.]", "", str(bundle or ""))


def order_ref(order: dict) -> str:
    """Our unique reference for DataMart. Stable per order, so a retry is idempotent."""
    return f"{'MSH' if is_mashup(order.get('network')) else 'EXP'}{order['id']}"


def purchase_url(order: dict, base: str) -> str:
    return f"{base}/mashup/purchase" if is_mashup(order.get("network")) else f"{base}/purchase"


def combo_cost_of(bundle) -> int:
    """MashUp bundles are labelled by the package price, e.g. "GH20" -> 20."""
    return int(float(capacity_of(bundle) or 0))


def purchase_payload(order: dict) -> dict:
    if is_mashup(order.get("network")):
        return {"phoneNumber": order["phone_number"], "comboCost": combo_cost_of(order["bundle"]), "ref": order_ref(order)}
    return {"phoneNumber": order["phone_number"], "network": DATAMART_NETWORK,
            "capacity": capacity_of(order["bundle"]), "gateway": "wallet",
            "express": True, "ref": order_ref(order)}


# ------------------------------------------------------------------ prices

def _why(body: dict) -> str:
    """DataMart's own short reason for refusing, for the logs."""
    return str(body.get("code") or body.get("message") or body.get("status") or "")[:80]

def sell_price(cost: float) -> float:
    return round(float(cost) + MARKUP_GHS, 2)


def fetch_cost_prices(force: bool = False) -> Optional[dict]:
    """{"enabled": bool, "prices": {"5": 27.5, ...}} from DataMart, cached; None if unreachable."""
    now = time.monotonic()
    with _lock:
        if not force and _prices["data"] is not None and now - _prices["at"] < PRICES_TTL:
            return _prices["data"]
    try:
        r = requests.get(f"{_base()}/express-prices", headers=_headers(), timeout=10)
        body = r.json()
        d = body.get("data") or {}
        if r.status_code in (401, 403):             # our account or key may not use Express: sell none
            out = {"enabled": False, "prices": {}}
            logger.warning("express: DataMart refused the price list (%s %s)", r.status_code, _why(body))
        elif r.status_code >= 400 or body.get("status") != "success":
            raise ValueError(f"{r.status_code} {_why(body)}")      # a passing fault: keep the rows we have
        else:
            out = {"enabled": bool(d.get("enabled")), "prices": {str(k): float(v) for k, v in (d.get("prices") or {}).items()}}
            if not out["enabled"] or not out["prices"]:
                logger.warning("express: DataMart says Express is not available (enabled=%s, sizes=%d)",
                               out["enabled"], len(out["prices"]))
    except Exception as exc:
        logger.warning("express: prices unavailable (%s)", exc)
        with _lock:
            return _prices["data"]
    with _lock:
        _prices.update(at=now, data=out)
    return out


def _write_rows(db, network: str, want: dict) -> int:
    """Make the `lane_prices` rows of one network equal to `want` {bundle: {price, cost, details}}."""
    have = db.table(LANE_TABLE).select("*").eq("network", network).execute().data or []
    by = {r.get("bundle"): r for r in have}
    n = 0
    for bundle, new in want.items():
        row = by.get(bundle)
        if row is None:
            db.table(LANE_TABLE).insert({"network": network, "bundle": bundle, **new}).execute()
        elif (abs(float(row.get("price") or 0) - new["price"]) > 0.004
              or abs(float(row.get("cost") or 0) - new["cost"]) > 0.004 or row.get("details") != new["details"]):
            db.table(LANE_TABLE).update({**new, "updated_at": datetime.now(timezone.utc).isoformat()}) \
                .eq("network", network).eq("bundle", bundle).execute()
        else:
            continue
        n += 1
    for bundle in by:
        if bundle not in want:
            db.table(LANE_TABLE).delete().eq("network", network).eq("bundle", bundle).execute()
            n += 1
    return n


def sync_price_rows(db) -> int:
    """Keep the MTN_EXPRESS rows in `lane_prices` equal to DataMart's price + markup. Sizes DataMart no longer
    offers are removed, so they can't be bought. Returns how many rows were written."""
    info = fetch_cost_prices(force=True)
    if info is None:
        return 0
    want = {}
    if info["enabled"]:
        for cap, cost in info["prices"].items():
            label = f"{cap[:-2] if cap.endswith('.0') else cap}GB"
            want[label] = {"price": sell_price(cost), "cost": float(cost), "details": None}
    n = _write_rows(db, EXPRESS_NETWORK, want)
    if n:
        logger.info("express: %d price rows synced (markup GH₵%.2f)", n, MARKUP_GHS)
    return n


# ------------------------------------------------------------------ number check

def check_number(phone: str, bundle: str) -> dict:
    """Free pre-payment check. -> {"eligible": True|False|None, "reason": str|None}
    None = couldn't tell (DataMart busy); the page then lets the customer retry and never charges."""
    key = (re.sub(r"\D", "", str(phone or "")), capacity_of(bundle))
    now = time.monotonic()
    with _lock:
        hit = _checks.get(key)
        if hit and now < hit[0]:
            return hit[1]
    try:
        resp = requests.post(f"{_base()}/express-check", headers=_headers(), timeout=15,
                             json={"phoneNumber": phone, "capacity": key[1]})
        body = resp.json()
    except Exception as exc:
        logger.warning("express: check failed (%s)", exc)
        return {"eligible": None, "reason": "busy"}
    d = body.get("data") or {}
    if resp.status_code >= 500 or (body.get("status") != "success" and "eligible" not in d):
        return {"eligible": None, "reason": "busy"}
    out = {"eligible": bool(d.get("eligible")), "reason": d.get("reason")}
    with _lock:
        _checks[key] = (now + (CHECK_TTL_OK if out["eligible"] else CHECK_TTL_NO), out)
    return out


# ------------------------------------------------------------------ dispatch

NOT_CHARGED = ("EXPRESS_NOT_ELIGIBLE", "EXPRESS_UNAVAILABLE", "EXPRESS_CHECK_FAILED")


def interpret(resp_json: dict) -> dict:
    """-> {"ok": bool, "ref", "order_id", "code", "retry": bool}.  DUPLICATE_REFERENCE = already placed by us."""
    d = resp_json.get("data") or {}
    code = str(resp_json.get("code") or d.get("code") or resp_json.get("error") or "").upper()
    got = d.get("orderReference") or d.get("reference")
    if resp_json.get("status") == "success" and got:
        return {"ok": True, "ref": got, "order_id": d.get("orderId"), "code": None, "retry": False}
    if "DUPLICATE_REFERENCE" in code:
        return {"ok": True, "ref": d.get("orderReference") or d.get("reference"), "order_id": d.get("orderId"), "code": code, "retry": False, "duplicate": True}
    return {"ok": False, "ref": None, "order_id": None, "code": code or "REJECTED",
            "retry": code in ("EXPRESS_CHECK_FAILED",) or not code}  # MASHUP_UNAVAILABLE / MASHUP_NOT_ENABLED: not charged, give up + refund


def refund_paystack(reference: str) -> bool:
    """Ask Paystack to return a card/MoMo payment. Wallet payments are returned by the database trigger instead."""
    ref = str(reference or "")
    if not ref or ref.startswith(("EVOS-WLT-", "EVOS-AGT-")):
        return False
    try:
        r = requests.post("https://api.paystack.co/refund",
                          headers={"Authorization": f"Bearer {_m().PAYSTACK_SECRET}", "Content-Type": "application/json"},
                          json={"transaction": ref}, timeout=15).json()
        ok = bool(r.get("status"))
        logger.warning("express: paystack refund %s for %s (%s)", "requested" if ok else "REFUSED", ref, r.get("message"))
        return ok
    except Exception as exc:
        logger.error("express: paystack refund error for %s (%s)", ref, exc)
        return False


# ------------------------------------------------------------------ MashUp (own lane, own network "MASHUP")

MASHUP_NETWORK = "MASHUP"
MASHUP_MARKUP_GHS = _float_env("MASHUP_MARKUP_GHS", 1.00)
_mash = {"at": 0.0, "data": None}


def fetch_mashup(force: bool = False) -> Optional[dict]:
    """{"open": bool, "packages": [{cost, price, title, mb, capacity, onnetMins, offnetMins, sms, validityDays}]} or None.
    DataMart says not to poll this in a loop, so it is cached for 5 minutes."""
    now = time.monotonic()
    with _lock:
        if not force and _mash["data"] is not None and now - _mash["at"] < PRICES_TTL:
            return _mash["data"]
    try:
        r = requests.get(f"{_base()}/mashup/packages", headers=_headers(), timeout=10)
        body = r.json()
        if r.status_code >= 400 or body.get("status") != "success":
            out = {"open": False, "packages": [], "reason": _why(body) or str(r.status_code)}
            logger.warning("mashup: DataMart refused the catalogue (%s %s)", r.status_code, out["reason"])
        else:
            # `open` sits beside `data`, and `data` is the list of packages
            pk = []
            for p in body.get("data") or []:
                cost = int(float(p.get("comboCost") or 0))
                if cost <= 0 or p.get("price") is None:
                    continue
                pk.append({"cost": cost, "price": float(p["price"]), "title": p.get("title"), "mb": p.get("mb"),
                           "capacity": p.get("capacity"), "onnetMins": p.get("onnetMins"), "offnetMins": p.get("offnetMins"),
                           "sms": p.get("sms"), "validityDays": p.get("validityDays")})
            out = {"open": bool(body.get("open")), "packages": pk}
            if not out["open"] or not pk:
                logger.warning("mashup: not on sale at DataMart (open=%s, packages=%d)", out["open"], len(pk))
    except Exception as exc:
        logger.warning("mashup: catalogue unavailable (%s)", exc)
        with _lock:
            return _mash["data"]
    with _lock:
        _mash.update(at=now, data=out)
    return out


def mashup_label(cost) -> str:
    return f"GH{int(cost)}"


def sync_mashup_rows(db) -> int:
    """MASHUP rows in `lane_prices` = DataMart's package price + markup, only while the lane is open."""
    info = fetch_mashup(force=True)
    if info is None:
        return 0
    keys = ("title", "mb", "capacity", "onnetMins", "offnetMins", "sms", "validityDays")
    want = {mashup_label(p["cost"]): {"price": round(p["price"] + MASHUP_MARKUP_GHS, 2), "cost": float(p["price"]),
                                      "details": {k: p.get(k) for k in keys}}
            for p in info["packages"]} if info["open"] else {}
    return _write_rows(db, MASHUP_NETWORK, want)


def public_mashup() -> dict:
    """What the Shop shows: package contents keyed by bundle label, with our selling price."""
    info = fetch_mashup() or {"open": False, "packages": []}
    return {"open": info["open"], "packages": [
        {**p, "bundle": mashup_label(p["cost"]), "sell_price": round(p["price"] + MASHUP_MARKUP_GHS, 2)} for p in info["packages"]]}
