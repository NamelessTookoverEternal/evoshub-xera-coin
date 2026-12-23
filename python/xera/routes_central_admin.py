"""Central administration API (mounted at /api/admin/central). Every route checks permissions in the central tables.
Only the owner can grant access or decide approval requests; those rules are enforced inside the SQL functions."""
import asyncio
import logging

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase, limiter
from xera import central_authz as authz
from xera.exchange import rpc_json

logger = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)


class RoleBody(BaseModel):
    user_id: int
    role: str = Field(max_length=60)


class AccessBody(BaseModel):
    user_id: int
    product: str = Field(max_length=40)
    level: str = Field(pattern="^(manage|view|none)$")


class DecideBody(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)


class RequestBody(BaseModel):
    action_type: str = Field(max_length=60)
    payload: dict = Field(default_factory=dict)


@router.get("/me")
@limiter.limit("60/minute")
def me(request: Request, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    return rpc_json("admin_my_permissions", {"p_user": uid})


@router.get("/roles")
@limiter.limit("30/minute")
def roles(request: Request, authorization: str = Header(default="")):
    authz.require(authorization, "admin:users:view")
    r = supabase.table("admin_roles").select("id,name,description").order("id").execute().data
    products = supabase.table("admin_products").select("id,name").order("id").execute().data
    return {"roles": r, "products": products}


@router.get("/users")
@limiter.limit("30/minute")
def users(request: Request, authorization: str = Header(default="")):
    """Everyone with admin access (signed-in switch on, a role, or a per-area level), with their names."""
    authz.require(authorization, "admin:users:view")
    ur = supabase.table("admin_user_roles").select("user_id,role_id,granted_at").is_("revoked_at", "null").execute().data
    ua = supabase.table("admin_user_access").select("user_id,product,level").execute().data
    agents = supabase.table("admin_agents").select("user_id").eq("is_active", True).execute().data
    ids = sorted({r["user_id"] for r in ur + ua + agents})
    info = {}
    if ids:
        for u in supabase.table("users").select("id,username,full_name").in_("id", ids).execute().data:
            info[u["id"]] = u
    out = {i: {"user_id": i, "username": info.get(i, {}).get("username"), "full_name": info.get(i, {}).get("full_name"),
               "roles": [], "access": {}} for i in ids}
    for r in ur:
        out[r["user_id"]]["roles"].append(r["role_id"])
    for a in ua:
        out[a["user_id"]]["access"][a["product"]] = a["level"]
    return {"users": list(out.values())}


@router.get("/search")
@limiter.limit("30/minute")
def search(request: Request, q: str = "", authorization: str = Header(default="")):
    """Owner only: find any account by username or name, to give it a role."""
    uid = authz.admin_id(authorization)
    if not authz.is_owner(uid):
        raise HTTPException(status_code=403, detail="Only the owner can search accounts.")
    q = "".join(ch for ch in q if ch.isalnum() or ch in " _.-").strip()[:40]
    if len(q) < 2:
        return {"users": []}
    found = {}
    for column in ("username", "full_name"):
        rows = supabase.table("users").select("id,username,full_name").ilike(column, f"%{q}%").limit(10).execute().data
        for u in rows:
            found[u["id"]] = {"user_id": u["id"], "username": u.get("username"), "full_name": u.get("full_name")}
    return {"users": list(found.values())[:10]}


@router.post("/roles/grant")
@limiter.limit("20/minute")
def grant(request: Request, body: RoleBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    return authz.result_or_http(rpc_json("admin_grant_role", {"p_actor": uid, "p_target": body.user_id, "p_role": body.role}))


@router.post("/roles/revoke")
@limiter.limit("20/minute")
def revoke(request: Request, body: RoleBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    return authz.result_or_http(rpc_json("admin_revoke_role", {"p_actor": uid, "p_target": body.user_id, "p_role": body.role}))


@router.post("/access")
@limiter.limit("20/minute")
def set_access(request: Request, body: AccessBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    return authz.result_or_http(rpc_json("admin_set_access", {"p_actor": uid, "p_target": body.user_id, "p_product": body.product, "p_level": body.level}))


class AssignBody(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    role: str = Field(max_length=60)


@router.post("/assign")
@limiter.limit("20/minute")
def assign(request: Request, body: AssignBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    # Called directly so a database failure can be shown to the admin and logged in full.
    try:
        r = supabase.postgrest.session.post("rpc/admin_assign", json={"p_actor": uid, "p_username": body.username, "p_role": body.role})
    except Exception as exc:  # noqa: BLE001
        logger.exception("admin_assign request failed")
        raise HTTPException(status_code=502, detail=f"Could not reach the database: {type(exc).__name__}: {exc}"[:300])
    if not r.is_success:
        logger.error("admin_assign failed: %s %s", r.status_code, r.text[:500])
        raise HTTPException(status_code=500, detail=f"Database said {r.status_code}: {r.text[:300]}")
    return authz.result_or_http(r.json())


@router.get("/summary")
@limiter.limit("30/minute")
def summary(request: Request, authorization: str = Header(default="")):
    authz.require(authorization, "reports:summary:view")
    return rpc_json("admin_summary", {})


@router.get("/audit")
@limiter.limit("30/minute")
def audit(request: Request, limit: int = 100, authorization: str = Header(default="")):
    authz.require(authorization, "admin:audit:view")
    rows = supabase.table("admin_audit_log").select("*").order("id", desc=True).limit(max(1, min(limit, 300))).execute().data
    return {"events": rows}


@router.get("/approvals")
@limiter.limit("30/minute")
def approvals(request: Request, status: str = "", authorization: str = Header(default="")):
    authz.require(authorization, "admin:approvals:view")
    q = supabase.table("admin_approval_requests").select("*")
    if status:
        q = q.eq("status", status)
    return {"requests": q.order("id", desc=True).limit(100).execute().data}


@router.post("/requests")
@limiter.limit("20/minute")
def submit(request: Request, body: RequestBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    payload = dict(body.payload)
    if body.action_type.startswith("developers."):
        try:
            payload = {"submission_id": int(payload["submission_id"])}
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=400, detail="submission_id is required.")
    elif body.action_type == "evosdata.reprocess":
        ids = [int(i) for i in payload.get("order_ids", []) if str(i).isdigit()][:50]
        if not ids:
            raise HTTPException(status_code=400, detail="Select at least one order.")
        payload = {"order_ids": ids, "force": bool(payload.get("force")), "provider": payload.get("provider")}
    res = authz.result_or_http(rpc_json("admin_submit_request", {"p_actor": uid, "p_type": body.action_type, "p_payload": payload}))
    return res


@router.post("/approvals/{request_id}/decide")
@limiter.limit("30/minute")
async def decide(request: Request, request_id: int, body: DecideBody, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    res = authz.result_or_http(rpc_json("admin_decide_request", {"p_actor": uid, "p_id": request_id, "p_approve": body.approve, "p_note": body.note}))
    if body.approve:
        asyncio.get_running_loop().run_in_executor(None, authz.process_approvals)
    return res


@router.post("/developers/{submission_id}/review")
@limiter.limit("30/minute")
def review(request: Request, submission_id: int, body: dict, authorization: str = Header(default="")):
    uid = authz.admin_id(authorization)
    decision = str(body.get("decision", ""))
    note = str(body.get("note", ""))[:1000]
    return authz.result_or_http(rpc_json("admin_developer_review", {"p_actor": uid, "p_submission": submission_id, "p_decision": decision, "p_note": note}))
