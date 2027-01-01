import requests

from services.evosdata import dispatch_safety as ds


def test_read_timeout_is_unknown():
    assert ds.outcome_unknown("HTTPSConnectionPool(host='api.datamartgh.shop', port=443): Read timed out. (read timeout=10)")
    assert ds.outcome_unknown(requests.exceptions.ReadTimeout("x"))
    assert ds.outcome_unknown("Expecting value: line 1 column 1 (char 0)")


def test_never_sent_or_rejected_is_safe_to_retry():
    assert not ds.outcome_unknown("Max retries exceeded (Caused by ConnectTimeoutError('timed out. (connect timeout=10)'))")
    assert not ds.outcome_unknown("Max retries exceeded (Caused by NewConnectionError('Failed to establish'))")
    assert not ds.outcome_unknown("Bundles Ghana fetch failed: Read timed out")
    assert not ds.outcome_unknown("Insufficient wallet balance")


def test_marker():
    assert ds.is_unconfirmed(ds.marker(730))
    assert not ds.is_unconfirmed("MN-ABC123")
    assert not ds.is_unconfirmed(None)
