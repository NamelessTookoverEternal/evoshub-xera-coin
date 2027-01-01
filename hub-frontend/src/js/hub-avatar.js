// Profile pictures: shared helpers. A picture lives at /api/hub/avatar/<id>?v=<version>; without one we show the initial.
import { XERA_API } from './xera-public.js';

const KEY = 'evos_avatar';

export function avatarUrl(id, v) { return id && v ? `${XERA_API}/api/hub/avatar/${id}?v=${v}` : ''; }

// Remember my own picture so the top bar and side bar can show it straight away on every Hub page.
export function rememberMine(id, v) {
    try { v ? localStorage.setItem(KEY, JSON.stringify({ id, v })) : localStorage.removeItem(KEY); } catch (e) { /* private mode */ }
}
export function mineUrl() {
    try { const m = JSON.parse(localStorage.getItem(KEY) || 'null'); return m ? avatarUrl(m.id, m.v) : ''; } catch (e) { return ''; }
}

// Puts the picture inside an existing circle element (keeps the initial as the fallback if it fails to load).
export function paint(elm, url) {
    if (!elm || !url) return;
    const img = new Image();
    img.alt = '';
    img.className = 'hub-avatar-img';
    img.onload = () => { elm.querySelectorAll('img').forEach((o) => o.remove()); [...elm.childNodes].forEach((n) => { if (n.nodeType === 3) n.remove(); }); elm.prepend(img); };
    img.src = url;
}

// Shrinks a chosen photo in the browser before upload (the server re-encodes it again).
export function shrink(file, max = 512) {
    return new Promise((resolve, reject) => {
        if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) return reject(new Error('Choose a JPG, PNG or WebP picture.'));
        if (file.size > 12 * 1024 * 1024) return reject(new Error('That picture is too big.'));
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            const s = Math.min(1, max / Math.min(img.width, img.height));
            const w = Math.round(img.width * s), h = Math.round(img.height * s);
            const c = document.createElement('canvas'); c.width = w; c.height = h;
            c.getContext('2d').drawImage(img, 0, 0, w, h);
            URL.revokeObjectURL(url);
            resolve(c.toDataURL('image/jpeg', 0.85));
        };
        img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('That file is not a valid picture.')); };
        img.src = url;
    });
}
