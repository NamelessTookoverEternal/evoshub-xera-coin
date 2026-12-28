"""Public market prices for the Trade tab (display only).

EVOS Hub does not trade these tokens. We only show their public prices, fetched server-side from CoinGecko's
public API, cached for a minute so the page never hammers the provider, and served to everyone without login.
If the provider is down we keep serving the last good copy (marked stale) for up to 15 minutes, then say unavailable.
"""
import logging
import threading
import time
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Request

from main import limiter

logger = logging.getLogger(__name__)
router = APIRouter()

# (CoinGecko id, symbol, name) in display order.
COINS = [
    ("bitcoin", "BTC", "Bitcoin"),
    ("ethereum", "ETH", "Ethereum"),
    ("binancecoin", "BNB", "BNB"),
    ("solana", "SOL", "Solana"),
    ("tether", "USDT", "Tether"),
]
URL = "https://api.coingecko.com/api/v3/coins/markets"
FRESH_SECONDS = 60
STALE_SECONDS = 15 * 60
SPARK_POINTS = 24

_lock = threading.Lock()
_cache = {"at": 0.0, "coins": None}


def _downsample(series, n=SPARK_POINTS):
    """Keep about n evenly spaced points of a price series."""
    vals = [float(v) for v in (series or []) if isinstance(v, (int, float))]
    if len(vals) <= n:
        return vals
    step = (len(vals) - 1) / (n - 1)
    return [round(vals[round(i * step)], 8) for i in range(n)]


def _fetch():
    r = httpx.get(
        URL,
        params={
            "vs_currency": "usd",
            "ids": ",".join(c[0] for c in COINS),
            "sparkline": "true",
            "price_change_percentage": "24h",
        },
        headers={"accept": "application/json", "user-agent": "evoshub-markets/1.0"},
        timeout=8.0,
    )
    r.raise_for_status()
    rows = {row.get("id"): row for row in r.json() if isinstance(row, dict)}
    out = []
    for cg_id, sym, name in COINS:
        row = rows.get(cg_id)
        if not row or not isinstance(row.get("current_price"), (int, float)):
            continue
        change = row.get("price_change_percentage_24h_in_currency", row.get("price_change_percentage_24h"))
        out.append({
            "symbol": sym,
            "name": name,
            "price": float(row["current_price"]),
            "change_24h": round(float(change), 2) if isinstance(change, (int, float)) else None,
            "spark": _downsample((row.get("sparkline_in_7d") or {}).get("price")),
        })
    if not out:
        raise ValueError("no usable rows")
    return out


def get_markets(now=None):
    """Return the response dict. Never raises."""
    now = time.time() if now is None else now
    with _lock:
        age = now - _cache["at"]
        if _cache["coins"] is not None and age < FRESH_SECONDS:
            return _shape(_cache["coins"], _cache["at"], False)
        try:
            coins = _fetch()
            _cache.update(at=now, coins=coins)
            return _shape(coins, now, False)
        except Exception as e:  # provider down, rate limited, bad payload
            logger.warning("MARKETS FETCH FAILED: %s", str(e)[:200])
            if _cache["coins"] is not None and age < STALE_SECONDS:
                return _shape(_cache["coins"], _cache["at"], True)
            return {"status": "unavailable", "coins": []}


def _shape(coins, at, stale):
    return {
        "status": "ok",
        "stale": stale,
        "updated": datetime.fromtimestamp(at, tz=timezone.utc).isoformat(),
        "source": "CoinGecko",
        "currency": "USD",
        "coins": coins,
    }


@router.get("/markets")
@limiter.limit("30/minute")
def markets(request: Request):
    return get_markets()
