// Central administration: one entry point, sections drawn from what the server says this person may do.
// The server decides everything; hiding a button here is only a courtesy, never the protection.
import { API_BASE, authHeaders, token } from './admin-console-session.js'

const $ = (id) => document.getElementById(id)
const msg = (t, ok) => { const m = $('acMsg'); m.textContent = t || ''; m.classList.toggle('ok', !!ok) }
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
let me = null
let tab = 'overview'

async function api(path, opts = {}) {
  const res = await fetch(`${API_BASE}/api/admin/central${path}`, { ...opts, headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(opts.headers || {}) } })
  let data = null
  try { data = await res.json() } catch (e) { /* empty */ }
  if (!res.ok) throw new Error((data && typeof data.detail === 'string' && data.detail) || `Request failed (${res.status})`)
  return data
}
async function devApi(path = '') {
  const res = await fetch(`${API_BASE}/api/admin/developers${path}`, { headers: authHeaders() })
  const data = await res.json().catch(() => null)
  if (!res.ok) throw new Error((data && data.detail) || `Request failed (${res.status})`)
  return data
}

const can = (p) => me && me.permissions.includes(p)
// Dashboards, grouped by what they are for. A group with nothing the person may open is not drawn.
const AREA_GROUPS = [
  ['Operations', [
    ['hub_admin', 'Original Admin Console', '/phasepage'],
    ['evosdata', 'Evosdata (DashXERA)', '/evosdata/dashxera'],
    ['xera', 'XERA administration', '/admin-xera-wallet.html'],
  ]],
  ['Platform', [
    ['developers', 'Developer Integrations', '#developers'],
    ['evosgpt', 'EVOSGPT', null],
    ['school', 'Evox School', null],
  ]],
  ['Security', [
    ['defensecore', 'DefenseCore', '/admin-defensecore.html'],
  ]],
  ['Business', [
    ['support', 'Customer Care', null],
    ['finance', 'Finance and Reports', null],
    ['reports', 'Business reports', null],
  ]],
]
const levelOf = (p) => (me.access && me.access[p]) || 'none'

const ICON = {
  overview: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
  approvals: '<path d="M9 12l2 2 4-4"/><circle cx="12" cy="12" r="9"/>',
  developers: '<path d="M8 8l-4 4 4 4"/><path d="M16 8l4 4-4 4"/><path d="M14 5l-4 14"/>',
  people: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6"/><path d="M16 5.5a3 3 0 010 5.8"/><path d="M18 14.3c1.8.8 3 2.6 3 4.7"/>',
  audit: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/><path d="M9 13h7M9 17h7"/>',
  summary: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  records: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/>',
  drop: '<path d="M12 3v12m0 0-4-4m4 4 4-4M5 21h14"/>',
  networks: '<path d="M5 12a7 7 0 0 1 14 0M8.5 12a3.5 3.5 0 0 1 7 0"/><circle cx="12" cy="16" r="1.2"/>',
  gifts: '<path d="M20 12v9H4v-9"/><path d="M2 7h20v5H2z"/><path d="M12 21V7"/><path d="M12 7H8a2.5 2.5 0 010-5C11 2 12 7 12 7z"/><path d="M12 7h4a2.5 2.5 0 000-5C13 2 12 7 12 7z"/>',
}
const SECTIONS = [
  ['Command', [['overview', 'Overview', 'Overview', 'What needs you, and where you can work.']]],
  ['Decisions', [
    ['approvals', 'Approvals', 'Approvals', 'Requests sent by admins. Critical ones always wait for the owner.'],
    ['developers', 'Projects', 'Developer projects', 'Projects waiting for a review, and the ones already live.'],
  ]],
  ['Access', [['people', 'People', 'People and roles', 'Everyone with admin access, grouped under their role.']]],
  ['Rewards', [
    ['gifts', 'Gifts', 'Weekend gifts', 'Gift days, gifts and codes. Only the owner can change these.'],
    ['drop', 'Free data drop', 'Scheduled free data drop', 'Announce a drop to everyone: the order window, the drop time and the channel. Owner only.'],
  ]],
  ['Sales', [['networks', 'Networks', 'Network switches', 'Turn a whole network, or one bundle, off or on. Owner only.']]],
  ['Community', [['chat', 'Chat', 'Chat', 'Reported messages, the General room note and room controls. Owner only.']]],
  ['Records', [['records', 'Reports', 'Reports', 'Totals, and everything that changed, grouped by product.']]],
]
const NEEDS = { overview: () => true, gifts: () => !!(me && me.owner), drop: () => !!(me && me.owner), networks: () => !!(me && me.owner), chat: () => !!(me && me.owner), approvals: () => can('admin:approvals:view'), developers: () => can('developers:submissions:view'), people: () => can('admin:users:view'), records: () => can('admin:audit:view') || can('reports:summary:view') }
let counts = { approvals: 0, developers: 0 }

