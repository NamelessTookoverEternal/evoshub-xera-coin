"""Central administration authorisation. One place decides who may do what; every protected admin route calls it.

Order of checks (default deny): valid admin token -> account still active in admin_agents (live) -> permission in the
central tables (SQL function). The user id always comes from the verified token, never from the request body.
"""
import asyncio
import logging

from fastapi import HTTPException

from main import supabase
from xera.admin_auth import AdminTokenInvalid, require_active_admin
from xera.exchange import rpc_json

logger = logging.getLogger(__name__)


def admin_id(authorization: str) -> int:
    try:
        return require_active_admin(supabase, authorization)
    except AdminTokenInvalid:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Admin access has been revoked.")


def has_permission(uid: int, permission: str) -> bool:
    return bool(rpc_json("admin_has_permission", {"p_user": uid, "p_permission": permission}))


def require(authorization: str, permission: str) -> int:
    uid = admin_id(authorization)
    if not has_permission(uid, permission):
        raise HTTPException(status_code=403, detail="You do not have permission for this.")
    return uid


def is_owner(uid: int) -> bool:
    return bool(rpc_json("admin_is_owner", {"p_user": uid}))


def result_or_http(res: dict) -> dict:
    """Turns the {ok, error} answer of a SQL function into an HTTP error."""
    if res.get("ok"):
        return res
    err = res.get("error")
    code, msg = {
        "permission_denied": (403, "You do not have permission for this."),
        "self_grant": (400, "You cannot change your own access."),
        "invalid_role": (400, "That role cannot be given this way."),
        "invalid": (400, "That change is not valid."),
        "not_found": (404, "Not found."),
        "already_decided": (409, "This request was already decided."),
        "unknown_action": (400, "Unknown action."),
    }.get(err, (400, "That change is not valid."))
    raise HTTPException(status_code=code, detail=msg)


# ---- approval queue: runs approved requests ----

def _run_reprocess(req: dict) -> dict:
    from services.evosdata import dashxera
    p = req["payload"]
    single = dashxera.ReprocessRequest(provider=p.get("provider"), force=bool(p.get("force")))
    actor = f"{p.get('actor_name') or 'admin'} (approved request {req['id']})"
    results = []
    for oid in p.get("order_ids", [])[:50]:
        results.append(dashxera._reprocess_one(int(oid), single, actor))
    return {"results": results}


EXECUTORS = {"evosdata.reprocess": _run_reprocess}


def process_approvals() -> int:
    """Auto-approves routine requests whose review window passed, then runs everything that is approved."""
    rpc_json("admin_auto_approve_due", {})
    claimed = rpc_json("admin_claim_approved", {}) or []
    for req in claimed:
        fn = EXECUTORS.get(req["action_type"])
        try:
            if fn is None:
                raise RuntimeError(f"no executor for {req['action_type']}")
            out = fn(req)
            rpc_json("admin_finish_request", {"p_id": req["id"], "p_ok": True, "p_result": out})
        except Exception as e:  # noqa: BLE001 - a failed run is recorded, never lost
            logger.exception("approved request %s failed", req.get("id"))
            rpc_json("admin_finish_request", {"p_id": req["id"], "p_ok": False, "p_result": {"error": str(e)[:300]}})
    return len(claimed)


async def approvals_loop(every_seconds: int = 60):
    while True:
        try:
            await asyncio.to_thread(process_approvals)
        except Exception:  # noqa: BLE001
            logger.exception("approval processing failed")
        await asyncio.sleep(every_seconds)
