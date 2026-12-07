import os, sys, types
from datetime import datetime, timedelta, timezone

# stub the web bits so the pure functions can be tested anywhere
fa = types.ModuleType("fastapi")
class _R:
    def get(self, *a, **k): return lambda f: f
fa.APIRouter = lambda **k: _R(); fa.Request = object
rl = types.ModuleType("utils.rate_limit")
rl.limiter = types.SimpleNamespace(limit=lambda s: (lambda f: f))
sys.modules.update({"fastapi": fa, "utils": types.ModuleType("utils"), "utils.rate_limit": rl})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python", "services", "evosdata"))
import lanes, pricing

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
def iso(mins_ago): return (NOW - timedelta(minutes=mins_ago)).isoformat()
def done(ref, placed_ago, took_min):
    return {"status": "successful", "evosdata_ref": ref, "created_at": iso(placed_ago),
            "delivered_at": iso(placed_ago - took_min)}
def proc(ref, placed_ago): return {"status": "processing", "evosdata_ref": ref, "created_at": iso(placed_ago)}

# 10 delivered orders: EVOS = fastest, Standard = next one (a bit slower)
rows = [done("AAAA0001", 30, 2), done("BBBB0002", 40, 5), done("CCCC0003", 50, 30)] + [done(f"ZZZ{i:05d}", 60 + i, 20 + i) for i in range(7)]
out = lanes.compute(rows, [], NOW)
assert out["evos"]["seconds"] == 120 and out["evos"]["ref"] == "AA•••••1", out["evos"]
assert out["standard"]["seconds"] == 300 and out["standard"]["ref"] == "BB•••••2", out["standard"]
assert out["standard"]["seconds"] > out["evos"]["seconds"]

# an early delivery among many becomes the EVOS order
rows.append(done("FAST0009", 5, 1))
assert lanes.compute(rows, [], NOW)["evos"]["ref"] == "FA•••••9"

# processing under 20 min is not moved; 20 min+ is moved; 4 hr+ is delayed
assert lanes.compute(rows, [proc("OLD00001", 19)], NOW)["standard"]["state"] != "moved"
m = lanes.compute(rows, [proc("OLD00001", 90)], NOW)
assert m["standard"]["state"] == "moved" and m["standard"]["note"].startswith("Moved to Standard") and m["moved_count"] == 1
d = lanes.compute(rows, [proc("OLD00001", 90), proc("OLD00002", 300)], NOW)
assert d["standard"]["state"] == "delayed" and d["standard"]["ref"] == "OL•••••2" and d["delayed_count"] == 1
assert d["moved_count"] == 2                       # one card shown, the count is kept, nothing overflows
# the 20-minute example: order A processing 20 min, a later order delivered in 2 min -> EVOS shows the 2 min, A is on Standard
ex = lanes.compute([done("NEW00001", 10, 2)], [proc("AAAA2222", 20)], NOW)
assert ex["evos"]["seconds"] == 120 and ex["standard"]["state"] == "moved" and ex["standard"]["ref"] == "AA•••••2", ex
# 100 stuck orders still show exactly one Standard card
many = [proc(f"X{i:07d}", 70 + i) for i in range(100)]
assert lanes.compute(rows, many, NOW)["standard"]["ref"] is not None
# failed / refunded orders never count as processing
assert lanes.compute(rows, [{**proc("BAD00001", 500), "status": "failed"}], NOW)["standard"]["state"] in ("ok", "slow")
# nothing delivered yet -> idle, no crash
assert lanes.compute([], [], NOW)["evos"]["state"] == "idle"
# the moved order, once delivered, just shows its real time (it is ranked like any delivery)
fin = lanes.compute(rows + [done("OLD00001", 150, 130)], [], NOW)
assert fin["standard"]["seconds"] == 120

# pricing: 5.50 - 0.50 = 5.00 wallet, Paystack +3% = 5.15; 24.00 -> 24.75 (rounded half up)
q = pricing.quote(5.50, 0.50)
assert q["wallet"] == 5.00 and q["paystack"] == 5.15, q
assert pricing.quote(24.00, 0)["paystack"] == 24.72
assert pricing.quote(5.50, 0)["paystack"] == 5.67        # half-up, matches the screen
assert pricing.quote(0.10, 0)["paystack"] > pricing.quote(0.10, 0)["wallet"]
w = pricing.wallet_options(5.50, 0.50, 6.00); assert w["can_pay_wallet"] and w["wallet_shortfall"] == 0
w = pricing.wallet_options(24.00, 0, 6.00); assert not w["can_pay_wallet"] and w["wallet_shortfall"] == 18.0
print("all tests passed")
