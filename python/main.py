"""
EVOS Business Hub — Backend API
Powered by EVOXERA TECHNOLOGY
Run:  uvicorn main:app --reload
Docs: http://localhost:8000/docs  (disabled automatically when ENVIRONMENT=production)
"""
import os
from dotenv import load_dotenv

# Loads .env for local dev only — a no-op if the file doesn't exist, so it
# never overrides real platform env vars (Fly secrets, Netlify env, etc.)
# in production, and never errors if .env is absent (e.g. `os.environ`
# already populated by the host).
load_dotenv()

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware
from routes import admin, contact, website_requests
from routes.evosdata import mount_evosdata
from routes.evosgpt import mount_evosgpt
from utils.rate_limit import limiter
from utils.transient_retry import TransientRetryMiddleware
from utils.xera_supabase import supabase
from xera.routes import router as xera_router
from xera.exchange import router as xera_exchange_router
from xera.markets import router as xera_markets_router
from xera.routes_admin_exchange import router as xera_admin_exchange_router
from xera.routes_admin_gifts import router as xera_admin_gifts_router
from xera.routes_admin import router as xera_admin_router
from xera.routes_developers import router as developers_router, admin_router as developers_admin_router
from xera.routes_central_admin import router as central_admin_router
from xera.routes_admin_chain import router as xera_admin_chain_router
from xera.routes_auth import router as xera_auth_router
from xera.routes_telegram import router as xera_telegram_router
from xera.notifications import router as xera_notify_router, watcher_loop as _notify_watcher
from xera.routes_chain import router as xera_chain_router
from xera.routes_readiness import router as xera_readiness_router, admin_router as xera_admin_readiness_router
from xera.routes_hashrate import router as xera_hashrate_router
from xera.routes_referral import router as xera_referral_router
from xera.routes_profile import router as hub_profile_router
from xera.routes_pi import router as pi_router
from xera.routes_drop import router as hub_drop_router, admin_router as hub_drop_admin_router, networks_router as admin_networks_router
from xera.routes_chat import router as hub_chat_router, admin_router as hub_chat_admin_router
from xera.p2p import router as xera_p2p_router
from xera.routes_admin_p2p import router as xera_admin_p2p_router
from xera.routes_admin_vaults import router as xera_admin_vaults_router
from xera.name_change import router as xera_name_change_router
from xera.routes_admin_name_change import router as xera_admin_name_change_router
from xera.account_deletion import router as xera_account_deletion_router
from xera.routes_admin_account_deletion import router as xera_admin_account_deletion_router
from routes.updates import router as updates_router, admin_router as updates_admin_router
from routes.product_switches import router as products_router, admin_router as products_admin_router
_IS_PROD = os.getenv("ENVIRONMENT", "development").strip().lower() == "production"
app = FastAPI(
    title="EVOS Business Hub API",
    description="Backend API for evoshub.xyz — EVOXERA TECHNOLOGY",
    version="1.0.0",
    # In production, don't hand out a free map of every endpoint/schema to
    # anyone who requests it. Keep /docs available in dev for convenience.
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # Without this, an unhandled exception propagates past CORSMiddleware
    # before it can attach Access-Control-Allow-Origin, and the browser
    # reports a confusing "CORS policy" error instead of the real 500 —
    # this is exactly what happened with the missing Supabase env vars.
    print(f"Unhandled error on {request.url.path}: {exc!r}")
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
class CatchAllErrorsMiddleware(BaseHTTPMiddleware):
    """
    Must be added BEFORE CORSMiddleware so it sits inside it. An unhandled
    exception otherwise surfaces in Starlette's outermost ServerErrorMiddleware
    — past CORS — so the 500 has no Access-Control-Allow-Origin header and the
    browser reports a misleading "blocked by CORS policy" instead of the real
    error. @app.exception_handler(Exception) alone does NOT fix this.
    """
    async def dispatch(self, request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            print(f"Unhandled error on {request.url.path}: {exc!r}")
            return JSONResponse(status_code=500, content={"detail": "Internal server error"})
# Added BEFORE the catch-all so it sits inside it: a dropped idle DB connection on a read-only GET is
# retried once instead of surfacing as a 500; anything else still reaches the catch-all below.
# Innermost, so CORS headers still reach a refused admin request.
from xera.admin_guard import admin_guard
app.middleware("http")(admin_guard)
app.add_middleware(TransientRetryMiddleware)
app.add_middleware(CatchAllErrorsMiddleware)
_allowed_origins = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "https://evoshub.xyz,https://www.evoshub.xyz,http://localhost:5173").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    # X-* headers are the Evosdata auth headers (agent/user token, admin secret).
    allow_headers=["Authorization", "Content-Type", "X-Agent-Token", "X-User-Token", "X-Admin-Secret",
                   "X-Xera-Authorization"],  # website payments: optional XERA sign-in for the 10% saving
)
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Belt-and-suspenders headers for a JSON API. The frontend (Vercel) sets
    its own equivalent headers for the HTML it serves — these cover direct
    hits to the API domain itself (e.g. someone opening the API URL
    directly, or a misconfigured client rendering a response as HTML).

    /docs, /redoc, and /openapi.json are the one exception: Swagger UI and
    Redoc are real HTML pages that need to load JS/CSS from a CDN and run
    inline scripts, so they get a looser CSP scoped to just those paths.
    'self' resolves to whatever origin serves the response — on Render
    that's https://evoxera.onrender.com, no hardcoding needed. This branch
    is also dead code in production anyway, since docs_url is None there.
    """
    _DOCS_PATHS = {"/docs", "/redoc", "/openapi.json"}

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        if request.url.path in self._DOCS_PATHS:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "img-src 'self' https://fastapi.tiangolo.com data:; "
                "font-src 'self' https://cdn.jsdelivr.net; "
                "connect-src 'self';"
            )
        else:
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"

        if _IS_PROD:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response
app.add_middleware(SecurityHeadersMiddleware)
app.include_router(admin.router, prefix="/api")
app.include_router(contact.router, prefix="/api")
app.include_router(website_requests.router, prefix="/api")
app.include_router(xera_auth_router, prefix="/api/xera/auth", tags=["xera-auth"])
app.include_router(xera_telegram_router, prefix="/api/xera/auth/telegram", tags=["xera-telegram"])
app.include_router(xera_notify_router, prefix="/api/xera/notify", tags=["xera-notify"])
app.include_router(xera_router, prefix="/api/xera", tags=["xera"])
app.include_router(xera_exchange_router, prefix="/api/xera", tags=["xera-exchange"])
app.include_router(xera_markets_router, prefix="/api/xera", tags=["xera-markets"])
app.include_router(xera_admin_exchange_router, prefix="/api/admin/xera/exchange", tags=["xera-admin-exchange"])
app.include_router(xera_admin_gifts_router, prefix="/api/admin/gift-day", tags=["gift-day-admin"])
app.include_router(xera_admin_router, prefix="/api/admin/xera", tags=["xera-admin"])
app.include_router(developers_router, prefix="/api/developers", tags=["developers"])
app.include_router(developers_admin_router, prefix="/api/admin/developers", tags=["developers-admin"])
app.include_router(central_admin_router, prefix="/api/admin/central", tags=["central-admin"])
app.include_router(xera_admin_chain_router, prefix="/api/admin/xera/pilot", tags=["xera-admin-pilot"])
app.include_router(xera_chain_router, prefix="/api/xera", tags=["xera-chain"])
app.include_router(xera_readiness_router, prefix="/api/xera", tags=["xera-readiness"])
app.include_router(xera_admin_readiness_router, prefix="/api/admin/xera", tags=["xera-admin-kyc"])
app.include_router(xera_hashrate_router, prefix="/api/xera/hashrate", tags=["xera-hashrate"])
app.include_router(xera_referral_router, prefix="/api/xera/referral", tags=["xera-referral"])
app.include_router(hub_profile_router, prefix="/api/hub", tags=["hub-profile"])
app.include_router(pi_router, prefix="/api/pi", tags=["pi"])
app.include_router(hub_chat_router, prefix="/api/hub/chat", tags=["hub-chat"])
app.include_router(hub_chat_admin_router, prefix="/api/admin/chat", tags=["hub-chat-admin"])
app.include_router(hub_drop_router, prefix="/api/hub/drop", tags=["hub-drop"])
app.include_router(hub_drop_admin_router, prefix="/api/admin/drop", tags=["hub-drop-admin"])
app.include_router(admin_networks_router, prefix="/api/admin/networks", tags=["admin-networks"])
app.include_router(xera_p2p_router, prefix="/api/xera/transfer", tags=["xera-p2p"])
app.include_router(xera_admin_p2p_router, prefix="/api/admin/xera/p2p", tags=["xera-admin-p2p"])
app.include_router(xera_admin_vaults_router, prefix="/api/admin/xera/vaults", tags=["xera-admin-vaults"])
app.include_router(xera_name_change_router, prefix="/api/xera/name-change", tags=["xera-name-change"])
app.include_router(xera_admin_name_change_router, prefix="/api/admin/xera/name-change", tags=["xera-admin-name-change"])
app.include_router(xera_account_deletion_router, prefix="/api/xera/account-deletion", tags=["xera-account-deletion"])
app.include_router(xera_admin_account_deletion_router, prefix="/api/admin/xera/account-deletion", tags=["xera-admin-account-deletion"])
app.include_router(updates_router, prefix="/api/updates", tags=["updates"])
app.include_router(updates_admin_router, prefix="/api/admin/updates")
app.include_router(products_router, prefix="/api/products", tags=["products"])
app.include_router(products_admin_router, prefix="/api/admin/products")
# EVOS Data Services: served by this same application (see routes/evosdata.py).
mount_evosdata(app)
# EVOSGPT: also served by this application (see routes/evosgpt.py), at /api/evosgpt.
mount_evosgpt(app)


def _route_registered(path: str, method: str) -> bool:
    return any(getattr(r, "path", None) == path and method in (getattr(r, "methods", None) or set()) for r in app.routes)


def _build_id() -> str | None:
    # Whichever of these the host injects: Render, Fly, Railway, or a manual GIT_SHA.
    for key in ("RENDER_GIT_COMMIT", "GIT_SHA", "RAILWAY_GIT_COMMIT_SHA", "FLY_IMAGE_REF"):
        value = os.getenv(key)
        if value:
            return value[-12:] if key == "FLY_IMAGE_REF" else value[:12]
    return None


@app.get("/")
@app.head("/")
def root():
    return {
        "status": "ok",
        "platform": "EVOS Business Hub",
        "powered_by": "EVOXERA TECHNOLOGY",
        "docs": None if _IS_PROD else "/docs",
        # Deployment diagnostics (no secrets): lets you tell, with one GET, whether
        # the RUNNING build contains the XERA claim routes and which commit it is.
        "build": _build_id(),
        "xera_claim_sign_registered": _route_registered("/api/xera/claim/sign", "POST"),
    }



@app.on_event("startup")
async def _start_notification_watcher():
    import asyncio
    asyncio.create_task(_notify_watcher())
    from xera.central_authz import approvals_loop
    asyncio.create_task(approvals_loop())
