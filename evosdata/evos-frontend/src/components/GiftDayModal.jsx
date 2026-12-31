import { useEffect, useState } from "react";
import { userApi } from "../lib/userApi";
import { COMMUNITY_URL } from "../lib/community";

// Free gift day: enter the code from the channel, see the gift, and if it is data pick the number to receive it.
// The server decides everything (account, 2 purchases today, one win per day, random gift); this only shows it.
const NETS = { MTN: "MTN", AIRTELTIGO: "AirtelTigo", TELECEL: "Telecel" };
const clean = (v) => v.replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 7);

export default function GiftDayModal({ user, info, onClose, onChanged, guest = false, onLogin }) {
  const [view, setView] = useState("main");     // "main" | "steps"
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [win, setWin] = useState(null);        // { kind, amount, code_id, needs_number, networks }
  const [done, setDone] = useState(null);      // data sent
  const [phone, setPhone] = useState("");
  const [network, setNetwork] = useState("");

  // a data gift won earlier and not yet sent: go straight to picking the number
  useEffect(() => {
    const p = info?.pending_data;
    if (p && !win) setWin({ kind: "DATA", amount: p.gb, code_id: p.code_id, needs_number: true, networks: p.networks });
  }, [info?.pending_data]); // eslint-disable-line react-hooks/exhaustive-deps

  const need = Math.max(0, (info?.needed || 2) - (info?.purchases || 0));
  const submit = async () => {
    setErr(""); setBusy(true);
    const r = await userApi(user, "/gift-day/redeem", { method: "POST", body: { user_id: user.id, code } });
    setBusy(false);
    if (r.ok && r.data.status === "won") { setWin(r.data); onChanged?.(); return; }
    setErr(typeof r.data?.detail === "string" ? r.data.detail : r.needsLogin ? "Please sign in again." : "Could not check the code. Try again.");
  };
  const send = async () => {
    setErr(""); setBusy(true);
    const r = await userApi(user, "/gift-day/claim-data", {
      method: "POST", body: { user_id: user.id, code_id: win.code_id, phone: phone.replace(/[\s\-()]/g, ""), network },
    });
    setBusy(false);
    if (r.ok && r.data.status === "claimed") { setDone(r.data); onChanged?.(); return; }
    setErr(typeof r.data?.detail === "string" ? r.data.detail : "Could not send it. Try again.");
  };

  const nets = win?.networks || {};
  const phoneOk = /^\d{9,15}$/.test(phone.replace(/[\s\-()]/g, ""));
  const wonLine = win && (win.kind === "DATA" ? `${win.amount}GB data` : win.kind === "XERA" ? `${win.amount} XERA` : `GH₵ ${Number(win.amount).toFixed(2)} in your wallet`);

  return (
    <div style={s.scrim} onClick={onClose}>
      <div style={s.box} role="dialog" aria-label="Free gift code" onClick={(e) => e.stopPropagation()}>
        <div style={s.head}><b>Free gift code</b><button style={s.x} onClick={onClose} aria-label="Close">✕</button></div>

        {view === "steps" ? (
          <div>
            <button style={s.back} onClick={() => setView("main")}>‹ Back</button>
            <div style={s.stepsTitle}>How to get free data</div>
            <div style={s.sub}>Follow these steps on a Free Data Day:</div>
            {[
              ["Log in or create an account", ""],
              [`Buy data ${info?.needed || 2} times today`, "Paid orders needed to qualify"],
              ["Join the official community", "The gift code is posted there"],
              ["Copy the code and paste it", "Paste it in the Free Data window"],
            ].map(([t, d], i) => (
              <div key={i} style={s.step}>
                <span style={s.stepN}>{i + 1}</span>
                <div style={{ textAlign: "left" }}><div style={{ fontSize: 14 }}>{t}</div>{d && <div style={s.stepD}>{d}</div>}</div>
              </div>
            ))}
            <button style={s.btn} onClick={() => window.open(COMMUNITY_URL, "_blank", "noopener")}>Join community</button>
            <button style={s.btn2} onClick={() => setView("main")}>Got it</button>
          </div>
        ) : done ? (
          <div style={s.ok}>
            <div style={s.big}>✅ {done.gb}GB is on its way</div>
            <div style={s.sub}>To {done.phone} ({NETS[done.network] || done.network}).</div>
            {done.delivery === "queued" && <div style={s.sub}>It is queued and will be delivered shortly.</div>}
            <button style={s.btn} onClick={onClose}>Done</button>
          </div>
        ) : win ? (
          <div style={s.ok}>
            <div style={s.big}>🎉 You won {wonLine}</div>
            {win.kind === "DATA" ? (
              <>
                <div style={s.sub}>Pick the number to receive it and its network.</div>
                <input style={s.input} inputMode="tel" placeholder="e.g. 0241234567" value={phone} onChange={(e) => setPhone(e.target.value)} />
                <div style={s.row}>
                  {Object.keys(NETS).map((k) => {
                    const n = nets[k] || { available: false };
                    return <button key={k} disabled={!n.available} onClick={() => setNetwork(k)}
                      style={{ ...s.net, ...(network === k ? s.netOn : {}), opacity: n.available ? 1 : 0.4 }}>{NETS[k]}</button>;
                  })}
                </div>
                {err && <div style={s.err}>{err}</div>}
                <button style={s.btn} disabled={busy || !phoneOk || !network} onClick={send}>{busy ? "Sending…" : `Send my ${win.amount}GB`}</button>
                <div style={s.sub}>You have 7 days to pick the number.</div>
              </>
            ) : (
              <>
                <div style={s.sub}>{win.payout === "paid" ? "Added to your account." : win.kind === "XERA" ? "It is added as soon as your XERA wallet is active." : "It is being added to your account."}</div>
                <button style={s.btn} onClick={onClose}>Done</button>
              </>
            )}
          </div>
        ) : (
          <div>
            {!win && <button style={s.how} onClick={() => setView("steps")}>ⓘ How to get free data</button>}
            {info?.won_today ? (
              <div style={s.sub}>You already won a gift today. See you on the next gift day.</div>
            ) : info?.gifts_finished ? (
              <div style={s.sub}>Today's gifts are finished. Come back on the next gift day.</div>
            ) : (
              <>
                <div style={s.sub}>Buy data {info?.needed || 2} times today to qualify, then enter the code from our channel.</div>
                {!guest && <div style={s.prog}>Your purchases today: <b>{info?.purchases || 0} of {info?.needed || 2}</b>{need > 0 ? ` · ${need} more to go` : " ✓"}</div>}
                {guest ? (
                  <>
                    <div style={s.sub}>Log in or create an account first. Your purchases are counted once you are signed in.</div>
                    <button style={s.btn} onClick={onLogin}>Log in / Create account</button>
                    <button style={s.btn2} onClick={() => window.open(COMMUNITY_URL, "_blank", "noopener")}>Join community</button>
                  </>
                ) : (
                  <>
                    <input style={{ ...s.input, letterSpacing: 4, textAlign: "center", fontSize: 18 }} placeholder="CODE" value={code}
                      onChange={(e) => setCode(clean(e.target.value))} autoCapitalize="characters" autoComplete="off" />
                    {err && <div style={s.err}>{err}</div>}
                    <button style={s.btn} disabled={busy || code.length !== 7} onClick={submit}>{busy ? "Checking…" : "Claim my gift"}</button>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

const s = {
  scrim: { position: "fixed", inset: 0, zIndex: 9100, background: "rgba(5,8,12,.6)", display: "flex", alignItems: "center", justifyContent: "center", padding: 16 },
  box: { width: "100%", maxWidth: 380, background: "#0f1722", color: "#e5e7eb", border: "1px solid rgba(255,255,255,.12)", borderRadius: 18, padding: 18, boxShadow: "0 24px 60px rgba(0,0,0,.6)" },
  head: { display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12, fontSize: 16 },
  x: { background: "none", border: 0, color: "#9fb0c6", fontSize: 16, cursor: "pointer" },
  sub: { fontSize: 13, color: "#9fb0c6", lineHeight: 1.5, margin: "6px 0" },
  prog: { fontSize: 13, margin: "8px 0 12px" },
  input: { width: "100%", boxSizing: "border-box", padding: 12, borderRadius: 10, border: "1px solid #2a3b60", background: "#0b1220", color: "#fff", fontSize: 16, margin: "6px 0" },
  btn: { width: "100%", marginTop: 10, padding: 12, borderRadius: 10, border: 0, background: "#22c55e", color: "#04210f", fontWeight: 800, fontSize: 15, cursor: "pointer" },
  ok: { textAlign: "center" },
  how: { background: "none", border: 0, color: "#4ade80", fontSize: 13, fontWeight: 700, textDecoration: "underline", cursor: "pointer", padding: 0, marginBottom: 6 },
  back: { background: "none", border: 0, color: "#9fb0c6", fontSize: 12, cursor: "pointer", padding: 0, marginBottom: 6 },
  stepsTitle: { fontSize: 18, fontWeight: 800, margin: "2px 0 4px" },
  step: { display: "flex", gap: 11, alignItems: "flex-start", margin: "11px 0" },
  stepN: { flex: "none", width: 26, height: 26, borderRadius: "50%", background: "#22c55e", color: "#04210f", fontWeight: 900, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13 },
  stepD: { fontSize: 12, color: "#9fb0c6", marginTop: 1 },
  btn2: { width: "100%", marginTop: 8, padding: 12, borderRadius: 10, border: 0, background: "rgba(255,255,255,.08)", color: "#fff", fontWeight: 700, fontSize: 14, cursor: "pointer" },
  big: { fontSize: 18, fontWeight: 800, color: "#6ee7a0", margin: "4px 0 8px" },
  err: { color: "#ff8a8a", fontSize: 13, margin: "6px 0" },
  row: { display: "flex", gap: 8, justifyContent: "center", margin: "8px 0" },
  net: { padding: "8px 12px", borderRadius: 10, border: "1px solid #2a3b60", background: "#1a2640", color: "#fff", fontWeight: 700, cursor: "pointer" },
  netOn: { background: "#2563eb", borderColor: "#2563eb" },
};
