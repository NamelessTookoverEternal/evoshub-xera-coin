import { useEffect, useState } from "react";
import API from "../api";

// Two slim cards above the network picker, for everyone (guests included). From the latest deliveries across the
// whole platform: EVOS lane = the fastest, Standard lane = the slowest. Read-only.

const fmt = (s) => (s == null ? "—" : s < 60 ? `${Math.max(1, s)}s` : `~${Math.round(s / 60)} min`);
const clock = (iso) => {
  if (!iso) return "";
  try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }); } catch { return ""; }
};

function Lane({ name, accent, lane }) {
  const slow = lane.state === "slow";
  const idle = lane.state === "idle";
  const color = slow ? "#f59e0b" : idle ? "#64748b" : accent;
  return (
    <div style={{ borderRadius: 12, padding: "6px 10px", background: "rgba(255,255,255,0.04)",
                  border: "1px solid rgba(255,255,255,0.09)", minWidth: 0 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 11.5, color }}>
        <span className="lane-dot" style={{ width: 7, height: 7, borderRadius: "50%", background: color,
              boxShadow: `0 0 0 3px ${color}2e`, flex: "none" }} />
        <span style={{ whiteSpace: "nowrap" }}>{name}</span>
        <span style={{ marginLeft: "auto", color: "#e5e7eb", whiteSpace: "nowrap" }}>
          {idle ? "—" : slow ? `slow · ${fmt(lane.seconds)}` : fmt(lane.seconds)}
        </span>
      </div>
      <div style={{ opacity: 0.7, fontSize: 10.5, marginTop: 2, lineHeight: 1.45, whiteSpace: "nowrap" }}>
        {lane.ref ? (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
              <span>Placed {clock(lane.placed_at)}</span>
              <span style={{ fontFamily: "ui-monospace, Menlo, monospace", opacity: 0.85 }}>{lane.ref}</span>
            </div>
            <div>Delivered {clock(lane.delivered_at)}</div>
          </>
        ) : <><div>Placed …</div><div>Delivered …</div></>}
      </div>
    </div>
  );
}

const KEY = "evosLanes";
const EMPTY = { evos: { state: "idle" }, standard: { state: "idle" } };
const readCache = () => { try { return JSON.parse(localStorage.getItem(KEY)) || EMPTY; } catch { return EMPTY; } };

export default function LaneStrip() {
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
    const t = setInterval(load, 60000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  return (
    <div style={{ margin: "10px 0 12px" }} aria-label="Delivery speed">
      <style>{`@keyframes laneP{50%{opacity:.35}}.lane-dot{animation:laneP 1.8s infinite}`}</style>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
        <Lane name="EVOS lane" accent="#22c55e" lane={d.evos || EMPTY.evos} />
        <Lane name="Standard lane" accent="#60a5fa" lane={d.standard || EMPTY.standard} />
      </div>
    </div>
  );
}
