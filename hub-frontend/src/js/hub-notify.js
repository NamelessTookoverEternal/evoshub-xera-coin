// Evoxera Technology notifications: bell, sound and web-push opt-in for signed-in users.
// Loaded from pwa.js (every Hub page) and the Hub dashboard. Does nothing when signed out.
import { XERA_API } from './xera-public.js'
import { getToken, isLoggedIn, onAuthChange } from './evos-session.js'
import { chatCounts } from './chat-unread.js'
import { getDrop, bellLine } from './hub-drop.js'

const MUTE_KEY = 'evoxera_notify_mute'
const SEEN_KEY = 'evoxera_notify_seen'
const POS_KEY = 'evoxera_notify_pos'
const API = `${XERA_API}/api/xera/notify`
let state = { items: [], unread: 0, chat: 0, drop: null, open: false, push: false, key: '' }
let root = null, timer = null, audioCtx = null

const store = {
  get: (k) => { try { return localStorage.getItem(k) } catch (_e) { return null } },
  set: (k, v) => { try { localStorage.setItem(k, v) } catch (_e) { /* ignore */ } },
}
const muted = () => store.get(MUTE_KEY) === '1'

async function api(path, opts = {}) {
  const res = await fetch(API + path, { ...opts, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${getToken()}` } })
  return res.json()
}

// Two-note chime from WebAudio, so there is no sound file to host.
function chime() {
  if (muted()) return
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)()
    if (audioCtx.state === 'suspended') audioCtx.resume()
    const t0 = audioCtx.currentTime
    ;[[880, 0], [1318, 0.14]].forEach(([f, d]) => {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain()
      o.type = 'sine'; o.frequency.value = f
      g.gain.setValueAtTime(0.0001, t0 + d)
      g.gain.exponentialRampToValueAtTime(0.25, t0 + d + 0.02)
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.35)
      o.connect(g).connect(audioCtx.destination)
      o.start(t0 + d); o.stop(t0 + d + 0.4)
    })
  } catch (_e) { /* sound is optional */ }
}

const ago = (iso) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  return m < 1 ? 'now' : m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h` : `${Math.floor(m / 1440)}d`
}
const esc = (s) => String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
// Small popup for a brand-new notification (auto-hides), in addition to the bell.
function toast(n) {
  if (!n) return
  const t = document.createElement('a')
  t.href = n.url || '/hub/'
  t.style.cssText = 'position:fixed;top:64px;right:12px;z-index:9991;width:min(320px,calc(100vw - 24px));padding:12px 14px;border-radius:14px;background:#0f172a;color:#e5e7eb;border:1px solid rgba(96,165,250,.5);box-shadow:0 14px 40px rgba(0,0,0,.5);text-decoration:none;font:13px system-ui,sans-serif;animation:evxIn .25s ease'
  t.innerHTML = `<b style="display:block;font-size:14px">${ICON[n.kind] || '🔔'} ${esc(n.title)}</b><span style="opacity:.8">${esc(n.body)}</span>`
  document.body.appendChild(t)
  setTimeout(() => t.remove(), 7000)
}
const ICON = { order: '📦', claim: '✅', mining: '⛏️', update: '📣', tip: '💡' }

function css() {
  if (document.getElementById('evxNotifyCss')) return
  const s = document.createElement('style'); s.id = 'evxNotifyCss'
  s.textContent = `
  #evxBell{position:fixed;top:12px;right:12px;z-index:9990;font-family:system-ui,sans-serif}
  #evxBell button.b{width:42px;height:42px;border-radius:50%;border:1px solid rgba(255,255,255,.18);background:rgba(17,24,39,.92);color:#fff;font-size:19px;cursor:pointer;position:relative;backdrop-filter:blur(8px)}
  #evxBell .n{position:absolute;top:-4px;right:-4px;min-width:18px;height:18px;border-radius:99px;background:#ef4444;color:#fff;font-size:11px;font-weight:800;display:flex;align-items:center;justify-content:center;padding:0 4px}
  #evxBell button.b{touch-action:none;cursor:grab}
  #evxBell[data-v=up] .p{top:auto;bottom:50px}
  #evxBell[data-h=left] .p{right:auto;left:0}
  #evxBell .p{position:absolute;top:50px;right:0;width:min(340px,calc(100vw - 24px));max-height:70vh;overflow:auto;background:#0f172a;color:#e5e7eb;border:1px solid rgba(255,255,255,.12);border-radius:16px;box-shadow:0 20px 50px rgba(0,0,0,.5)}
  #evxBell .h{padding:12px 14px;border-bottom:1px solid rgba(255,255,255,.08);display:flex;justify-content:space-between;align-items:center;font-weight:800;font-size:14px}
  #evxBell .h small{font-weight:600;opacity:.6;font-size:11px}
  #evxBell .i{display:flex;gap:10px;padding:11px 14px;border-bottom:1px solid rgba(255,255,255,.05);cursor:pointer;text-decoration:none;color:inherit}
  #evxBell .i.u{background:rgba(59,130,246,.10)}
  #evxBell .i b{font-size:13px;display:block}#evxBell .i span{font-size:12px;opacity:.75;display:block;margin-top:2px}
  #evxBell .i em{font-style:normal;font-size:11px;opacity:.5;margin-left:auto;white-space:nowrap}
  #evxBell .e{padding:22px 14px;text-align:center;opacity:.6;font-size:13px}
  #evxBell .a{padding:10px 14px;display:flex;gap:8px;flex-wrap:wrap}
  #evxBell .a button{flex:1;padding:9px;border-radius:10px;border:1px solid rgba(255,255,255,.16);background:transparent;color:#fff;font-weight:700;font-size:12px;cursor:pointer}
  #evxBell .a button.go{background:#2563eb;border-color:#2563eb}
  #evxBell .i{position:relative;padding-right:34px}
  #evxBell .x{position:absolute;top:8px;right:8px;width:24px;height:24px;border-radius:50%;border:0;background:rgba(255,255,255,.08);color:#cbd5e1;font-size:12px;cursor:pointer;line-height:24px;padding:0}
  #evxBell .x:hover{background:rgba(239,68,68,.35);color:#fff}`
  document.head.appendChild(s)
}

function render() {
  if (!root) return
  const chatLine = state.chat ? `<a class="i u" href="/hub/chat.html"><div>💬</div><div><b>${state.chat} new in your chats</b><span>Updates, General and Friends</span></div></a>` : ''
  const list = bellLine(state.drop) + chatLine + (state.items.length
    ? state.items.map((n) => `<a class="i ${n.read_at ? '' : 'u'}" href="${esc(n.url)}"><div>${ICON[n.kind] || '🔔'}</div><div><b>${esc(n.title)}</b><span>${esc(n.body)}</span></div><em>${ago(n.created_at)}</em><button class="x" type="button" data-del="${Number(n.id)}" aria-label="Delete notification" title="Delete">✕</button></a>`).join('')
    : '<div class="e">Nothing yet. Order, claim and mining alerts will show here.</div>')
  const canPush = 'Notification' in window && 'serviceWorker' in navigator && 'PushManager' in window && state.key
  const needAllow = canPush && Notification.permission !== 'granted'
  root.innerHTML = `<button class="b" aria-label="Notifications">🔔${(state.unread + state.chat) ? `<span class="n">${(state.unread + state.chat) > 9 ? '9+' : (state.unread + state.chat)}</span>` : ''}</button>
  ${state.open ? `<div class="p"><div class="h">Evoxera Technology <small>${muted() ? 'Sound off' : 'Sound on'}</small></div>
    <div class="a">${needAllow ? '<button class="go" data-a="allow">Turn on alerts</button>' : ''}<button data-a="mute">${muted() ? '🔇 Sound off' : '🔊 Sound on'}</button>${state.items.length ? '<button data-a="clear">🗑 Clear all</button>' : ''}</div>${list}</div>` : ''}`
  root.querySelector('.b').onclick = toggle
  root.querySelectorAll('[data-a]').forEach((b) => (b.onclick = () => action(b.dataset.a)))
  root.querySelectorAll('[data-del]').forEach((b) => (b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); removeOne(Number(b.dataset.del)) }))
}

