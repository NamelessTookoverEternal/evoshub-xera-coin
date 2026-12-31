// DefenseCore: reads the security log from the server. The server decides who may read it (every admin role except
// investor). Nothing on this page is trusted to protect anything.
import { API_BASE, authHeaders, token } from './admin-console-session.js'
import { explain } from './defensecore-explain.js'

const $ = (id) => document.getElementById(id)
const LEVELS = ['info', 'notice', 'warning', 'high', 'critical']
const AREAS = [['', 'All areas'], ['identity', 'Sign-ins and accounts'], ['admin_activity', 'Admin activity'], ['api', 'API access'], ['incident', 'Incidents'], ['integrity', 'System integrity'], ['infrastructure', 'Infrastructure']]
const MODS = [
  ['Sign-ins', 'Admin sign-ins, failed attempts and lockouts, plus XERA account events.', 'Live'],
  ['Admin activity', 'Who changed what, and when: roles, access and approval decisions.', 'Live'],
  ['API access', 'Unusual or repeated requests.', 'Planned'],
  ['Incidents', 'Record, contain and close security problems.', 'Planned'],
  ['System integrity', 'Unexpected setting or code changes.', 'Planned'],
  ['Infrastructure', 'Servers, database and hosting health.', 'Later'],
]
const seenKeys = new Set()   // events already shown; a serious one that is new pops up once
let firstLoad = true
const state = { hours: 24, level: '', area: '', data: null }
let timer = null

