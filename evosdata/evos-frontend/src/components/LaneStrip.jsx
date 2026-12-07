import { useEffect, useState } from "react";
import API from "../api";

// Two slim cards above the network picker: EVOS lane (first-choice provider) and Standard lane
// (orders that were moved on to the next provider). Read-only; hides itself if the server can't answer.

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
          {slow ? "slow" : idle ? "ready" : fmt(lane.seconds)}
        </span>
      </div>
      <div style={{ opacity: 0.6, fontFamily: "ui-monospace, Menlo, monospace", fontSize: 10.5, marginTop: 1,
                    whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
        {lane.ref ? `${lane.ref} · ${clock(lane.delivered_at)}` : "waiting for orders"}
      </div>
    </div>
  );
}

export default function LaneStrip() {
  const [d, setD] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await API.get("/lanes");
        if (alive) setD(r.data?.status === "ok" ? r.data : null);
      } catch { if (alive) setD(null); }
    };
    load();
    const t = setInterval(load, 60000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  if (!d) return null;
  return (
    <div style={{ margin: "10px 0 12px" }} aria-label="Delivery speed">
      <style>{`@keyframes laneP{50%{opacity:.35}}.lane-dot{animation:laneP 1.8s infinite}`}</style>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
        <Lane name="EVOS lane" accent="#22c55e" lane={d.evos} />
        <Lane name="Standard lane" accent="#60a5fa" lane={d.standard} />
      </div>
      {d.moved > 0 && (
        <div style={{ marginTop: 6, fontSize: 10.5, opacity: 0.8, padding: "4px 10px", borderRadius: 999,
                      background: "rgba(245,158,11,0.08)", border: "1px solid rgba(245,158,11,0.25)", color: "#e5e7eb" }}>
          ↪ {d.moved} order{d.moved === 1 ? "" : "s"} moved to the Standard lane to finish faster
        </div>
      )}
    </div>
  );
}
