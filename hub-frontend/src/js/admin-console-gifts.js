// Admin console: Weekend gifts (Owner only). The server checks the Owner on every call; nothing here is an authority.
// All server text is set with textContent. Codes are shown here once after Generate and can be copied for the channel.
import { API_BASE, token, signedOut, refusalError } from './admin-console-session.js';

const BASE = '/api/admin/gift-day';
const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n || 0).toLocaleString('en-US', { maximumFractionDigits: 2 });
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }

async function call(path, opts = {}) {
  const r = await fetch(API_BASE + BASE + path, { ...opts, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token()}`, ...(opts.headers || {}) } });
  if (r.status === 401) { signedOut(); throw new Error('signed out'); }
  if (r.status === 403 || r.status === 423) throw await refusalError(r, opts.method, 'signed out');
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Request failed');
  return d;
}
const err = (m) => { const b = $('gf-err'); b.textContent = m || ''; b.hidden = !m; };
const guard = (fn) => async (...a) => { err(''); try { await fn(...a); } catch (e) { if (e.message !== 'signed out') err(e.message); } };

let cfg = null;
let pool = [];
let wired = false;
let lastCodes = [];

function kpi(l, v, f, tone) {
  const c = el('div', 'dx-card dx-kpi'); const x = el('div', 'v', v); if (tone) x.style.color = tone;
  c.append(el('div', 'l', l), x); if (f) c.append(el('div', 'f', f)); return c;
}

function drawPool() {
  const box = $('gf-pool'); box.textContent = '';
  pool.forEach((g, i) => {
    const row = el('div'); row.style.cssText = 'display:flex;gap:8px;align-items:center;margin:6px 0;flex-wrap:wrap';
    const kind = el('select', 'dx-select'); kind.style.width = 'auto';
    [['DATA', 'Data (GB)'], ['XERA', 'XERA'], ['CEDI', 'Wallet (GH\u20b5)']].forEach(([v, t]) => { const o = el('option', '', t); o.value = v; if (g.kind === v) o.selected = true; kind.append(o); });
    kind.addEventListener('change', () => { g.kind = kind.value; });
    const amt = el('input', 'dx-input'); amt.type = 'number'; amt.step = 'any'; amt.min = '0'; amt.value = g.amount; amt.style.width = '90px';
    amt.addEventListener('input', () => { g.amount = Number(amt.value); });
    const pct = el('input', 'dx-input'); pct.type = 'number'; pct.step = 'any'; pct.min = '0'; pct.max = '100'; pct.value = g.pct; pct.style.width = '80px';
    pct.addEventListener('input', () => { g.pct = Number(pct.value); sum(); });
    const rm = el('button', 'dx-btn danger sm', 'Remove'); rm.type = 'button';
    rm.addEventListener('click', () => { pool.splice(i, 1); drawPool(); });
    row.append(kind, el('span', 'dx-note', 'amount'), amt, el('span', 'dx-note', 'chance %'), pct, rm);
    box.append(row);
  });
  sum();
}
function sum() {
  const t = pool.reduce((a, g) => a + (Number(g.pct) || 0), 0);
  const s = $('gf-sum'); s.textContent = `Chances add up to ${fmt(t)}%`; s.style.color = Math.abs(t - 100) < 0.01 ? '' : '#ff7b7b';
}

function drawDays(days) {
  const box = $('gf-days'); box.textContent = '';
  if (!days.length) { box.append(el('span', 'dx-note', 'No extra days. Only the default day is a gift day.')); return; }
  days.forEach((d) => {
    const row = el('div'); row.style.cssText = 'display:flex;gap:8px;align-items:center;margin:4px 0';
    const pill = el('span', `dx-pill ${d.kind === 'extra' ? 'ok' : 'warn'}`, d.kind === 'extra' ? 'Extra day' : 'Switched off');
    const rm = el('button', 'dx-btn ghost sm', 'Remove'); rm.type = 'button';
    rm.addEventListener('click', guard(async () => { await call(`/days/${d.gift_date}`, { method: 'DELETE' }); await load(); }));
    row.append(el('b', '', d.gift_date), pill, rm); box.append(row);
  });
}


let rfPrizes = [];
const rfKinds = { WALLET: 'Wallet (GH\u20b5)', XERA: 'XERA', GPT: 'EVOSGPT trial' };
function rfDraw() {
  const tb = $('rf-rows'); if (!tb) return; tb.textContent = '';
  rfPrizes.forEach((p, i) => {
    const tr = el('tr');
    const kind = el('select'); Object.entries(rfKinds).forEach(([k, v]) => { const o = el('option', '', v); o.value = k; if (k === p.kind) o.selected = true; kind.append(o); });
    kind.addEventListener('change', () => { p.kind = kind.value; if (p.kind === 'GPT') { p.tier = p.tier || 'Pro'; p.days = p.days || 3; } rfDraw(); });
    const amt = p.kind === 'GPT' ? el('select') : el('input'); 
    if (p.kind === 'GPT') { ['Pro', 'Core'].forEach((t) => { const o = el('option', '', t); o.value = t; if (t === p.tier) o.selected = true; amt.append(o); }); amt.addEventListener('change', () => { p.tier = amt.value; }); }
    else { amt.type = 'number'; amt.min = '0'; amt.step = '0.5'; amt.className = 'dx-input'; amt.style.width = '90px'; amt.value = p.amount ?? ''; amt.addEventListener('input', () => { p.amount = Number(amt.value); }); }
    const days = el('input'); days.type = 'number'; days.min = '1'; days.max = '30'; days.className = 'dx-input'; days.style.width = '70px'; days.disabled = p.kind !== 'GPT'; days.value = p.kind === 'GPT' ? (p.days ?? 3) : ''; days.addEventListener('input', () => { p.days = Number(days.value); });
    const w = el('input'); w.type = 'number'; w.min = '1'; w.className = 'dx-input'; w.style.width = '80px'; w.value = p.weight ?? 10; w.addEventListener('input', () => { p.weight = Number(w.value); });
    const del = el('button', 'dx-btn ghost sm', 'Remove'); del.type = 'button'; del.addEventListener('click', () => { rfPrizes.splice(i, 1); rfDraw(); });
    [kind, amt, days, w, del].forEach((c) => { const td = el('td'); td.append(c); tr.append(td); });
    tb.append(tr);
  });
}
async function rfLoad() {
  if (!$('rf-card')) return;
  const d = await call('/referral-config'); const c = d.config;
  $('rf-on').checked = !!c.enabled; $('rf-cap').value = c.monthly_cap; $('rf-min').value = c.min_order_cedi;
  rfPrizes = (c.prizes || []).map((p) => ({ ...p })); rfDraw();
}

let budMode = 'fixed';
function budgetFields() {
  if (!$('gf-pct')) return {};
  return { budget_mode: budMode, profit_pct: Number($('gf-pct').value), profit_days: Number($('gf-days-back').value),
    pool_min: Number($('gf-pmin').value), pool_max: Number($('gf-pmax').value) };
}
function setMode(m) {
  budMode = m;
  const on = (id, yes) => { const b = $(id); if (b) b.className = yes ? 'dx-btn sm' : 'dx-btn ghost sm'; };
  on('gf-m-fixed', m === 'fixed'); on('gf-m-auto', m === 'auto');
  if ($('gf-autobox')) $('gf-autobox').style.display = m === 'auto' ? 'flex' : 'none';
}
function drawBudget(d) {
  if (!$('gf-bud-kpis')) return;
  const b = d.budget || {};
  const modeText = { fixed: 'Today the pool is the fixed budget.', auto: 'Today the pool follows profit.', override: 'Today the pool is your manual number.' }[b.mode] || '';
  $('gf-mode-note').textContent = modeText;
  const e = $('gf-bud-err'); e.hidden = !b.error; e.textContent = b.error || '';
  const k = $('gf-bud-kpis'); k.textContent = '';
  const hasProfit = b.profit !== null && b.profit !== undefined;
  k.append(
    kpi(`Profit, last ${(d.config.profit_days || 3)} days`, hasProfit ? `GH\u20b5 ${fmt(b.profit)}` : '—', hasProfit ? '' : 'Shown in auto mode'),
    kpi(`${fmt(b.pct != null ? b.pct : d.config.profit_pct)} % share`, hasProfit ? `GH\u20b5 ${fmt(b.share)}` : '—', ''),
    kpi("Today's gift pool", `GH\u20b5 ${fmt(b.pool)}`, b.mode === 'override' ? 'manual' : b.mode === 'auto' ? 'automatic' : 'fixed', '#c8ff3e'),
    kpi('Free data this buys', `\u2248 ${fmt(b.gb)} GB`, `at GH\u20b5${fmt(d.config.data_gift_cost_cedi)} per GB`));
  const tb = $('gf-bud-rows'); tb.textContent = '';
  (b.days || []).forEach((r, i) => {
    const tr = el('tr');
    [i === 0 ? 'Today' : i === 1 ? 'Yesterday' : r.day, String(r.orders), `GH\u20b5 ${fmt(r.sales)}`, `GH\u20b5 ${fmt(r.profit)}`].forEach((v) => { tr.append(el('td', '', v)); });
    tb.append(tr);
  });
  $('gf-bud-foot').textContent = b.unpriced ? `${b.unpriced} order(s) had no known cost and count as 0 profit.` : '';
}

async function load() {
  const d = await call('/overview');
  cfg = d.config; pool = (cfg.pool || []).map((g) => ({ ...g }));
  const k = $('gf-kpis'); k.textContent = '';
  const t = d.totals || {};
  k.append(
    kpi('Today', d.today_is_gift_day ? 'Gift day' : 'No gifts today', d.today, d.today_is_gift_day ? '#c8ff3e' : ''),
    kpi('Codes today', `${t.used || 0} of ${t.codes || 0} used`, `${t.open || 0} still open`),
    kpi('Value given today', `GH\u20b5 ${fmt(d.spent_cedi)} of ${fmt((d.budget && d.budget.pool != null) ? d.budget.pool : cfg.budget_cap_cedi)}`, `${fmt(t.given_gb)}GB data counted at GH\u20b5${fmt(cfg.data_gift_cost_cedi)} each`),
    kpi('XERA given today', `${fmt(t.given_xera)} of ${fmt(cfg.xera_cap)}`, 'Spendable, not claimable on-chain'));
  $('gf-today').textContent = `Today is ${d.today}`;
  const wd = $('gf-weekday'); wd.textContent = '';
  DAYS.forEach((n, i) => { const o = el('option', '', n); o.value = i; if (i === cfg.default_weekday) o.selected = true; wd.append(o); });
  $('gf-enabled').checked = !!cfg.enabled; $('gf-min').value = cfg.min_purchases;
  if ($('gf-percode')) $('gf-percode').value = cfg.codes_per_person || 1;
  $('gf-cap').value = cfg.budget_cap_cedi; $('gf-datacost').value = cfg.data_gift_cost_cedi; $('gf-xcap').value = cfg.xera_cap;
  if (!$('gf-cdate').value) $('gf-cdate').value = d.today;
  if (!$('gf-day').value) $('gf-day').value = d.today;
  rfLoad().catch(() => {});
  if ($('gf-pct')) {
    $('gf-pct').value = cfg.profit_pct; $('gf-days-back').value = cfg.profit_days; $('gf-pmin').value = cfg.pool_min; $('gf-pmax').value = cfg.pool_max;
    $('gf-ov').value = (cfg.pool_override != null && String(cfg.pool_override_date || '').slice(0, 10) === d.today) ? cfg.pool_override : '';
    setMode(cfg.budget_mode === 'auto' ? 'auto' : 'fixed'); drawBudget(d);
  }
  drawPool(); drawDays(d.days || []);
  await loadCodes();
}

async function loadCodes() {
  const date = $('gf-cdate').value; if (!date) return;
  const d = await call(`/codes?date=${encodeURIComponent(date)}`);
  const tb = $('gf-rows'); tb.textContent = '';
  lastCodes = (d.codes || []).filter((c) => c.status === 'open').map((c) => c.code);
  if (!d.codes.length) { const tr = el('tr'); const td = el('td', 'dx-dim', 'No codes for this day yet.'); td.colSpan = 5; tr.append(td); tb.append(tr); return; }
  d.codes.forEach((c) => {
    const tr = el('tr');
    const gift = c.reward_kind ? (c.reward_kind === 'DATA' ? `${c.reward_amount}GB` : c.reward_kind === 'XERA' ? `${fmt(c.reward_amount)} XERA` : `GH\u20b5${fmt(c.reward_amount)}`) : '—';
    [c.code, c.status === 'open' ? 'Unused' : c.status === 'void' ? 'Cancelled' : 'Used', c.used_by ? `#${c.used_by}` : '—', gift, c.payout || '—']
      .forEach((v, i) => { const td = el('td'); if (i === 0) { const cd = el('code', '', v); td.append(cd); } else td.textContent = v; tr.append(td); });
    tb.append(tr);
  });
}

