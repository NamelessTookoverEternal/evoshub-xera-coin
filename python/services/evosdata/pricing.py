"""
Customer checkout prices for the "How do you want to pay?" popup.

  wallet price   = bundle price with the XERA discount applied (the cheapest price, e.g. 5.50 - 0.50 = 5.00)
  paystack price = wallet price + PAYSTACK_SURCHARGE_PERCENT (3% -> 5.00 becomes 5.15)

Customer purchases only. Agent store prices are NOT touched by this module.
Paystack always costs more than the wallet, so the wallet is always the cheaper choice.
"""

import os
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _pct() -> Decimal:
    try:
        return Decimal(str(os.getenv("PAYSTACK_SURCHARGE_PERCENT", "3")))
    except Exception:
        return Decimal("3")


def _money(v) -> Decimal:
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


def quote(base_price, xera_discount=0, surcharge_percent=None) -> dict:
    """base_price and xera_discount in cedis. Returns wallet / paystack prices as floats rounded to 2 places."""
    pct = _pct() if surcharge_percent is None else Decimal(str(surcharge_percent))
    wallet = max(_money(base_price) - _money(xera_discount), Decimal("0.00"))
    paystack = (wallet * (Decimal(1) + pct / Decimal(100))).quantize(CENT, rounding=ROUND_HALF_UP)
    if paystack <= wallet and wallet > 0:            # never let Paystack be equal or cheaper than the wallet
        paystack = wallet + CENT
    return {"wallet": float(wallet), "paystack": float(paystack), "fee": float(paystack - wallet),
            "surcharge_percent": float(pct)}


def discounted_paystack(list_price, final_price, surcharge_percent=None) -> float:
    """Paystack price for an XERA-discounted bundle. The 3% payment fee is added to the discounted price, but the
    customer must never pay more than the normal table price: the fee eats at most HALF of the discount.
    List 34.50, discount 0.60 -> wallet 33.90; Paystack 34.92 would be dearer than 34.50, so it becomes 34.20
    (a 0.30 discount). A big discount keeps more: 5.50 - 0.50 -> wallet 5.00, Paystack 5.15."""
    lst, fin = _money(list_price), _money(final_price)
    plain = Decimal(str(quote(fin, 0, surcharge_percent)["paystack"]))
    disc = max(lst - fin, Decimal("0.00"))
    cap = (lst - disc / 2).quantize(CENT, rounding=ROUND_HALF_UP)       # keeps at least half of the discount
    price = min(plain, cap, lst - CENT) if disc > 0 else plain
    return float(max(price, fin))                                        # never below the wallet price


def wallet_options(base_price, xera_discount, balance) -> dict:
    q = quote(base_price, xera_discount)
    bal = _money(balance or 0)
    need = max(_money(q["wallet"]) - bal, Decimal("0.00"))
    return {**q, "balance": float(bal), "can_pay_wallet": need == 0, "wallet_shortfall": float(need)}
