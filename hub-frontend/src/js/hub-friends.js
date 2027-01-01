import { initTheme } from './hub-theme.js';
import { mountHubShell } from './hub-shell.js';
import { guestGate } from './guest-access.js';
import { apiFetch } from './hub-api.js';
import { avatarUrl, paint } from './hub-avatar.js';

initTheme();

const esc = (v) => { const d = document.createElement('div'); d.textContent = String(v ?? ''); return d.innerHTML; };
let state = null;

if (guestGate('invite friends and claim rewards')) {
    mountHubShell('friends');
    load();
}

async function load() {
    let d = null;
    try { d = await apiFetch('/api/hub/friends'); } catch (e) { /* offline */ }
    if (!d || d.status !== 'ok') {
        document.getElementById('hfCode').innerHTML = '<p class="hp-note">Could not load your friends just now. Please try again.</p>';
        document.getElementById('hfList').innerHTML = '';
        return;
    }
    state = d;
    draw();
}

function draw() {
    const d = state;
    document.getElementById('hfCode').innerHTML = `
        <div class="hp-sub">Your referral code</div>
        <div class="hf-code">${esc(d.code || '—')}</div>
        <div class="hf-btns">
            <button type="button" class="hp-pill" id="hfCopy">Copy link</button>
            <a class="hp-pill hf-ghost" id="hfWa" target="_blank" rel="noopener" href="https://wa.me/?text=${encodeURIComponent('Join me on EVOS: ' + d.link)}">Share on WhatsApp</a>
        </div>`;
    document.getElementById('hfCopy').addEventListener('click', async (e) => {
        try { await navigator.clipboard.writeText(d.link); e.target.textContent = 'Copied \u2713'; } catch (x) { e.target.textContent = d.link; }
        setTimeout(() => { e.target.textContent = 'Copy link'; }, 2000);
    });
    const chat = document.getElementById('hfChat');
    if (chat) {
        chat.innerHTML = d.friends.length
            ? `<div class="hp-sub">Friends group chat</div><div style="font-weight:700;margin:2px 0 8px">You and ${d.friends.length} friend${d.friends.length === 1 ? '' : 's'}</div><div class="hf-btns"><a class="hp-pill" href="/hub/chat.html#friends">Open group chat</a></div>
               <label class="hp-sub" style="display:flex;gap:8px;align-items:center;margin-top:10px"><input type="checkbox" id="hfNudgeOn" ${d.nudges_on === false ? '' : 'checked'}/> Let friends nudge me when I am quiet</label>`
            : '<div class="hp-sub">Friends group chat</div><p class="hp-note" style="margin:6px 0 0">It opens as soon as your first friend joins.</p>';
        const sw = document.getElementById('hfNudgeOn');
        if (sw) sw.addEventListener('change', () => apiFetch('/api/hub/chat/nudge-settings', { method: 'POST', body: JSON.stringify({ allow: sw.checked }) }).catch(() => {}));
    }
    window.setTimeout(() => document.querySelectorAll('[data-av]').forEach((n) => paint(n, n.dataset.av)), 0);
    document.getElementById('hfTitle').textContent = `My friends \u00b7 ${d.friends.length} joined`;
    const list = document.getElementById('hfList');
    list.innerHTML = d.friends.length ? d.friends.map((f) => {
        const sub = f.state === 'claimed' ? `Claimed: ${esc(f.prize || '')}` : f.state === 'claimable' ? 'Made a first order' : 'Joined \u00b7 waiting for a first order';
        const btn = f.state === 'claimable' ? `<button type="button" class="hp-pill" data-claim="${f.friend_id}">Claim</button>`
            : f.state === 'claimed' ? '<span class="hp-ok">\u2714 Claimed</span>' : '<span class="hp-pill hf-ghost">Waiting</span>';
        const quiet = Number(f.quiet_days || 0);
        const nudge = quiet >= 3 && d.nudge_ok !== false
            ? (f.can_nudge ? `<button type="button" class="hp-pill hf-ghost" data-nudge="${f.friend_id}">\u{1F44B} Nudge</button>` : `<span class="hp-sub">${f.nudged ? 'Nudged' : ''}</span>`) : '';
        const act = quiet >= 3 ? `<span class="hp-sub">quiet ${quiet} days</span>` : '<span class="hp-sub" style="color:#3ddc97">active</span>';
        return `<div class="hf-row"><span class="hp-av hf-av" data-av="${avatarUrl(f.friend_id, f.avatar_v)}">${esc(String(f.name || '?').trim().charAt(0).toUpperCase())}</span><div style="flex:1;min-width:0"><div class="hf-name">${esc(f.name)}</div><div class="hp-sub">${sub}</div><div>${act}</div></div><div class="hf-btns" style="justify-content:flex-end">${nudge}${btn}</div></div>`;
    }).join('') : '<p class="hp-note" style="margin:10px 0">Nobody yet. Share your link and friends who join and place a first paid order will show up here.</p>';
    list.querySelectorAll('[data-nudge]').forEach((b) => b.addEventListener('click', () => nudge(Number(b.dataset.nudge), b)));
    list.querySelectorAll('[data-claim]').forEach((b) => b.addEventListener('click', () => claim(Number(b.dataset.claim), b)));
    document.getElementById('hfNote').textContent = `A friend counts once, after their first paid order of GH\u20b5${d.min_order_cedi} or more. ${d.enabled ? '' : 'Rewards are paused right now.'}`;
}

