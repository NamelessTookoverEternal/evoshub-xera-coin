"""Known-number check: extracts the helper from core.py (core needs live env to import) and runs it against a fake orders table."""
import logging, os, re, types
src = open(os.path.join(os.path.dirname(__file__), "..", "python", "services", "evosdata", "core.py")).read()
block = src[src.index("KNOWN_NUMBER_STATUSES"):src.index('@router.post("/verify-number")')]
ORDERS = [
    {"phone_number": "0241111111", "network": "MTN", "status": "successful"},
    {"phone_number": "0242222222", "network": "MTN", "status": "processing"},   # paid but not delivered yet: still new
    {"phone_number": "0243333333", "network": "MTN", "status": "failed"},
    {"phone_number": "0244444444", "network": "TELECEL", "status": "successful"},  # delivered on another network
]
class Q:
    def __init__(s): s.f = []
    def select(s, *a): return s
    def eq(s, c, v): s.f.append(lambda r: r[c] == v); return s
    def in_(s, c, vs): s.f.append(lambda r: r[c] in vs); return s
    def limit(s, n): return s
    def execute(s): return types.SimpleNamespace(data=[r for r in ORDERS if all(f(r) for f in s.f)])
class DB:
    def table(s, n): return Q()
ns = {"supabase": DB(), "logger": logging.getLogger("t")}
exec(block, ns)
f = ns["_number_served_before"]
assert f("0241111111") is True            # delivered before: skips the check
assert f("0242222222") is False           # only processing: still new
assert f("0243333333") is False           # failed order doesn't count
assert f("0244444444") is False           # delivered, but on another network
assert f("0249999999") is False           # never seen: must verify
class Boom:
    def table(s, n): raise RuntimeError("db down")
ns["supabase"] = Boom(); assert f("0241111111") is False   # DB error: falls back to the normal check
# the lookup runs before the DataMart quota/cache path
v = src[src.index('def verify_number'):]
assert v.index("_number_served_before(phone") < v.index("_can_call_datamart_verify()")
print("known-number tests passed")
