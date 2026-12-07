import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python", "services", "evosdata"))
import pricing
q = pricing.quote(5.00); assert (q["wallet"], q["paystack"], q["fee"]) == (5.0, 5.15, 0.15), q
assert pricing.quote(10)["paystack"] == 10.30 and pricing.quote(1)["paystack"] == 1.03 and pricing.quote(50)["paystack"] == 51.50
print("top-up fee ok")
