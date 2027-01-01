// Scheduled free data drop: the banner everyone sees, with a live countdown, plus a one-line summary for the bell.
// The normal free data claim is a separate thing and is not touched here.
import { XERA_API } from './xera-public.js';
import { getToken, isLoggedIn } from './evos-session.js';

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const CSS = `.fdd{border-radius:16px;padding:14px 16px;margin:0 0 14px;color:#fff;background:linear-gradient(135deg,#0ea5e9,#7c3aed);box-shadow:0 6px 22px rgba(60,80,200,.25)}
.fdd[data-p=live]{background:linear-gradient(135deg,#f59e0b,#ef4444);animation:fddp 1.6s ease-in-out infinite}
@keyframes fddp{50%{box-shadow:0 6px 30px rgba(239,68,68,.55)}}
.fdd b{font-size:15px}.fdd p{margin:5px 0 0;font-size:13px;line-height:1.45;opacity:.95}
.fdd-row{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:10px}
.fdd-clock{font-variant-numeric:tabular-nums;font-weight:800;font-size:18px}
.fdd-btn{background:#fff;color:#111827;border-radius:10px;padding:9px 14px;font-weight:700;font-size:13px;text-decoration:none}
.fdd-bar{height:7px;border-radius:9px;background:rgba(255,255,255,.3);margin-top:10px;overflow:hidden}.fdd-bar i{display:block;height:100%;background:#fff;border-radius:9px}`;

let skew = 0;
export async function getDrop() {
    try {
        const headers = isLoggedIn() ? { Authorization: `Bearer ${getToken()}` } : {};
        const r = await (await fetch(`${XERA_API}/api/hub/drop/current`, { headers })).json();
        if (r && r.drop) skew = new Date(r.drop.server_time).getTime() - Date.now();
        return r && r.drop ? r.drop : null;
    } catch (e) { return null; }
}

const at = (iso) => new Date(iso).toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
const left = (iso) => {
    const t = Math.max(0, Math.floor((new Date(iso).getTime() - (Date.now() + skew)) / 1000));
    const d = Math.floor(t / 86400), h = Math.floor((t % 86400) / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
    return (d ? d + 'd ' : '') + [h, m, s].map((n) => String(n).padStart(2, '0')).join(':');
};

// What to show right now. Phases change on the clock, so this is recomputed every second from the server's times.
function phaseNow(d) {
    const n = Date.now() + skew, t = (k) => new Date(d[k]).getTime();
    if (n >= t('drop_at')) return 'live';
    if (n > t('window_end')) return 'waiting';
    if (n >= t('window_start')) return 'open';
    return 'soon';
}

function view(d) {
    const p = phaseNow(d), me = d.me, need = d.orders_needed;
    const win = `${at(d.window_start)} to ${at(d.window_end)}`;
    const join = `<a class="fdd-btn" href="${esc(d.channel_url)}">Join the channel</a>`;
    const out = { p, title: `\u{1F381} ${esc(d.title)}`, body: '', clock: '', extra: '', btn: join };
    if (p === 'soon') { out.body = `Place ${need} orders between ${win} to qualify. Codes drop at ${at(d.drop_at)} in the channel.`; out.clock = `Opens in ${left(d.window_start)}`; }
    if (p === 'open') {
        out.body = `Place ${need} orders before ${at(d.window_end)} to qualify. Codes drop at ${at(d.drop_at)} in the channel.`; out.clock = `Closes in ${left(d.window_end)}`;
        if (me) out.extra = `<div class="fdd-bar"><i style="width:${Math.min(100, Math.round(me.orders / need * 100))}%"></i></div><p>${me.qualified ? '\u2714 You qualify. Be in the channel when it drops.' : `${me.orders} of ${need} orders placed`}</p>`;
        else out.btn = '<a class="fdd-btn" href="/evosdata">Order now</a>';
    }
    if (p === 'waiting') {
        out.body = me ? (me.qualified ? `\u2714 You qualified with ${me.orders} orders. Be in the channel at ${at(d.drop_at)}.` : `The order window is closed. You placed ${me.orders} of ${need}.`) : `The order window is closed. Codes drop at ${at(d.drop_at)}.`;
        out.clock = `Drop in ${left(d.drop_at)}`;
    }
    if (p === 'live') { out.title = `\u{1F525} ${esc(d.title)} is LIVE`; out.body = `Codes are being posted in the channel now. The faster you are, the more you can claim.${me && me.qualified ? ' You qualify.' : ''}`; out.btn = '<a class="fdd-btn" href="' + esc(d.channel_url) + '">Go to the channel</a>'; }
    if (d.note) out.body += ` ${esc(d.note)}`;
    return out;
}

export function bellLine(d) {
    if (!d) return '';
    const v = view(d);
    return `<a class="i u" href="${esc(d.channel_url)}"><div>\u{1F381}</div><div><b>${v.title.replace(/^\S+\s/, '')}</b><span>${v.p === 'live' ? 'Live now in the channel' : v.clock}</span></div></a>`;
}

export async function mountDrop(box) {
    if (!box) return;
    if (!document.getElementById('fddCss')) { const s = document.createElement('style'); s.id = 'fddCss'; s.textContent = CSS; document.head.append(s); }
    let d = await getDrop();
    const paint = () => {
        if (!d) { box.innerHTML = ''; return; }
        if (Date.now() + skew > new Date(d.drop_at).getTime() + 3 * 3600 * 1000) { d = null; box.innerHTML = ''; return; }
        const v = view(d);
        box.innerHTML = `<section class="fdd" data-p="${v.p}" aria-label="Free data drop"><b>${v.title}</b><p>${v.body}</p>${v.extra}<div class="fdd-row"><span class="fdd-clock">${v.clock}</span>${v.btn}</div></section>`;
    };
    paint();
    setInterval(paint, 1000);
    setInterval(async () => { d = await getDrop(); }, 60000);
}

const box = document.getElementById('dropBanner');
if (box) mountDrop(box);
