"""/api/hub/drop (everyone) and /api/admin/drop + /api/admin/networks (owner only)."""
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from utils.xera_supabase import supabase
from xera import central_authz as authz
from xera import free_drop as fd
from xera.routes_profile import _order_rules
from xera.user_auth import verify_user_token, XeraTokenInvalid

router = APIRouter()
admin_router = APIRouter()
networks_router = APIRouter()


def _maybe_user(authorization: str):
    try:
        return int(verify_user_token(authorization.removeprefix("Bearer ").strip()))
    except (XeraTokenInvalid, ValueError, TypeError, Exception):
        return None


@router.get("/current")
def current(authorization: str = Header(default="")):
    """Everyone, guests included, sees the announcement. Signed-in people also get their own order count."""
    d = fd.current(supabase)
    if not d:
        return {"status": "ok", "drop": None}
    out = fd.shape(d)
    uid = _maybe_user(authorization)
    if uid:
        paid, excl = _order_rules()
        out["me"] = fd.progress(supabase, paid, excl, d, uid)
    return {"status": "ok", "drop": out}


def _owner(authorization: str) -> str:
    uid = authz.admin_id(authorization)
    if not authz.is_owner(uid):
        raise HTTPException(status_code=403, detail="Only the Owner can do that.")
    return str(uid)


class DropBody(BaseModel):
    title: str = Field(max_length=80)
    prize: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=300)
    announce_at: str = ""
    window_start: str
    window_end: str
    orders_needed: int = 3
    drop_at: str
    channel_url: str = Field(default="https://whatsapp.com/channel/0029VaTrnsZEgGfFXkIcjt1M", max_length=200)


@admin_router.get("")
def admin_overview(authorization: str = Header(default="")):
    _owner(authorization)
    rows = supabase.table("free_data_drops").select(fd.COLS).order("id", desc=True).limit(10).execute().data or []
    cur = fd.current(supabase)
    info = None
    if cur:
        paid, excl = _order_rules()
        counts = fd.qualifying_orders(supabase, paid, excl, cur)
        need = int(cur["orders_needed"])
        info = {**fd.shape(cur), "people": len(counts), "qualified": sum(1 for n in counts.values() if n >= need)}
    return {"status": "ok", "current": info, "history": [{**r, "phase": fd.phase(r)} for r in rows]}


@admin_router.post("")
def admin_create(body: DropBody, authorization: str = Header(default="")):
    by = _owner(authorization)
    try:
        row = fd.create(supabase, by, body.model_dump())
    except fd.DropError as e:
        raise HTTPException(status_code=e.status, detail=e.msg)
    return {"status": "ok", "id": row.get("id")}


@admin_router.post("/{drop_id}/end")
def admin_end(drop_id: int, authorization: str = Header(default="")):
    _owner(authorization)
    fd.end(supabase, drop_id)
    return {"status": "ok"}


# ------------------------------------------------ network on/off switches (same switches as DashXera, owner only)
class SwitchBody(BaseModel):
    network: str = Field(min_length=1, max_length=40)
    bundle: str = Field(default="", max_length=40)
    out: bool


@networks_router.get("")
def networks(authorization: str = Header(default="")):
    _owner(authorization)
    from services.evosdata import datamart_stock
    return {"status": "ok", **datamart_stock.switches_status()}


@networks_router.post("")
def network_set(body: SwitchBody, authorization: str = Header(default="")):
    who = _owner(authorization)
    from services.evosdata import datamart_stock
    try:
        datamart_stock.set_owner_switch(body.network, body.bundle, body.out, actor=f"owner:{who}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Could not save the switch. Has the stock_overrides SQL been run?")
    return {"status": "ok", **datamart_stock.switches_status()}
