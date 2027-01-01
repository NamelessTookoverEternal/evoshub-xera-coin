import { useEffect, useState } from "react";
import { clearEvosdataSession } from "../lib/hubSession";

import { smartFetch } from "../config";

// What an agent can do, grouped by the job they are doing. Every page key already exists in App.jsx.
const ACTION_GROUPS = [
    {
        title: "Sell",
        items: [
            { label: "Buy data",       desc: "Bundles at your agent price", page: "agent-buy-data" },
            { label: "Buy AFA",        desc: "AFA registrations",           page: "agent-buy-afa" },
            { label: "Result checkers", desc: "WAEC and other checkers",    page: "agent-buy-checker" },
        ],
    },
    {
        title: "Money",
        items: [
            { label: "Add money", desc: "Top up your agent wallet", page: "agent-deposit" },
            { label: "Withdraw",  desc: "Send to your MoMo",        page: "agent-withdraw" },
        ],
    },
    {
        title: "Your store",
        items: [
            { label: "Store settings",   desc: "Link, name and logo",         page: "agent-store-settings" },
            { label: "Data prices",      desc: "Set your bundle markups",     page: "agent-pricing" },
            { label: "Checker prices",   desc: "Set your checker markups",    page: "agent-checker-pricing" },
        ],
    },
];

const money = (n) => Number(n || 0).toLocaleString("en-GH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const when = (iso) => {
    if (!iso) return "";
    try {
        return new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true });
    } catch { return ""; }
};

