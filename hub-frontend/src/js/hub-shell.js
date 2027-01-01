/* EVOS HUB — shared app shell: sidebar (desktop), topbar, and bottom
 * nav (mobile). One small module so every Hub page (dashboard, settings,
 * and future product pages) gets the same chrome without copy-pasting
 * markup. Product pages that already have their own shell (XERA) don't
 * use this — it's for the Hub's own pages only. */

import { getUser, logout, isLoggedIn } from './evos-session.js';
import { apiFetch } from './hub-api.js';
import { mineUrl, paint } from './hub-avatar.js';

const NAV_ITEMS = [
    { key: 'overview',   label: 'Home',       href: '/appevoxera', icon: 'grid' },
    { key: 'xera',       label: 'XERA',       href: '/xera', icon: 'bolt' },
    { key: 'ecosystem',  label: 'Ecosystem',  href: '/appevoxera#ecosystem', icon: 'signal' },
    { key: 'integrated', label: 'Integrated', href: '/integrated.html', icon: 'link' },
    { key: 'chat',       label: 'Chat',       href: '/hub/chat.html', icon: 'chat' },
    { key: 'activity',   label: 'Activity',   href: '/hub/#activity', icon: 'clock' },
    { key: 'friends',    label: 'Friends',    href: '/hub/friends.html', icon: 'users' },
    { key: 'profile',    label: 'Profile',    href: '/hub/profile.html', icon: 'user' },
    { key: 'settings',   label: 'Settings',   href: '/hub/settings.html', icon: 'gear' },
];

// Mobile bottom nav is intentionally a shorter set — section 4 of the
// brief is explicit about not overcrowding it.
const MOBILE_ITEMS = [
    { key: 'overview',  label: 'Home',      href: '/appevoxera', icon: 'grid' },
    { key: 'chat',      label: 'Chat',      href: '/hub/chat.html', icon: 'chat' },
    { key: 'xera',      label: 'XERA',      href: '/xera', icon: 'bolt', raised: true },
    { key: 'friends',   label: 'Friends',   href: '/hub/friends.html', icon: 'users' },
    { key: 'profile',   label: 'Profile',   href: '/hub/profile.html', icon: 'user' },
];

const ICONS = {
    grid:   '<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>',
    signal: '<path d="M4 20V14M10 20V10M16 20V6M22 20H2" stroke-linecap="round"/>',
    bolt:   '<path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z" stroke-linejoin="round"/>',
    clock:  '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2" stroke-linecap="round"/>',
    gear:   '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09A1.7 1.7 0 0 0 9 19.36a1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.64 15a1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.64 9a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.64 1.7 1.7 0 0 0 10 3.09V3a2 2 0 1 1 4 0v.09A1.7 1.7 0 0 0 15 4.64a1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.7 1.7 0 0 0 19.36 9c.1.63.5 1.17 1 1.45.32.16.68.25 1.06.25H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1Z"/>',
    link:   '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" stroke-linecap="round"/>',
    building: '<path d="M4 21V5l8-2v18M12 9l8 2v10M3 21h18M8 8h1M8 12h1M8 16h1" stroke-linecap="round" stroke-linejoin="round"/>',
    users:  '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 4.7a3.5 3.5 0 0 1 0 6.6M18 14.4c2.1.7 3.5 2.6 3.5 5.6" stroke-linecap="round"/>',
    user:   '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7" stroke-linecap="round"/>',
    chat:   '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z" stroke-linejoin="round"/>',
    admin:  '<path d="M12 3 4 6v6c0 4.5 3.2 8 8 9 4.8-1 8-4.5 8-9V6l-8-3Z" stroke-linejoin="round"/><path d="m9 12 2 2 4-4" stroke-linecap="round" stroke-linejoin="round"/>',
    logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" stroke-linecap="round" stroke-linejoin="round"/>',
};

function icon(name, cls = '') {
    return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">${ICONS[name] || ''}</svg>`;
}

/**
 * Mounts the shell into #hubSidebar (desktop), #hubTopbar (mobile top
 * bar) and #hubBottomNav (mobile bottom nav) if those elements exist on
 * the page. Pass the active NAV_ITEMS key so the current section is
 * highlighted.
 */
