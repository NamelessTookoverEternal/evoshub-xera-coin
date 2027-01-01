"""Pi edition API: /api/pi/*. Needs PI_API_KEY in the environment (Render). The key is never sent to the browser."""
import logging
import os

import requests
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from utils.rate_limit import limiter
from utils.xera_supabase import supabase
from xera import pi_edition as pe
from xera.routes_auth import pwd_context
from xera.routes_profile import _user_id
from xera.security_log import log_event
from xera.user_auth import make_user_token

logger = logging.getLogger(__name__)
router = APIRouter()
API_BASE = os.getenv("PI_API_BASE", "https://api.minepi.com")


def _http(method, path, headers, body):
    try:
        r = requests.request(method, f"{API_BASE}{path}", headers=headers, json=body, timeout=12)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
    except requests.RequestException:
        logger.warning("pi: request to Pi failed: %s %s", method, path)
        return 599, None


def _pi() -> pe.PiClient:
    key = os.getenv("PI_API_KEY", "")
    if not key:
        raise HTTPException(status_code=503, detail="Pi is not set up on the server yet.")
    return pe.PiClient(_http, key)


def _run(fn, *a):
    try:
        return fn(*a)
    except pe.PiError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


class Tok(BaseModel):
    accessToken: str = Field(min_length=10, max_length=4000)


class LinkBody(Tok):
    password: str = Field(min_length=1, max_length=512)


class Pw(BaseModel):
    password: str = Field(min_length=1, max_length=512)


class Pay(BaseModel):
    paymentId: str = Field(min_length=3, max_length=200)
    txid: str = Field(default="", max_length=300)


def _check_password(user_id: int, password: str) -> None:
    rows = supabase.table("users").select("id,password").eq("id", user_id).limit(1).execute().data or []
    stored = (rows[0].get("password") if rows else None) or ""
    try:
        ok = bool(stored) and pwd_context.verify(password, stored)
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        log_event("warning", "identity", "Pi link: wrong password", actor=user_id)
        raise HTTPException(status_code=403, detail="That password is not right.")


@router.post("/auth")
@limiter.limit("20/minute")
def pi_auth(request: Request, body: Tok):
    out = _run(pe.sign_in, supabase, _pi(), body.accessToken)
    if not out["user_id"]:
        return {"status": "ok", "linked": False, "pi_username": out["pi"]["username"]}
    rows = supabase.table("users").select("id,username,email,full_name").eq("id", out["user_id"]).limit(1).execute().data or []
    if not rows:
        raise HTTPException(status_code=404, detail="Linked account not found.")
    u = rows[0]
    log_event("info", "identity", "Signed in with Pi", actor=int(u["id"]))
    return {"status": "ok", "linked": True, "token": make_user_token(int(u["id"])),
            "user": {"id": u["id"], "username": u.get("username"), "email": u.get("email"), "full_name": u.get("full_name")}}


@router.get("/status")
def pi_status(authorization: str = Header(default="")):
    row = pe.link_of_user(supabase, _user_id(authorization))
    return {"linked": bool(row), "pi_username": (row or {}).get("pi_username"), "linked_at": (row or {}).get("linked_at"),
            "configured": bool(os.getenv("PI_API_KEY"))}


@router.post("/link")
@limiter.limit("5/minute")
def pi_link(request: Request, body: LinkBody, authorization: str = Header(default="")):
    uid = _user_id(authorization)
    _check_password(uid, body.password)
    who = _run(pe.link, supabase, _pi(), uid, body.accessToken)
    log_event("notice", "identity", "Pi account linked", actor=uid)
    return {"status": "ok", "pi_username": who["username"]}


@router.post("/unlink")
@limiter.limit("5/minute")
def pi_unlink(request: Request, body: Pw, authorization: str = Header(default="")):
    uid = _user_id(authorization)
    _check_password(uid, body.password)
    _run(pe.unlink, supabase, uid)
    log_event("notice", "identity", "Pi account unlinked", actor=uid)
    return {"status": "ok"}


@router.post("/payments/approve")
@limiter.limit("30/minute")
def pay_approve(request: Request, body: Pay, authorization: str = Header(default="")):
    return _run(pe.approve_payment, supabase, _pi(), _user_id(authorization), body.paymentId)


@router.post("/payments/complete")
@limiter.limit("30/minute")
def pay_complete(request: Request, body: Pay, authorization: str = Header(default="")):
    return _run(pe.complete_payment, supabase, _pi(), _user_id(authorization), body.paymentId, body.txid)


@router.post("/payments/cancel")
def pay_cancel(body: Pay, authorization: str = Header(default="")):
    pe.cancel_payment(supabase, _user_id(authorization), body.paymentId)
    return {"status": "ok"}
