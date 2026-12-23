"""XERA internal exchange, user API (mounted under /api/xera).

Internal XERA is a database balance, not an on-chain token. Every rule that moves a balance lives in the
Postgres functions (migrations 20261222 and 20261223); this module authenticates, verifies payment and translates.
Live settlement is not implemented: the database refuses it.
"""
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase, limiter
from xera.user_auth import verify_user_token, XeraTokenInvalid
from xera.payments.base import PaymentProviderError

from utils.transient_retry import is_transient_connection_error

logger = logging.getLogger(__name__)
router = APIRouter()

REFERENCE_PREFIX = "xera-ex-"
_TF = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
_ERRORS = {
    "exchange_closed": (403, "The exchange is closed."),
    "exchange_maintenance": (503, "The exchange is under maintenance."),
    "exchange_suspended": (503, "Trading is temporarily suspended."),
    "side_disabled": (403, "This side of the exchange is turned off."),
    "live_settlement_disabled": (403, "Real-money trading is not enabled."),
    "not_a_tester": (403, "The exchange is not open yet."),
    "account_locked": (403, "Trading is paused on this account. Contact support."),
    "invalid_amount": (400, "Enter a valid XERA amount."),
    "bad_idempotency_key": (400, "Invalid request key. Refresh and try again."),
    "idempotency_conflict": (409, "This request key was already used for a different trade."),
    "daily_limit_reached": (429, "Daily buy limit reached."),
    "insufficient_balance": (400, "Not enough XERA."),
    "insufficient_liquidity": (409, "Not enough liquidity for this trade right now."),
}


# A pooled connection that Supabase already closed fails on first use ("Server disconnected"), usually before the
# request is processed. Only functions that are reads or safe to repeat are retried; trades and approvals are not.
_RETRY_SAFE = frozenset({
    "admin_has_permission", "admin_is_owner", "admin_access_level", "admin_my_permissions", "admin_summary",
    "admin_assign", "admin_grant_role", "admin_set_access", "xera_exchange_status",
})


def rpc_json(function: str, params: dict):
    """Call a Postgres function and return its JSON as is.

    supabase-py's .rpc().execute() insists the reply is a list of rows and raises "JSON could not be generated" for the
    single JSON object these functions return. Posting to the same REST endpoint directly avoids that."""
    attempts = 3 if function in _RETRY_SAFE else 1
    for attempt in range(attempts):
        try:
            r = supabase.postgrest.session.post(f"rpc/{function}", json=params)
            break
        except Exception as exc:  # noqa: BLE001
            if attempt + 1 >= attempts or not is_transient_connection_error(exc):
                raise
            logger.warning("Retrying %s after a dropped connection: %r", function, exc)
    if not r.is_success:
        logger.error("XERA exchange %s failed: %s %s", function, r.status_code, r.text[:300])
        raise HTTPException(status_code=500, detail="Something went wrong. Please try again.")
    return r.json()


def _rpc(name: str, params: dict):
    return rpc_json(f"xera_exchange_{name}", params)


def _fail(code: str):
    status, message = _ERRORS.get(code, (400, "This trade could not be completed."))
    raise HTTPException(status_code=status, detail=message)


def _user_id(authorization: str, *, optional: bool = False):
    token = authorization.removeprefix("Bearer ").strip()
    try:
        return verify_user_token(token)
    except XeraTokenInvalid:
        if optional:
            return None
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")


def _config() -> dict:
    return supabase.table("xera_exchange_config").select("*").eq("id", 1).limit(1).execute().data[0]


class TradeBody(BaseModel):
    xera_amount: Decimal = Field(gt=0, le=1_000_000_000, max_digits=14, decimal_places=4)
    idempotency_key: str = Field(min_length=8, max_length=100)


@router.get("/exchange/status")
@limiter.limit("60/minute")
def exchange_status(request: Request, authorization: str = Header(default="")):
    return _rpc("status", {"p_user_id": _user_id(authorization, optional=True)})


@router.get("/exchange/candles")
@limiter.limit("60/minute")
def exchange_candles(request: Request, tf: str = "1h", limit: int = 500, authorization: str = Header(default="")):
    if tf not in _TF:
        raise HTTPException(status_code=400, detail="Unknown timeframe.")
    data = _rpc("candles", {"p_user_id": _user_id(authorization, optional=True), "p_seconds": _TF[tf], "p_limit": limit})
    return {"tf": tf, **data}


@router.get("/exchange/trades")
@limiter.limit("60/minute")
def exchange_trades(request: Request, limit: int = 20, authorization: str = Header(default="")):
    return {"trades": _rpc("my_trades", {"p_user_id": _user_id(authorization), "p_limit": limit})}


