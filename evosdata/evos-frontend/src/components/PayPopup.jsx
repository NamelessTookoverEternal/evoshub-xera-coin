// "How do you want to pay?" bottom popup for customer purchases. Opens when the customer taps Pay.
// Props (all prices in cedis, from the server quote in services/evosdata/pricing.py):
//   open, onClose, title ("1GB MTN"), discountApplied (bool)
//   walletPrice, paystackPrice, balance
//   onWallet(), onPaystack(), onTopUp()
// Wallet is always the cheaper option. If the balance is too low the wallet row is greyed with "need GH₵ X more".

const money = (n) => `GH₵ ${Number(n || 0).toFixed(2)}`;

export default function PayPopup({ open, onClose, title, discountApplied, walletPrice, paystackPrice, balance,
                                   onWallet, onPaystack, onTopUp }) {
  if (!open) return null;
  const enough = Number(balance) >= Number(walletPrice);
  const need = Math.max(0, Number(walletPrice) - Number(balance));
  const save = Math.max(0, Number(paystackPrice) - Number(walletPrice));

  const row = { display: "flex", alignItems: "center", gap: 12, width: "100%", textAlign: "left", borderRadius: 16,
                padding: "14px 16px", background: "rgba(255,255,255,0.04)", border: "1px solid rgba(255,255,255,0.1)",
                color: "inherit", font: "inherit", cursor: "pointer" };
  const sub = { fontSize: 12.5, opacity: 0.7, marginTop: 2, lineHeight: 1.35 };
  const price = { fontWeight: 800, fontSize: 18, whiteSpace: "nowrap", marginLeft: "auto" };

  return (
    <div role="dialog" aria-modal="true" aria-label="How do you want to pay?" onClick={onClose}
         style={{ position: "fixed", inset: 0, zIndex: 1000, background: "rgba(0,0,0,0.6)", display: "flex", alignItems: "flex-end" }}>
      <div onClick={(e) => e.stopPropagation()}
           style={{ width: "100%", maxWidth: 520, margin: "0 auto", background: "#161e2c", color: "#f1f5f9",
                    borderRadius: "24px 24px 0 0", padding: "10px 18px 22px", animation: "payUp .22s ease-out" }}>
        <style>{`@keyframes payUp{from{transform:translateY(40px);opacity:0}to{transform:none;opacity:1}}`}</style>
        <div style={{ width: 40, height: 4, borderRadius: 4, background: "rgba(255,255,255,0.25)", margin: "0 auto 14px" }} />
        <div style={{ fontWeight: 800, fontSize: 20 }}>How do you want to pay?</div>
        <div style={{ fontSize: 13.5, opacity: 0.7, margin: "2px 0 14px" }}>
          {title}{discountApplied ? " · XERA discount applied" : ""}
        </div>

        {enough ? (
          <button type="button" onClick={onWallet} style={{ ...row, border: "1.5px solid #22c55e", background: "rgba(34,197,94,0.1)" }}>
            <span style={{ fontSize: 26 }} aria-hidden="true">👛</span>
            <span>
              <span style={{ fontWeight: 700, fontSize: 16 }}>Wallet </span>
              <span style={{ fontSize: 10.5, fontWeight: 800, background: "#22c55e", color: "#052e16", borderRadius: 999, padding: "2px 8px", verticalAlign: "middle" }}>CHEAPEST</span>
              <div style={sub}>Balance {money(balance)} · instant</div>
            </span>
            <span style={price}>{money(walletPrice)}</span>
          </button>
        ) : (
          <>
            <div style={{ ...row, cursor: "default", opacity: 0.55 }} aria-disabled="true">
              <span style={{ fontSize: 26 }} aria-hidden="true">👛</span>
              <span>
                <span style={{ fontWeight: 700, fontSize: 16 }}>Wallet</span>
                <div style={sub}>Balance {money(balance)} · need {money(need)} more</div>
              </span>
              <span style={price}>{money(walletPrice)}</span>
            </div>
            <button type="button" onClick={onTopUp}
                    style={{ background: "none", border: 0, color: "#fbbf24", fontWeight: 700, fontSize: 14.5, padding: "12px 2px", cursor: "pointer" }}>
              + Top up wallet
            </button>
          </>
        )}

        <button type="button" onClick={onPaystack} style={{ ...row, marginTop: enough ? 10 : 0 }}>
          <span style={{ fontSize: 26 }} aria-hidden="true">💳</span>
          <span>
            <span style={{ fontWeight: 700, fontSize: 16 }}>Paystack</span>
            <div style={sub}>{save > 0 ? "Mobile money or card · includes payment fee" : "Mobile money or card"}</div>
          </span>
          <span style={price}>{money(paystackPrice)}</span>
        </button>

        <div style={{ textAlign: "center", fontSize: 13, opacity: 0.65, marginTop: 14 }}>
          {enough && save > 0 ? `Save ${money(save)} on every order by paying from your wallet` : save > 0 ? "Wallet orders are cheaper than Paystack" : "Pay instantly from your wallet, or with Paystack"}
        </div>
      </div>
    </div>
  );
}
