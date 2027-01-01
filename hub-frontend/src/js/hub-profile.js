import { initTheme } from './hub-theme.js';
import { getUser } from './evos-session.js';
import { mountHubShell } from './hub-shell.js';
import { guestGate } from './guest-access.js';
import { apiFetch } from './hub-api.js';
import { mountPiCard } from './pi-card.js';

initTheme();

const PRODUCTS = [
    { key: 'evosdata', name: 'EVOS Data', href: '/evosdata', color: '#12b886', icon: '<path d="M4 18v-3M9.3 18v-6M14.7 18v-9M20 18V4"/>' },
    { key: 'xera',     hidePi: true, name: 'XERA',      href: '/xera',     color: '#5b6cff', icon: '<path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z"/>' },
    { key: 'evosgpt',  name: 'EVOSGPT',   href: '/evosgpt',  color: '#f59f00', icon: '<rect x="7" y="7" width="10" height="10" rx="2"/><circle cx="12" cy="12" r="1.8"/>' },
];

const esc = (v) => { const d = document.createElement('div'); d.textContent = String(v ?? ''); return d.innerHTML; };

if (guestGate('see your profile')) {
    mountHubShell('profile');
    mountPiCard(document.getElementById('hpPi'));
    load();
}

async function load() {
    const local = getUser() || {};
    drawMe({ name: local.full_name || local.username || '', username: local.username || '', member_since: '' });
    drawProducts(null);
    let data = null;
    try { data = await apiFetch('/api/hub/profile'); } catch (e) { /* offline: keep the local details */ }
    if (data && data.status === 'ok') {
        drawMe(data);
        drawProducts(data.products || {});
        if (data.products && data.products.xera && !(document.documentElement.dataset.edition === 'pi' && document.documentElement.dataset.xera === 'hidden')) loadMining();
        loadRewards();
    } else {
        drawProducts({});
        setNote('Could not load your product activity just now.');
    }
}

function drawMe(d) {
    const initial = (d.name || d.username || '?').trim().charAt(0).toUpperCase();
    const since = d.member_since ? ` · Member since ${new Date(d.member_since + 'T00:00:00').toLocaleDateString(undefined, { month: 'short', year: 'numeric' })}` : '';
    document.getElementById('hpMe').innerHTML = `
        <div class="hp-me-row">
            <div class="hp-av" aria-hidden="true">${esc(initial)}</div>
            <div><div class="hp-name">${esc(d.name || d.username || 'Your account')}</div>
            <div class="hp-sub">${d.username ? '@' + esc(d.username) : ''}${esc(since)}</div></div>
        </div>`;
}

function drawProducts(used) {
    const el = document.getElementById('hpProducts');
    el.innerHTML = PRODUCTS.filter((p) => !(p.hidePi && document.documentElement.dataset.edition === 'pi' && document.documentElement.dataset.xera === 'hidden')).map((p) => {
        const known = used !== null;
        const on = known && !!used[p.key];
        const state = !known ? '' : on ? '<span class="hp-ok">&#10004; In use</span>' : '<span class="hp-no">&#10006; Not used yet</span>';
        return `<a class="hp-prod" href="${p.href}">
            <span class="hp-ico" style="--c:${p.color}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${p.icon}</svg></span>
            <span class="hp-pname">${p.name}</span>${state}</a>`;
    }).join('') + '<p class="hp-note" id="hpNote" hidden></p>';
}

function setNote(t) { const n = document.getElementById('hpNote'); if (n) { n.hidden = false; n.textContent = t; } }

let tick = null;
async function loadMining() {
    const box = document.getElementById('hpMine');
    let res = null;
    try { res = await apiFetch('/api/xera/mining/status'); } catch (e) { return; }
    if (!res || res.status !== 'ok') return;
    box.hidden = false;
    const m = res.mining;
    if (!m) { box.innerHTML = '<div class="hp-mine-row"><div><div class="hp-sub">XERA mining</div><div class="hp-time">Ready to mine</div></div><a class="hp-pill" href="/xera">Open XERA</a></div>'; return; }
    const ends = new Date(m.expires_at).getTime();
    const paint = () => {
        const left = ends - Date.now();
        const clock = left <= 0 ? 'Claim ready' : fmt(left);
        box.innerHTML = `<div class="hp-mine-row"><div><div class="hp-sub">XERA mining</div><div class="hp-time">${clock}</div></div><a class="hp-pill" href="/xera">${left <= 0 ? 'Claim' : 'Open XERA'}</a></div>`;
        if (left <= 0) clearInterval(tick);
    };
    paint(); clearInterval(tick); tick = setInterval(paint, 1000);
}
function fmt(ms) {
    const t = Math.max(0, Math.floor(ms / 1000));
    return [Math.floor(t / 3600), Math.floor((t % 3600) / 60), t % 60].map((n) => String(n).padStart(2, '0')).join(':');
}

async function loadRewards() {
    const box = document.getElementById('hpRewards');
    let r = null;
    try { r = await apiFetch('/api/hub/rewards'); } catch (e) { /* offline */ }
    if (!r || r.status !== 'ok') { box.innerHTML = '<p class="hp-note" style="margin:6px 0">Could not load your rewards just now.</p>'; return; }
    if (!r.claims) { box.innerHTML = '<p class="hp-note" style="margin:6px 0">No rewards yet. <a class="hp-link" href="/hub/friends.html">Invite friends</a> and claim a prize for each one who orders.</p>'; return; }
    const rows = [];
    if (r.wallet) rows.push(['EVOS Data wallet', 'GH\u20b5' + r.wallet.toLocaleString(undefined, { maximumFractionDigits: 2 })]);
    if (r.xera) rows.push(['XERA', r.xera.toLocaleString(undefined, { maximumFractionDigits: 2 })]);
    (r.gpt_trials || []).forEach((t) => rows.push([t, '']));
    box.innerHTML = rows.map(([a, b]) => `<div class="hp-rw"><span>${esc(a)}</span><b>${esc(b)}</b></div>`).join('') +
        `<p class="hp-note" style="margin:8px 0 0">${r.claims} friend${r.claims === 1 ? '' : 's'} claimed \u00b7 <a class="hp-link" href="/hub/friends.html">Friends</a></p>`;
}