// Delete: the row disappears at once; if the server refuses, the next refresh puts it back.
async function removeOne(id) {
  state.items = state.items.filter((n) => n.id !== id)
  state.unread = state.items.filter((n) => !n.read_at).length
  render()
  try { await api('/delete', { method: 'POST', body: JSON.stringify({ id }) }) } catch (_e) { refresh() }
}
async function clearAll() {
  state.items = []; state.unread = 0
  render()
  try { await api('/clear', { method: 'POST' }) } catch (_e) { refresh() }
}

async function toggle() {
  if (justDragged) return
  state.open = !state.open
  render()
  if (state.open && state.unread) {
    try { await api('/read', { method: 'POST' }); state.unread = 0; render() } catch (_e) { /* ignore */ }
  }
}

function action(a) {
  if (a === 'mute') { store.set(MUTE_KEY, muted() ? '0' : '1'); if (!muted()) chime(); render() }
  if (a === 'allow') enablePush()
  if (a === 'clear') clearAll()
}

const b64 = (s) => { const p = '='.repeat((4 - (s.length % 4)) % 4); const r = atob((s + p).replace(/-/g, '+').replace(/_/g, '/')); return Uint8Array.from([...r].map((c) => c.charCodeAt(0))) }

async function enablePush() {
  try {
    const perm = await Notification.requestPermission()
    if (perm !== 'granted') return render()
    const reg = await navigator.serviceWorker.ready
    const sub = (await reg.pushManager.getSubscription()) || (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(state.key) }))
    const j = sub.toJSON()
    await api('/subscribe', { method: 'POST', body: JSON.stringify({ endpoint: j.endpoint, keys: j.keys }) })
    chime()
  } catch (_e) { /* user can try again */ }
  render()
}

