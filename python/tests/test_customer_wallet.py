"""Wallet price maths + the 'no cross-buying' guarantees for the customer wallet."""
import sys, types
import pytest
from fastapi import HTTPException

cw = pytest.importorskip("services.evosdata.customer_wallet")


def test_wallet_price_is_base_price_with_xera_applied():
    assert cw.wallet_price(5.50, 4.0) == 5.50
    assert cw.wallet_price(5.00, 4.0) == 5.00       # XERA-discounted price is already the wallet price


def test_paystack_is_always_dearer_than_wallet():
    from services.evosdata import pricing
    for p in (0.10, 5.00, 24.00):
        assert pricing.quote(cw.wallet_price(p, 0))["paystack"] > cw.wallet_price(p, 0)


def test_uses_its_own_tables_not_agent_wallet():
    src = open(cw.__file__).read()
    assert "agent_wallets" not in src and "agent_transactions" not in src
    assert "customer_wallets" in src and "customer_wallet_purchase" in src


def test_no_withdraw_route():
    paths = {r.path for r in cw.router.routes}
    assert not any("withdraw" in p for p in paths)
