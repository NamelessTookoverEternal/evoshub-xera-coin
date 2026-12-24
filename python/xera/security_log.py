"""DefenseCore's security log. Writing an event must never break the request that caused it.

Never pass passwords, tokens, keys or what a person typed into a sign-in box. Only short fixed wording and ids.
The source address is stored only as a short salted one-way hash, so repeats can be spotted without keeping it."""
import hashlib
import logging
import os

logger = logging.getLogger(__name__)

LEVELS = ("info", "notice", "warning", "high", "critical")
AREAS = ("identity", "admin_activity", "api", "incident", "integrity", "infrastructure")


def hash_ip(ip) -> str | None:
    if not ip:
        return None
    salt = os.getenv("ADMIN_TOKEN_SECRET", "")
    return hashlib.sha256(f"{salt}|{ip}".encode("utf-8")).hexdigest()[:12]


def log_event(level: str, area: str, event: str, detail: str = "", *, actor: int | None = None, ip: str | None = None, meta: dict | None = None) -> None:
    if level not in LEVELS or area not in AREAS:
        logger.error("security_log: bad level/area %r/%r", level, area)
        return
    try:
        from main import supabase   # imported late: main imports the routes that import this file
        supabase.table("security_events").insert({
            "level": level, "area": area, "event": event[:120], "detail": (detail or "")[:300],
            "actor_user_id": actor, "ip_hash": hash_ip(ip), "meta": meta or {},
        }).execute()
    except Exception as exc:  # noqa: BLE001
        logger.error("security_log: could not record %r: %s", event, exc)
