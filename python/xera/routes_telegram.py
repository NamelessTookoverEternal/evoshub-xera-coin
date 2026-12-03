"""
Telegram Mini App sign-in.

The Mini App is the same website opened inside Telegram. Telegram hands the page signed "init data" that proves
which Telegram account is opening it. This module checks that signature (HMAC with the bot token, as documented by
Telegram), and maps the Telegram account to an EVOS account through the `telegram_links` table:

  POST /session   init data -> a normal EVOS session token if that Telegram account is linked, else {"linked": false}
  POST /link      (EVOS bearer token + init data) -> links this Telegram account to the signed-in EVOS account
  POST /unlink    (EVOS bearer token) -> removes the link

The token returned is the same one /api/xera/auth/login returns, so the account is the same one used in Chrome.
Needs the TELEGRAM_BOT_TOKEN environment variable (from @BotFather).
"""

import hashlib
import hmac
import json
import os
import logging
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase
from utils.rate_limit import limiter
from xera.user_auth import make_user_token, verify_user_token, XeraTokenInvalid

router = APIRouter()

_INIT_DATA_MAX_AGE_SECONDS = 24 * 60 * 60


class TelegramAuthError(Exception):
    pass


def verify_init_data(init_data: str, bot_token: str | None = None, max_age: int = _INIT_DATA_MAX_AGE_SECONDS) -> dict:
    """Returns the Telegram user dict ({"id": ..., "username": ...}) if the signature and age check out."""
    token = bot_token if bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise TelegramAuthError("telegram_not_configured")
    if not init_data or len(init_data) > 4096:
        raise TelegramAuthError("invalid_init_data")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    given_hash = pairs.pop("hash", "")
    if not given_hash:
        raise TelegramAuthError("invalid_init_data")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, given_hash):
        raise TelegramAuthError("invalid_init_data")
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        raise TelegramAuthError("invalid_init_data")
    if auth_date <= 0 or time.time() - auth_date > max_age:
        raise TelegramAuthError("init_data_expired")
    try:
        user = json.loads(pairs.get("user", ""))
        int(user["id"])
    except Exception:
        raise TelegramAuthError("invalid_init_data")
    return user


_ERRORS = {
    "telegram_not_configured": (503, "Telegram sign-in is not set up yet."),
    "invalid_init_data":       (401, "Could not verify your Telegram session. Close and reopen the app from Telegram."),
    "init_data_expired":       (401, "Your Telegram session expired. Close and reopen the app from Telegram."),
}


def _verified_user(init_data: str) -> dict:
    try:
        return verify_init_data(init_data)
    except TelegramAuthError as e:
        status, message = _ERRORS.get(str(e), (401, "Could not verify your Telegram session."))
        raise HTTPException(status_code=status, detail=message)


def _session_for(user_id: int) -> dict:
    res = supabase.table("users").select("id,username,email,full_name").eq("id", user_id).limit(1).execute()
    if not res.data:
        raise HTTPException(status_code=401, detail="Account not found.")
    user = res.data[0]
    return {
        "status": "ok",
        "linked": True,
        "token": make_user_token(int(user["id"])),
        "user": {"id": user["id"], "username": user.get("username"), "email": user.get("email"), "full_name": user.get("full_name")},
    }


def _bearer_user_id(authorization: str) -> int:
    try:
        return verify_user_token(authorization.removeprefix("Bearer ").strip())
    except XeraTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")


class InitDataRequest(BaseModel):
    init_data: str = Field(..., min_length=1, max_length=4096)


@router.post("/session")
@limiter.limit("30/minute")
def telegram_session(request: Request, data: InitDataRequest):
    tg = _verified_user(data.init_data)
    res = supabase.table("telegram_links").select("user_id").eq("telegram_id", int(tg["id"])).limit(1).execute()
    if not res.data:
        return {"status": "ok", "linked": False}
    supabase.table("telegram_links").update({"last_login_at": datetime.now(timezone.utc).isoformat(), "telegram_username": tg.get("username")}) \
        .eq("telegram_id", int(tg["id"])).execute()
    return _session_for(int(res.data[0]["user_id"]))


