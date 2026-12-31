"""Hub Friends: who joined with my code, who has made a first paid order, and the random claim prize.

Stdlib only; the database is passed in so it can be tested. The payout itself is ONE Postgres function
(hub_referral_grant) that claims and pays in a single transaction, so a failed payout leaves the friend claimable.
A friend qualifies only by a first PAID EVOS Data order of at least `min_order_cedi` (free accounts and free mining
sessions cost nothing, so they never qualify).
"""
from __future__ import annotations

import random
from typing import Iterable, List, Optional

KINDS = ("WALLET", "XERA", "GPT")
GPT_TIERS = ("Pro", "Core")
DEFAULT_PRIZES = [
    {"kind": "WALLET", "amount": 0.5, "weight": 40}, {"kind": "WALLET", "amount": 1, "weight": 25},
    {"kind": "XERA", "amount": 50, "weight": 18}, {"kind": "WALLET", "amount": 2, "weight": 10},
    {"kind": "GPT", "tier": "Pro", "days": 3, "weight": 5}, {"kind": "GPT", "tier": "Core", "days": 3, "weight": 2},
]
IN_CHUNK = 200


def _num(v, d=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def label(p: dict) -> str:
    k = p.get("kind")
    if k == "WALLET":
        return f"GH\u20b5{_num(p.get('amount')):g} wallet"
    if k == "XERA":
        return f"{_num(p.get('amount')):g} XERA"
    return f"EVOSGPT {p.get('tier')} \u00b7 {int(_num(p.get('days'), 3))} days"


def validate_prizes(prizes) -> List[dict]:
    """Clean owner input; raises ValueError with a plain message."""
    if not isinstance(prizes, list) or not (1 <= len(prizes) <= 12):
        raise ValueError("Add between 1 and 12 prizes.")
    out = []
    for p in prizes:
        kind = str(p.get("kind", "")).upper()
        w = _num(p.get("weight"))
        if kind not in KINDS or w <= 0 or w > 1000:
            raise ValueError("Each prize needs a type and a chance above 0.")
        if kind == "GPT":
            tier, days = str(p.get("tier", "")), int(_num(p.get("days"), 0))
            if tier not in GPT_TIERS or not (1 <= days <= 30):
                raise ValueError("EVOSGPT prizes need the Pro or Core plan and 1 to 30 days.")
            out.append({"kind": "GPT", "tier": tier, "days": days, "weight": w})
        else:
            amt = _num(p.get("amount"))
            if not (0 < amt <= (100 if kind == "WALLET" else 100000)):
                raise ValueError("Each wallet or XERA prize needs an amount above 0 (wallet up to GH\u20b5100).")
            out.append({"kind": kind, "amount": round(amt, 2), "weight": w})
    if not any(p["kind"] != "GPT" for p in out):
        raise ValueError("Keep at least one wallet or XERA prize, so everyone can win something.")
    return out


def pick_prize(prizes: Iterable[dict], rng: Optional[random.Random] = None, exclude_kinds=()) -> dict:
    pool = [p for p in prizes if p.get("kind") not in exclude_kinds and _num(p.get("weight")) > 0]
    if not pool:
        raise ValueError("no prize available")
    r = (rng or random.SystemRandom()).uniform(0, sum(_num(p["weight"]) for p in pool))
    acc = 0.0
    for p in pool:
        acc += _num(p["weight"])
        if r <= acc:
            return p
    return pool[-1]


def load_config(db) -> dict:
    rows = db.table("hub_referral_config").select("*").eq("id", 1).limit(1).execute().data or []
    cfg = rows[0] if rows else {}
    cfg.setdefault("enabled", True)
    cfg["monthly_cap"] = int(_num(cfg.get("monthly_cap"), 20))
    cfg["min_order_cedi"] = _num(cfg.get("min_order_cedi"), 3)
    cfg["prizes"] = cfg.get("prizes") or DEFAULT_PRIZES
    return cfg


def _chunks(seq, n=IN_CHUNK):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _like(code: str) -> str:
    """Escape LIKE wildcards so 'rebirth_1234' matches that code (any letter case) and nothing else."""
    return code.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def friends(db, user_id: int, code: str, cfg: dict, paid_statuses, excluded_sources, mask) -> List[dict]:
    """Everyone who joined with my code, old and new, with claim state.

    Sources: users.referred_by (written by EVOS Data, EVOSGPT and XERA sign-ups, any letter case) plus the XERA
    referral table. Nothing is skipped for being old. A friend qualifies by a first PAID order of at least
    min_order_cedi; friends who joined BEFORE the rewards started also qualify if XERA already marked them qualified
    (they were invited under the old rules, where mining counted).
    """
    users = {}
    if code:
        for r in (db.table("users").select("id,username,created_at,referred_by").ilike("referred_by", _like(code))
                  .neq("id", user_id).limit(1000).execute().data or []):
            users[int(r["id"])] = r
    xera_q = set()
    for x in (db.table("xera_referrals").select("referred_user_id,status").eq("referrer_user_id", user_id)
              .limit(1000).execute().data or []):
        fid = int(x["referred_user_id"])
        if fid == user_id:
            continue
        if str(x.get("status", "")).upper() == "QUALIFIED":
            xera_q.add(fid)
        if fid not in users:
            users[fid] = None
    missing = [i for i, r in users.items() if r is None]
    for ch in _chunks(missing):
        for r in (db.table("users").select("id,username,created_at,referred_by").in_("id", ch).execute().data or []):
            users[int(r["id"])] = r
    rows = sorted([r for r in users.values() if r], key=lambda r: str(r.get("created_at", "")), reverse=True)
    ids = [int(r["id"]) for r in rows]
    started = str(cfg.get("starts_at") or "1970-01-01")
    qualified, claimed = set(), {}
    excl = set(excluded_sources)
    for ch in _chunks(ids):
        for o in (db.table("orders").select("user_id,price,source").in_("user_id", ch)
                  .in_("status", list(paid_statuses)).execute().data or []):
            if o.get("source") not in excl and _num(o.get("price")) >= cfg["min_order_cedi"]:
                qualified.add(int(o["user_id"]))
        for c in (db.table("hub_referral_claims").select("friend_id,label").in_("friend_id", ch).execute().data or []):
            claimed[int(c["friend_id"])] = c.get("label")
    out = []
    for r in rows:
        fid = int(r["id"])
        legacy_ok = fid in xera_q and str(r.get("created_at", "")) < started
        state = "claimed" if fid in claimed else "claimable" if (fid in qualified or legacy_ok) else "waiting"
        out.append({"friend_id": fid, "name": mask(r.get("username")), "joined": str(r.get("created_at", ""))[:10],
                    "state": state, "prize": claimed.get(fid)})
    return out


def rewards_summary(db, user_id: int) -> dict:
    rows = db.table("hub_referral_claims").select("kind,amount,tier,days,label,created_at").eq("referrer_id", user_id) \
        .order("created_at", desc=True).limit(500).execute().data or []
    wallet = round(sum(_num(r["amount"]) for r in rows if r["kind"] == "WALLET"), 2)
    xera = round(sum(_num(r["amount"]) for r in rows if r["kind"] == "XERA"), 2)
    trials = [r["label"] for r in rows if r["kind"] == "GPT"]
    return {"wallet": wallet, "xera": xera, "gpt_trials": trials, "claims": len(rows),
            "recent": [{"label": r["label"], "at": str(r["created_at"])[:10]} for r in rows[:10]]}


def claim(db, user_id: int, friend_row: dict, cfg: dict, rng: Optional[random.Random] = None) -> dict:
    """Pick the prize on the server, then pay it atomically. Returns {"ok": True, "prize": {...}} or {"ok": False, "reason"}."""
    exclude: tuple = ()
    for _ in range(2):
        prize = pick_prize(cfg["prizes"], rng, exclude)
        args = {"p_referrer": user_id, "p_friend": friend_row["friend_id"], "p_kind": prize["kind"],
                "p_amount": prize.get("amount"), "p_tier": prize.get("tier"), "p_days": prize.get("days"),
                "p_label": label(prize), "p_cap": cfg["monthly_cap"]}
        try:
            res = db.rpc("hub_referral_grant", args).execute().data
        except Exception as exc:
            msg = str(exc)
            if "gpt_not_applicable" in msg and "GPT" not in exclude:
                exclude = exclude + ("GPT",)       # already on a paid plan / in a trial: give a wallet or XERA prize instead
                continue
            if "wallet_not_active" in msg and "XERA" not in exclude:
                exclude = exclude + ("XERA",)
                continue
            raise
        res = res if isinstance(res, dict) else (res[0] if res else {})
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason", "failed")}
        return {"ok": True, "prize": {"label": label(prize), "kind": prize["kind"]}}
    return {"ok": False, "reason": "failed"}
