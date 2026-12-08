import os, sys, types
from datetime import datetime, timedelta, timezone
fa = types.ModuleType("fastapi")
class _R:
    def get(self, *a, **k): return lambda f: f
fa.APIRouter = lambda **k: _R(); fa.Request = object
rl = types.ModuleType("utils.rate_limit")
rl.limiter = types.SimpleNamespace(limit=lambda s: (lambda f: f))
sys.modules.update({"fastapi": fa, "utils": types.ModuleType("utils"), "utils.rate_limit": rl})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python", "services", "evosdata"))
import lanes

NOW = datetime(2026, 12, 8, 9, 30, tzinfo=timezone.utc)
iso = lambda m: (NOW - timedelta(minutes=m)).isoformat()
done = lambda ref, ago, took: {"status": "successful", "evosdata_ref": ref.ljust(8, "X"), "created_at": iso(ago), "delivered_at": iso(ago - took)}
proc = lambda ref, ago, st="processing": {"status": st, "evosdata_ref": ref.ljust(8, "X"), "created_at": iso(ago)}
ref = lambda lane: lane["ref"]

r = lanes.compute([], NOW); assert r["evos"]["state"] == "idle" and r["last_delivered"] is None
# one order: EVOS, processing at once
r = lanes.compute([proc("AAAA0001", 1)], NOW)
assert r["evos"]["state"] == "processing" and r["standard"]["state"] == "idle"
assert lanes.compute([proc("AAAA0001", 2, "weird")], NOW)["evos"]["state"] == "processing"
assert lanes.compute([proc("AAAA0001", 2, "pending_payment")], NOW)["evos"]["state"] == "idle"

# A: new order while EVOS still processing -> old one moves to Standard, new takes EVOS
r = lanes.compute([proc("OLD00001", 15), proc("NEW00002", 1)], NOW)
assert ref(r["evos"]) == "NE•••••2" and ref(r["standard"]) == "OL•••••1", r

# B: both processing and a third order comes: nothing moves, third waits
r = lanes.compute([proc("P1", 30), proc("P2", 10), proc("P3XXXXX3", 1)], NOW)
assert ref(r["evos"]) == "P2" or r["evos"]["ref"].startswith("P2"), r
assert r["standard"]["ref"].startswith("P1") and r["waiting"] == 1, r

# C: EVOS order delivers while the third waits -> waiting order takes the free EVOS lane, Standard stays
r = lanes.compute([proc("P1", 30), done("P2", 10, 3), proc("P3XXXXX3", 1)], NOW)
assert r["evos"]["ref"].startswith("P3") and r["standard"]["ref"].startswith("P1") and r["waiting"] == 0, r
# ...and when the waiting order arrived AFTER the delivery it takes EVOS straight away
r = lanes.compute([proc("P1", 30), done("P2", 20, 3), proc("P3XXXXX3", 2)], NOW)
assert r["evos"]["ref"].startswith("P3") and r["standard"]["ref"].startswith("P1")
# a delivery that happens later frees a lane held by a waiting order
r = lanes.compute([proc("P1", 30), done("P2", 10, 8), proc("P3XXXXX3", 5)], NOW)   # P2 delivered 2 min ago, P3 waited 3 min
assert r["evos"]["ref"].startswith("P3") and r["standard"]["ref"].startswith("P1"), r
# both delivered, new order: old EVOS moves to Standard
r = lanes.compute([done("D1", 40, 2), done("D2", 30, 3), proc("NEW00009", 1)], NOW)
assert r["evos"]["ref"].startswith("NE") and r["standard"]["ref"].startswith("D2"), r
# only the lane cards hold one order each, however many are waiting
r = lanes.compute([proc("P1", 60), proc("P2", 50)] + [proc(f"W{i:07d}", 20 - i) for i in range(10)], NOW)
assert r["evos"]["ref"] and r["standard"]["ref"] and r["waiting"] >= 1

# 4 hr+ processing: red, and no longer blocks the lane
r = lanes.compute([proc("STUCK001", 300)], NOW)
assert r["evos"]["state"] == "delayed" and r["evos"]["note"] and r["delayed_count"] == 1
r = lanes.compute([proc("STUCK001", 300), proc("STUCK002", 290), proc("NEWONE03", 1)], NOW)
assert r["evos"]["ref"].startswith("NE"), r

# footer: last delivered
r = lanes.compute([done("D1", 40, 2), done("D2", 30, 3), proc("NEW00009", 1)], NOW)
assert r["last_delivered"]["ref"].startswith("D2") and r["checked_at"]
print("all lane tests passed")
