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

NOW = datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc)
iso = lambda m: (NOW - timedelta(minutes=m)).isoformat()
done = lambda ref, ago, took: {"status": "successful", "evosdata_ref": ref, "created_at": iso(ago), "delivered_at": iso(ago - took)}
proc = lambda ref, ago, st="processing": {"status": st, "evosdata_ref": ref, "created_at": iso(ago)}

assert lanes.compute([], NOW)["evos"]["state"] == "idle"
# one order: EVOS card, processing right away, standard waits
o = lanes.compute([proc("NEW00001", 1)], NOW)
assert o["evos"]["state"] == "processing" and o["evos"]["ref"] == "NE•••••1" and o["standard"]["state"] == "idle"
# any unknown paid status still counts as processing; unpaid/failed are ignored
assert lanes.compute([proc("AAAA0001", 2, "weird_status")], NOW)["evos"]["state"] == "processing"
assert lanes.compute([proc("AAAA0001", 2, "pending_payment")], NOW)["evos"]["state"] == "idle"
# the bug: a newer, slower order must show even when older fast ones exist
rows = [done("NEW30001", 30, 9), done("OLD00002", 90, 1), done("OLD00003", 100, 1)]
r = lanes.compute(rows, NOW)
assert {r["evos"]["ref"], r["standard"]["ref"]} == {"NE•••••1", "OL•••••2"} or "NE•••••1" in (r["evos"]["ref"], r["standard"]["ref"]), r
# two orders, both processing: first -> EVOS, second -> Standard
r = lanes.compute([proc("SECOND02", 1), proc("FIRST001", 5)], NOW)
assert r["evos"]["ref"] == "FI•••••1" and r["standard"]["ref"] == "SE•••••2"
# second lands first: stays put, first still processing
r = lanes.compute([done("SECOND02", 1, 0.5), proc("FIRST001", 5)], NOW)
assert r["evos"]["state"] == "processing" and r["evos"]["ref"] == "FI•••••1" and r["standard"]["state"] == "ok"
# both delivered: fastest EVOS, slowest Standard
r = lanes.compute([done("SECOND02", 10, 8), done("FIRST001", 20, 2)], NOW)
assert r["evos"]["seconds"] == 120 and r["standard"]["seconds"] == 480
# only the 2 latest count
r = lanes.compute([done("C3", 3, 1), done("B2", 20, 1), done("A1", 40, 1)], NOW)
assert r["evos"]["ref"] != "A•••" and "A1" not in str(r)
# 4h+ processing: red
r = lanes.compute([proc("STUCK001", 250)], NOW)
assert r["evos"]["state"] == "delayed" and r["evos"]["note"] and r["delayed_count"] == 1
print("all lane tests passed")