async function refresh(first = false) {
  if (!isLoggedIn()) return
  try {
    const r = await api('/list')
    if (r.status !== 'ok') return
    const newest = r.items.length ? r.items[0].id : 0
    const seen = Number(store.get(SEEN_KEY) || 0)
    if (!first && newest > seen && r.unread > 0) { chime(); toast(r.items.find((x) => x.id > seen && !x.read_at)) }
    if (newest > seen) store.set(SEEN_KEY, String(newest))
    state.items = r.items; state.unread = r.unread
    try { const c = await chatCounts({ updates: false }); state.chat = c.general + c.friends } catch (_e) { state.chat = 0 }
    try { state.drop = await getDrop() } catch (_e) { state.drop = null }
    render()
    try { window.dispatchEvent(new Event('evos-bell-count')) } catch (_e) { /* ignore */ }
  } catch (_e) { /* offline: try again next tick */ }
}

async function mount() {
  if (root || !isLoggedIn()) return
  css()
  root = document.createElement('div'); root.id = 'evxBell'
  document.body.appendChild(root)
  restoreBell(); enableDrag()
  try { const c = await (await fetch(`${API}/config`)).json(); state.key = c.push ? c.public_key : '' } catch (_e) { /* push off */ }
  render()
  await refresh(true)
  timer = setInterval(() => { if (document.visibilityState === 'visible') refresh() }, 30000)
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') refresh() })
  document.addEventListener('click', (e) => { if (state.open && root && !e.composedPath().includes(root)) { state.open = false; render() } })
  if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', (e) => { if (e.data && e.data.type === 'evoxera-push') { refresh() } })
}

// ---- drag the bell anywhere; position is remembered on this device ----
let justDragged = false
function placeBell(x, y) {
  if (!root) return
  const W = 42, nx = Math.min(Math.max(4, x), window.innerWidth - W - 4), ny = Math.min(Math.max(4, y), window.innerHeight - W - 4)
  root.style.left = nx + 'px'; root.style.top = ny + 'px'; root.style.right = 'auto'
  root.dataset.v = ny > window.innerHeight / 2 ? 'up' : 'down'
  root.dataset.h = nx > window.innerWidth / 2 ? 'right' : 'left'
  return [nx, ny]
}
function restoreBell() {
  try { const p = JSON.parse(store.get(POS_KEY) || 'null'); if (p && isFinite(p.x) && isFinite(p.y)) placeBell(p.x, p.y); else placeBell(window.innerWidth - 54, 12) } catch (_e) { placeBell(window.innerWidth - 54, 12) }
}
function enableDrag() {
  let start = null
  const onMove = (e) => {
    if (!start) return
    const dx = e.clientX - start.px, dy = e.clientY - start.py
    if (!start.moved && Math.hypot(dx, dy) < 6) return
    start.moved = true
    placeBell(start.x + dx, start.y + dy)
  }
  const onEnd = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onEnd)
    window.removeEventListener('pointercancel', onEnd)
    if (start && start.moved && root) {
      justDragged = true; setTimeout(() => { justDragged = false }, 0)
      const r = root.getBoundingClientRect(); store.set(POS_KEY, JSON.stringify({ x: r.left, y: r.top }))
    }
    start = null
  }
  root.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('.b')) return
    const r = root.getBoundingClientRect()
    start = { px: e.clientX, py: e.clientY, x: r.left, y: r.top, moved: false }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onEnd)
    window.addEventListener('pointercancel', onEnd)
  })
  window.addEventListener('resize', restoreBell)
}

function unmount() { if (timer) clearInterval(timer); timer = null; if (root) root.remove(); root = null }

function boot() { if (isLoggedIn()) mount() }
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot()
onAuthChange(() => { if (isLoggedIn()) mount(); else unmount() })