export default function AgentDashboard({ user, setPage, onCustomerView }) {
    const [loading, setLoading]             = useState(true);
    const [error, setError]                 = useState("");
    const [reloadTick, setReloadTick]       = useState(0);
    const [stats, setStats]                 = useState({
        wallet_balance: 0, total_sales: 0, total_profit: 0,
        total_orders: 0, transactions: [],
    });
    // FIX: read token from user prop first (available immediately after login),
    // fall back to storage for page refreshes where user is rehydrated from storage
    const getToken = () =>
        user?.agent_token
        || sessionStorage.getItem("agentToken")
        || localStorage.getItem("agentToken")
        || "";

    const agentHeaders = () => ({
        "Content-Type": "application/json",
        "X-Agent-Token": getToken(),
    });

    useEffect(() => {
        if (!user) { setPage("login"); return; }
        if (user.role !== "agent" || user.agent_status !== "approved") {
            setPage("dashboard");
        }
    }, [user, setPage]);

    useEffect(() => {
        if (!user?.id) return;

        // FIX: also persist token to storage here so page refreshes work
        if (user.agent_token) {
            sessionStorage.setItem("agentToken", user.agent_token);
            localStorage.setItem("agentToken", user.agent_token);
        }

        const loadDashboard = async () => {
            try {
                setLoading(true);
                setError("");
                const headers = agentHeaders();
                const [dashRes, txRes] = await Promise.all([
                    smartFetch(`/agent/dashboard/${user.id}`, { headers }),
                    smartFetch(`/agent/transactions/${user.id}`, { headers }),
                ]);

                // FIX: if any request is 403, token is missing — send back to login
                if (dashRes.status === 403 || txRes.status === 403) {
                    sessionStorage.removeItem("agentToken");
                    localStorage.removeItem("agentToken");
                    setPage("login");
                    return;
                }

                const data   = await dashRes.json();
                const txData = await txRes.json();

                setStats({
                    wallet_balance: Number(data.wallet_balance  || 0),
                    total_sales:    Number(data.total_sales     || 0),
                    total_profit:   Number(data.total_profit    || 0),
                    total_orders:   Number(data.total_orders    || 0),
                    transactions:   txData.transactions || [],
                });
            } catch (err) {
                console.log(err);
                setError("We could not load your dashboard. Check your connection and try again.");
            } finally {
                setLoading(false);
            }
        };

        loadDashboard();
    }, [user, reloadTick]);

    const logout = () => {
        clearEvosdataSession();
        setPage("login");
    };

    const txs = stats.transactions.slice(0, 10);

    return (
        <div className="ad">
            <style>{CSS}</style>

            <header className="ad-top">
                <div className="ad-who">
                    <div className="ad-name">@{user?.username}</div>
                    <span className="ad-pill">Active agent</span>
                </div>
                <div className="ad-top-actions">
                    <button className="ad-ghost" onClick={() => setReloadTick((t) => t + 1)} disabled={loading}>
                        {loading ? "Loading" : "Refresh"}
                    </button>
                    <button className="ad-ghost" onClick={() => (onCustomerView ? onCustomerView() : setPage("dashboard"))}>Customer view</button>
                    <button className="ad-ghost ad-danger" onClick={logout}>Sign out</button>
                </div>
            </header>

            {error && (
                <div className="ad-error" role="alert">
                    <span>{error}</span>
                    <button className="ad-ghost" onClick={() => setReloadTick((t) => t + 1)}>Try again</button>
                </div>
            )}

            <div className="ad-grid">
                <div className="ad-col">
                    {/* The balance: a till slip. Gold on top, the two money actions below the tear line. */}
                    <section className="ad-slip" aria-label="Wallet balance">
                        <div className="ad-slip-top">
                            <div className="ad-slip-label">Wallet balance</div>
                            {loading
                                ? <div className="ad-skel ad-skel-big" />
                                : <div className="ad-balance"><span className="ad-cur">GH₵</span>{error ? "--" : money(stats.wallet_balance)}</div>}
                        </div>
                        <div className="ad-slip-bottom">
                            <button className="ad-btn ad-btn-ink" onClick={() => setPage("agent-buy-data")}>Buy data</button>
                            <button className="ad-btn ad-btn-line" onClick={() => setPage("agent-withdraw")}>Withdraw</button>
                        </div>
                    </section>

                    <section className="ad-figures" aria-label="Your totals">
                        <div className="ad-fig">
                            <div className="ad-fig-val ad-mint">{loading || error ? "--" : `GH₵ ${money(stats.total_profit)}`}</div>
                            <div className="ad-fig-label">Total profit</div>
                        </div>
                        <div className="ad-fig">
                            <div className="ad-fig-val">{loading || error ? "--" : stats.total_orders.toLocaleString()}</div>
                            <div className="ad-fig-label">Total orders</div>
                        </div>
                        <div className="ad-fig">
                            <div className="ad-fig-val">{loading || error ? "--" : stats.total_sales.toLocaleString()}</div>
                            <div className="ad-fig-label">Total sales</div>
                        </div>
                    </section>

                    <nav className="ad-actions" aria-label="Agent tools">
                        {ACTION_GROUPS.map((g) => (
                            <div key={g.title} className="ad-group">
                                <h2 className="ad-h">{g.title}</h2>
                                <div className="ad-rows">
                                    {g.items.map((a) => (
                                        <button key={a.page} className="ad-row" onClick={() => setPage(a.page)}>
                                            <span className="ad-row-text">
                                                <span className="ad-row-label">{a.label}</span>
                                                <span className="ad-row-desc">{a.desc}</span>
                                            </span>
                                            <svg className="ad-chev" width="8" height="14" viewBox="0 0 8 14" aria-hidden="true">
                                                <path d="M1 1l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                                            </svg>
                                        </button>
                                    ))}
                                </div>
                            </div>
                        ))}
                    </nav>
                </div>

                <section className="ad-col ad-ledger" aria-label="Recent activity">
                    <div className="ad-ledger-head">
                        <h2 className="ad-h">Recent activity</h2>
                        {!loading && !error && txs.length > 0 && <span className="ad-count">Latest {txs.length} of {stats.transactions.length}</span>}
                    </div>

                    {loading ? (
                        <div>
                            {[0, 1, 2, 3].map((i) => <div key={i} className="ad-skel ad-skel-row" />)}
                        </div>
                    ) : error ? null : txs.length === 0 ? (
                        <div className="ad-empty">
                            <div className="ad-empty-title">Nothing here yet</div>
                            <p>Your deposits, purchases, commission and withdrawals show up here. Share your store link to get your first sale.</p>
                            <button className="ad-btn ad-btn-gold" onClick={() => setPage("agent-store-settings")}>Open store settings</button>
                        </div>
                    ) : (
                        <ul className="ad-list">
                            {txs.map((tx, i) => {
                                const isCredit = tx.type === "credit";
                                const kind = txKind(tx);
                                return (
                                    <li key={tx.id ?? i} className={`ad-tx ${isCredit ? "ad-in" : "ad-out"}`}>
                                        <div className="ad-tx-main">
                                            <div className="ad-tx-type">{TX_LABEL[kind]}</div>
                                            <div className="ad-tx-meta">
                                                {when(tx.created_at)}{tx.created_at && tx.reference ? "  " : ""}<span className="ad-ref">{tx.reference || ""}</span>
                                            </div>
                                        </div>
                                        <div className="ad-tx-amt">
                                            {isCredit ? "+" : "-"}GH₵ {money(Math.abs(Number(tx.amount || 0)))}
                                        </div>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </section>
            </div>
        </div>
    );
}

// All styling lives here so it can use real CSS (the notched slip, focus rings, the two-column layout).
// What a wallet line really is. Credits tied to a customer order are store commission, a "-REFUND" reference is a refund,
// and any other credit is money the agent put in. Debits are purchases from the wallet.
const TX_LABEL = { deposit: "Deposit", debit: "Debit", commission: "Commission earned", withdrawal: "Withdrawal", refund: "Refund" };
function txKind(tx) {
    if (tx.type === "withdrawal") return "withdrawal";
    if (tx.type === "debit") return "debit";
    if (String(tx.reference || "").toUpperCase().endsWith("-REFUND")) return "refund";
    return tx.order_id ? "commission" : "deposit";
}

const CSS = `
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700;12..96,800&display=swap');

.ad {
  --ink: #0c1118; --panel: #141b26; --panel-2: #19222f; --line: #263042;
  --text: #eef2f7; --muted: #8b98ab; --gold: #ffb020; --gold-ink: #1a1205;
  --mint: #3ddc97; --coral: #ff7a59;
  --display: "Bricolage Grotesque", ui-sans-serif, system-ui, Arial, sans-serif;
  color: var(--text);
  font-family: ui-sans-serif, system-ui, Arial, sans-serif;
  max-width: 1040px; margin: 0 auto; padding: 14px 16px 72px;
}
.ad *, .ad *::before, .ad *::after { box-sizing: border-box; }
.ad button { font-family: inherit; }
.ad button:focus-visible { outline: 2px solid var(--gold); outline-offset: 2px; }

/* top bar */
.ad-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 6px 0 18px; }
.ad-who { display: flex; align-items: center; gap: 10px; min-width: 0; }
.ad-name { font-family: var(--display); font-weight: 800; font-size: 22px; letter-spacing: -0.01em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ad-pill { font-size: 12px; font-weight: 700; color: var(--mint); background: rgba(61,220,151,.12); border-radius: 99px; padding: 4px 10px; white-space: nowrap; }
.ad-top-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.ad-ghost { border: 1px solid var(--line); background: transparent; color: #c5cfdc; border-radius: 10px; padding: 8px 12px; font-size: 13px; font-weight: 600; cursor: pointer; transition: background .15s, border-color .15s; }
.ad-ghost:hover:not(:disabled) { background: var(--panel-2); border-color: #34425a; }
.ad-ghost:disabled { opacity: .6; cursor: default; }
.ad-danger { color: var(--coral); }

.ad-error { display: flex; align-items: center; justify-content: space-between; gap: 12px; background: rgba(255,122,89,.1); border: 1px solid rgba(255,122,89,.35); color: #ffb199; border-radius: 12px; padding: 12px 14px; font-size: 14px; margin-bottom: 16px; }

/* layout: one column on a phone, two from tablet up */
.ad-grid { display: grid; grid-template-columns: 1fr; gap: 26px; }
.ad-col { min-width: 0; }
@media (min-width: 920px) {
  .ad-grid { grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr); gap: 36px; align-items: start; }
  .ad-ledger { position: sticky; top: 14px; }
}

/* the till slip */
.ad-slip { --cut: 84px; background: var(--gold); color: var(--gold-ink); border-radius: 22px; position: relative;
  -webkit-mask: radial-gradient(circle 11px at 0 calc(100% - var(--cut)), transparent 98%, #000) left / 51% 100% no-repeat,
                radial-gradient(circle 11px at 100% calc(100% - var(--cut)), transparent 98%, #000) right / 51% 100% no-repeat;
          mask: radial-gradient(circle 11px at 0 calc(100% - var(--cut)), transparent 98%, #000) left / 51% 100% no-repeat,
                radial-gradient(circle 11px at 100% calc(100% - var(--cut)), transparent 98%, #000) right / 51% 100% no-repeat; }
.ad-slip-top { padding: 22px 22px 24px; }
.ad-slip-label { font-size: 14px; font-weight: 700; opacity: .75; margin-bottom: 6px; }
.ad-balance { font-family: var(--display); font-weight: 800; font-size: clamp(38px, 11vw, 56px); line-height: 1; letter-spacing: -0.03em; font-variant-numeric: tabular-nums; }
.ad-cur { font-size: .42em; font-weight: 700; letter-spacing: 0; margin-right: 8px; opacity: .8; }
.ad-slip-bottom { height: var(--cut); padding: 0 18px; display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-items: center; margin: 0; position: relative; }
.ad-slip-bottom::before { content: ""; position: absolute; left: 16px; right: 16px; top: 0; border-top: 2px dashed rgba(26,18,5,.28); }
.ad-btn { border-radius: 12px; padding: 13px 14px; font-size: 15px; font-weight: 800; cursor: pointer; border: 2px solid transparent; transition: transform .12s, background .15s; }
.ad-btn:active { transform: translateY(1px); }
.ad-btn-ink  { background: var(--gold-ink); color: var(--gold); }
.ad-btn-line { background: transparent; color: var(--gold-ink); border-color: var(--gold-ink); }
.ad-btn-gold { background: var(--gold); color: var(--gold-ink); }
.ad-slip .ad-btn:focus-visible { outline-color: var(--gold-ink); }

/* totals: one strip, not three cards */
.ad-figures { display: grid; grid-template-columns: 1.4fr 1fr 1fr; margin: 18px 0 8px; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); }
.ad-fig { padding: 14px 12px 14px 0; min-width: 0; }
.ad-fig + .ad-fig { padding-left: 14px; border-left: 1px solid var(--line); }
.ad-fig-val { font-family: var(--display); font-weight: 700; font-size: 19px; font-variant-numeric: tabular-nums; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ad-fig-label { font-size: 12px; color: var(--muted); margin-top: 3px; }
.ad-mint { color: var(--mint); }

/* tools */
.ad-group { margin-top: 24px; }
.ad-h { font-family: var(--display); font-size: 17px; font-weight: 700; margin: 0 0 8px; letter-spacing: -0.01em; }
.ad-rows { background: var(--panel); border-radius: 16px; overflow: hidden; }
.ad-row { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 12px; text-align: left; padding: 15px 16px; min-height: 58px; background: transparent; border: 0; color: inherit; cursor: pointer; transition: background .15s; }
.ad-row + .ad-row { border-top: 1px solid var(--line); }
.ad-row:hover { background: var(--panel-2); }
.ad-row-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.ad-row-label { font-weight: 700; font-size: 15px; }
.ad-row-desc { font-size: 13px; color: var(--muted); }
.ad-chev { color: #5a6980; flex-shrink: 0; }
.ad-row:hover .ad-chev { color: var(--gold); }

/* activity ledger */
.ad-ledger-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 8px; }
.ad-ledger-head .ad-h { margin: 0; }
.ad-count { font-size: 12px; color: var(--muted); }
.ad-list { list-style: none; margin: 0; padding: 0; background: var(--panel); border-radius: 16px; overflow: hidden; }
.ad-tx { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 14px 16px 14px 14px; border-left: 4px solid transparent; }
.ad-tx + .ad-tx { border-top: 1px solid var(--line); }
.ad-in  { border-left-color: var(--mint); }
.ad-out { border-left-color: var(--coral); }
.ad-tx-main { min-width: 0; }
.ad-tx-type { font-weight: 700; font-size: 15px; }
.ad-tx-meta { font-size: 12px; color: var(--muted); margin-top: 3px; display: flex; gap: 8px; flex-wrap: wrap; }
.ad-ref { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 150px; opacity: .8; }
.ad-tx-amt { font-family: var(--display); font-weight: 700; font-size: 16px; font-variant-numeric: tabular-nums; flex-shrink: 0; }
.ad-in .ad-tx-amt { color: var(--mint); }
.ad-out .ad-tx-amt { color: var(--coral); }
.ad-empty { background: var(--panel); border-radius: 16px; padding: 28px 22px; }
.ad-empty-title { font-family: var(--display); font-weight: 700; font-size: 18px; margin-bottom: 6px; }
.ad-empty p { color: var(--muted); font-size: 14px; line-height: 1.5; margin: 0 0 16px; max-width: 34ch; }

/* loading placeholders */
.ad-skel { background: linear-gradient(90deg, rgba(255,255,255,.05), rgba(255,255,255,.1), rgba(255,255,255,.05)); background-size: 200% 100%; animation: ad-shimmer 1.4s linear infinite; border-radius: 10px; }
.ad-slip .ad-skel { background: linear-gradient(90deg, rgba(26,18,5,.1), rgba(26,18,5,.2), rgba(26,18,5,.1)); background-size: 200% 100%; }
.ad-skel-big { height: 52px; width: 70%; }
.ad-skel-row { height: 62px; margin-bottom: 8px; border-radius: 14px; }
@keyframes ad-shimmer { to { background-position: -200% 0; } }
@media (prefers-reduced-motion: reduce) { .ad-skel { animation: none; } .ad-btn, .ad-row, .ad-ghost { transition: none; } }

@media (max-width: 380px) {
  .ad { padding-left: 12px; padding-right: 12px; }
  .ad-fig-val { font-size: 16px; }
}
`;
