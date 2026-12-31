import { initTheme } from './hub-theme.js';
import { mountHubShell } from './hub-shell.js';
import { guestGate } from './guest-access.js';
import { apiFetch } from './hub-api.js';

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
    document.getElementById('hfTitle').textContent = `My friends \u00b7 ${d.friends.length} joined`;
    const list = document.getElementById('hfList');
    list.innerHTML = d.friends.length ? d.friends.map((f) => {
        const sub = f.state === 'claimed' ? `Claimed: ${esc(f.prize || '')}` : f.state === 'claimable' ? 'Made a first order' : 'Joined \u00b7 waiting for a first order';
        const btn = f.state === 'claimable' ? `<button type="button" class="hp-pill" data-claim="${f.friend_id}">Claim</button>`
            : f.state === 'claimed' ? '<span class="hp-ok">\u2714 Claimed</span>' : '<span class="hp-pill hf-ghost">Waiting</span>';
        return `<div class="hf-row"><div><div class="hf-name">${esc(f.name)}</div><div class="hp-sub">${sub}</div></div>${btn}</div>`;
    }).join('') : '<p class="hp-note" style="margin:10px 0">Nobody yet. Share your link and friends who join and place a first paid order will show up here.</p>';
    list.querySelectorAll('[data-claim]').forEach((b) => b.addEventListener('click', () => claim(Number(b.dataset.claim), b)));
    document.getElementById('hfNote').textContent = `A friend counts once, after their first paid order of GH\u20b5${d.min_order_cedi} or more. ${d.enabled ? '' : 'Rewards are paused right now.'}`;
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