function tabs() {
  const visible = SECTIONS.map(([g, items]) => [g, items.filter(([id]) => NEEDS[id]())]).filter(([, items]) => items.length)
  const flat = visible.flatMap(([, items]) => items)
  const nav = $('acTabs')
  nav.hidden = flat.length < 2
  if (!flat.some(([id]) => id === tab)) tab = 'overview'
  nav.innerHTML = visible.map(([g, items]) => `<span class="ac-group">${g}</span>` + items.map(([id, label]) => {
    const n = counts[id] || 0
    return `<button type="button" class="ac-link" data-tab="${id}" ${id === tab ? 'aria-current="page"' : ''}><svg viewBox="0 0 24 24" aria-hidden="true">${ICON[id]}</svg><span>${label}</span>${n ? `<em class="ac-count" aria-label="${n} waiting">${n}</em>` : ''}</button>`
  }).join('')).join('')
  const cur = flat.find(([id]) => id === tab)
  if (cur) { $('acTitle').textContent = cur[2]; $('acSubtitle').textContent = cur[3] }
}

const initial = (t) => esc((t || '?').trim().charAt(0).toUpperCase() || '?')
const PILL = { pending: 'wait', pending_review: 'wait', approved: 'good', executed: 'good', auto_approved: 'good', rejected: 'bad', revoked: 'bad', suspended: 'bad', failed: 'bad', cancelled: 'bad' }
const pill = (status) => `<span class="ac-pill ${PILL[status] || ''}">${esc(String(status).replace(/_/g, ' '))}</span>`
const ago = (d) => new Date(d).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

async function loadCounts() {
  const tryGet = async (fn) => { try { return await fn() } catch (e) { return null } }
  const [a, d] = await Promise.all([
    can('admin:approvals:view') ? tryGet(() => api('/approvals?status=pending')) : null,
    can('developers:submissions:view') ? tryGet(() => devApi('?status=pending_review')) : null,
  ])
  counts = { approvals: a ? a.requests.length : 0, developers: d ? d.submissions.length : 0 }
  return { a, d }
}

// Owner-only live cards. Each fails quiet: a card that cannot load is simply not drawn.
async function todayCards() {
  const box = $('acToday'); if (!box) return
  const get = async (path) => { try { const r = await fetch(`${API_BASE}${path}`, { headers: authHeaders() }); return r.ok ? await r.json() : null } catch (e) { return null } }
  const [g, f] = await Promise.all([get('/api/admin/gift-day/overview'), get('/api/admin/gift-day/referral-config')])
  const cards = []
  if (g) {
    const b = g.budget || {}, t = g.totals || {}
    cards.push(`<button type="button" class="ac-card" data-goto="gifts"><span class="ac-card-k">Free data</span>
      <b>${g.today_is_gift_day ? 'Gift day is on' : 'No gift day today'}</b>
      <small>${g.today_is_gift_day ? `${t.open ?? 0} codes open, ${t.used ?? 0} used` : 'Weekend gift days are set in Gifts'}</small>
      <small>Pool today: GH\u20b5${Number(b.pool || 0).toLocaleString(undefined, { maximumFractionDigits: 2 })} (${esc(b.mode || 'fixed')})</small></button>`)
  }
  if (f && f.config) {
    cards.push(`<button type="button" class="ac-card" data-goto="gifts"><span class="ac-card-k">Friend rewards</span>
      <b>${f.config.enabled ? 'On' : 'Paused'}</b>
      <small>${(f.config.prizes || []).length} prizes, up to ${f.config.monthly_cap} claims per person a month</small></button>`)
  }
  box.innerHTML = cards.join('')
}