async function nudge(friendId, btn) {
    btn.disabled = true; btn.textContent = '\u2026';
    let res;
    try { res = await apiFetch('/api/hub/chat/nudge', { method: 'POST', body: JSON.stringify({ friend_id: friendId }) }); }
    catch (e) { res = { detail: 'Network problem. Please try again.' }; }
    if (res && res.status === 'ok') { btn.textContent = 'Nudged \u2713'; return; }
    btn.disabled = false; btn.textContent = '\u{1F44B} Nudge';
    alert((res && res.detail) || 'Could not send the nudge.');
}

async function claim(friendId, btn) {
    btn.disabled = true; btn.textContent = '\u2026';
    let res;
    try { res = await apiFetch('/api/hub/friends/claim', { method: 'POST', body: JSON.stringify({ friend_id: friendId }) }); }
    catch (e) { res = { detail: 'Network problem. Please try again.' }; }
    if (!res || res.status !== 'ok') {
        btn.disabled = false; btn.textContent = 'Claim';
        alert((res && res.detail) || 'We could not claim this just now.');
        return;
    }
    await spin(res.prize.label, res.reel);
    load();
}

// The prize is already decided and saved by the server; this is only the show.
function spin(winner, reel) {
    return new Promise((resolve) => {
        const labels = (reel && reel.length ? reel : [winner]).slice();
        const ov = document.createElement('div');
        ov.className = 'hf-ov';
        ov.innerHTML = `<div class="hf-modal" role="dialog" aria-modal="true" aria-label="Your reward">
            <h2>\ud83c\udf81 Your reward</h2><p id="hfSpinTxt">Spinning\u2026</p>
            <div class="hf-slot"><div id="hfSlot" class="hf-mid">\u2014</div></div>
            <div id="hfWon" class="hf-won" hidden></div>
            <button type="button" class="hp-pill hf-done" id="hfDone" hidden>Great!</button></div>`;
        document.body.appendChild(ov);
        const slot = ov.querySelector('#hfSlot');
        let i = 0, delay = 70, steps = 0;
        const total = 22 + Math.floor(Math.random() * 6);
        const tick = () => {
            steps += 1;
            const last = steps >= total;
            slot.textContent = last ? winner : labels[i++ % labels.length];
            slot.classList.toggle('hf-flash', !last);
            if (last) {
                ov.querySelector('#hfSpinTxt').textContent = 'You won';
                const w = ov.querySelector('#hfWon'); w.hidden = false; w.textContent = winner;
                const b = ov.querySelector('#hfDone'); b.hidden = false; b.addEventListener('click', () => { ov.remove(); resolve(); });
                return;
            }
            delay += steps > total - 8 ? 55 : 6;          // slows down at the end
            setTimeout(tick, delay);
        };
        tick();
    });
}
