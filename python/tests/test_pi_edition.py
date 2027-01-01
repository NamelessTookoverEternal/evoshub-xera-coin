import pytest
from datetime import datetime, timezone
from xera import pi_edition as pe
from tests.test_hub_chat import DB


class FakePi:
    def __init__(self):
        self.users = {"tok-a": {"uid": "pi-a", "username": "alice"}, "tok-b": {"uid": "pi-b", "username": "bob"}}
        self.payments, self.approved, self.completed = {}, [], []

    def http(self, method, path, headers, body):
        if path == "/v2/me":
            u = self.users.get(headers["Authorization"].removeprefix("Bearer "))
            return (200, u) if u else (401, None)
        pid = path.split("/")[3]
        if method == "GET":
            return (200, self.payments[pid]) if pid in self.payments else (404, None)
        if path.endswith("/approve"): self.approved.append(pid); return 200, {}
        if path.endswith("/complete"): self.completed.append((pid, body["txid"])); return 200, {}


def setup():
    fake = FakePi()
    return DB({"pi_accounts": [], "pi_unlink_log": [], "pi_payments": []}), pe.PiClient(fake.http, "KEY"), fake


def pay(fake, pid="P1", uid="pi-a", amount=1.0, purpose="support", txid=None):
    fake.payments[pid] = {"user_uid": uid, "amount": amount, "memo": "m", "metadata": {"purpose": purpose}, "status": {}, "transaction": {"txid": txid, "verified": True} if txid else None}


def test_bad_token_is_rejected():
    db, pi, _ = setup()
    with pytest.raises(pe.PiError) as e: pe.sign_in(db, pi, "nope")
    assert e.value.status == 401


def test_link_and_sign_in():
    db, pi, _ = setup()
    assert pe.sign_in(db, pi, "tok-a")["user_id"] is None
    pe.link(db, pi, 10, "tok-a")
    assert pe.sign_in(db, pi, "tok-a")["user_id"] == 10


def test_one_to_one_only():
    db, pi, _ = setup()
    pe.link(db, pi, 10, "tok-a")
    with pytest.raises(pe.PiError): pe.link(db, pi, 10, "tok-b")      # account already has a Pi
    with pytest.raises(pe.PiError): pe.link(db, pi, 11, "tok-a")      # Pi already used by another account


def test_unlink_blocks_relink_for_24h():
    db, pi, _ = setup()
    pe.link(db, pi, 10, "tok-a"); pe.unlink(db, 10)
    with pytest.raises(pe.PiError) as e: pe.link(db, pi, 10, "tok-a")
    assert e.value.status == 429
    with pytest.raises(pe.PiError): pe.unlink(db, 10)


def test_payment_needs_link_owner_purpose_amount():
    db, pi, fake = setup()
    pay(fake)
    with pytest.raises(pe.PiError) as e: pe.approve_payment(db, pi, 10, "P1")   # not linked
    assert e.value.status == 403
    pe.link(db, pi, 10, "tok-a")
    pay(fake, "P2", uid="pi-b")
    with pytest.raises(pe.PiError): pe.approve_payment(db, pi, 10, "P2")          # someone else's payment
    pay(fake, "P3", purpose="free_stuff")
    with pytest.raises(pe.PiError): pe.approve_payment(db, pi, 10, "P3")          # unknown purpose
    pay(fake, "P4", amount=5000)
    with pytest.raises(pe.PiError): pe.approve_payment(db, pi, 10, "P4")          # too large
    assert pe.approve_payment(db, pi, 10, "P1") == {"status": "approved"} and fake.approved == ["P1"]
    assert pe.approve_payment(db, pi, 10, "P1") == {"status": "approved"} and fake.approved == ["P1"]   # repeat is harmless


def test_complete_flow_and_idempotence():
    db, pi, fake = setup()
    pe.link(db, pi, 10, "tok-a"); pay(fake)
    pe.approve_payment(db, pi, 10, "P1")
    with pytest.raises(pe.PiError): pe.complete_payment(db, pi, 10, "P1", "")      # no txid
    pay(fake, txid="TX1")
    with pytest.raises(pe.PiError): pe.complete_payment(db, pi, 11, "P1", "TX1")   # other user
    assert pe.complete_payment(db, pi, 10, "P1", "TX1")["status"] == "completed"
    assert pe.complete_payment(db, pi, 10, "P1", "TX1")["status"] == "completed"
    assert fake.completed == [("P1", "TX1")]


def test_unfinished_payment_from_earlier_visit_is_taken_in():
    db, pi, fake = setup()
    pe.link(db, pi, 10, "tok-a"); pay(fake, "P9", txid="TX9")
    assert pe.complete_payment(db, pi, 10, "P9", "TX9")["status"] == "completed"
