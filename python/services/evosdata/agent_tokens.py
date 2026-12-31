"""Agent login tokens (the X-Agent-Token that unlocks wallet, withdrawals and orders).

What changed (security audit):
  * Tokens now EXPIRE (30 days) and carry their expiry inside the signed text.
  * Signed with their own key (AGENT_TOKEN_SECRET if set, otherwise a key derived from ADMIN_SECRET with a domain prefix),
    no longer the raw admin secret.
  * The agent must STILL be an approved agent in the database on every use (cached for 30 seconds), so removing or
    suspending an agent locks them out within seconds, not never.
  * Old-style tokens (no expiry) keep working only until LEGACY_AGENT_TOKEN_UNTIL (a short grace so nobody is logged out in
    the middle of work), and are also checked against the database. After that date every agent just logs in again.
"""
import base64
import calendar
import hashlib
import hmac
import os
import threading
import time

AGENT_TOKEN_TTL_SECONDS = 30 * 24 * 3600
# 2027-01-07 00:00 UTC. Override with AGENT_LEGACY_TOKEN_UNTIL=<epoch seconds>; 0 switches old tokens off now.
LEGACY_AGENT_TOKEN_UNTIL = calendar.timegm((2027, 1, 7, 0, 0, 0))
_APPROVED_CACHE_SECONDS = 30


def _legacy_until() -> int:
    try:
        return int(os.getenv("AGENT_LEGACY_TOKEN_UNTIL", LEGACY_AGENT_TOKEN_UNTIL))
    except ValueError:
        return LEGACY_AGENT_TOKEN_UNTIL


def _key(admin_secret: str) -> bytes:
    own = os.getenv("AGENT_TOKEN_SECRET", "")
    if len(own) >= 32:
        return own.encode()
    return hmac.new(admin_secret.encode(), b"evos-agent-token-key-v2", hashlib.sha256).digest()


def _sig(admin_secret: str, msg: bytes) -> str:
    return hmac.new(_key(admin_secret), msg, hashlib.sha256).hexdigest()


def make_agent_token(admin_secret: str, agent_id: int, ttl: int = AGENT_TOKEN_TTL_SECONDS, now=None) -> str:
    now = int(time.time() if now is None else now)
    msg = f"agent2:{int(agent_id)}:{now + int(ttl)}".encode()
    return f"{base64.urlsafe_b64encode(msg).decode()}.{_sig(admin_secret, msg)}"


_cache: dict = {}
_cache_lock = threading.Lock()


def approved_cached(agent_id: int, lookup, now=None) -> bool:
    """lookup(agent_id) -> bool is the live database check; remembered for a few seconds so busy agents do not hammer it."""
    now = time.time() if now is None else now
    with _cache_lock:
        hit = _cache.get(agent_id)
        if hit and now - hit[0] < (_APPROVED_CACHE_SECONDS if hit[1] else 5):   # a 'no' is re-checked after 5s (database blips)
            return hit[1]
    ok = bool(lookup(agent_id))
    with _cache_lock:
        _cache[agent_id] = (now, ok)
        if len(_cache) > 5000:
            _cache.clear()
    return ok


def forget(agent_id: int) -> None:
    with _cache_lock:
        _cache.pop(agent_id, None)


def verify_agent_token(admin_secret: str, token: str, agent_id: int, lookup, now=None):
    """True only for a genuine, unexpired token for this exact agent who is still approved.
    Returns None (not False) when the token is not ours at all, so the caller can try the Hub-session fallback."""
    now = time.time() if now is None else now
    try:
        payload, sig = token.rsplit(".", 1)
        msg = base64.urlsafe_b64decode(payload.encode())
        text = msg.decode()
    except Exception:
        return None
    try:
        if text.startswith("agent2:"):
            _, id_s, exp_s = text.split(":", 2)
            if int(id_s) != int(agent_id) or int(exp_s) < now:
                return False
            if not hmac.compare_digest(sig, _sig(admin_secret, msg)):
                return False
            return approved_cached(int(agent_id), lookup, now)
        if text.isdigit():                                   # old format: just the agent id, never expires
            if now >= _legacy_until() or int(text) != int(agent_id):
                return False
            old = hmac.new(admin_secret.encode(), msg, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, old):
                return False
            return approved_cached(int(agent_id), lookup, now)
    except Exception:
        return False
    return None
