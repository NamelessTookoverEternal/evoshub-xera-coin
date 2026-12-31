"""Short EVOSGPT plan trials (from Friends rewards). Stdlib only; the database is passed in.

A trial sets users.evosgpt_tier for a few days and remembers the tier to go back to (evosgpt_trials). Expiry is
checked whenever the user row is read (get_user_by_id), so every EVOSGPT route sees the right tier with no cron.
If the person bought or redeemed a plan during the trial (their tier no longer matches the trial's), the trial row is
just dropped and their tier is left alone.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


def _parse(ts) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def settle(db, user: Optional[dict], now: Optional[datetime] = None) -> Optional[dict]:
    """Returns the user row with the right tier. Does one cheap lookup, and only for non-Basic users."""
    if not user or (user.get("evosgpt_tier") or "Basic") == "Basic":
        return user
    try:
        rows = db.table("evosgpt_trials").select("tier,previous_tier,expires_at").eq("user_id", user["id"]).limit(1).execute().data or []
        if not rows:
            return user
        t = rows[0]
        exp = _parse(t.get("expires_at"))
        if exp is None or exp > (now or datetime.now(timezone.utc)):
            return user
        if user.get("evosgpt_tier") == t.get("tier"):
            back = t.get("previous_tier") or "Basic"
            db.table("users").update({"evosgpt_tier": back}).eq("id", user["id"]).eq("evosgpt_tier", t["tier"]).execute()
            user = {**user, "evosgpt_tier": back}
        db.table("evosgpt_trials").delete().eq("user_id", user["id"]).execute()
    except Exception:                                   # never block a chat because the trial check failed
        pass
    return user