// Control centre (owner): draws the same panel into the page body. The markup is fixed text, nothing from the server.
const MARKUP = `<div class="gf-root">
        <div class="dx-stack">
          <p class="dx-card dx-panel dx-note" style="font-size:12.5px">
            <b>Owner only.</b> On a gift day, make codes and paste them in the channel. A customer with an account and enough paid data purchases that day can use codes, and each code gives a random gift. A code works once; you set how many codes one person can use in a day. Nothing here runs by itself.
          </p>
          <p class="banner-error" id="gf-err" role="alert" hidden></p>
          <div class="dx-kpis" id="gf-kpis"></div>

          <div class="dx-card dx-panel">
            <div class="dx-panel-head"><h2 class="dx-panel-title">Gift days</h2><span class="dx-note" id="gf-today"></span></div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
              <label class="dx-note">Default day <select class="dx-select" id="gf-weekday" style="width:auto"></select></label>
              <label class="dx-note"><input type="checkbox" id="gf-enabled"> Default day on</label>
              <label class="dx-note">Purchases needed <input class="dx-input" id="gf-min" type="number" min="1" max="20" style="width:80px"></label>
              <label class="dx-note">Codes one person can use per day <input class="dx-input" id="gf-percode" type="number" min="1" max="20" style="width:80px"></label>
            </div>
            <div style="margin-top:12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap"><button type="button" class="dx-btn" id="gf-savedays">Save these settings</button><span class="dx-note" id="gf-savedays-msg" role="status"></span></div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px">
              <input class="dx-input" id="gf-day" type="date" style="width:auto">
              <select class="dx-select" id="gf-daykind" style="width:auto"><option value="extra">Extra gift day</option><option value="off">Switch this day off</option></select>
              <button type="button" class="dx-btn sm" id="gf-dayadd">Add day</button>
            </div>
            <div id="gf-days" style="margin-top:10px"></div>
          </div>

          <div class="dx-card dx-panel" id="rf-card">
            <div class="dx-panel-head"><h2 class="dx-panel-title">Friend rewards</h2><span class="dx-note">Owner only</span></div>
            <p class="dx-note">When a friend joins with someone's code and makes a first paid order, that person can claim one random prize. Chances are relative weights (a prize with 40 wins twice as often as one with 20).</p>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:10px 0">
              <label class="dx-note"><input type="checkbox" id="rf-on"> Rewards on</label>
              <label class="dx-note">Claims per person per month <input class="dx-input" id="rf-cap" type="number" min="1" max="500" style="width:80px"></label>
              <label class="dx-note">Friend's first order at least (GH&#8373;) <input class="dx-input" id="rf-min" type="number" min="0" step="0.5" style="width:90px"></label>
            </div>
            <div class="dx-table-wrap"><table class="dx-table"><thead><tr><th>Prize</th><th>Amount / plan</th><th>Days</th><th>Chance</th><th></th></tr></thead><tbody id="rf-rows"></tbody></table></div>
            <p class="banner-error" id="rf-err" hidden></p>
            <div style="display:flex;gap:8px;margin-top:10px"><button type="button" class="dx-btn ghost sm" id="rf-add">Add prize</button><button type="button" class="dx-btn" id="rf-save">Save friend rewards</button></div>
          </div>

          <div class="dx-card dx-panel" id="gf-budgetcard">
            <div class="dx-panel-head"><h2 class="dx-panel-title">Gift day budget</h2><span class="dx-note">Owner only</span></div>
            <p class="dx-note">How much the system may give away on a gift day. Profit = what customers paid minus the agent base price, on paid orders only.</p>
            <div style="display:flex;gap:8px;margin:10px 0">
              <button type="button" class="dx-btn sm" id="gf-m-fixed">Fixed amount</button>
              <button type="button" class="dx-btn sm" id="gf-m-auto">Auto from profit</button>
            </div>
            <div id="gf-autobox" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
              <label class="dx-note">Share of profit (%) <input class="dx-input" id="gf-pct" type="number" min="0" max="100" step="1" style="width:90px"></label>
              <label class="dx-note">Look back (days) <input class="dx-input" id="gf-days-back" type="number" min="1" max="30" style="width:80px"></label>
              <label class="dx-note">Minimum pool (GH&#8373;) <input class="dx-input" id="gf-pmin" type="number" min="0" step="1" style="width:100px"></label>
              <label class="dx-note">Maximum pool (GH&#8373;, 0 = none) <input class="dx-input" id="gf-pmax" type="number" min="0" step="1" style="width:100px"></label>
            </div>
            <p class="dx-note" id="gf-mode-note" style="margin-top:8px"></p>
            <p class="banner-error" id="gf-bud-err" hidden></p>
            <div class="dx-kpis" id="gf-bud-kpis" style="margin-top:10px"></div>
            <div class="dx-table-wrap" style="margin-top:10px"><table class="dx-table">
              <thead><tr><th>Day</th><th>Orders</th><th>Sales</th><th>Profit</th></tr></thead>
              <tbody id="gf-bud-rows"></tbody>
            </table></div>
            <p class="dx-note" id="gf-bud-foot" style="margin-top:6px"></p>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px">
              <label class="dx-note">Manual pool for today (GH&#8373;) <input class="dx-input" id="gf-ov" type="number" min="0" step="1" style="width:110px" placeholder="empty = automatic"></label>
              <button type="button" class="dx-btn ghost sm" id="gf-ov-set">Use for today</button>
              <button type="button" class="dx-btn ghost sm" id="gf-ov-clear">Clear</button>
            </div>
            <div style="margin-top:12px"><button type="button" class="dx-btn" id="gf-save2">Save budget settings</button></div>
          </div>

          <div class="dx-card dx-panel">
            <div class="dx-panel-head"><h2 class="dx-panel-title">Gifts and chances</h2><span class="dx-note" id="gf-sum"></span></div>
            <div id="gf-pool"></div>
            <button type="button" class="dx-btn ghost sm" id="gf-addgift" style="margin-top:8px">Add a gift</button>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px">
              <label class="dx-note">Fixed budget per day (GH&#8373;) <input class="dx-input" id="gf-cap" type="number" min="0" step="1" style="width:110px"></label>
              <label class="dx-note">1GB counted as (GH&#8373;) <input class="dx-input" id="gf-datacost" type="number" min="0" step="0.5" style="width:110px"></label>
              <label class="dx-note">XERA per day <input class="dx-input" id="gf-xcap" type="number" min="0" step="10" style="width:110px"></label>
            </div>
            <div style="margin-top:12px"><button type="button" class="dx-btn" id="gf-save">Save changes</button></div>
          </div>

          <div class="dx-card dx-panel">
            <div class="dx-panel-head"><h2 class="dx-panel-title">Codes</h2></div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
              <input class="dx-input" id="gf-cdate" type="date" style="width:auto">
              <label class="dx-note">How many <input class="dx-input" id="gf-count" type="number" min="1" max="500" value="50" style="width:90px"></label>
              <button type="button" class="dx-btn" id="gf-gen">Generate codes</button>
              <button type="button" class="dx-btn ghost sm" id="gf-copy">Copy unused codes</button>
              <button type="button" class="dx-btn danger sm" id="gf-void">Cancel unused codes</button>
            </div>
            <div class="dx-table-wrap" style="margin-top:12px"><table class="dx-table">
              <thead><tr><th>Code</th><th>Status</th><th>Won by</th><th>Gift</th><th>Payout</th></tr></thead>
              <tbody id="gf-rows"><tr><td colspan="5" class="dx-dim">Loading…</td></tr></tbody>
            </table></div>
          </div>
        </div>
      
</div>`
export async function mountGifts(root) {
  root.innerHTML = MARKUP
  wired = false
  await initGifts()
}