async function overview() {
  const groups = AREA_GROUPS.map(([title, areas]) => {
    const tiles = areas.filter(([p]) => levelOf(p) !== 'none').map(([p, name, href]) => {
      const lv = levelOf(p)
      const badge = `<span class="ac-badge ${lv}">${lv === 'manage' ? 'Manage' : 'View only'}</span>`
      const inner = `<span class="ac-ava">${initial(name)}</span><span class="ac-tile-t"><b>${esc(name)}</b><small>${href ? 'Open' : 'Not ready yet'}</small></span>${badge}`
      return href
        ? `<a class="ac-tile" href="${esc(href)}" ${href.startsWith('#') ? 'data-goto="' + href.slice(1) + '"' : ''}>${inner}</a>`
        : `<div class="ac-tile off">${inner}</div>`
    })
    return tiles.length ? `<h2 class="ac-h">${title}</h2><div class="ac-tiles">${tiles.join('')}</div>` : ''
  }).join('')
  if (!groups && !me.owner) { $('acBody').innerHTML = '<div class="ac-panel">You are signed in, but no administration area has been assigned to you yet. Ask the owner.</div>'; return }
  $('acBody').innerHTML = `<h2 class="ac-h">Needs you</h2><div id="acNeeds" class="ac-needs"></div>
    <h2 class="ac-h">At a glance</h2><div class="ac-stats" id="acStats"></div>
    ${me.owner ? '<div class="ac-cards" id="acToday"></div>' : ''}
    ${groups ? `<h2 class="ac-h" style="margin-top:22px">Your areas</h2>${groups}` : ''}`
  if (me.owner) todayCards()
  const { a, d } = await loadCounts()
  tabs()
  const needs = []
  if (counts.approvals) needs.push(`<button type="button" class="ac-need" data-goto="approvals"><b>${counts.approvals}</b><span><strong>${counts.approvals === 1 ? 'request is' : 'requests are'} waiting for approval</strong><small>Routine ones run by themselves after the wait time</small></span><i aria-hidden="true">›</i></button>`)
  if (counts.developers) needs.push(`<button type="button" class="ac-need" data-goto="developers"><b>${counts.developers}</b><span><strong>${counts.developers === 1 ? 'project needs' : 'projects need'} a review</strong><small>Developers are waiting to hear back</small></span><i aria-hidden="true">›</i></button>`)
  if (a || d) $('acNeeds').innerHTML = needs.join('') || '<div class="ac-need ac-clear" style="cursor:default"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span><strong>All clear</strong><small>Nothing is waiting for you right now.</small></span></div>'
  else $('acNeeds').remove()
  const stats = []
  if (a) stats.push([counts.approvals, 'Waiting for approval'])
  if (d) stats.push([counts.developers, 'Projects to review'])
  if (can('admin:users:view')) { try { stats.push([(await api('/users')).users.length, 'Admins']) } catch (e) { /* empty */ } }
  const box = $('acStats')
  if (box) box.innerHTML = stats.map(([n, l]) => `<div class="ac-stat"><b>${n}</b><span>${l}</span></div>`).join('')
}

async function approvals() {
  const body = $('acBody')
  body.innerHTML = '<p class="ac-meta">Loading…</p>'
  const { requests } = await api('/approvals')
  const rows = requests.map((r) => {
    const open = r.status === 'pending'
    const when = r.auto_approve_at ? `Runs by itself ${ago(r.auto_approve_at)} unless you reject it` : 'Waits for you. It never runs by itself.'
    const acts = open && me.owner ? `<div class="ac-actions"><button class="ac-btn" data-decide="${r.id}" data-yes="1">Approve</button><button class="ac-btn no" data-decide="${r.id}">Reject</button></div>` : ''
    return `<article class="ac-item"><div class="ac-item-h"><b>${esc(r.action_type.replace(/[._]/g, ' '))}</b>${pill(r.status)}</div>
      <span class="ac-meta">#${r.id} · sent by admin ${r.submitted_by} · ${ago(r.submitted_at)}</span>
      ${open ? `<span class="ac-meta">${esc(when)}</span>` : ''}<code class="ac-code">${esc(JSON.stringify(r.payload))}</code>${acts}</article>`
  })
  body.innerHTML = `<div class="ac-list">${rows.join('') || '<div class="ac-panel">No requests yet.</div>'}</div>`
}