const msg = (t) => { $('dcMsg').textContent = t || '' }
function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n }
function ago(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86400)} d ago`
}
const areaName = (a) => (AREAS.find(([id]) => id === a) || [a, a])[1]

function drawLevels() {
  const box = $('dcLevels'); box.textContent = ''
  const stats = (state.data && state.data.stats) || {}
  LEVELS.forEach((l) => {
    const n = stats[l] || 0
    const b = el('button', `dc-lv${n && (l === 'high' || l === 'critical') ? ' hot' : ''}`)
    b.type = 'button'; b.dataset.l = l; b.setAttribute('aria-pressed', state.level === l ? 'true' : 'false')
    b.append(el('b', '', String(n)), el('span', '', l))
    box.append(b)
  })
}
function drawAreas() {
  const box = $('dcAreas'); box.textContent = ''
  AREAS.slice(0, 3).forEach(([id, label]) => {
    const b = el('button', 'dc-chip', label)
    b.type = 'button'; b.dataset.a = id; b.setAttribute('aria-pressed', state.area === id ? 'true' : 'false')
    box.append(b)
  })
}
const RANK = { info: 0, notice: 1, warning: 2, high: 3, critical: 4 }
const open = new Set()   // cards the reader has opened; kept across refreshes
const stamp = (iso) => new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

// Most events seen inside any BURST_MIN-minute stretch. Events arrive newest first.
const BURST_AT = 5, BURST_MIN = 10
function burstOf(events) {
  const t = events.map((e) => new Date(e.at).getTime()).filter((x) => !Number.isNaN(x))
  let best = { n: 0, at: 0 }, j = 0
  for (let i = 0; i < t.length; i++) {
    while (t[j] - t[i] > BURST_MIN * 60000) j++
    if (i - j + 1 > best.n) best = { n: i - j + 1, at: t[i] }
  }
  return best
}

// Events with the same title and area become one card. Click a card to see each event inside it.
function groupEvents(events) {
  const map = new Map()
  events.forEach((e) => {
    const key = `${e.area}|${e.title}`
    let g = map.get(key)
    if (!g) { g = { key, title: e.title, area: e.area, level: e.level, events: [], people: new Set() }; map.set(key, g) }
    g.events.push(e)
    if (RANK[e.level] > RANK[g.level]) g.level = e.level
    if (e.who) g.people.add(e.who)
  })
  map.forEach((g) => {
    g.burst = burstOf(g.events)
    // A quiet event type that suddenly comes in a rush deserves a closer look: show it one level higher (display only).
    if (g.burst.n >= BURST_AT && g.level === 'info') g.level = 'notice'
  })
  return [...map.values()].sort((a, b) => RANK[b.level] - RANK[a.level] || new Date(b.events[0].at) - new Date(a.events[0].at))
}
function drawCard(g, i) {
  const card = el('article', 'dc-card'); card.dataset.l = g.level
  const id = `dcb${i}`
  const head = el('button', 'dc-card-h'); head.type = 'button'; head.dataset.k = g.key
  const isOpen = open.has(g.key)
  head.setAttribute('aria-expanded', isOpen ? 'true' : 'false'); head.setAttribute('aria-controls', id)
  const t = el('span', 'dc-card-t')
  const who = g.people.size ? ` · ${g.people.size} ${g.people.size === 1 ? 'person' : 'people'}` : ''
  const ex = explain(g.title, g.level)
  t.append(el('b', '', g.title), el('small', '', `${areaName(g.area)}${who} · latest ${ago(g.events[0].at)}`), ...(ex.known ? [el('span', 'dc-card-s', ex.short)] : []), ...(g.burst && g.burst.n >= BURST_AT ? [el('span', 'dc-card-burst', `${g.burst.n} within ${BURST_MIN} minutes`)] : []))
  const n = el('span', 'dc-card-n', String(g.events.length)); n.title = `${g.events.length} ${g.events.length === 1 ? 'event' : 'events'}`
  head.append(t, el('i', 'dc-lvl', g.level), n, el('span', 'dc-chev'))
  const body = el('div', 'dc-card-b'); body.id = id; body.hidden = !isOpen
  if (g.burst && g.burst.n >= BURST_AT) {
    const b = el('p', 'dc-burst')
    b.append(el('b', '', `${g.burst.n} in ${BURST_MIN} minutes`), document.createTextNode(` around ${stamp(new Date(g.burst.at).toISOString())}. A rush like this is more likely a bot or a loop than a person, so the card is shown one level higher.`))
    body.append(b)
  }
  const why = el('div', 'dc-why')
  ;[['What happened', ex.what], ['Usual reason', ex.why], ['What to do', ex.todo]].forEach(([k, v]) => {
    const p = el('p'); p.append(el('b', '', k), document.createTextNode(v)); why.append(p)
  })
  body.append(why)
  g.events.slice(0, 100).forEach((e) => {
    const row = el('div', 'dc-row')
    const tm = el('time', '', stamp(e.at)); tm.dateTime = e.at; tm.title = new Date(e.at).toLocaleString()
    row.append(tm)
    const detail = e.detail === 'XERA account event' ? '' : e.detail
    const txt = el('span', '', [e.who || (ex.anon && !detail ? ex.anon : ''), detail].filter(Boolean).join(' · ') || 'No more detail')
    if (e.level !== g.level) txt.append(el('i', 'dc-lvl', e.level))
    row.append(txt); body.append(row)
  })
  if (g.events.length > 100) body.append(el('p', 'dc-more', `Showing the latest 100 of ${g.events.length}. Narrow the time window to see the rest.`))
  card.append(head, body)
  return card
}
function drawList() {
  const list = $('dcList'); list.textContent = ''
  const events = (state.data && state.data.events) || []
  const groups = groupEvents(events)
  $('dcCount').textContent = state.data ? `${events.length} ${events.length === 1 ? 'event' : 'events'} in ${groups.length} ${groups.length === 1 ? 'card' : 'cards'}` : ''
  if (!events.length) {
    const d = el('div', 'dc-empty')
    d.append(el('b', '', state.level || state.area ? 'Nothing matches this filter.' : 'Nothing to report in this window.'),
      document.createTextNode(state.level || state.area ? 'Clear the filter or widen the time window.' : 'Events appear here as admins sign in, access changes and approvals are decided.'))
    list.append(d); return
  }
  groups.forEach((g, i) => list.append(drawCard(g, i)))
}
function drawMods() {
  const box = $('dcMods'); box.textContent = ''
  MODS.forEach(([name, desc, status]) => {
    const m = el('div', `dc-mod${status === 'Live' ? ' live' : ''}`)
    m.append(el('b', '', name), el('small', '', desc), el('em', '', status)); box.append(m)
  })
}
function showBlocked(title, text, link) {
  $('dcLevels').textContent = ''; $('dcAreas').textContent = ''; $('dcCount').textContent = ''
  const list = $('dcList'); list.textContent = ''
  const d = el('div', 'dc-empty'); d.append(el('b', '', title), document.createTextNode(text))
  if (link) { d.append(document.createTextNode(' ')); const a = el('a', '', link[0]); a.href = link[1]; d.append(a) }
  list.append(d)
}

// Only high and critical events pop up, and only when new since the page opened. Everything else waits in its card.
function popNew(events) {
  const fresh = events.filter((e) => !seenKeys.has(e.key))
  events.forEach((e) => seenKeys.add(e.key))
  if (firstLoad) { firstLoad = false; return }
  fresh.filter((e) => RANK[e.level] >= RANK.high).slice(0, 3).forEach((e) => {
    const t = el('div', 'dc-pop', `${e.title}${e.who ? ' \u00b7 ' + e.who : ''}`)
    t.setAttribute('role', 'alert'); t.dataset.l = e.level
    document.body.append(t); setTimeout(() => t.remove(), 9000)
  })
}

async function load() {
  msg('')
  if (!token()) return showBlocked('You are not signed in.', 'Sign in to the admin console, then open DefenseCore again.', ['Sign in', '/phasepage'])
  const q = new URLSearchParams({ hours: String(state.hours), limit: '600' })
  if (state.level) q.set('level', state.level)
  if (state.area) q.set('area', state.area)
  try {
    const res = await fetch(`${API_BASE}/api/admin/central/security?${q}`, { headers: authHeaders() })
    if (res.status === 401) return showBlocked('Your session has ended.', 'Sign in again to continue.', ['Sign in', '/phasepage'])
    if (res.status === 403) return showBlocked('You do not have access to DefenseCore.', 'It is open to admins. If you are one, ask the owner to check your role.')
    if (!res.ok) throw new Error(String(res.status))
    state.data = await res.json()
    $('dcSub').textContent = `Security events across the platform. Updated ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`
    drawLevels(); drawAreas(); drawList(); popNew(state.data.events || [])
  } catch (e) { msg('Could not load the security log. Check your connection and refresh.') }
}

$('dcLevels').addEventListener('click', (e) => { const b = e.target.closest('.dc-lv'); if (!b) return; state.level = state.level === b.dataset.l ? '' : b.dataset.l; load() })
$('dcAreas').addEventListener('click', (e) => { const b = e.target.closest('.dc-chip'); if (!b) return; state.area = b.dataset.a; load() })
$('dcList').addEventListener('click', (e) => {
  const h = e.target.closest('.dc-card-h'); if (!h) return
  const now = h.getAttribute('aria-expanded') !== 'true'
  h.setAttribute('aria-expanded', String(now)); h.nextElementSibling.hidden = !now
  if (now) open.add(h.dataset.k); else open.delete(h.dataset.k)
})
$('dcHours').addEventListener('change', (e) => { state.hours = Number(e.target.value) || 24; load() })
$('dcRefresh').addEventListener('click', load)
function schedule() { clearInterval(timer); timer = setInterval(() => { if (!document.hidden) load() }, 60000) }
document.addEventListener('visibilitychange', () => { if (!document.hidden) load() })

// The Control centre is the founder's console: only the owner is pointed back to it.
fetch(`${API_BASE}/api/admin/central/me`, { headers: authHeaders() }).then((r) => (r.ok ? r.json() : null)).then((m) => { if (m && m.owner) $('dcBack').hidden = false }).catch(() => {})

drawMods(); drawAreas(); load(); schedule()
