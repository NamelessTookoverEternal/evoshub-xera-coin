// Unread counts for the Chats card and the bell. Each phone remembers the newest message it has seen per room.
import { apiFetch } from './hub-api.js';
import { isLoggedIn } from './evos-session.js';
import { fetchUpdates, getSeen } from './updates-core.js';

const KEY = 'evos_chat_seen';
const read = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; } };
const write = (o) => { try { localStorage.setItem(KEY, JSON.stringify(o)); } catch (e) { /* private mode */ } };

export function markSeen(roomId, id) {
    const s = read();
    if (id > (s[roomId] || 0)) { s[roomId] = id; write(s); }
}

/** { updates, general, friends, total } (all numbers). Never throws; missing parts are 0. */
export async function chatCounts({ updates: withUpdates = true } = {}) {
    const out = { updates: 0, general: 0, friends: 0, total: 0, preview: null };
    if (withUpdates) try {
        const { updates, hasMore } = await fetchUpdates({ limit: 10 });
        const seen = getSeen();
        out.updates = updates.filter((u) => u.id > seen).length;
        out.preview = updates[0] || null; out.more = hasMore;
    } catch (e) { /* offline */ }
    if (isLoggedIn()) {
        try {
            const rooms = (await apiFetch('/api/hub/chat/rooms')).rooms || [];
            const seen = read();
            const q = rooms.map((r) => `${r.id}=${seen[r.id] || 0}`).join(';');
            const u = (await apiFetch(`/api/hub/chat/unread?seen=${encodeURIComponent(q)}`)).unread || {};
            const next = { ...seen };
            rooms.forEach((r) => {
                const x = u[r.id]; if (!x) return;
                if (seen[r.id] === undefined) { next[r.id] = x.latest; return; }        // first time on this phone: start from now
                const n = Math.min(99, x.n);
                if (r.kind === 'general') out.general += n; else out.friends += n;
            });
            write(next);
        } catch (e) { /* offline */ }
    }
    out.total = out.updates + out.general + out.friends;
    return out;
}
