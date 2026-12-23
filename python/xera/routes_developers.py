"""Developer Integrations waitlist. Developers send a project for review; nothing is approved or enabled here.

POST /api/developers/submit   (signed-in user)   store a submission as pending_review
GET  /api/developers/mine     (signed-in user)   the user's own submissions and their status
GET  /api/admin/developers    (active admin)     read-only list for reviewers; approval comes later
"""
import ipaddress
import re
from urllib.parse import urlparse

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from main import supabase, limiter
from xera.user_auth import verify_user_token, XeraTokenInvalid

router = APIRouter()
admin_router = APIRouter(include_in_schema=False)

MAX_OPEN = 5  # pending submissions per user
PERMISSIONS = {"sign_in_with_evoxera", "xera_balance_read", "xera_payments", "other"}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def clean_url(raw: str):
    """Returns (https url, domain) or raises ValueError. Only public https sites with a real domain name are accepted."""
    u = urlparse((raw or "").strip())
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or u.port not in (None, 443):
        raise ValueError("Enter your website address starting with https://")
    try:
        ipaddress.ip_address(host)
        raise ValueError("Use a domain name, not an IP address.")
    except ValueError as e:
        if "IP address" in str(e):
            raise
    if not _HOST.match(host) or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Enter a valid domain name.")
    return f"https://{host}{u.path or ''}".rstrip("/"), host


class SubmitBody(BaseModel):
    developer_name: str = Field(min_length=2, max_length=120)
    contact_email: str = Field(min_length=5, max_length=200)
    project_name: str = Field(min_length=2, max_length=120)
    description: str = Field(min_length=20, max_length=2000)
    website_url: str = Field(max_length=300)
    requested_permissions: list[str] = Field(default_factory=list, max_length=8)


def _user(authorization: str) -> int:
    try:
        return verify_user_token(authorization.removeprefix("Bearer ").strip())
    except XeraTokenInvalid:
        raise HTTPException(status_code=401, detail="Sign in to send your project.")


@router.post("/submit")
@limiter.limit("5/minute")
def submit(request: Request, body: SubmitBody, authorization: str = Header(default="")):
    uid = _user(authorization)
    if not _EMAIL.match(body.contact_email.strip()):
        raise HTTPException(status_code=400, detail="Enter a valid contact email.")
    try:
        url, domain = clean_url(body.website_url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    perms = sorted({p for p in body.requested_permissions if p in PERMISSIONS})
    open_rows = (supabase.table("developer_submissions").select("id").eq("user_id", uid)
                 .eq("status", "pending_review").limit(MAX_OPEN + 1).execute().data)
    if len(open_rows) >= MAX_OPEN:
        raise HTTPException(status_code=429, detail="You already have several projects waiting for review.")
    row = {"user_id": uid, "developer_name": body.developer_name.strip(), "contact_email": body.contact_email.strip(),
           "project_name": body.project_name.strip(), "description": body.description.strip(),
           "website_url": url, "domain": domain, "requested_permissions": perms, "status": "pending_review"}
    supabase.table("developer_submissions").insert(row).execute()
    return {"ok": True, "status": "pending_review", "message": "Project received. It is waiting for review. Nothing is enabled yet."}


@router.get("/mine")
@limiter.limit("30/minute")
def mine(request: Request, authorization: str = Header(default="")):
    uid = _user(authorization)
    rows = (supabase.table("developer_submissions").select("id,project_name,domain,status,created_at")
            .eq("user_id", uid).order("created_at", desc=True).limit(50).execute().data)
    return {"submissions": rows}


@admin_router.get("")
@limiter.limit("30/minute")
def admin_list(request: Request, status: str = "", authorization: str = Header(default="")):
    from xera import central_authz as authz
    uid = authz.require(authorization, "developers:submissions:view")
    q = supabase.table("developer_submissions").select("*")
    if status:
        q = q.eq("status", status)
    rows = q.order("created_at", desc=True).limit(200).execute().data
    if not authz.has_permission(uid, "developers:contacts:view"):
        for r in rows:
            r.pop("contact_email", None)
            r.pop("developer_name", None)
    ids = [r["id"] for r in rows]
    reviews = {}
    if ids:
        for v in supabase.table("developer_reviews").select("*").in_("submission_id", ids).order("id").execute().data:
            reviews.setdefault(v["submission_id"], []).append(v)
    for r in rows:
        r["reviews"] = reviews.get(r["id"], [])
    return {"submissions": rows}
