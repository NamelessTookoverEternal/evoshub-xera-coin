// Hub Chat: Updates (the same public feed as /updates, read only), the General room and the Friends room.
import { avatarUrl, paint } from './hub-avatar.js';
import { initTheme } from './hub-theme.js';
import { mountHubShell } from './hub-shell.js';
import { apiFetch } from './hub-api.js';
import { isLoggedIn } from './evos-session.js';
import { markSeen } from './chat-unread.js';
import { fetchUpdates, getSeen, setSeen, renderPost } from './updates-core.js';

initTheme();
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
const time = (iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const TABS = ['updates', 'general', 'friends', 'more'];
const S = { tab: 'updates', rooms: null, roomId: null, last: 0, timer: null, loaded: false, oldest: null };

mountHubShell('chat');

function show(tab) {
    S.tab = TABS.includes(tab) ? tab : 'updates';
    document.querySelectorAll('.hc-tab').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.t === S.tab)));
    $('hcUpdates').hidden = S.tab !== 'updates';
    $('hcRoom').hidden = !['general', 'friends'].includes(S.tab);
    $('hcMore').hidden = S.tab !== 'more';
    clearInterval(S.timer);
    try { history.replaceState(null, '', `#${S.tab}`); } catch (e) { /* ignore */ }
    if (S.tab === 'updates') loadUpdates(true);
    else if (!$('hcRoom').hidden) openRooms();
}
$('hcTabs').addEventListener('click', (e) => { const b = e.target.closest('.hc-tab'); if (b) show(b.dataset.t); });

// ---------------------------------------------------------------- Updates (read only, same data as /updates)
async function loadUpdates(first) {
    const feed = $('feed');
    if (first) { if (S.loaded) return; feed.textContent = 'Loading…'; }
    try {
        const seen = getSeen();
        const { updates, hasMore } = await fetchUpdates({ limit: 15, before: first ? undefined : S.oldest });
        if (first) feed.textContent = '';
        if (first && !updates.length) { feed.textContent = 'No updates yet. Check back soon.'; return; }
        if (first) setSeen(updates[0].id);
        updates.forEach((u) => feed.appendChild(renderPost(u, { isNew: u.id > seen }).el));
        if (updates.length) S.oldest = updates[updates.length - 1].id;
        $('moreBtn').hidden = !hasMore;
        S.loaded = true;
    } catch (e) { feed.textContent = 'Could not load updates right now.'; }
}
$('moreBtn').addEventListener('click', () => loadUpdates(false));

// ---------------------------------------------------------------- Rooms
function gate() {
    if (isLoggedIn()) return true;
    const box = $('hcList'); box.textContent = '';
    box.append(el('p', 'hp-note', 'Sign in to join the chat.'));
    const a = el('a', 'hub-btn', 'Sign in'); a.href = '/login.html'; box.append(a);
    $('hcForm').hidden = true; $('hcPicker').hidden = true; $('hcPin').hidden = true; $('hcMod').hidden = true;
    return false;
}

async function openRooms() {
    if (!gate()) return;
    clearInterval(S.timer);                     // switching rooms must not stack up extra pollers
    $('hcForm').hidden = false;
    // The General room needs no room list to start, so its messages load at the same time as the list.
    let early = null;
    if (!S.rooms && S.tab === 'general') { S.roomId = 'general'; S.last = 0; $('hcList').textContent = ''; early = poll(true); }
    if (!S.rooms) {
        let d = null;
        try { d = await apiFetch('/api/hub/chat/rooms'); } catch (e) { /* offline */ }
        if (!d || !d.rooms) { $('hcList').textContent = 'Could not load the chat. Try again.'; return; }
        S.rooms = d.rooms;
    }
    const pool = S.rooms.filter((r) => (S.tab === 'general' ? r.kind === 'general' : r.kind === 'friends'));
    const picker = $('hcPicker'); picker.textContent = '';
    if (!pool.length) {
        $('hcList').textContent = ''; $('hcForm').hidden = true; $('hcPin').hidden = true; $('hcMod').hidden = true; picker.hidden = true;
        $('hcList').append(el('p', 'hp-note', 'No friends room yet. It opens when you invite a friend or join with someone\u2019s code.'));
        return;
    }
    if (!pool.some((r) => r.id === S.roomId)) S.roomId = pool[0].id;
    picker.hidden = pool.length < 2;
    pool.forEach((r) => { const b = el('button', 'hc-chip', r.title); b.type = 'button'; b.setAttribute('aria-pressed', String(r.id === S.roomId)); b.addEventListener('click', () => { S.roomId = r.id; openRooms(); }); picker.append(b); });
    if (early && S.roomId === 'general') await early;
    else { S.last = 0; $('hcList').textContent = ''; await poll(true); }
    S.timer = setInterval(() => { if (!document.hidden) poll(false); }, 4000);
}

