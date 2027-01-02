import { useEffect, useState } from "react";
import API from "../api";

// Two slim cards above the network picker, for everyone (guests included). One order per card, never a queue.
// A new order takes the EVOS lane and the order that was there moves to Standard. If both lanes are still processing they
// stay until one is delivered. Every card says "processing" until delivered. 4 hr+ processing turns red ("delayed").
// Footer: when the lanes were last checked and the last delivered reference. Display only.

const fmt = (s) => {
  if (s == null) return "—";
  if (s < 60) return `${Math.max(1, s)}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `~${m} min`;
  const h = Math.floor(m / 60), r = m % 60;
  return r ? `${h} hr ${r} min` : `${h} hr`;
};
const clock = (iso) => {
  if (!iso) return "";
  try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }); } catch { return ""; }
};

const stamp = (iso) => {
  if (!iso) return "";
  try { return new Date(iso).toLocaleString([], { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }); } catch { return ""; }
};

const COLORS = { slow: "#f59e0b", delayed: "#ef4444", idle: "#64748b" };

// The short line under each lane, chosen by minutes. Delivered orders are judged on how long they took,
// orders still processing on how long they have waited. Display only: the numbers come from the server.
const doneWord = (m) => m <= 5 ? "Blazing fast" : m <= 10 ? "Fast" : m <= 30 ? "Delivered steadily"
  : m <= 60 ? "Delivered" : m <= 120 ? "A bit slow" : "Delivered after validation";
const waitWord = (m) => m < 10 ? "" : m < 30 ? "Delivering steadily" : m < 60 ? "Delivery ongoing"
  : m < 120 ? "Delivery is a bit slow" : m < 240 ? "A little validation" : "Validation ongoing";
function describe(lane) {
  const st = lane.state;
  if (st === "idle" || lane.seconds == null) return { word: "", tone: "" };
  const m = lane.seconds / 60;
  const pending = st === "processing" || st === "delayed";
  const word = pending ? waitWord(m) : doneWord(m);
  const tone = pending ? (m >= 240 ? "delayed" : m >= 60 ? "slow" : "") : (m > 60 ? "slow" : "");
  return { word, tone };
}

// One card: the order still processing (newest first), otherwise the most recent delivered one. Display only.
function pickMerged(d) {
  const all = [d.evos, d.standard].filter((l) => l && l.state && l.state !== "idle" && l.ref);
  if (!all.length) return { state: "idle" };
  const pend = all.filter((l) => l.state === "processing" || l.state === "delayed");
  const t = (x) => new Date(x || 0).getTime();
  if (pend.length) return pend.sort((a, b) => t(b.placed_at) - t(a.placed_at))[0];
  return all.sort((a, b) => t(b.delivered_at) - t(a.delivered_at))[0];
}

function Lane({ name, accent, lane }) {
  const st = lane.state;
  const idle = st === "idle";
  const pending = st === "processing" || st === "delayed";
  const { word, tone } = describe(lane);
  const color = COLORS[tone] || (idle ? COLORS.idle : accent);
  const label = idle ? "—" : pending ? "Processing" : fmt(lane.seconds);
  return (
    <div style={{ borderRadius: 12, padding: "6px 10px", background: "rgba(255,255,255,0.04)",
                  border: `1px solid ${tone === "delayed" ? "rgba(239,68,68,0.45)" : "rgba(255,255,255,0.09)"}`, minWidth: 0 }}>
      <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", columnGap: 6, rowGap: 1, fontWeight: 700, fontSize: 11.5, color }}>
        <span className="lane-dot" style={{ width: 7, height: 7, borderRadius: "50%", background: color,
              boxShadow: `0 0 0 3px ${color}2e`, flex: "none" }} />
        <span style={{ whiteSpace: "nowrap" }}>{name}</span>
        <span style={{ marginLeft: "auto", color: "#e5e7eb", whiteSpace: "nowrap" }}>{label}</span>
      </div>
      <div style={{ opacity: 0.7, fontSize: 10.5, marginTop: 2, lineHeight: 1.45, whiteSpace: "nowrap" }}>
        {lane.ref ? (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
              <span>Placed {clock(lane.placed_at)}</span>
              <span style={{ fontFamily: "ui-monospace, Menlo, monospace", opacity: 0.85 }}>{lane.ref}</span>
            </div>
            <div>{pending ? "Delivered …" : `Delivered ${clock(lane.delivered_at)}`}</div>
          </>
        ) : <><div>Placed …</div><div>Delivered …</div></>}
      </div>
      {pending && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 5, fontSize: 10.5, opacity: 0.85 }}>
          <span className="lane-spin" style={{ borderTopColor: color }} />Processing · Checking…
        </div>
      )}
      {word && (
        <div style={{ marginTop: 3, fontSize: 10.5, fontWeight: 700, lineHeight: 1.3, color, whiteSpace: "normal", overflowWrap: "anywhere" }}>{word}</div>
      )}
    </div>
  );
}

const KEY = "evosLanes";
const EMPTY = { evos: { state: "idle" }, standard: { state: "idle" } };
const readCache = () => { try { return JSON.parse(localStorage.getItem(KEY)) || EMPTY; } catch { return EMPTY; } };

export default function LaneStrip({ network }) {
  // Always on screen from the first paint: the last known numbers (saved on this device) show instantly,
  // and fresh ones replace them quietly. Nothing ever sits on a loading state or disappears.
  const [d, setD] = useState(readCache);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await API.get("/lanes");
        if (!alive || r.data?.status !== "ok") return;
        setD(r.data);
        try { localStorage.setItem(KEY, JSON.stringify(r.data)); } catch { /* private mode */ }
      } catch { /* keep what is showing */ }
    };
    load();
    const t = setInterval(load, 15000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  return (
    <div style={{ margin: "10px 0 12px" }} aria-label="Delivery speed">
      <style>{`@keyframes laneP{50%{opacity:.35}}.lane-dot{animation:laneP 1.8s infinite}.lane-spin{width:11px;height:11px;border:2px solid rgba(255,255,255,.2);border-radius:50%;animation:laneS 1s linear infinite;flex:none}@keyframes laneS{to{transform:rotate(360deg)}}`}</style>
      {network === "MASHUP"
        ? <Lane name="MashUp lane" accent="#a78bfa" lane={d.mashup || { state: "idle" }} />
        : network === "MTN_EXPRESS"
        ? <Lane name="Evos lane · MTN Express" accent="#FFCC00" lane={d.express || { state: "idle" }} />
        : <Lane name="Merged lane" accent="#22c55e" lane={pickMerged(d)} />}
      {d.checked_at && (
        <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginTop: 5, fontSize: 10.5, opacity: 0.65, lineHeight: 1.4 }}>
          <span>Last checked {stamp(d.checked_at)}</span>
          {d.last_delivered?.ref && (
            <span>Last delivered <b style={{ fontFamily: "ui-monospace, Menlo, monospace" }}>{d.last_delivered.ref}</b></span>
          )}
        </div>
      )}
    </div>
  );
}
