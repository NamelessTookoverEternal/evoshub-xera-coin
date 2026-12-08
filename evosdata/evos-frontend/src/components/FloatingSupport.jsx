import { useEffect, useRef, useState } from "react";

// The floating WhatsApp / support button, shared by every page that has it.
//  - Drag it anywhere on the screen; the spot is remembered on this device.
//  - Tap the small x to hide it. It comes back by itself after 24 hours.
//  - A short tap still opens the support popup.
const POS_KEY = "evos_fab_pos";
const HIDE_KEY = "evos_fab_hidden_until";
const SIZE = 54;

const readPos = () => { try { const p = JSON.parse(localStorage.getItem(POS_KEY)); return p && isFinite(p.x) && isFinite(p.y) ? p : null; } catch { return null; } };
const readHidden = () => { try { return Date.now() < Number(localStorage.getItem(HIDE_KEY) || 0); } catch { return false; } };
const clamp = (x, y) => ({
  x: Math.min(Math.max(8, x), Math.max(8, window.innerWidth - SIZE - 8)),
  y: Math.min(Math.max(8, y), Math.max(8, window.innerHeight - SIZE - 8)),
});

export default function FloatingSupport({ open, setOpen, popup, btnStyle }) {
  const ref = useRef(null);
  const drag = useRef(null);
  const posRef = useRef(null);
  const justDragged = useRef(false);
  const [pos, setPosState] = useState(() => { const p = readPos(); return p ? clamp(p.x, p.y) : null; });
  const [hidden, setHidden] = useState(readHidden);
  const setPos = (p) => { posRef.current = p; setPosState(p); };
  if (posRef.current === null && pos) posRef.current = pos;

  useEffect(() => {
    const onResize = () => setPosState((p) => (p ? clamp(p.x, p.y) : p));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  if (hidden) return null;

  const onDown = (e) => {
    const r = ref.current.getBoundingClientRect();
    drag.current = { sx: e.clientX, sy: e.clientY, ox: r.left, oy: r.top, moved: false };
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* old browsers */ }
  };
  const onMove = (e) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.sx, dy = e.clientY - d.sy;
    if (!d.moved && Math.hypot(dx, dy) < 6) return;
    d.moved = true;
    setPos(clamp(d.ox + dx, d.oy + dy));
  };
  const onUp = () => {
    const d = drag.current;
    drag.current = null;
    if (d?.moved) {
      justDragged.current = true;
      setTimeout(() => { justDragged.current = false; }, 250);
      try { localStorage.setItem(POS_KEY, JSON.stringify(posRef.current)); } catch { /* private mode */ }
    }
  };
  const onClick = () => { if (!justDragged.current) setOpen(!open); };
  const hide = (e) => {
    e.stopPropagation();
    setOpen(false);
    setHidden(true);
    try { localStorage.setItem(HIDE_KEY, String(Date.now() + 24 * 3600 * 1000)); } catch { /* ignore */ }
  };

  const cx = pos ? pos.x + SIZE / 2 : window.innerWidth - 16 - SIZE / 2;
  const cy = pos ? pos.y + SIZE / 2 : window.innerHeight - 20 - SIZE / 2;
  const above = cy > window.innerHeight / 2;
  const rightAligned = cx > window.innerWidth / 2;

  const wrap = { position: "fixed", zIndex: 9999, width: SIZE, height: SIZE,
                 ...(pos ? { left: pos.x, top: pos.y } : { right: 16, bottom: "calc(var(--dock, 0px) + 20px)" }) };
  const popupBox = { position: "absolute", ...(above ? { bottom: SIZE + 10 } : { top: SIZE + 10 }),
                     ...(rightAligned ? { right: 0 } : { left: 0 }) };

  return (
    <div ref={ref} style={wrap}>
      {open && <div style={popupBox}>{popup}</div>}
      <button type="button" aria-label="Support chat" style={{ ...btnStyle, touchAction: "none", cursor: "grab", userSelect: "none" }}
              onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp} onClick={onClick}>
        {open ? "✕" : "💬"}
      </button>
      {!open && (
        <button type="button" aria-label="Hide support button" onClick={hide}
                style={{ position: "absolute", top: -6, right: -6, width: 20, height: 20, borderRadius: "50%", padding: 0,
                         background: "#1f2937", border: "1px solid rgba(255,255,255,0.3)", color: "#fff", fontSize: 11,
                         lineHeight: "18px", cursor: "pointer" }}>✕</button>
      )}
    </div>
  );
}
