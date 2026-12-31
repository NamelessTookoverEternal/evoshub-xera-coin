import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getOrders } from "../api";
import { userApi } from "../lib/userApi";
import { COMMUNITY_URL } from "../lib/community";
import GiftDayModal from "./GiftDayModal";
import { smartFetch } from "../config";
import { IS_HUB_MOUNT } from "../lib/basePath";

// ONE floating bell for the whole app. Everything that used to pop up (spin, community, XERA, install,
// delivered orders) lands here instead, and the red number is how many are new.
const XERA_URL = IS_HUB_MOUNT ? "/xera" : "https://evoshub.xyz/xera";
const READ_KEY = "evosNcRead";
const MUTE_KEY = "evosNcMute";
const POS_KEY = "evosNcPos";
const GONE_KEY = "evosNcDeleted";
const HIDE_ON = new Set(["store", "login", "register", "forgot-password"]);

const ls = {
  get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
};
const readSet = () => { try { return new Set(JSON.parse(ls.get(READ_KEY) || "[]")); } catch { return new Set(); } };
const saveSet = (s) => ls.set(READ_KEY, JSON.stringify([...s].slice(-300)));
const goneSet = () => { try { return new Set(JSON.parse(ls.get(GONE_KEY) || "[]")); } catch { return new Set(); } };
const saveGone = (s) => ls.set(GONE_KEY, JSON.stringify([...s].slice(-500)));
const money = (n) => `GH₵ ${Number(n || 0).toFixed(2)}`;
const ago = (iso) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} d ago`;
};

let ctx = null;
function chime() {
  if (ls.get(MUTE_KEY) === "1") return;
  try {
    ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
    if (ctx.state === "suspended") ctx.resume();
    const t0 = ctx.currentTime;
    [[880, 0], [1318, 0.14]].forEach(([f, d]) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.type = "sine"; o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t0 + d);
      g.gain.exponentialRampToValueAtTime(0.25, t0 + d + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.35);
      o.connect(g).connect(ctx.destination);
      o.start(t0 + d); o.stop(t0 + d + 0.4);
    });
  } catch { /* sound is optional */ }
}

// The FREE DATA tab (public/free-data-tab.js) sends people here as /evosdata?freedata=1, or fires "evos:free-data" when they
// are already inside EVOS Data. Remember the wish for this tab so it survives the sign-in and the first redirect.
const FD_KEY = "evosFreeDataIntent";
try { if (/[?&]freedata=1\b/.test(window.location.search)) sessionStorage.setItem(FD_KEY, "1"); } catch { /* ignore */ }
const fdWanted = () => { try { return sessionStorage.getItem(FD_KEY) === "1"; } catch { return false; } };
const fdClear = () => { try { sessionStorage.removeItem(FD_KEY); } catch { /* ignore */ } };

export default function NotificationCenter({ user, page, setPage, inst }) {
  const [open, setOpen] = useState(false);
  const [orders, setOrders] = useState([]);
  const [canSpin, setCanSpin] = useState(false);
  const [gift, setGift] = useState(null);            // /gift-day/status, only filled on a gift day with codes
  const [giftOpen, setGiftOpen] = useState(false);
  const [guestGift, setGuestGift] = useState(null);   // signed-out visitors: { needed } from /gift-day/public
  const [joined, setJoined] = useState(() => ls.get("evosCommunityJoined") === "1");
  const [read, setRead] = useState(readSet);
  const [gone, setGone] = useState(goneSet);   // notifications this user deleted (remembered on this device)
  const [muted, setMuted] = useState(() => ls.get(MUTE_KEY) === "1");
  const seenOrders = useRef(null);
  // draggable bell: position {x,y} in px (top-left of the 56px bell), remembered on this device
  const SIZE = 56;
  const clampPos = (x, y) => ({ x: Math.min(Math.max(4, x), window.innerWidth - SIZE - 4), y: Math.min(Math.max(4, y), window.innerHeight - SIZE - 4) });
  const [pos, setPos] = useState(() => { try { const p = JSON.parse(ls.get(POS_KEY) || "null"); return p && isFinite(p.x) && isFinite(p.y) ? p : null; } catch { return null; } });
  const drag = useRef(null);
  const justDragged = useRef(false);
  useEffect(() => {
    const fix = () => setPos((p) => (p ? clampPos(p.x, p.y) : p));
    window.addEventListener("resize", fix);
    return () => window.removeEventListener("resize", fix);
  }, []);
  const onDown = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    drag.current = { px: e.clientX, py: e.clientY, x: r.left, y: r.top, moved: false };
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ }
  };
  const onMove = (e) => {
    const d = drag.current; if (!d) return;
    const dx = e.clientX - d.px, dy = e.clientY - d.py;
    if (!d.moved && Math.hypot(dx, dy) < 6) return;
    d.moved = true;
    setPos(clampPos(d.x + dx, d.y + dy));
  };
  const onUp = () => {
    const d = drag.current; drag.current = null;
    if (d?.moved) { justDragged.current = true; setTimeout(() => { justDragged.current = false; }, 0); setPos((p) => { if (p) ls.set(POS_KEY, JSON.stringify(p)); return p; }); }
  };

  const userId = (() => {
    try { return user?.id || localStorage.getItem("user_id") || JSON.parse(localStorage.getItem("user") || "{}")?.id || null; }
    catch { return user?.id || null; }
  })();

  // delivered / failed orders (polled while the page is visible)
  const loadOrders = useCallback(async () => {
    if (!userId) { setOrders([]); return; }
    try {
      const res = await getOrders(userId);
      const list = Array.isArray(res?.data?.orders) ? res.data.orders : [];
      const recent = list.filter((o) => ["successful", "failed"].includes(o.status) && Date.now() - new Date(o.created_at).getTime() < 3 * 864e5);
      const ids = new Set(recent.filter((o) => o.status === "successful").map((o) => o.id));
      if (seenOrders.current) { for (const id of ids) if (!seenOrders.current.has(id)) { chime(); break; } }
      seenOrders.current = ids;
      setOrders(recent);
    } catch { /* try again next tick */ }
  }, [userId]);

  useEffect(() => {
    loadOrders();
    const t = setInterval(() => { if (document.visibilityState === "visible") loadOrders(); }, 45000);
    return () => clearInterval(t);
  }, [loadOrders]);

  // free spin
  useEffect(() => {
    if (!user?.id || !user?.user_token) { setCanSpin(false); return; }
    let live = true;
    userApi(user, `/spin/status?user_id=${user.id}`).then((r) => { if (live) setCanSpin(!!(r.ok && (r.data.can_spin || r.data.pending_prize))); });
    return () => { live = false; };
  }, [user?.id, user?.user_token]);

  // free gift day: the "Free data" notice shows only on a gift day that has codes (the server decides)
  const loadGift = useCallback(async () => {
    if (!user?.id || !user?.user_token) { setGift(null); return; }
    const r = await userApi(user, `/gift-day/status?user_id=${user.id}`);
    const g = r.ok && (r.data.active || r.data.pending_data) ? r.data : null;
    setGift(g);
    if (!g && fdWanted()) fdClear();   // signed in, but no gift day to open
  }, [user?.id, user?.user_token]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    loadGift();
    const t = setInterval(() => { if (document.visibilityState === "visible") loadGift(); }, 60000);
    return () => clearInterval(t);
  }, [loadGift]);

  // let any code open the panel (the old "evos:community" trigger now opens the bell)
  useEffect(() => {
    const fn = () => setOpen(true);
    window.addEventListener("evos:community", fn);
    return () => window.removeEventListener("evos:community", fn);
  }, []);

  // FREE DATA tab: open the code window. Signed out -> the same window in guest mode (steps + log in), never a redirect.
  const [fdTick, setFdTick] = useState(0);
  useEffect(() => {
    const fn = () => {
      try { sessionStorage.setItem(FD_KEY, "1"); } catch { /* ignore */ }
      setFdTick((n) => n + 1);
    };
    window.addEventListener("evos:free-data", fn);
    return () => window.removeEventListener("evos:free-data", fn);
  }, []);
  useEffect(() => {
    if (!fdWanted()) return;
    if (user?.id && user?.user_token) {
      if (gift) { fdClear(); setGiftOpen(true); }
      return;
    }
    // guest: only open on a real gift day; the server says how many purchases it takes
    let live = true;
    (async () => {
      try {
        const res = await smartFetch("/gift-day/public");
        const d = res.ok ? await res.json() : null;
        if (!live) return;
        fdClear();
        if (d?.active) { setGuestGift({ needed: Number(d.needed) > 0 ? Number(d.needed) : 2, purchases: 0 }); setGiftOpen(true); }
      } catch { fdClear(); }
    })();
    return () => { live = false; };
  }, [gift, fdTick, user?.id, user?.user_token]);

  const today = new Date().toISOString().slice(0, 10);
  const items = useMemo(() => {
    const out = [];
    orders.forEach((o) => {
      const ok = o.status === "successful";
      out.push({
        id: `order-${o.id}-${o.status}`, at: o.delivered_at || o.created_at, ico: ok ? "✅" : "⚠️",
        title: ok ? "Data delivered" : "Delivery failed",
        lines: [`${o.network || ""} ${o.bundle || ""} → ${o.phone_number || ""}`, `${money(o.price)} · Ref ${o.evosdata_ref || o.paystack_ref || "-"}`, ok ? `Delivered ${ago(o.delivered_at || o.created_at)}` : "Contact support if you were charged."],
        actions: [{ t: "Track order", run: () => { try { sessionStorage.setItem("evos_track_prefill", JSON.stringify({ ref: o.evosdata_ref || o.paystack_ref || "" })); } catch { /* ignore */ } setPage("eta-track"); } }, { t: "My orders", run: () => setPage("orders") }],
      });
    });
    if (gift) {
      const left = Math.max(0, (gift.needed || 2) - (gift.purchases || 0));
      const line = gift.pending_data ? `You won ${gift.pending_data.gb}GB. Pick the number to receive it.`
        : gift.won_today ? "You already won a gift today."
        : gift.gifts_finished ? "Today's gifts are finished."
        : left > 0 ? `Buy data ${left} more time${left > 1 ? "s" : ""} today, then enter the code from our channel.` : "You qualify. Enter the code from our channel.";
      out.push({ id: `gift-${gift.date}`, ico: "🎁", title: "Free data today", lines: [line], actions: [{ t: gift.pending_data ? "Pick number" : "Enter code", primary: true, run: () => setGiftOpen(true) }], sticky: true, at: new Date().toISOString() });
    }
    if (canSpin) out.push({ id: `spin-${today}`, ico: "🎡", title: "Your free spin is ready", lines: ["Win free data up to 5GB or a random gift."], actions: [{ t: "Spin now", run: () => setPage("spin"), primary: true }], sticky: true });
    if (!joined) out.push({ id: "community", ico: "💬", title: "Join the EVOS community", lines: ["Price drops, restock alerts and quick help on WhatsApp."], actions: [{ t: "Join community", primary: true, run: () => { ls.set("evosCommunityJoined", "1"); setJoined(true); window.open(COMMUNITY_URL, "_blank", "noopener"); } }], sticky: true });
    out.push({ id: "xera-live", ico: "⛏️", title: "XERA is live", lines: ["Mine and claim XERA every day in the XERA app."], actions: [{ t: "Open XERA", primary: true, run: () => { window.location.href = XERA_URL; } }] });
    const installed = ls.get("evosInstalled") === "1";
    if (inst && !inst.standalone && !installed && (inst.native || inst.ios)) out.push({ id: "install", ico: "📲", title: "Install the EVOS Data app", lines: ["Faster access from your home screen."], actions: [{ t: "Install", primary: true, run: () => inst.install() }], sticky: true });
    return out.filter((i) => !gone.has(i.id)).sort((a, b) => (b.at ? new Date(b.at).getTime() : 0) - (a.at ? new Date(a.at).getTime() : 0));
  }, [orders, canSpin, gift, joined, inst, today, setPage, gone]);

  const unread = items.filter((i) => !read.has(i.id)).length;
  const removeItems = (ids) => { const s = new Set(gone); ids.forEach((id) => s.add(id)); saveGone(s); setGone(s); };

  const toggle = () => {
    if (justDragged.current) return;
    const next = !open;
    setOpen(next);
    if (next) { const s = new Set(read); items.forEach((i) => s.add(i.id)); saveSet(s); setTimeout(() => setRead(s), 600); }
  };

  if (HIDE_ON.has(page)) return null;

  return (
    <div data-no-community data-nc-root>
      <style>{`
        .nc-fab{position:fixed;z-index:9000;right:14px;bottom:calc(var(--dock,0px) + 16px);width:56px;height:56px;border-radius:50%;border:0;cursor:pointer;color:#fff;font-size:24px;display:grid;place-items:center;background:linear-gradient(145deg,#3b82f6,#1e40af);box-shadow:0 10px 28px rgba(37,99,235,.45),0 0 0 3px rgba(11,16,23,.9)}
        .nc-fab .n{position:absolute;top:-4px;right:-4px;min-width:22px;height:22px;padding:0 6px;border-radius:999px;display:grid;place-items:center;font-size:12px;font-weight:900;background:linear-gradient(145deg,#ff5468,#e0112b);border:2px solid #0b1017}
        .nc-gift{position:absolute;top:14px;padding:4px 10px;border-radius:999px;background:#22c55e;color:#04210f;font-size:12px;font-weight:800;white-space:nowrap;box-shadow:0 4px 14px rgba(34,197,94,.45)}
        .nc-scrim{position:fixed;inset:0;z-index:9001;background:rgba(5,8,12,.5)}
        .nc-panel{position:fixed;z-index:9002;right:12px;left:12px;bottom:calc(var(--dock,0px) + 84px);max-width:400px;margin-left:auto;max-height:70vh;overflow:auto;background:#0f1722;color:#e5e7eb;border:1px solid rgba(255,255,255,.12);border-radius:18px;box-shadow:0 24px 60px rgba(0,0,0,.6)}
        .nc-h{position:sticky;top:0;background:#0f1722;padding:13px 14px;display:flex;justify-content:space-between;align-items:center;font-weight:800;border-bottom:1px solid rgba(255,255,255,.08)}
        .nc-h button{background:none;border:1px solid rgba(255,255,255,.16);color:inherit;border-radius:10px;padding:5px 9px;font-size:12px;cursor:pointer}
        .nc-i{display:flex;gap:11px;padding:13px 14px;border-bottom:1px solid rgba(255,255,255,.06)}
        .nc-i .e{font-size:22px;line-height:1.2}
        .nc-i b{display:block;font-size:14px}.nc-i p{margin:3px 0 0;font-size:12.5px;color:#9fb0c6;word-break:break-word}
        .nc-a{display:flex;gap:7px;margin-top:9px;flex-wrap:wrap}
        .nc-a button{padding:8px 12px;border-radius:10px;border:1px solid rgba(255,255,255,.18);background:transparent;color:#fff;font-weight:700;font-size:12.5px;cursor:pointer}
        .nc-a button.p{background:#2563eb;border-color:#2563eb}
        .nc-new{width:8px;height:8px;border-radius:50%;background:#ef4444;margin-top:7px;flex:none}
        .nc-i{position:relative;padding-right:40px}
        .nc-x{position:absolute;top:9px;right:9px;width:26px;height:26px;border-radius:50%;border:0;background:rgba(255,255,255,.08);color:#cbd5e1;font-size:12px;cursor:pointer;padding:0}
        .nc-x:hover{background:rgba(239,68,68,.35);color:#fff}
        .nc-empty{padding:28px 14px;text-align:center;color:#9fb0c6;font-size:13px}`}</style>
      <button className="nc-fab" onClick={toggle} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
        style={pos ? { left: pos.x, top: pos.y, right: "auto", bottom: "auto", touchAction: "none", cursor: "grab" } : { touchAction: "none", cursor: "grab" }} aria-label={`Notifications${unread ? `, ${unread} new` : ""}`}>
        🔔{unread > 0 && <span className="n">{unread > 9 ? "9+" : unread}</span>}
        {gift && <span className="nc-gift" style={(pos ? pos.x > window.innerWidth / 2 : true) ? { right: "calc(100% + 8px)" } : { left: "calc(100% + 8px)" }}>Free data</span>}
      </button>
      {giftOpen && gift && <GiftDayModal user={user} info={gift} onClose={() => setGiftOpen(false)} onChanged={loadGift} />}
      {giftOpen && !gift && guestGift && !(user?.id && user?.user_token) && (
        <GiftDayModal user={user} info={guestGift} guest onClose={() => setGiftOpen(false)} onLogin={() => { setGiftOpen(false); try { sessionStorage.setItem(FD_KEY, "1"); } catch { /* ignore */ } setPage("login"); }} />
      )}
      {open && (
        <>
          <div className="nc-scrim" onClick={() => setOpen(false)} />
          <div className="nc-panel" role="dialog" aria-label="Notifications" style={pos ? {
              bottom: pos.y > window.innerHeight / 2 ? window.innerHeight - pos.y + 8 : "auto",
              top: pos.y > window.innerHeight / 2 ? "auto" : pos.y + SIZE + 8,
              maxHeight: Math.max(200, (pos.y > window.innerHeight / 2 ? pos.y : window.innerHeight - pos.y - SIZE) - 24),
              marginLeft: pos.x > window.innerWidth / 2 ? "auto" : 0, marginRight: pos.x > window.innerWidth / 2 ? 0 : "auto",
            } : undefined}>
            <div className="nc-h">
              <span>Notifications</span>
              <span style={{ display: "flex", gap: 6 }}>
              {items.length > 0 && <button onClick={() => removeItems(items.map((i) => i.id))}>🗑 Clear all</button>}
              <button onClick={() => { const m = !muted; setMuted(m); ls.set(MUTE_KEY, m ? "1" : "0"); if (!m) chime(); }}>{muted ? "🔇 Sound off" : "🔊 Sound on"}</button>
              </span>
            </div>
            {items.length === 0 && <div className="nc-empty">You're all caught up.</div>}
            {items.map((i) => (
              <div className="nc-i" key={i.id}>
                <div className="e">{i.ico}</div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <b>{i.title}</b>
                  {i.lines.map((l, k) => <p key={k}>{l}</p>)}
                  <div className="nc-a">{i.actions.map((a) => <button key={a.t} className={a.primary ? "p" : ""} onClick={() => { setOpen(false); a.run(); }}>{a.t}</button>)}</div>
                </div>
                {!read.has(i.id) && <span className="nc-new" />}
                <button className="nc-x" type="button" aria-label="Delete notification" title="Delete" onClick={() => removeItems([i.id])}>✕</button>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