@router.get("/exchange/rates")
@limiter.limit("30/minute")
def exchange_rates(request: Request):
    """Display only. Never changes a stored or charged amount, and never invents a rate."""
    from services.evosgpt import currency
    rates = currency._load_rates() or {}
    shown = {c: rates[c] for c in ("USD", "EUR") if isinstance(rates.get(c), (int, float)) and rates[c] > 0}
    country = (request.headers.get("cf-ipcountry") or "").upper()
    if not country:
        try:
            from xera.ipcheck import get_geo_context
            country = (get_geo_context(request).get("country_code") or "").upper()
        except Exception:
            country = ""
    suggested = "GHS"
    if shown and country and country != "GH":
        suggested = "EUR" if currency.COUNTRY_CURRENCY.get(country) == "EUR" and "EUR" in shown else "USD"
        suggested = suggested if suggested in shown else "GHS"
    stamp = datetime.fromtimestamp(currency._cache["at"], timezone.utc).isoformat() if shown and currency._cache["at"] else None
    return {"base": "GHS", "rates": shown, "suggested": suggested, "updated_at": stamp}


def _paystack_test_checkout(user_id: int, trade: dict) -> str:
    key = os.getenv("XERA_PAYSTACK_SECRET_KEY", "")
    if not key.startswith("sk_test_"):
        raise HTTPException(status_code=503, detail="Test payments are not configured.")
    user = supabase.table("users").select("email").eq("id", user_id).limit(1).execute().data
    if not user or not user[0].get("email"):
        raise HTTPException(status_code=400, detail="Add an email address to your account first.")
    body = {"reference": trade["payment_reference"], "email": user[0]["email"], "currency": "GHS",
            "amount": int(round(Decimal(str(trade["ghs_amount"])) * 100)),
            "metadata": {"user_id": user_id, "product": "xera_exchange", "mode": "test"}}
    try:
        data = httpx.post("https://api.paystack.co/transaction/initialize", json=body,
                          headers={"Authorization": f"Bearer {key}"}, timeout=15).json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(status_code=502, detail="Could not start the payment. Try again.")
    if not data.get("status"):
        raise HTTPException(status_code=502, detail="Could not start the payment. Try again.")
    return data["data"]["authorization_url"]


@router.post("/exchange/buy")
@limiter.limit("10/minute")
def exchange_buy(request: Request, body: TradeBody, authorization: str = Header(default="")):
    user_id = _user_id(authorization)
    res = _rpc("create_buy", {"p_user_id": user_id, "p_amount": str(body.xera_amount), "p_key": body.idempotency_key})
    if not res["ok"]:
        _fail(res["error"])
    trade = res["trade"]
    if trade["status"] != "PENDING":
        return {"ok": True, "duplicate": True, "trade": trade}
    if _config()["test_provider"] == "paystack_test":
        return {"ok": True, "trade": trade, "payment_url": _paystack_test_checkout(user_id, trade)}
    # Simulated payment: no money moves. Only testers get this far (enforced in the database).
    done = _rpc("settle_buy", {"p_reference": trade["payment_reference"], "p_currency": "GHS",
                               "p_amount_minor": int(round(Decimal(str(trade["ghs_amount"])) * 100))})
    if not done["ok"]:
        _fail(done["error"])
    return {"ok": True, "simulated": True, "trade": done["trade"]}


@router.post("/exchange/sell")
@limiter.limit("10/minute")
def exchange_sell(request: Request, body: TradeBody, authorization: str = Header(default="")):
    res = _rpc("sell", {"p_user_id": _user_id(authorization), "p_amount": str(body.xera_amount), "p_key": body.idempotency_key})
    if not res["ok"]:
        _fail(res["error"])
    return {"ok": True, "trade": res["trade"], "payout": "unavailable",
            "message": "Recorded in test mode. Withdrawals are not available."}


def is_exchange_reference(reference) -> bool:
    return isinstance(reference, str) and reference.startswith(REFERENCE_PREFIX)


def handle_paystack_webhook(raw_body: bytes, signature: str, payload: dict) -> dict:
    """Signature check, then re-verify with Paystack; the webhook body is never trusted for the amount."""
    from xera.payments.paystack_provider import PaystackHashrateProvider, verify_webhook_signature
    try:
        if not verify_webhook_signature(raw_body, signature):
            raise HTTPException(status_code=401, detail="Invalid webhook signature.")
        reference = payload["data"]["reference"]
        checked = PaystackHashrateProvider().verify(reference=reference)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="Payments are not configured.")
    except PaymentProviderError:
        raise HTTPException(status_code=502, detail="Could not verify the payment right now.")   # Paystack retries
    if not checked.get("confirmed"):
        return {"handled": False}
    res = _rpc("settle_buy", {"p_reference": reference, "p_amount_minor": checked.get("amount_minor"),
                              "p_currency": checked.get("currency")})
    if not res["ok"]:
        logger.critical("XERA exchange payment %s not credited: %s", reference, res["error"])
    return {"handled": bool(res["ok"])}