async function developers() {
  const body = $('acBody')
  body.innerHTML = '<p class="ac-meta">Loading…</p>'
  const { submissions } = await devApi()
  const canReview = can('developers:submissions:review')
  const rows = submissions.map((s) => {
    const rv = (s.reviews || []).map((v) => `${esc(v.decision.replace(/_/g, ' '))}${v.note ? ': ' + esc(v.note) : ''}`).join(' · ')
    const acts = canReview && s.status === 'pending_review' ? `<div class="ac-actions">
        <button class="ac-btn" data-rev="${s.id}" data-d="recommend_approve">Recommend approve</button>
        <button class="ac-btn no" data-rev="${s.id}" data-d="recommend_reject">Recommend reject</button>
        <button class="ac-btn ghost" data-rev="${s.id}" data-d="request_changes">Ask for changes</button>
        <button class="ac-btn" data-final="developers.approve" data-sid="${s.id}">Send for final approval</button>
        <button class="ac-btn no" data-final="developers.reject" data-sid="${s.id}">Send for final rejection</button></div>` : ''
    const ownerActs = s.status === 'approved' && canReview ? `<div class="ac-actions"><button class="ac-btn no" data-final="developers.suspend" data-sid="${s.id}">Request suspend</button><button class="ac-btn no" data-final="developers.revoke" data-sid="${s.id}">Request revoke</button></div>` : ''
    const who = s.developer_name ? `${esc(s.developer_name)} · ${esc(s.contact_email)}` : '<span class="ac-view-only">Contact details hidden</span>'
    return `<article class="ac-item"><div class="ac-item-h"><b>${esc(s.project_name)}</b>${pill(s.status)}</div>
      <span class="ac-meta">${esc(s.domain)} · ${who}</span><p class="ac-text">${esc(s.description)}</p>
      <span class="ac-meta">Wants: ${esc((s.requested_permissions || []).join(', ') || 'nothing listed')}</span>${rv ? `<span class="ac-meta">Review: ${rv}</span>` : ''}${acts}${ownerActs}</article>`
  })
  body.innerHTML = `${canReview ? '' : '<p class="ac-view-only">View only</p>'}<div class="ac-list">${rows.join('') || '<div class="ac-panel">No submissions yet.</div>'}</div>`
}

let allRoles = []
const roleName = (id) => (allRoles.find((r) => r.id === id) || {}).name || id

// One person: real name and username, with the owner's role picker on the same row.
function personRow(u, inRole) {
  const isOwner = (u.roles || []).includes('owner')
  const current = (u.roles || []).length === 1 ? u.roles[0] : ''
  const options = allRoles.filter((r) => r.id !== 'owner').map((r) => `<option value="${esc(r.id)}" ${r.id === current ? 'selected' : ''}>${esc(r.name)}</option>`).join('')
  const picker = me.owner && !isOwner ? `<form class="ac-form row"><input type="hidden" name="username" value="${esc(u.username)}">
      <label>Role<select name="role"><option value="">Choose a role…</option>${options}<option value="none">Remove admin access</option></select></label>
      <button class="ac-btn" data-act="assign">Save</button>
      ${(u.roles || []).length ? '<button class="ac-btn no" data-act="suspend" type="button">Suspend access</button>' : ''}</form>` : ''
  const others = (u.roles || []).filter((r) => r !== inRole && !isOwner).map(roleName)
  const also = others.length ? `<span class="ac-chip">Also: ${esc(others.join(', '))}</span>` : ''
  const name = u.full_name || 'No name set'
  return `<div class="ac-person"><div class="ac-person-h"><span class="ac-ava">${initial(u.full_name || u.username)}</span>
    <span class="ac-person-t"><b>${esc(name)}</b><small>@${esc(u.username)}</small></span>${also}</div>${picker}</div>`
}

function roleCard(id, name, desc, members) {
  return `<article class="ac-role" data-tone="${esc(id)}"><div class="ac-role-h"><div><h3>${esc(name)}</h3><p>${esc(desc || '')}</p></div><span class="ac-role-n">${members.length}</span></div>${members.map((u) => personRow(u, id)).join('')}</article>`
}

async function people() {
  const body = $('acBody')
  body.innerHTML = '<p class="ac-meta">Loading…</p>'
  const [{ users }, { roles }] = await Promise.all([api('/users'), api('/roles')])
  allRoles = roles
  const search = me.owner ? `<div class="ac-panel"><h2 class="ac-h" style="margin:0 0 10px">Give someone a role</h2><form class="ac-form row">
      <label>Name or username<input name="q" autocapitalize="none" autocomplete="off" required placeholder="Start typing a name"></label>
      <button class="ac-btn" data-act="search">Search</button></form><div id="acFound"></div></div>` : '<p class="ac-view-only">View only. Only the owner can change access.</p>'
  // The owner appears once, under Owner. Everyone else appears under each role they hold.
  const cards = []
  const owners = users.filter((u) => (u.roles || []).includes('owner'))
  const ordered = [...roles].sort((x, y) => (x.id === 'owner' ? -1 : y.id === 'owner' ? 1 : 0))
  const empty = []
  for (const r of ordered) {
    const members = r.id === 'owner' ? owners : users.filter((u) => (u.roles || []).includes(r.id) && !owners.includes(u))
    if (members.length) cards.push(roleCard(r.id, r.name, r.description, members))
    else if (r.id !== 'owner') empty.push(r.name)
  }
  const noRole = users.filter((u) => !(u.roles || []).length)
  if (noRole.length) cards.push(roleCard('none', 'Signed in, no role yet', 'Can sign in to the console but opens nothing until given a role.', noRole))
  body.innerHTML = `${search}<div class="ac-roles" style="margin-top:2px">${cards.join('') || '<div class="ac-panel">No admins yet.</div>'}</div>${empty.length ? `<p class="ac-quiet">Roles nobody holds yet: ${esc(empty.join(', '))}.</p>` : ''}`
}

