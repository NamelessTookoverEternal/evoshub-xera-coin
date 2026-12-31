"""Gift day budget that follows profit (stdlib only; the database is passed in so it can be tested).

  profit of an order = what the customer paid (orders.price) - cost of the bundle
                       (orders.base_price recorded on the order, else today's base_prices.cost_price = agent base price)
  gift pool          = profit_pct % of the profit over the last `profit_days` days, kept between pool_min and pool_max
  free data (GB)     = pool / the "1GB counted as" setting, rounded down

Only paid orders count; free orders (spin, gift_day) are left out. An order whose cost is unknown counts as 0 profit
(never invented) and is reported in `unpriced`. A manual override for today replaces the number, in either mode.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, Optional

PAGE = 1000
MAX_PAGES = 40          # 40k orders in the window is far beyond today's volume; stops a runaway query


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def cost_lookup(db) -> Dict[tuple, float]:
    rows = db.table("base_prices").select("network,bundle,cost_price").execute().data or []
    return {(str(r.get("network", "")).strip().lower(), str(r.get("bundle", "")).strip().lower()): _num(r.get("cost_price"))
            for r in rows if _num(r.get("cost_price")) > 0}


def order_profit(order: dict, costs: Dict[tuple, float]) -> Optional[float]:
    """Profit of one order, or None when its cost cannot be known."""
    price = _num(order.get("price"))
    if price <= 0:
        return None
    if order.get("base_price") is not None and _num(order["base_price"]) > 0:
        return price - _num(order["base_price"])
    key = (str(order.get("network", "")).strip().lower(), str(order.get("bundle", "")).strip().lower())
    cost = costs.get(key)
    return None if cost is None else price - cost


def window(today: date, days: int):
    days = max(1, int(days))
    start = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) - timedelta(days=days - 1)
    end = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) + timedelta(days=1)
    return start, end


def collect(db, today: date, days: int, paid_statuses: Iterable[str], excluded_sources: Iterable[str]) -> dict:
    start, end = window(today, days)
    costs = cost_lookup(db)
    excluded = set(excluded_sources)
    per_day: Dict[str, dict] = {}
    for i in range(max(1, int(days))):
        d = (today - timedelta(days=i)).isoformat()
        per_day[d] = {"day": d, "orders": 0, "sales": 0.0, "profit": 0.0}
    unpriced = 0
    for page in range(MAX_PAGES):
        rows = (db.table("orders").select("id,source,status,price,base_price,network,bundle,created_at")
                .in_("status", list(paid_statuses))
                .gte("created_at", start.isoformat()).lt("created_at", end.isoformat())
                .range(page * PAGE, page * PAGE + PAGE - 1).execute().data or [])
        for r in rows:
            if r.get("source") in excluded or _num(r.get("price")) <= 0:
                continue
            day = str(r.get("created_at", ""))[:10]
            if day not in per_day:
                continue
            p = order_profit(r, costs)
            b = per_day[day]
            b["orders"] += 1
            b["sales"] += _num(r.get("price"))
            if p is None:
                unpriced += 1
            else:
                b["profit"] += p
        if len(rows) < PAGE:
            break
    out = sorted(per_day.values(), key=lambda x: x["day"], reverse=True)
    for b in out:
        b["sales"], b["profit"] = round(b["sales"], 2), round(b["profit"], 2)
    return {"days": out, "profit": round(max(0.0, sum(b["profit"] for b in out)), 2), "unpriced": unpriced}


def pool_from(cfg: dict, profit: float, today_iso: str) -> dict:
    """The pool for today. `mode` is what decided it: fixed | auto | override."""
    ov, ov_date = cfg.get("pool_override"), str(cfg.get("pool_override_date") or "")[:10]
    pct = min(100.0, max(0.0, _num(cfg.get("profit_pct", 30))))
    share = round(profit * pct / 100.0, 2)
    lo, hi = max(0.0, _num(cfg.get("pool_min"))), max(0.0, _num(cfg.get("pool_max")))     # pool_max 0 = no maximum
    auto = max(share, lo)
    if hi > 0:
        auto = min(auto, hi)
    if ov is not None and ov_date == today_iso:
        pool, mode = max(0.0, _num(ov)), "override"
    elif cfg.get("budget_mode") == "auto":
        pool, mode = auto, "auto"
    else:
        pool, mode = _num(cfg.get("budget_cap_cedi")), "fixed"
    per_gb = _num(cfg.get("data_gift_cost_cedi", 5))
    return {"mode": mode, "pool": round(pool, 2), "share": share, "pct": pct,
            "gb": int(math.floor(pool / per_gb + 1e-9)) if per_gb > 0 else 0}


def effective_budget(db, cfg: dict, today: date, paid_statuses, excluded_sources) -> dict:
    """Summary + pool for today. Profit is only looked up when the answer needs it."""
    ov_today = cfg.get("pool_override") is not None and str(cfg.get("pool_override_date") or "")[:10] == today.isoformat()
    if cfg.get("budget_mode") != "auto" and not ov_today:
        return {**pool_from(cfg, 0.0, today.isoformat()), "profit": None, "days": [], "unpriced": 0}
    s = collect(db, today, int(cfg.get("profit_days", 3) or 3), paid_statuses, excluded_sources)
    return {**pool_from(cfg, s["profit"], today.isoformat()), **s}
