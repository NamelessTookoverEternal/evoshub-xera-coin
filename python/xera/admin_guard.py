"""One gate over every admin route: reading needs View on that product, changing needs Manage.
It only narrows access. Each route still runs its own login check, so a request without a valid admin token
is passed through for the route to reject."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from xera.admin_auth import AdminTokenInvalid, verify_admin_token
from xera.exchange import rpc_json
from xera.security_log import log_event
from utils.rate_limit import get_client_ip

logger = logging.getLogger(__name__)
_OPEN = ("/login", "/me")

# Blocked changes are recorded in DefenseCore. Nothing here suspends an account for good: that stays the owner's call.
BLOCKED = "Blocked change attempt"
WARN_AT, LOCK_AT, WINDOW_MIN, LOCK_MIN = 5, 10, 10, 15
LOCK_EVENT = "Temporary access lock"
LOCK_TEXT = f"Temporarily locked after repeated blocked changes. Try again in {LOCK_MIN} minutes."


def _count(uid: int, event: str, minutes: int) -> int:
    from main import supabase   # imported late, as in security_log
    since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    rows = supabase.table("security_events").select("id").eq("actor_user_id", uid).eq("event", event).gte("at", since).limit(100).execute().data
    return len(rows or [])


def _locked(uid: int) -> bool:
    return _count(uid, LOCK_EVENT, LOCK_MIN) > 0


def _record_block(uid: int, product: str, request, ip: str) -> bool:
    """Log a refused change; True when this attempt tips the account into the temporary lock."""
    log_event("warning", "admin_activity", BLOCKED, f"{product}: {request.method} {request.url.path}", actor=uid, ip=ip)
    n = _count(uid, BLOCKED, WINDOW_MIN)
    if n == WARN_AT:
        log_event("high", "admin_activity", "Repeated blocked changes", f"{n} blocked changes in {WINDOW_MIN} minutes", actor=uid, ip=ip)
    if n >= LOCK_AT:
        log_event("high", "admin_activity", LOCK_EVENT, f"Locked for {LOCK_MIN} minutes after {n} blocked changes in {WINDOW_MIN} minutes", actor=uid, ip=ip)
        return True
    return False


def _locked_response():
    return JSONResponse({"detail": LOCK_TEXT}, status_code=423)


def product_for(path: str):
    """The product an admin path belongs to, or None when this gate does not apply."""
    p = path.lower().rstrip("/")
    parts = p.split("/")
    if "admin" not in parts or p.endswith(_OPEN) or p.startswith("/api/admin/central"):
        return None
    if "dashxera" in parts or "evosdata" in parts:
        return "evosdata"
    if p.startswith("/api/admin/xera"):
        return "xera"
    if p.startswith("/api/admin/developers"):
        return "developers"
    return "hub_admin"   # PhasePage, and any new admin route until it is listed here


async def admin_guard(request, call_next):
    product = product_for(request.url.path)
    if product and request.method != "OPTIONS":
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        try:
            uid = verify_admin_token(token)
        except (AdminTokenInvalid, RuntimeError):
            uid = None
        if uid is not None:
            try:
                if await run_in_threadpool(_locked, uid):
                    return _locked_response()
            except Exception:   # the lock is an extra layer: if it cannot be checked, the normal permission check still runs
                logger.exception("admin lock check failed")
            try:
                level = await run_in_threadpool(rpc_json, "admin_access_level", {"p_user": uid, "p_product": product})
            except Exception:
                logger.exception("admin permission check failed")
                return JSONResponse({"detail": "Could not check your permissions. Try again."}, status_code=503)
            reading = request.method in ("GET", "HEAD")
            if level != "manage" and not (reading and level == "view"):
                detail = "View only: you cannot change this area." if level == "view" else "You do not have access to this area."
                if not reading:
                    try:
                        if await run_in_threadpool(_record_block, uid, product, request, get_client_ip(request)):
                            return _locked_response()
                    except Exception:
                        logger.exception("could not record blocked change")
                return JSONResponse({"detail": detail}, status_code=403)
    return await call_next(request)