const PRODUCT_NAME = { evosdata: 'EVOS Data', xera: 'XERA', hub: 'EVOS Hub', evosgpt: 'EVOSGPT', developers: 'Developers', school: 'Evox School', admin: 'Administration' }
const productName = (p) => PRODUCT_NAME[String(p || '').toLowerCase()] || (p ? String(p).replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : 'General')
// Actions that change money, access or accounts are flagged so the owner can find them quickly.
const SENSITIVE = /delete|remove|revoke|suspend|freeze|ban|reset|role|permission|wallet|refund|payout|withdraw|owner|approve/i

function auditCard(name, items) {
  const flagged = items.filter((e) => SENSITIVE.test(e.action)).length
  const row = (e) => `<div class="ac-row"><b>${esc(e.action.replace(/_/g, ' '))}${SENSITIVE.test(e.action) ? ' <span class="ac-pill warn">sensitive</span>' : ''}</b>
    <span class="ac-meta">${new Date(e.at).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })} \u00b7 by ${esc(e.actor ?? 'system')} ${esc(e.target || '')}</span>
    ${e.new ? `<span class="ac-meta">${esc(JSON.stringify(e.previous) || '')} \u2192 ${esc(JSON.stringify(e.new))}</span>` : ''}</div>`
  const first = items.slice(0, 5).map(row).join('')
  const rest = items.slice(5).map(row).join('')
  return `<div class="ac-panel ac-pg"><div class="ac-pg-h"><b>${esc(name)}</b><span class="ac-meta">${items.length} change${items.length === 1 ? '' : 's'}${flagged ? ` \u00b7 ${flagged} sensitive` : ''}</span></div>
    ${first}${rest ? `<details class="ac-more"><summary>Show ${items.length - 5} more</summary>${rest}</details>` : ''}</div>`
}

// Chat moderation (owner only): the General room note, pause switches and reported messages.
async function chatAdmin() {
  const body = $('acBody')
  const call = async (path, method = 'GET', data) => {
    const res = await fetch(`${API_BASE}/api/admin/chat${path}`, { method, headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: data ? JSON.stringify(data) : undefined })
    const j = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(j.detail || `Request failed (${res.status})`)
    return j
  }
  let d
  try { d = await call('/overview') } catch (e) { body.innerHTML = `<div class="ac-panel">${esc(e.message)}</div>`; return }
  const g = d.general
  body.innerHTML = `<h2 class="ac-h">General room</h2>
    <div class="ac-panel"><label class="ac-meta" for="acPin">Pinned note (everyone sees it at the top)</label>
      <textarea id="acPin" rows="2" maxlength="300" style="width:100%;margin:6px 0">${esc(g.pinned)}</textarea>
      <div class="ac-row" style="flex-direction:row;gap:8px;flex-wrap:wrap">
        <button class="ac-pill" id="acPinSave">Save note</button>
        <button class="ac-pill" id="acLinks">${g.links_allowed ? 'Turn links off' : 'Allow links'}</button>
        <button class="ac-pill ${g.frozen ? 'warn' : ''}" id="acFreeze">${g.frozen ? 'Resume room' : 'Pause room'}</button>
      </div></div>
    <h2 class="ac-h" style="margin-top:22px">Reported messages (${d.reports.length})</h2>
    ${d.reports.length ? d.reports.map((r) => `<div class="ac-panel" data-r="${r.id}"><b>${esc(r.author ? '@' + r.author : 'user')}</b> <span class="ac-meta">in ${esc(r.room_id)}</span>
      <div style="margin:6px 0">${r.deleted ? '<i>Already deleted</i>' : esc(r.body)}</div>${r.reason ? `<div class="ac-meta">Reason: ${esc(r.reason)}</div>` : ''}
      <div class="ac-row" style="flex-direction:row;gap:8px;margin-top:8px">${r.deleted ? '' : `<button class="ac-pill warn" data-del="${r.message_id}">Delete message</button>`}
      ${r.author_id ? `<button class="ac-pill" data-mute="${r.author_id}" data-room="${esc(r.room_id)}">Mute 24h</button>` : ''}<button class="ac-pill" data-close="${r.id}">Dismiss</button></div></div>`).join('') : '<div class="ac-panel">No open reports.</div>'}
    ${d.frozen_rooms.length ? `<p class="ac-meta">Paused rooms: ${d.frozen_rooms.map(esc).join(', ')}</p>` : ''}`
  const act = async (fn) => { try { await fn(); await chatAdmin() } catch (e) { $('acMsg').textContent = e.message } }
  $('acPinSave').onclick = () => act(() => call('/rooms/general/pin', 'POST', { text: $('acPin').value }))
  $('acLinks').onclick = () => act(() => call('/rooms/general/links', 'POST', { allowed: !g.links_allowed }))
  $('acFreeze').onclick = () => act(() => call('/rooms/general/freeze', 'POST', { allowed: !g.frozen }))
  body.querySelectorAll('[data-del]').forEach((b) => { b.onclick = () => act(() => call(`/messages/${b.dataset.del}`, 'DELETE')) })
  body.querySelectorAll('[data-close]').forEach((b) => { b.onclick = () => act(() => call(`/reports/${b.dataset.close}/close`, 'POST')) })
  body.querySelectorAll('[data-mute]').forEach((b) => { b.onclick = () => act(() => call(`/rooms/${encodeURIComponent(b.dataset.room)}/mute`, 'POST', { user_id: Number(b.dataset.mute), hours: 24 })) })
}