@router.post("/link")
@limiter.limit("10/minute")
def telegram_link(request: Request, data: InitDataRequest, authorization: str = Header(default="")):
    user_id = _bearer_user_id(authorization)
    tg = _verified_user(data.init_data)
    tg_id = int(tg["id"])

    by_tg = supabase.table("telegram_links").select("user_id").eq("telegram_id", tg_id).limit(1).execute()
    if by_tg.data:
        if int(by_tg.data[0]["user_id"]) == user_id:
            return {"status": "ok", "linked": True}
        raise HTTPException(status_code=409, detail="This Telegram account is already linked to a different EVOS account.")
    by_user = supabase.table("telegram_links").select("telegram_id").eq("user_id", user_id).limit(1).execute()
    if by_user.data:
        raise HTTPException(status_code=409, detail="This EVOS account is already linked to a different Telegram account. Unlink it first.")
    try:
        supabase.table("telegram_links").insert(
            {"telegram_id": tg_id, "user_id": user_id, "telegram_username": tg.get("username")}).execute()
    except Exception:
        raise HTTPException(status_code=409, detail="Could not link this Telegram account. Please try again.")
    return {"status": "ok", "linked": True}


@router.post("/unlink")
@limiter.limit("10/minute")
def telegram_unlink(request: Request, authorization: str = Header(default="")):
    user_id = _bearer_user_id(authorization)
    supabase.table("telegram_links").delete().eq("user_id", user_id).execute()
    return {"status": "ok", "linked": False}


# ---------------------------------------------------------------- the bot itself
# The bot only does three things: greet people with a button that opens the app, answer /help, and deliver
# the same notifications the bell shows (see notifications.notify) to people who linked their account.
#
# Setup (once): create the bot with @BotFather, set env TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET (any long random
# string) and optionally TELEGRAM_MINIAPP_URL, then register the webhook:
#   https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://api.evoshub.xyz/api/xera/auth/telegram/webhook&secret_token=<SECRET>

_log = logging.getLogger("telegram")
_MINIAPP_URL = os.getenv("TELEGRAM_MINIAPP_URL", "https://evoshub.xyz/hub/")


def _tg_api(method: str, payload: dict) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        return False
    try:
        import requests
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=8)
        if r.status_code == 403:      # the person blocked the bot: stop trying for them
            return False
        return r.ok
    except Exception as e:
        _log.warning("telegram %s failed: %s", method, e)
        return False


def send_to_user(user_id: int, title: str, body: str = "", path: str = "") -> bool:
    """Send a notification to the Telegram chat linked to this EVOS account, if any."""
    if not os.getenv("TELEGRAM_BOT_TOKEN"):
        return False
    try:
        res = supabase.table("telegram_links").select("telegram_id").eq("user_id", int(user_id)).limit(1).execute()
    except Exception:
        return False
    if not res.data:
        return False
    text = f"<b>{_esc(title)}</b>\n{_esc(body)}".strip()
    payload = {"chat_id": int(res.data[0]["telegram_id"]), "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    payload["reply_markup"] = {"inline_keyboard": [[{"text": "Open Evoxera", "web_app": {"url": _MINIAPP_URL}}]]}
    return _tg_api("sendMessage", payload)


def _esc(t: str) -> str:
    return str(t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_WELCOME = ("<b>Welcome to Evoxera Technology</b>\n\nMine XERA, manage your account and get alerts when your "
            "mining ends, an EVOS Data order is delivered, or there is a new update.\n\nTap the button below to open the app. "
            "Sign in once and Telegram stays connected to the same account you use on the website.")


@router.post("/webhook")
async def telegram_webhook(request: Request):
    secret = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    if not secret or not hmac.compare_digest(request.headers.get("x-telegram-bot-api-secret-token", ""), secret):
        raise HTTPException(status_code=403, detail="forbidden")
    try:
        update = await request.json()
    except Exception:
        return {"ok": True}
    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip().lower()
    if chat_id and msg.get("chat", {}).get("type") == "private":
        if text.startswith("/help"):
            _tg_api("sendMessage", {"chat_id": chat_id, "parse_mode": "HTML",
                    "text": "Open the app with the button, or type /start. For support write to support@evoshub.xyz."})
        else:
            _tg_api("sendMessage", {"chat_id": chat_id, "parse_mode": "HTML", "text": _WELCOME,
                    "reply_markup": {"inline_keyboard": [[{"text": "Open Evoxera", "web_app": {"url": _MINIAPP_URL}}]]}})
    return {"ok": True}
