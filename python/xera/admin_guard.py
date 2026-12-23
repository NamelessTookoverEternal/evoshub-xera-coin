"""One gate over every admin route: reading needs View on that product, changing needs Manage.
It only narrows access. Each route still runs its own login check, so a request without a valid admin token
is passed through for the route to reject."""
import logging

from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from xera.admin_auth import AdminTokenInvalid, verify_admin_token
from xera.exchange import rpc_json

logger = logging.getLogger(__name__)
_OPEN = ("/login", "/me")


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
                level = await run_in_threadpool(rpc_json, "admin_access_level", {"p_user": uid, "p_product": product})
            except Exception:
                logger.exception("admin permission check failed")
                return JSONResponse({"detail": "Could not check your permissions. Try again."}, status_code=503)
            reading = request.method in ("GET", "HEAD")
            if level != "manage" and not (reading and level == "view"):
                detail = "View only: you cannot change this area." if level == "view" else "You do not have access to this area."
                return JSONResponse({"detail": detail}, status_code=403)
    return await call_next(request)