// Owner calls for the drop and network switches.
async function ownerCall(path, method = 'GET', data) {
  const res = await fetch(`${API_BASE}/api/admin${path}`, { method, headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: data ? JSON.stringify(data) : undefined })
  const j = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error((typeof j.detail === 'string' && j.detail) || `Request failed (${res.status})`)
  return j
}
const stamp = (h) => { const d = new Date(Date.now() + h * 3600e3); d.setMinutes(0, 0, 0); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16) }
const pretty = (iso) => new Date(iso).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })

// Scheduled free data drop. It announces and counts orders; the codes themselves are posted in the channel.
async function dropAdmin() {
  const body = $('acBody')
  let d
  try { d = await ownerCall('/drop') } catch (e) { body.innerHTML = `<div class="ac-panel">${esc(e.message)}</div>`; return }
  const c = d.current
  const live = c ? `<div class="ac-panel"><b>${esc(c.title)}</b> <span class="ac-meta">${esc(c.phase)}</span>
      <div class="ac-meta">${esc(c.prize)}</div>
      <div class="ac-meta">Orders: ${pretty(c.window_start)} to ${pretty(c.window_end)} · ${c.orders_needed} needed · Drop ${pretty(c.drop_at)}</div>
      <div class="ac-stats" style="margin-top:8px"><div class="ac-stat"><b>${c.people}</b><span>people ordered in the window</span></div><div class="ac-stat"><b>${c.qualified}</b><span>qualify so far</span></div></div>
      <div class="ac-row" style="flex-direction:row;gap:8px;margin-top:10px"><button class="ac-pill warn" id="acDropEnd">End this drop</button></div></div>` : '<div class="ac-panel">No drop is running. Everyone sees the banner as soon as you publish one.</div>'
  body.innerHTML = `<h2 class="ac-h">Current drop</h2>${live}
    <h2 class="ac-h" style="margin-top:22px">New drop</h2>
    <form class="ac-panel ac-form" id="acDropForm">
      <label class="ac-meta">Title<input name="title" maxlength="80" value="Free data drop" required></label>
      <label class="ac-meta">Prize (shown to everyone)<input name="prize" maxlength="120" placeholder="1GB MTN, 40 codes"></label>
      <label class="ac-meta">Announce at<input type="datetime-local" name="announce_at" value="${stamp(0)}"></label>
      <label class="ac-meta">Order window opens<input type="datetime-local" name="window_start" value="${stamp(1)}" required></label>
      <label class="ac-meta">Order window closes<input type="datetime-local" name="window_end" value="${stamp(10)}" required></label>
      <label class="ac-meta">Paid orders needed<input type="number" name="orders_needed" min="1" max="50" value="3"></label>
      <label class="ac-meta">Codes drop at<input type="datetime-local" name="drop_at" value="${stamp(12)}" required></label>
      <label class="ac-meta">Channel link<input name="channel_url" value="https://whatsapp.com/channel/0029VaTrnsZEgGfFXkIcjt1M"></label>
      <label class="ac-meta">Extra line (optional)<input name="note" maxlength="300" placeholder="Codes go fast, be quick."></label>
      <button class="ac-btn" type="submit">Publish and announce to everyone</button></form>
    <p class="ac-meta">Publishing replaces any drop that is running. The normal free data claim is not affected.</p>`
  const act = async (fn) => { try { await fn(); await dropAdmin() } catch (e) { $('acMsg').textContent = e.message } }
  const endBtn = $('acDropEnd'); if (endBtn) endBtn.onclick = () => { if (confirm('End this drop now?')) act(() => ownerCall(`/drop/${c.id}/end`, 'POST')) }
  $('acDropForm').onsubmit = (e) => {
    e.preventDefault()
    const f = Object.fromEntries(new FormData(e.target))
    for (const k of ['announce_at', 'window_start', 'window_end', 'drop_at']) f[k] = new Date(f[k]).toISOString()
    f.orders_needed = Number(f.orders_needed)
    act(async () => { await ownerCall('/drop', 'POST', f); msg('Published. Everyone can see it now.', true) })
  }
}

