"""Agent tokens: expire, are separately keyed, and die when the agent is no longer approved."""
import base64, hashlib, hmac, time
import pytest
from services.evosdata import agent_tokens as at

SECRET = "admin-secret-for-tests-0123456789abcdef"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    at._cache.clear()
    monkeypatch.delenv("AGENT_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("AGENT_LEGACY_TOKEN_UNTIL", raising=False)
    yield


yes = lambda _id: True
no = lambda _id: False


def legacy_token(agent_id):
    msg = str(agent_id).encode()
    return f"{base64.urlsafe_b64encode(msg).decode()}.{hmac.new(SECRET.encode(), msg, hashlib.sha256).hexdigest()}"


def test_fresh_token_works_for_its_agent_only():
    t = at.make_agent_token(SECRET, 7)
    assert at.verify_agent_token(SECRET, t, 7, yes) is True
    assert at.verify_agent_token(SECRET, t, 8, yes) is False


def test_token_expires():
    t = at.make_agent_token(SECRET, 7, ttl=100, now=1000)
    assert at.verify_agent_token(SECRET, t, 7, yes, now=1050) is True
    at._cache.clear()
    assert at.verify_agent_token(SECRET, t, 7, yes, now=1101) is False


def test_removed_agent_is_locked_out_even_with_a_valid_token():
    t = at.make_agent_token(SECRET, 7)
    assert at.verify_agent_token(SECRET, t, 7, no) is False


def test_lockout_is_fast_after_the_30_second_cache():
    t = at.make_agent_token(SECRET, 7)
    assert at.verify_agent_token(SECRET, t, 7, yes, now=1000) is True
    assert at.verify_agent_token(SECRET, t, 7, no, now=1010) is True      # still cached
    assert at.verify_agent_token(SECRET, t, 7, no, now=1031) is False     # re-checked


def test_tampering_is_rejected():
    t = at.make_agent_token(SECRET, 7)
    payload, sig = t.rsplit(".", 1)
    bad_msg = base64.urlsafe_b64encode(b"agent2:7:99999999999").decode()
    assert at.verify_agent_token(SECRET, f"{bad_msg}.{sig}", 7, yes) is False
    assert at.verify_agent_token(SECRET, payload + ".00", 7, yes) is False
    assert at.verify_agent_token("another-secret-another-secret-123456", t, 7, yes) is False


def test_customer_token_or_garbage_is_not_ours():
    user_msg = base64.urlsafe_b64encode(b"7:9999999999").decode()
    assert at.verify_agent_token(SECRET, f"{user_msg}.abc", 7, yes) is False or at.verify_agent_token(SECRET, f"{user_msg}.abc", 7, yes) is None
    assert at.verify_agent_token(SECRET, "not-a-token", 7, yes) is None   # falls through to the Hub-session check


def test_new_tokens_are_not_signed_with_the_raw_admin_secret():
    t = at.make_agent_token(SECRET, 7)
    payload, sig = t.rsplit(".", 1)
    msg = base64.urlsafe_b64decode(payload)
    assert sig != hmac.new(SECRET.encode(), msg, hashlib.sha256).hexdigest()


def test_own_secret_env_changes_the_key(monkeypatch):
    t = at.make_agent_token(SECRET, 7)
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "x" * 40)
    assert at.verify_agent_token(SECRET, t, 7, yes) is False


def test_legacy_token_works_during_grace_then_stops(monkeypatch):
    t = legacy_token(7)
    assert at.verify_agent_token(SECRET, t, 7, yes, now=at.LEGACY_AGENT_TOKEN_UNTIL - 10) is True
    at._cache.clear()
    assert at.verify_agent_token(SECRET, t, 7, yes, now=at.LEGACY_AGENT_TOKEN_UNTIL + 10) is False
    at._cache.clear()
    monkeypatch.setenv("AGENT_LEGACY_TOKEN_UNTIL", "0")
    assert at.verify_agent_token(SECRET, t, 7, yes, now=1) is False


def test_legacy_token_also_needs_an_approved_agent():
    assert at.verify_agent_token(SECRET, legacy_token(7), 7, no, now=at.LEGACY_AGENT_TOKEN_UNTIL - 10) is False
