import os, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

class Q:
    def __init__(self, db, kind): self.db, self.kind, self.f, self.upd = db, kind, [], None
    def select(self, *a, **k): self.count = k.get("count"); return self
    def update(self, d): self.upd = d; return self
    def eq(self, c, v): self.f.append(("eq", c, v)); return self
    def is_(self, c, v): self.f.append(("is", c, v)); return self
    def order(self, *a, **k): return self
    def limit(self, *a, **k): return self
    def execute(self):
        if any(c == "deleted_at" for _, c, _ in self.f) and not self.db.has_col: raise Exception("column deleted_at does not exist")
        rows = [r for r in self.db.rows if all((r.get(c) == v if op == "eq" else (r.get(c) is None)) for op, c, v in self.f)]
        if self.upd:
            for r in rows: r.update(self.upd)
        return types.SimpleNamespace(data=rows, count=len(rows))
class DB:
    def __init__(self): self.has_col = True; self.rows = [{"id": i, "user_id": 1 if i < 4 else 2, "read_at": None, "deleted_at": None} for i in range(1, 6)]
    def table(self, n): return Q(self, n)
db = DB()
m = types.ModuleType("main"); m.supabase = db; sys.modules["main"] = m
ua = types.ModuleType("xera.user_auth"); ua.verify_user_token = lambda t: int(t); ua.XeraTokenInvalid = Exception
xp = types.ModuleType("xera"); xp.__path__ = [os.path.join(os.path.dirname(__file__), "..", "python", "xera")]; sys.modules["xera"] = xp; sys.modules["xera.user_auth"] = ua
import xera.notifications as n

assert len(n.list_notifications("Bearer 1")["items"]) == 3
n.delete_one(n.DeleteBody(id=2), "Bearer 1")
assert sorted(r["id"] for r in n.list_notifications("Bearer 1")["items"]) == [1, 3]
n.delete_one(n.DeleteBody(id=5), "Bearer 1")                     # someone else's: untouched
assert len(n.list_notifications("Bearer 2")["items"]) == 2
n.clear_all("Bearer 1"); assert n.list_notifications("Bearer 1")["items"] == []
assert len(n.list_notifications("Bearer 2")["items"]) == 2        # other user unaffected
assert any(r["id"] == 2 for r in db.rows)                          # soft delete: row kept so the event can't re-notify
db.has_col = False; assert n.list_notifications("Bearer 2")["status"] == "ok"   # bell survives before the SQL is run
print("notification delete tests passed")