export async function initGifts() {
  if (!wired) {
    wired = true;
    $('gf-addgift').addEventListener('click', () => { pool.push({ kind: 'CEDI', amount: 1, pct: 0 }); drawPool(); });
    $('gf-savedays').addEventListener('click', async () => {
      const msg = $('gf-savedays-msg'); msg.textContent = 'Saving...'
      try {
        await call('/config', { method: 'PUT', body: JSON.stringify({
          enabled: $('gf-enabled').checked, default_weekday: Number($('gf-weekday').value), min_purchases: Number($('gf-min').value),
          codes_per_person: Number($('gf-percode').value) }) })
        msg.textContent = 'Saved'; await load()
      } catch (e) { msg.textContent = ''; const er = $('gf-err'); er.textContent = e.message || 'Could not save'; er.hidden = false }
    })
    $('gf-save').addEventListener('click', guard(async () => {
      await call('/config', { method: 'PUT', body: JSON.stringify({
        enabled: $('gf-enabled').checked, default_weekday: Number($('gf-weekday').value), min_purchases: Number($('gf-min').value),
        ...($('gf-percode') ? { codes_per_person: Number($('gf-percode').value) } : {}),
        pool, budget_cap_cedi: Number($('gf-cap').value), data_gift_cost_cedi: Number($('gf-datacost').value), xera_cap: Number($('gf-xcap').value), ...budgetFields() }) });
      await load();
    }));
    if ($('rf-card')) {
      $('rf-add').addEventListener('click', () => { rfPrizes.push({ kind: 'WALLET', amount: 1, weight: 10 }); rfDraw(); });
      $('rf-save').addEventListener('click', guard(async () => {
        const e = $('rf-err'); e.hidden = true;
        try {
          await call('/referral-config', { method: 'PUT', body: JSON.stringify({ enabled: $('rf-on').checked, monthly_cap: Number($('rf-cap').value), min_order_cedi: Number($('rf-min').value), prizes: rfPrizes }) });
          await rfLoad();
        } catch (err) { e.hidden = false; e.textContent = err.message || 'Could not save.'; throw err; }
      }));
    }
    if ($('gf-m-fixed')) {
      $('gf-m-fixed').addEventListener('click', () => setMode('fixed'));
      $('gf-m-auto').addEventListener('click', () => setMode('auto'));
      $('gf-save2').addEventListener('click', () => $('gf-save').click());
      $('gf-ov-set').addEventListener('click', guard(async () => {
        const v = $('gf-ov').value; if (v === '') throw new Error('Type the amount for today first.');
        await call('/config', { method: 'PUT', body: JSON.stringify({ pool_override: Number(v) }) }); await load();
      }));
      $('gf-ov-clear').addEventListener('click', guard(async () => {
        await call('/config', { method: 'PUT', body: JSON.stringify({ clear_override: true }) }); await load();
      }));
    }
    $('gf-dayadd').addEventListener('click', guard(async () => {
      await call('/days', { method: 'POST', body: JSON.stringify({ date: $('gf-day').value, kind: $('gf-daykind').value }) }); await load();
    }));
    $('gf-cdate').addEventListener('change', guard(loadCodes));
    $('gf-gen').addEventListener('click', guard(async () => {
      const n = Number($('gf-count').value);
      if (!confirm(`Make ${n} codes for ${$('gf-cdate').value}?`)) return;
      await call('/codes', { method: 'POST', body: JSON.stringify({ date: $('gf-cdate').value, count: n }) });
      await load();
    }));
    $('gf-copy').addEventListener('click', guard(async () => {
      if (!lastCodes.length) throw new Error('There are no unused codes to copy.');
      try { await navigator.clipboard.writeText(lastCodes.join('\n')); } catch { throw new Error('Could not copy. Select the codes in the table instead.'); }
      $('gf-copy').textContent = `Copied ${lastCodes.length}`; setTimeout(() => { $('gf-copy').textContent = 'Copy unused codes'; }, 2000);
    }));
    $('gf-void').addEventListener('click', guard(async () => {
      if (!confirm('Cancel all unused codes for this day? Used codes are not affected.')) return;
      await call('/codes/void', { method: 'POST', body: JSON.stringify({ date: $('gf-cdate').value }) }); await load();
    }));
  }
  err('');
  try { await load(); } catch (e) { if (e.message !== 'signed out') err(e.message); }
}
