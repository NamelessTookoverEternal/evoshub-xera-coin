import { useEffect, useState } from "react";
import { withBase } from "../lib/basePath";

import { smartFetch } from "../config";

const SESSION_KEY = "evos_store_state";
const NETS = [
  { key: "", label: "All" },
  { key: "MTN", label: "MTN", color: "#ffcc00" },
  { key: "Telecel", label: "Telecel", color: "#e60000" },
  { key: "AirtelTigo", label: "AirtelTigo", color: "#2563eb" },
];
const netColor = (n) => (NETS.find((x) => x.key && String(n || "").toLowerCase().startsWith(x.key.toLowerCase())) || {}).color || "#6b7280";

const STATUS_CONFIG = {
  pending_payment: {
    label: "Confirming Payment",
    color: "#f59e0b",
    bg: "rgba(245,158,11,0.1)",
    border: "rgba(245,158,11,0.3)",
    eta: "If you have already paid, your order will be queued in a moment. If you have not paid yet, complete your payment to continue.",
    icon: "⏳",
  },
  paid: {
    label: "Order Is Being Queued",
    color: "#ffb020",
    bg: "rgba(255,176,32,0.1)",
    border: "rgba(255,176,32,0.3)",
    eta: "Payment confirmed. Your order is being queued for delivery and usually starts within 1-2 minutes.",
    icon: "🕒",
  },
  processing: {
    label: "Processing",
    color: "#5eead4",
    bg: "rgba(94,234,212,0.1)",
    border: "rgba(94,234,212,0.3)",
    eta: "Data bundle is being delivered. Usually arrives within 5-30 minutes.",
    icon: "📡",
  },
  successful: {
    label: "Delivered",
    color: "#22c55e",
    bg: "rgba(34,197,94,0.1)",
    border: "rgba(34,197,94,0.3)",
    eta: "Your data bundle has been delivered successfully.",
    icon: "🎉",
  },
  failed: {
    label: "Failed",
    color: "#ef4444",
    bg: "rgba(239,68,68,0.1)",
    border: "rgba(239,68,68,0.3)",
    eta: "Delivery attempt failed. The system will automatically retry delivery within 24 hours. No action needed.",
    icon: "❌",
  },
};

// "(took 30 min)" - how long this order took from being placed to being delivered.
function tookText(order) {
  const a = new Date(order.created_at).getTime(), b = new Date(order.delivered_at).getTime();
  if (!(b > a)) return "";
  const m = Math.round((b - a) / 60000);
  return m < 1 ? "" : m < 60 ? ` (took ${m} min)` : ` (took ${Math.floor(m / 60)} hr${m % 60 ? ` ${m % 60} min` : ""})`;
}

