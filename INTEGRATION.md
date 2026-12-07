# lanes-v4

Replaces lanes-v2 / lanes-v3. Deploy backend + EVOS Data frontend.

## Lanes (no new SQL)
- python/services/evosdata/lanes.py  (same route /lanes, same install(app) call as before)
- evosdata/evos-frontend/src/components/LaneStrip.jsx  (same import as before)
Optional Render env vars: LANES_MOVE_AFTER_MINUTES=60, LANES_DELAYED_AFTER_MINUTES=240,
LANES_SAMPLE_SIZE=10, LANES_PROCESSING_STATUSES=processing,pending_delivery,queued,in_progress
(set the last one to the exact status words your paid-but-not-delivered orders use).

## Pay popup + prices (customer purchases only)
- python/services/evosdata/pricing.py: quote(base, xera_discount) -> wallet / paystack; PAYSTACK_SURCHARGE_PERCENT=3
- evosdata/evos-frontend/src/components/PayPopup.jsx: the bottom popup
NOT yet wired into Shop.jsx / checkout: those files were not in the zips, so send them and I will connect them.

Tests: python3 tests/test_lanes_pricing.py
