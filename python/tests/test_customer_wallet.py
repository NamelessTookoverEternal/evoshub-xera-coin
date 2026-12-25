"""Wallet price maths + the 'no cross-buying' guarantees for the customer wallet."""
import sys, types
import pytest
from fastapi import HTTPException

cw = pytest.importorskip("services.evosdata.customer_wallet")


def test_wallet_price_is_base_price_with_xera_applied():
    assert cw.wallet_price(5.50, 4.0) == 5.50
    assert cw.wallet_price(5.00, 4.0) == 5.00       # XERA-discounted price is already the wallet price


def test_normal_paystack_price_is_the_table_price_no_fee():
    # no XERA discount: Paystack costs exactly the table price (guest or signed in)
    for p in (0.10, 5.50, 24.00):
        assert cw.wallet_price(p, 0) == p


def test_fee_only_on_top_of_a_discounted_price():
    from services.evosdata import pricing
    q = pricing.quote(5.00)                         # XERA-discounted 5.50 - 0.50
    assert q["wallet"] == 5.00 and q["paystack"] == 5.15


def test_uses_its_own_tables_not_agent_wallet():
    src = open(cw.__file__).read()
    assert "agent_wallets" not in src and "agent_transactions" not in src
    assert "customer_wallets" in src and "customer_wallet_purchase" in src


def test_no_withdraw_route():
    paths = {r.path for r in cw.router.routes}
    assert not any("withdraw" in p for p in paths)


def test_xera_choice_is_saved_on_the_account():
    paths = {(r.path, tuple(sorted(r.methods))) for r in cw.router.routes}
    assert ("/wallet/xera-pref", ("GET",)) in paths and ("/wallet/xera-pref", ("POST",)) in paths


def test_xera_paystack_never_dearer_than_table_price():
    from services.evosdata import pricing
    assert pricing.discounted_paystack(34.50, 33.90) == 34.20          # 0.60 discount, fee eats half
    assert pricing.discounted_paystack(5.50, 5.00) == 5.15             # big discount keeps more
    for lst, fin in [(34.5, 33.9), (5.5, 5.0), (20, 19.5), (100, 99.0), (10, 9.99)]:
        p = pricing.discounted_paystack(lst, fin)
        assert fin <= p <= lst