// Network switches: the same switches as DashXera, so turning one off here stops sales exactly the same way.
async function networksAdmin() {
  const body = $('acBody')
  let d
  try { d = await ownerCall('/networks') } catch (e) { body.innerHTML = `<div class="ac-panel">${esc(e.message)}</div>`; return }
  const set = async (network, bundle, out) => { try { await ownerCall('/networks', 'POST', { network, bundle, out }); await networksAdmin() } catch (e) { $('acMsg').textContent = e.message } }
  body.innerHTML = `<p class="ac-meta">${d.off_count ? `${d.off_count} switched off by you.` : 'Everything is on.'} Turning a network off stops new orders on it straight away.</p>` + d.networks.map((n) => `
    <div class="ac-panel"><div class="ac-row" style="flex-direction:row;justify-content:space-between;align-items:center;gap:10px">
      <div><b>${esc(n.network)}</b> <span class="ac-meta">${n.owner_out ? 'OFF' : `${n.bundles_total - n.bundles_off} of ${n.bundles_total} bundles on`}</span></div>
      <button class="ac-pill ${n.owner_out ? 'warn' : ''}" data-net="${esc(n.network)}" data-out="${n.owner_out ? 0 : 1}">${n.owner_out ? 'Turn ON' : 'Turn OFF'}</button></div>
      <details style="margin-top:8px"><summary class="ac-meta">Bundles</summary>${n.bundles.map((b) => `<div class="ac-row" style="flex-direction:row;justify-content:space-between;align-items:center;gap:10px;padding:5px 0">
        <span>${esc(b.bundle)} <span class="ac-meta">GH\u20b5${esc(b.price)}${b.owner_out ? ' · off' : b.available ? '' : ' · ' + esc(b.reason || 'unavailable')}</span></span>
        <button class="ac-pill ${b.owner_out ? 'warn' : ''}" data-net="${esc(n.network)}" data-bun="${esc(b.bundle)}" data-out="${b.owner_out ? 0 : 1}">${b.owner_out ? 'ON' : 'OFF'}</button></div>`).join('')}</details></div>`).join('')
  body.querySelectorAll('[data-net]').forEach((b) => { b.onclick = () => set(b.dataset.net, b.dataset.bun || '', b.dataset.out === '1') })
}

async function records() {
  const body = $('acBody')
  body.innerHTML = '<p class="ac-meta">Loading\u2026</p>'
  const [sum, aud] = await Promise.all([
    can('reports:summary:view') ? api('/summary').catch(() => null) : null,
    can('admin:audit:view') ? api('/audit?limit=300').catch(() => null) : null,
  ])
  let html = ''
  if (sum) {
    html += `<h2 class="ac-h">Totals</h2><div class="ac-stats">${Object.entries(sum).map(([k, v]) => `<div class="ac-stat"><b>${esc(v)}</b><span>${esc(k.replace(/_/g, ' '))}</span></div>`).join('')}</div>`
  }
  if (aud) {
    const groups = new Map()
    for (const e of aud.events || []) {
      const k = productName(e.product)
      if (!groups.has(k)) groups.set(k, [])
      groups.get(k).push(e)
    }
    html += `<h2 class="ac-h" style="margin-top:22px">What changed, by product</h2>`
    html += groups.size ? `<div class="ac-cards ac-cards-wide">${[...groups.entries()].map(([name, items]) => auditCard(name, items)).join('')}</div>`
      : '<div class="ac-panel">Nothing recorded yet.</div>'
    html += '<p class="ac-meta">Showing the latest 300 changes. The full trail is kept permanently.</p>'
  }
  body.innerHTML = html || '<div class="ac-panel">Nothing to show with your access.</div>'
}

