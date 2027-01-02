"""
Where bundle prices live. MTN Express and MashUp prices are written by code from DataMart, so they
have their own table, `lane_prices`. The hand-managed `prices` table is never written by a sync.
"""
import logging

logger = logging.getLogger(__name__)

LANE_TABLE = "lane_prices"
LANE_NETWORKS = ("MTN_EXPRESS", "MASHUP")
PRIVATE_COLUMNS = ("cost", "details")


def table_for(network) -> str:
    return LANE_TABLE if str(network or "").strip().upper() in LANE_NETWORKS else "prices"


def all_price_rows(db, cols: str = "*", limit: int = 5000) -> list:
    """Every sellable bundle: `prices` plus the lane prices. Lane rows left in `prices` are ignored."""
    rows = db.table("prices").select(cols).limit(limit).execute().data or []
    rows = [r for r in rows if table_for(r.get("network")) == "prices"]
    try:
        # `cost` and `details` stay private: these rows are served publicly by /prices.
        lane = db.table(LANE_TABLE).select(cols).limit(limit).execute().data or []
        rows += [{k: v for k, v in r.items() if k not in PRIVATE_COLUMNS} for r in lane]
    except Exception as exc:      # table not created yet: normal networks must keep working
        logger.warning("lane_prices unavailable (%s)", exc)
    return rows