export function mountHubShell(activeKey) {
    const noXera = document.documentElement.dataset.edition === 'pi' && document.documentElement.dataset.xera === 'hidden';
    const keep = (list) => (noXera ? list.filter((i) => i.key !== 'xera') : list);
    const user = getUser();
    const displayName = user?.full_name || user?.username || 'there';
    const initial = (user?.full_name || user?.username || 'E').trim().charAt(0).toUpperCase();

    const sidebar = document.getElementById('hubSidebar');
    if (sidebar) {
        sidebar.innerHTML = `
            <div class="hub-side-brand">
                <img class="hub-side-brand-mark" src="/assets/images/evoxera-mark.png" alt="Evoxera Technology" width="32" height="32" decoding="async">
                <span class="hub-side-brand-text">EVOXERA</span>
            </div>
            <nav class="hub-side-nav" aria-label="EVOS Hub">
                ${keep(NAV_ITEMS).map(item => `
                    <a class="hub-side-link${item.key === activeKey ? ' active' : ''}" href="${item.href}">
                        ${icon(item.icon, 'hub-side-icon')}
                        <span>${item.label}</span>
                    </a>
                `).join('')}
            </nav>
            <div class="hub-side-foot">
                <div class="hub-side-user">
                    <span class="hub-avatar">${initial}</span>
                    <span class="hub-side-username">${escapeHtml(displayName)}</span>
                </div>
                <button type="button" class="hub-side-link hub-logout-btn" id="hubLogoutBtn">
                    ${icon('logout', 'hub-side-icon')}
                    <span>Log out</span>
                </button>
            </div>
        `;
    }

    const topbar = document.getElementById('hubTopbar');
    if (topbar) {
        topbar.innerHTML = `
            <span class="hub-topbar-brand"><img src="/assets/images/evoxera-mark.png" alt="" width="24" height="24" style="border-radius:50%;background:#fff;vertical-align:-6px;margin-right:8px">EVOXERA</span>
            <span class="hub-avatar hub-avatar-sm">${initial}</span>
        `;
    }

    const mine = mineUrl();
    if (mine) document.querySelectorAll('.hub-avatar').forEach((a) => paint(a, mine));

    const bottomNav = document.getElementById('hubBottomNav');
    if (bottomNav) {
        bottomNav.innerHTML = keep(MOBILE_ITEMS).map(item => item.raised ? `
            <a class="hub-bottom-link hub-bottom-mid" href="${item.href}" aria-label="${item.label}">
                ${icon(item.icon, 'hub-bottom-icon')}
            </a>
        ` : `
            <a class="hub-bottom-link${item.key === activeKey ? ' active' : ''}" href="${item.href}">
                ${icon(item.icon, 'hub-bottom-icon')}
                <span>${item.label}</span>
            </a>
        `).join('');
    }

    showAdminLink(sidebar, topbar);

    const logoutBtn = document.getElementById('hubLogoutBtn');
    if (logoutBtn) {
        logoutBtn.addEventListener('click', () => {
            logout();
            location.href = '/xera';
        });
    }
}

// Admin entry: only for an active admin agent (same check as the EVOXERA app page).
// It just shows a link; every admin page still asks for the admin login.
async function showAdminLink(sidebar, topbar) {
    if (!isLoggedIn()) return;
    let res;
    try { res = await apiFetch('/api/updates/agent-status'); } catch (e) { return; }
    if (!res || res.is_agent !== true) return;
    if (sidebar) {
        const nav = sidebar.querySelector('.hub-side-nav');
        if (nav) nav.insertAdjacentHTML('beforeend', `<a class="hub-side-link" href="/phasepage" target="_blank" rel="noopener">${icon('admin', 'hub-side-icon')}<span>Admin console</span></a>`);
    }
    if (topbar) {
        topbar.insertAdjacentHTML('beforeend', `<a class="hub-topbar-admin" href="/phasepage" target="_blank" rel="noopener" aria-label="Admin console" style="display:inline-flex;margin-left:auto;margin-right:10px;color:inherit">${icon('admin', '').replace('<svg ', '<svg width="22" height="22" ')}</a>`);
        const av = topbar.querySelector('.hub-avatar'); const a = topbar.querySelector('.hub-topbar-admin');
        if (av && a) topbar.insertBefore(a, av);
    }
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = String(str ?? '');
    return div.innerHTML;
}