async function poll(first) {
    const id = S.roomId; if (!id) return;
    let d = null;
    try { d = await apiFetch(`/api/hub/chat/rooms/${encodeURIComponent(id)}/messages?after=${S.last}`); } catch (e) { return; }
    if (id !== S.roomId || !d || !d.room) { if (d && d.detail && first) $('hcList').textContent = d.detail; return; }
    const pin = $('hcPin'); pin.hidden = !d.room.pinned; pin.textContent = ''; if (d.room.pinned) { pin.append(el('b', '', 'Pinned: '), document.createTextNode(d.room.pinned)); }
    drawMod(d.room);
    $('hcNote').textContent = d.room.frozen ? 'This room is paused.' : d.room.muted ? 'You are muted here for now.' : d.room.links_allowed ? '' : 'Links are off in this room.';
    const list = $('hcList'); const stick = first || list.scrollHeight - list.scrollTop - list.clientHeight < 80;
    if (first && !d.messages.length) list.append(el('p', 'hp-note', 'No messages yet. Say hello.'));
    d.messages.forEach((m) => { if (m.id > S.last) { list.querySelector('.hp-note')?.remove(); list.append(bubble(m, d.room)); S.last = m.id; } });
    if (S.last) markSeen(id, S.last);
    if (stick) list.scrollTop = list.scrollHeight;
}

function bubble(m, room) {
    const row = el('div', `hc-m${m.mine ? ' me' : ''}`); row.dataset.id = m.id;
    const b = el('div', 'hc-b');
    if (!m.mine) { const a = el('span', 'hc-av', String(m.who || '?').trim().charAt(0).toUpperCase()); row.append(a); paint(a, avatarUrl(m.user_id, m.avatar_v)); }
    if (!m.mine) b.append(el('div', 'hc-n', m.who));
    b.append(el('div', 'hc-t', m.body), el('div', 'hc-ts', time(m.at)));
    const acts = el('div', 'hc-acts'); acts.hidden = true;
    const act = (label, fn) => { const x = el('button', 'hc-act', label); x.type = 'button'; x.addEventListener('click', async () => { await fn(); acts.hidden = true; }); acts.append(x); };
    if (m.mine || room.can_moderate) act('Delete', async () => { await apiFetch(`/api/hub/chat/messages/${m.id}`, { method: 'DELETE' }); row.remove(); });
    if (room.can_moderate && !m.mine) act('Mute 24h', async () => { await apiFetch(`/api/hub/chat/rooms/${encodeURIComponent(S.roomId)}/mute`, { method: 'POST', body: JSON.stringify({ user_id: m.user_id, hours: 24 }) }); $('hcNote').textContent = `${m.who} is muted for 24 hours.`; });
    if (!m.mine) act('Report', async () => { await apiFetch(`/api/hub/chat/messages/${m.id}/report`, { method: 'POST', body: JSON.stringify({ reason: '' }) }); $('hcNote').textContent = 'Reported. Thank you.'; });
    b.addEventListener('click', () => { acts.hidden = !acts.hidden; });
    b.append(acts); row.append(b);
    return row;
}

function drawMod(room) {
    const box = $('hcMod'); box.hidden = !room.can_moderate; box.textContent = '';
    if (!room.can_moderate) return;
    const pin = el('button', 'hc-chip', room.pinned ? 'Change pinned note' : 'Pin a note'); pin.type = 'button';
    pin.addEventListener('click', async () => { const t = prompt('Pinned note (leave empty to remove)', room.pinned || ''); if (t === null) return; await apiFetch(`/api/hub/chat/rooms/${encodeURIComponent(S.roomId)}/pin`, { method: 'POST', body: JSON.stringify({ text: t }) }); poll(false); S.last = 0; $('hcList').textContent = ''; poll(true); });
    const ln = el('button', 'hc-chip', room.links_allowed ? 'Turn links off' : 'Allow links'); ln.type = 'button';
    ln.addEventListener('click', async () => { await apiFetch(`/api/hub/chat/rooms/${encodeURIComponent(S.roomId)}/links`, { method: 'POST', body: JSON.stringify({ allowed: !room.links_allowed }) }); S.last = 0; $('hcList').textContent = ''; poll(true); });
    box.append(pin, ln);
}

$('hcForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const inp = $('hcText'); const text = inp.value.trim(); if (!text) return;
    $('hcSend').disabled = true;
    try {
        const d = await apiFetch(`/api/hub/chat/rooms/${encodeURIComponent(S.roomId)}/messages`, { method: 'POST', body: JSON.stringify({ text }) });
        if (d && d.status === 'ok') { inp.value = ''; await poll(false); } else $('hcNote').textContent = (d && d.detail) || 'Could not send.';
    } catch (err) { $('hcNote').textContent = 'Could not send. Check your connection.'; }
    $('hcSend').disabled = false; inp.focus();
});

document.addEventListener('visibilitychange', () => { if (!document.hidden && !$('hcRoom').hidden) poll(false); });
show((location.hash || '#updates').slice(1));