async function render() {
  tabs()
  msg('')
  try {
    if (tab === 'overview') await overview()
    else if (tab === 'approvals') await approvals()
    else if (tab === 'developers') await developers()
    else if (tab === 'people') await people()
    else if (tab === 'records') await records()
    else if (tab === 'chat') await chatAdmin()
    else if (tab === 'drop') await dropAdmin()
    else if (tab === 'networks') await networksAdmin()
    else if (tab === 'gifts') await (await import('./admin-console-gifts.js')).mountGifts($('acBody'))
  } catch (e) { msg(e.message) }
  tabs()
}

document.addEventListener('click', async (e) => {
  const t = e.target.closest('[data-tab],[data-decide],[data-rev],[data-final],[data-act],[data-goto]')
  if (!t) return
  try {
    if (t.dataset.tab) { tab = t.dataset.tab; return render() }
    if (t.dataset.goto) { e.preventDefault(); tab = t.dataset.goto; return render() }
    if (t.dataset.decide) {
      const note = t.dataset.yes ? '' : (prompt('Reason (optional)') || '')
      await api(`/approvals/${t.dataset.decide}/decide`, { method: 'POST', body: JSON.stringify({ approve: !!t.dataset.yes, note }) })
      return render()
    }
    if (t.dataset.rev) {
      const note = prompt('Note for the owner (optional)') || ''
      await api(`/developers/${t.dataset.rev}/review`, { method: 'POST', body: JSON.stringify({ decision: t.dataset.d, note }) })
      return render()
    }
    if (t.dataset.final) {
      await api('/requests', { method: 'POST', body: JSON.stringify({ action_type: t.dataset.final, payload: { submission_id: Number(t.dataset.sid) } }) })
      msg('Sent to the owner. It is not final until the owner approves.')
      return
    }
    if (t.dataset.act) {
      e.preventDefault()
      const f = Object.fromEntries(new FormData(t.closest('form')))
      if (t.dataset.act === 'search') {
        const { users } = await api(`/search?q=${encodeURIComponent(f.q || '')}`)
        $('acFound').innerHTML = users.map(({ user_id, username, full_name }) => personRow({ user_id, username, full_name })).join('') || '<p class="ac-meta">No account found.</p>'
        return
      }
      if (t.dataset.act === 'suspend') {
        if (!confirm(`Suspend @${f.username}? They keep their account but lose all admin access right away. You can give a role back at any time.`)) return
        await api('/assign', { method: 'POST', body: JSON.stringify({ username: f.username, role: 'none' }) })
        await render(); msg(`@${f.username} is suspended. Pick a role for them to give access back.`, true); return
      }
      if (!f.role || !confirm(`Set @${f.username} to ${f.role === 'none' ? 'no admin access' : roleName(f.role)}?`)) return
      await api('/assign', { method: 'POST', body: JSON.stringify({ username: f.username, role: f.role }) })
      await render(); msg('Saved.', true); return
    }
  } catch (err) { msg(err.message) }
})
document.addEventListener('submit', (e) => e.preventDefault())

;(async () => {
  if (!token()) { $('acMeName').textContent = 'Not signed in'; $('acWho').textContent = 'Sign in first'; $('acBody').innerHTML = '<div class="ac-panel"><a href="/phasepage">Sign in to the admin console</a>, then come back here.</div>'; return }
  try {
    me = await api('/me')
    const names = me.owner ? ['Owner / Founder'] : me.roles.map((r) => (r === 'legacy_admin' ? 'Admin (PhasePage)' : r.replace(/_/g, ' ')))
    $('acMeName').textContent = names[0] || 'Admin, no role yet'
    $('acWho').textContent = me.owner ? 'Signed in as Owner' : `Signed in${names.length > 1 ? ' · +' + (names.length - 1) + ' more' : ''}`
    $('acMeAva').textContent = (names[0] || 'A').charAt(0).toUpperCase()
    if (!me.owner && can('reports:summary:view') && !can('admin:dashboard:view')) tab = 'records'
    render()
    if (tab !== 'overview') loadCounts().then(tabs)
  } catch (e) { $('acWho').textContent = 'Access denied'; msg(e.message) }
})()
