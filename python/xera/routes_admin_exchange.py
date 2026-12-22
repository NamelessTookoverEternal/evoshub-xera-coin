"""Admin API for the XERA exchange (mounted at /api/admin/xera/exchange). Reads need an active admin;
changes also need a row in xera_exchange_permissions, checked and audited inside the database function."""
from decimal import Decimal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase, limiter
from xera.exchange import rpc_json
from xera.admin_auth import AdminTokenInvalid, require_active_admin

router = APIRouter(include_in_schema=False)


def _admin(authorization: str) -> int:
    try:
        return require_active_admin(supabase, authorization)
    except AdminTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Admin access has been revoked.")


def _change(name: str, params: dict):
    res = rpc_json(f"xera_exchange_admin_{name}", params)
    if not res["ok"]:
        if res["error"] == "permission_denied":
            raise HTTPException(status_code=403, detail="You do not have permission for this change.")
        raise HTTPException(status_code=400, detail="That change is not valid.")
    return res


def _rows(table: str, limit: int):
    return supabase.table(table).select("*").order("id", desc=True).limit(min(max(limit, 1), 200)).execute().data


class ConfigBody(BaseModel):
    changes: dict
    reason: str = Field(min_length=3, max_length=500)


class TreasuryBody(BaseModel):
    mode: str = Field(pattern="^(test|live)$")
    xera_delta: Decimal = Decimal(0)
    ghs_delta: Decimal = Decimal(0)
    reason: str = Field(min_length=3, max_length=500)


class TesterBody(BaseModel):
    user_id: int
    allow: bool = True
    reason: str = Field(min_length=3, max_length=500)


@router.get("/config")
@limiter.limit("30/minute")
def read_config(request: Request, authorization: str = Header(default="")):
    _admin(authorization)
    return {
        "config": supabase.table("xera_exchange_config").select("*").eq("id", 1).execute().data[0],
        "treasury": supabase.table("xera_exchange_treasury").select("*").execute().data,
    }


@router.post("/config")
@limiter.limit("20/minute")
def update_config(request: Request, body: ConfigBody, authorization: str = Header(default="")):
    return _change("update", {"p_admin": _admin(authorization), "p_changes": body.changes, "p_reason": body.reason})


@router.post("/treasury")
@limiter.limit("10/minute")
def update_treasury(request: Request, body: TreasuryBody, authorization: str = Header(default="")):
    return _change("treasury", {"p_admin": _admin(authorization), "p_mode": body.mode, "p_xera": str(body.xera_delta),
                                "p_ghs": str(body.ghs_delta), "p_reason": body.reason})


@router.post("/testers")
@limiter.limit("20/minute")
def update_tester(request: Request, body: TesterBody, authorization: str = Header(default="")):
    return _change("tester", {"p_admin": _admin(authorization), "p_user_id": body.user_id, "p_allow": body.allow,
                              "p_reason": body.reason})


@router.get("/trades")
@limiter.limit("30/minute")
def admin_trades(request: Request, limit: int = 50, authorization: str = Header(default="")):
    _admin(authorization)
    return {"trades": _rows("xera_exchange_trades", limit)}


@router.get("/price-history")
@limiter.limit("30/minute")
def admin_price_history(request: Request, limit: int = 50, authorization: str = Header(default="")):
    _admin(authorization)
    return {"history": _rows("xera_exchange_price_history", limit)}


@router.get("/rejections")
@limiter.limit("30/minute")
def admin_rejections(request: Request, limit: int = 50, authorization: str = Header(default="")):
    _admin(authorization)
    return {"rejections": _rows("xera_exchange_rejections", limit)}
