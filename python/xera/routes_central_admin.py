"""Central administration API (mounted at /api/admin/central). Every route checks permissions in the central tables.
Only the owner can grant access or decide approval requests; those rules are enforced inside the SQL functions."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase, limiter
from xera import central_authz as authz
from xera.exchange import rpc_json
from xera.security_log import AREAS, LEVELS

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


# ---------------- DefenseCore: the security log ----------------
# One list from three sources: the new security log (sign-ins, failures, lockouts), the admin audit trail (who changed
# what) and the XERA security events. Nothing sensitive is returned: no addresses, no metadata, no tokens.
_NOTICE_ACTIONS = {"role_assigned", "role_granted", "role_revoked", "access_changed", "request_approved", "request_rejected",
                   "request_decided", "developer_reviewed", "developer_approved", "developer_rejected"}
_XERA_WARN_WORDS = ("REJECT", "DUPLICATE", "FAIL", "BLOCK", "INVALID", "DENIED")


def _ts(value) -> datetime:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _words(text: str) -> str:
    t = str(text or "").replace("_", " ").replace(".", " ").strip()
    return (t[:1].upper() + t[1:].lower()) if t else ""


@router.get("/security")
@limiter.limit("30/minute")
def security(request: Request, hours: int = 24, level: str = "", area: str = "", limit: int = 100, authorization: str = Header(default="")):
    authz.require(authorization, "security:events:view")
    hours = max(1, min(hours, 2160))   # up to 90 days
    limit = max(1, min(limit, 600))
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    events = []

    for r in supabase.table("security_events").select("id,at,level,area,event,detail,actor_user_id").gte("at", since).order("at", desc=True).limit(1000).execute().data or []:
        events.append({"key": f"s{r['id']}", "at": r["at"], "level": r["level"], "area": r["area"], "title": r["event"], "detail": r["detail"], "user_id": r.get("actor_user_id")})

    for r in supabase.table("admin_audit_log").select("id,at,actor,action,product,target").gte("at", since).order("id", desc=True).limit(600).execute().data or []:
        action = str(r.get("action") or "")
        target = str(r.get("target") or "")
        events.append({"key": f"a{r['id']}", "at": r["at"], "level": "notice" if action in _NOTICE_ACTIONS else "info", "area": "admin_activity",
                       "title": _words(action), "detail": "", "user_id": r.get("actor"),
                       "_target_user": int(target) if r.get("product") == "central" and target.isdigit() else None,
                       "_what": "" if r.get("product") == "central" else " ".join(x for x in (str(r.get("product") or ""), target) if x)[:200]})

    # EVOS Data admin actions (Reprocess, stock switches, incident resolves): who pressed what, and how it went.
    # A failed action is a warning, so it shows up in colour; a successful one is plain activity.
    try:
        for r in supabase.table("dashxera_actions").select("id,created_at,action,outcome,detail,actor,reference").gte("created_at", since).order("id", desc=True).limit(600).execute().data or []:
            outcome = str(r.get("outcome") or "").lower()
            events.append({"key": f"d{r['id']}", "at": r["created_at"],
                           "level": "warning" if outcome == "failed" else "info", "area": "admin_activity",
                           "title": f"EVOS Data: {_words(r.get('action'))}" + (" (failed)" if outcome == "failed" else ""),
                           "detail": f"{str(r.get('detail') or '')[:160]} {('ref ' + str(r['reference'])) if r.get('reference') else ''}".strip(),
                           "user_id": None, "_actor_name": str(r.get("actor") or "admin")[:60]})
    except Exception:  # noqa: BLE001  the table may be missing on a fresh database
        logger.warning("security: EVOS Data admin actions not readable")

    try:
        for r in supabase.table("xera_security_events").select("id,created_at,event_type,user_id").gte("created_at", since).order("created_at", desc=True).limit(600).execute().data or []:
            et = str(r.get("event_type") or "")
            events.append({"key": f"x{r['id']}", "at": r["created_at"], "level": "warning" if any(w in et.upper() for w in _XERA_WARN_WORDS) else "info",
                           "area": "identity", "title": _words(et), "detail": "XERA account event", "user_id": r.get("user_id")})
    except Exception:  # noqa: BLE001  the XERA table may not exist yet
        logger.warning("security: XERA events not readable")

    stats = {lv: 0 for lv in LEVELS}
    for e in events:
        stats[e["level"]] = stats.get(e["level"], 0) + 1
    areas = {a: 0 for a in AREAS}
    for e in events:
        areas[e["area"]] = areas.get(e["area"], 0) + 1

    shown = [e for e in events if (not level or e["level"] == level) and (not area or e["area"] == area)]
    shown.sort(key=lambda e: _ts(e["at"]), reverse=True)
    shown = shown[:limit]

    names = {}
    ids = sorted({i for e in shown for i in (e.get("user_id"), e.get("_target_user")) if i})
    if ids:
        for u in supabase.table("users").select("id,username").in_("id", ids).execute().data or []:
            names[u["id"]] = u.get("username")
    for e in shown:
        tu, what = e.pop("_target_user", None), e.pop("_what", None)
        if what is not None:
            e["detail"] = what or (f"Account @{names[tu]}" if tu in names and names[tu] else (f"Account {tu}" if tu else ""))
        uid = e.pop("user_id", None)
        e["who"] = e.pop("_actor_name", None) or (f"@{names[uid]}" if uid in names and names[uid] else (f"user {uid}" if uid else ""))
    return {"hours": hours, "stats": stats, "areas": areas, "events": shown}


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