function formatDate(dateStr) {
  if (!dateStr) return "—";
  const d = new Date(dateStr);
  return d.toLocaleString("en-GH", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

// Read saved store session
function getStoreSession() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (_) {
    return null;
  }
}

export default function ETATrack({ setPage, backTo = "home" }) {
  const [phone, setPhone] = useState("");
  const [mode, setMode] = useState("phone");   // "phone" | "ref"
  const [net, setNet] = useState("");          // "" = all networks
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [searched, setSearched] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);

  // The Orders page can hand over a reference to track ("Track" button on an order card).
  useEffect(() => {
    try {
      const pre = sessionStorage.getItem("evos_track_prefill");
      if (pre) {
        sessionStorage.removeItem("evos_track_prefill");
        const j = JSON.parse(pre);
        if (j?.ref) { setMode("ref"); setPhone(j.ref); setTimeout(() => search(j.ref, "ref"), 0); }
      }
    } catch { /* ignore */ }
    // eslint-disable-next-line
  }, []);

  // Read store session — used to build the correct back label and action
  const storeSession = getStoreSession();
  const hasStoreSession = !!storeSession?.agentId;

  const search = async (valueArg, modeArg, netArg) => {
    setError("");
    setOrders([]);
    setSearched(false);

    const m = modeArg || mode;
    const n = netArg !== undefined ? netArg : net;
    const cleaned = String(valueArg !== undefined ? valueArg : phone).trim();
    if (m === "phone" && cleaned.replace(/\D/g, "").length < 9) {
      setError("Enter a valid phone number");
      return;
    }
    if (m === "ref" && cleaned.length < 6) {
      setError("Enter the full order reference");
      return;
    }

    setLoading(true);
    try {
      const tok = (() => { try { return localStorage.getItem("userToken") || ""; } catch { return ""; } })();
      const qs = (m === "ref" ? `ref=${encodeURIComponent(cleaned)}` : `phone=${encodeURIComponent(cleaned)}`)
        + (n ? `&network=${encodeURIComponent(n)}` : "");
      const res = await smartFetch(`/orders/track?${qs}`, tok ? { headers: { "X-User-Token": tok } } : {});
      const data = await res.json();

      if (!res.ok && data?.detail) {
        setError(typeof data.detail === "string" ? data.detail : "Could not track this order.");
      } else if (data.orders && data.orders.length > 0) {
        // newest first
        setOrders([...data.orders].sort((a, b) => new Date(b.created_at) - new Date(a.created_at)));
      } else {
        setError(m === "ref" ? "No order found with this reference." : `No orders found for this number${n ? ` on ${n}` : ""}.`);
      }
      setSearched(true);
    } catch (e) {
      setError("Network error. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  const handleBack = () => {
    if (hasStoreSession) {
      // Restore exact URL and page — StorePage will read the session and restore step/network
      const { agentId } = storeSession;
      window.history.pushState({}, "", withBase(`/store/${agentId}`));
      setPage("store");
    } else {
      // No store session — fall back to home or whatever backTo says
      setPage(backTo === "store" ? "home" : backTo);
    }
  };

  // Build a meaningful back label
  const backLabel = hasStoreSession
    ? "← Back to Store"
    : backTo === "home"
    ? "← Back to Home"
    : backTo === "dashboard"
    ? "← Back to Dashboard"
    : "← Back";

  return (
    <div style={styles.wrap}>
      <h2 style={styles.title}>Track Your Order</h2>
      <p style={styles.sub}>Track by phone number or order reference, on any network</p>

      {/* BACK + NEED HELP */}
      <div style={styles.topActions}>
        {setPage && (
          <button style={styles.backBtnTop} onClick={handleBack}>
            {backLabel}
          </button>
        )}
        <button
          style={styles.helpBtnTop}
          onClick={() => setChatOpen(!chatOpen)}
        >
          💬 Need Help?
        </button>
      </div>

      {/* SEARCH */}
      <div style={styles.modeRow}>
        {[["phone", "📱 Phone number"], ["ref", "🔖 Reference"]].map(([k, t]) => (
          <button key={k} type="button"
            onClick={() => { setMode(k); setPhone(""); setError(""); setOrders([]); }}
            style={{ ...styles.modeBtn, ...(mode === k ? styles.modeOn : null) }}>{t}</button>
        ))}
      </div>
      <div style={styles.netRow}>
        {NETS.map((n) => (
          <button key={n.key || "all"} type="button"
            onClick={() => { setNet(n.key); if (phone.trim()) search(undefined, undefined, n.key); }}
            style={{ ...styles.netChip, ...(net === n.key ? { background: n.color || "#ffb020", color: n.key === "Telecel" || n.key === "AirtelTigo" ? "#fff" : "#000", borderColor: "transparent" } : null) }}>
            {n.label}
          </button>
        ))}
      </div>
      <div style={styles.searchBox}>
        <input
          type={mode === "phone" ? "tel" : "text"}
          placeholder={mode === "phone" ? "e.g. 0244000000" : "Paste your order reference"}
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && search()}
          style={styles.input}
        />
        <button
          onClick={() => search()}
          disabled={loading}
          style={{ ...styles.searchBtn, opacity: loading ? 0.6 : 1 }}
        >
          {loading ? "..." : "Track"}
        </button>
      </div>

      {/* ERROR */}
      {error && <div style={styles.errorBox}>{error}</div>}

      {/* RESULTS */}
      <div style={styles.results}>
      {orders.map((order, i) => {
        const status = order.status || "processing";
        const cfg = STATUS_CONFIG[status] || STATUS_CONFIG.processing;

        return (
          <div key={i} style={{ ...styles.card, borderTop: `4px solid ${netColor(order.network)}` }}>

            {/* STATUS BADGE */}
            <div style={{
              ...styles.statusBadge,
              background: cfg.bg,
              border: `1px solid ${cfg.border}`,
              color: cfg.color,
            }}>
              <span style={styles.statusIcon}>{cfg.icon}</span>
              <span style={styles.statusLabel}>{cfg.label}</span>
            </div>

            {/* ORDER DETAILS */}
            <div style={styles.detailGrid}>
              <div style={styles.detailRow}>
                <span style={styles.detailLabel}>Network</span>
                <span style={styles.detailVal}>{order.network}</span>
              </div>
              <div style={styles.detailRow}>
                <span style={styles.detailLabel}>Bundle</span>
                <span style={styles.detailVal}>{order.bundle}</span>
              </div>
              <div style={styles.detailRow}>
                <span style={styles.detailLabel}>Amount Paid</span>
                <span style={{ ...styles.detailVal, color: "#ffb020", fontWeight: 800 }}>
                  {order.masked ? "Hidden" : <>GH&#8373; {Number(order.price || 0).toFixed(2)}</>}
                </span>
              </div>
              <div style={styles.detailRow}>
                <span style={styles.detailLabel}>Phone</span>
                <span style={styles.detailVal}>{order.phone_number}</span>
              </div>
              <div style={styles.detailRow}>
                <span style={styles.detailLabel}>Time Placed</span>
                <span style={styles.detailVal}>{formatDate(order.created_at)}</span>
              </div>
              <div style={{ ...styles.detailRow, borderBottom: "none" }}>
                <span style={styles.detailLabel}>Reference</span>
                <span style={{ ...styles.detailVal, fontSize: 11, color: "#8b98ab" }}>
                  {order.evosdata_ref || order.paystack_ref || "—"}
                </span>
              </div>
              {order.masked && (
                <p style={{ fontSize: 11, color: "#8b98ab", margin: "8px 0 0" }}>
                  🔒 Sign in to see the amount and reference of your own orders.
                </p>
              )}
            </div>

            {/* ETA */}
            <div style={{
              ...styles.etaBox,
              background: cfg.bg,
              border: `1px solid ${cfg.border}`,
            }}>
              <p style={{ ...styles.etaText, color: cfg.color }}>
                {status === "successful" && order.delivered_at
                  ? `Delivered at ${formatDate(order.delivered_at)}${tookText(order)}.`
                  : order.eta_text || cfg.eta}
              </p>
            </div>

          </div>
        );
      })}
      </div>

      {/* FLOATING WHATSAPP SUPPORT */}
      <div style={styles.floatWrap}>
        {chatOpen && (
          <div style={styles.chatPopup}>
            <div style={styles.chatHeader}>
              <span>💬 EVOS Support</span>
              <button style={styles.chatClose} onClick={() => setChatOpen(false)}>
                ✕
              </button>
            </div>
            <p style={styles.chatMsg}>
              Hi! Need help with your order? Chat with us on WhatsApp and we'll sort it out quickly. 👇
            </p>
            <button
              style={styles.chatBtn}
              onClick={() => window.open("https://wa.me/233537314125", "_blank")}
            >
              Open WhatsApp Chat
            </button>
          </div>
        )}

        <button
          style={styles.floatBtn}
          onClick={() => setChatOpen(!chatOpen)}
        >
          {chatOpen ? "✕" : "💬"}
        </button>
      </div>
    </div>
  );
}

const styles = {
  results: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))", gap: 14 },
  modeRow: { display: "flex", gap: 8, marginBottom: 10 },
  modeBtn: { flex: 1, padding: "10px 8px", borderRadius: 12, border: "1px solid rgba(255,255,255,0.14)", background: "transparent", color: "#b3bece", fontWeight: 700, fontSize: 13, cursor: "pointer" },
  modeOn: { background: "rgba(255,176,32,0.14)", borderColor: "#ffb020", color: "#ffb020" },
  netRow: { display: "flex", gap: 6, marginBottom: 10, flexWrap: "wrap" },
  netChip: { padding: "7px 14px", borderRadius: 99, border: "1px solid rgba(255,255,255,0.16)", background: "transparent", color: "#e5e7eb", fontWeight: 700, fontSize: 12, cursor: "pointer" },
  wrap: {
    maxWidth: 760,
    margin: "0 auto",
    padding: "24px 18px 80px",
    color: "#e5e7eb",
    fontFamily: "ui-sans-serif, system-ui, Arial",
  },
  title: {
    fontSize: 24,
    fontWeight: 900,
    margin: "0 0 6px",
    textAlign: "center",
  },
  sub: {
    color: "#b3bece",
    fontSize: 13,
    textAlign: "center",
    marginBottom: 16,
  },
  topActions: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    marginBottom: 14,
    gap: 10,
  },
  backBtnTop: {
    background: "none",
    border: "none",
    color: "#ffb020",
    fontSize: 13,
    fontWeight: 700,
    cursor: "pointer",
    padding: 0,
  },
  helpBtnTop: {
    background: "rgba(37,211,102,0.1)",
    border: "1px solid rgba(37,211,102,0.3)",
    color: "#25D366",
    fontSize: 13,
    fontWeight: 700,
    cursor: "pointer",
    padding: "6px 12px",
    borderRadius: 8,
  },
  searchBox: {
    display: "flex",
    gap: 10,
    marginBottom: 16,
  },
  input: {
    flex: 1,
    padding: "13px 14px",
    borderRadius: 12,
    border: "1px solid rgba(255,255,255,0.1)",
    background: "rgba(11,16,23,0.75)",
    color: "white",
    fontSize: 15,
    outline: "none",
  },
  searchBtn: {
    padding: "13px 20px",
    borderRadius: 12,
    border: "none",
    background: "linear-gradient(135deg,#ffb020,#f59300)",
    color: "#000",
    fontWeight: 900,
    fontSize: 14,
    cursor: "pointer",
    flexShrink: 0,
  },
  errorBox: {
    background: "rgba(239,68,68,0.1)",
    border: "1px solid rgba(239,68,68,0.3)",
    color: "#f87171",
    padding: "12px 14px",
    borderRadius: 10,
    fontSize: 13,
    marginBottom: 14,
  },
  card: {
    background: "rgba(22,30,41,0.88)",
    backdropFilter: "blur(16px)",
    WebkitBackdropFilter: "blur(16px)",
    borderRadius: 18,
    padding: "18px 16px",
    border: "1px solid rgba(255,255,255,0.07)",
    marginBottom: 16,
    boxShadow: "0 8px 32px rgba(0,0,0,0.3)",
  },
  statusBadge: {
    display: "flex",
    alignItems: "center",
    gap: 8,
    padding: "10px 14px",
    borderRadius: 10,
    marginBottom: 16,
  },
  statusIcon: { fontSize: 18 },
  statusLabel: { fontWeight: 800, fontSize: 14 },
  detailGrid: {
    background: "rgba(11,16,23,0.5)",
    borderRadius: 12,
    padding: "4px 14px",
    marginBottom: 14,
    border: "1px solid rgba(255,255,255,0.05)",
  },
  detailRow: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    padding: "10px 0",
    borderBottom: "1px solid rgba(255,255,255,0.05)",
  },
  detailLabel: { fontSize: 12, color: "#8b98ab" },
  detailVal: { fontSize: 13, fontWeight: 600, color: "#e5e7eb" },
  etaBox: { padding: "10px 14px", borderRadius: 10 },
  etaText: { fontSize: 12, margin: 0, lineHeight: 1.55, fontWeight: 500 },
  floatWrap: {
    position: "fixed",
    bottom: 24,
    right: 20,
    zIndex: 9999,
    display: "flex",
    flexDirection: "column",
    alignItems: "flex-end",
    gap: 10,
  },
  chatPopup: {
    background: "#161e29",
    border: "1px solid rgba(255,255,255,0.1)",
    borderRadius: 16,
    padding: "16px",
    width: 260,
    boxShadow: "0 8px 32px rgba(0,0,0,0.5)",
  },
  chatHeader: {
    display: "flex",
    justifyContent: "space-between",
    alignItems: "center",
    marginBottom: 10,
    fontWeight: 700,
    fontSize: 14,
    color: "#e5e7eb",
  },
  chatClose: {
    background: "none",
    border: "none",
    color: "#8b98ab",
    cursor: "pointer",
    fontSize: 14,
    padding: "2px 6px",
  },
  chatMsg: {
    fontSize: 13,
    color: "#b3bece",
    lineHeight: 1.55,
    margin: "0 0 14px",
  },
  chatBtn: {
    width: "100%",
    padding: "10px",
    borderRadius: 10,
    border: "none",
    background: "linear-gradient(135deg,#25D366,#128C7E)",
    color: "white",
    fontWeight: 800,
    fontSize: 13,
    cursor: "pointer",
  },
  floatBtn: {
    width: 52,
    height: 52,
    borderRadius: "50%",
    background: "linear-gradient(135deg,#25D366,#128C7E)",
    border: "none",
    color: "white",
    fontSize: 22,
    cursor: "pointer",
    boxShadow: "0 4px 20px rgba(37,211,102,0.5)",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
  },
};
