/* EVOS Hub - product gate.
 *
 * When an admin switches a product off ("Product switches" in the admin console), anyone who opens that product's page
 * (from a link, the EVOS Data popup, a bookmark, or a redirect after login) sees a greyed-out page with the admin's
 * message, or the default text when no message was typed. Included on each product's page with
 *   <script src="/product-gate.js" data-product="evosdata" defer></script>
 *
 * Rules:
 *   - FAIL OPEN: if the status request fails, the page opens normally.
 *   - Admins signed in to the admin console (same browser tab session) see a small banner instead of the block, so they can test.
 *   - Re-checks every 60 s, so a page that is already open greys out (or comes back) without a reload.
 *   - Paid orders, webhooks and tracking are server-side and are never stopped by this script.
 *   - All text from the server is set with textContent.
 */
(function () {
  'use strict';
  if (window.__evosProductGate) return;
  window.__evosProductGate = true;

  var me = document.currentScript;
  var KEY = me && me.getAttribute('data-product');
  if (!KEY) return;
  var fromBuild = me.getAttribute('data-api');
  var API = (fromBuild && /^https?:\/\//.test(fromBuild)) ? fromBuild.replace(/\/+$/, '')
    : (location.hostname === 'localhost' || location.hostname === '127.0.0.1') ? 'http://localhost:8000' : 'https://api.evoshub.xyz';

  var LABEL = { xera: 'XERA', evosdata: 'EVOS Data', evosgpt: 'EVOSGPT', games: 'Africa Games', roadmap: 'Roadmap', website: 'Website creation' };
  var EXTRA = {
    evosdata: ' Orders already paid for will still be delivered.',
    evosgpt: '',
    xera: ' Your XERA balance and claims are safe.'
  };
  var label = LABEL[KEY] || 'This product';
  var HUB = /(^|\.)evoshub\.xyz$|^localhost$|^127\.0\.0\.1$/.test(location.hostname) ? '/hub/' : 'https://evoshub.xyz/hub/';
  var SUPPORT = /(^|\.)evoshub\.xyz$|^localhost$|^127\.0\.0\.1$/.test(location.hostname) ? '/contact' : 'https://evoshub.xyz/contact';

  var isAdmin = false;
  try { isAdmin = !!sessionStorage.getItem('evoshub_admin_token'); } catch (e) { /* private mode */ }

  var css = document.createElement('style');
  css.textContent =
    '#evosGate{position:fixed;inset:0;z-index:2147483000;display:flex;align-items:center;justify-content:center;padding:18px;' +
    'background:rgba(8,11,16,.62);-webkit-backdrop-filter:grayscale(1) blur(2px);backdrop-filter:grayscale(1) blur(2px);' +
    'font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}' +
    '#evosGate .eg-card{width:min(420px,100%);background:#161e29;color:#f4f6f9;border:1px solid rgba(255,255,255,.14);' +
    'border-radius:20px;padding:24px 20px;text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.6)}' +
    '#evosGate .eg-ic{width:52px;height:52px;border-radius:50%;background:rgba(255,255,255,.08);display:flex;align-items:center;justify-content:center;font-size:24px;margin:0 auto 12px}' +
    '#evosGate h1{font-size:18px;line-height:1.3;margin:0}' +
    '#evosGate p{font-size:14px;line-height:1.55;color:#b3bece;margin:10px 0 18px;white-space:pre-line;word-break:break-word}' +
    '#evosGate a.eg-btn{display:block;background:linear-gradient(#ffb020,#f59300);color:#111;font-weight:800;font-size:14px;padding:12px;border-radius:12px;text-decoration:none}' +
    '#evosGate a.eg-help{display:inline-block;margin-top:12px;font-size:12.5px;color:#9fb0c6}' +
    '#evosGateBar{position:fixed;left:0;right:0;bottom:0;z-index:2147483000;background:#b45309;color:#fff;font:600 12.5px/1.4 system-ui,sans-serif;text-align:center;padding:7px 12px}';
  document.head.appendChild(css);

  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }

  function setInert(on) {
    var kids = document.body ? document.body.children : [];
    for (var i = 0; i < kids.length; i++) {
      var k = kids[i];
      if (k.id === 'evosGate' || k.id === 'evosGateBar' || k.tagName === 'SCRIPT' || k.tagName === 'STYLE') continue;
      if (on) { k.setAttribute('inert', ''); k.setAttribute('aria-hidden', 'true'); }
      else { k.removeAttribute('inert'); k.removeAttribute('aria-hidden'); }
    }
  }

  function remove() {
    var g = document.getElementById('evosGate'), b = document.getElementById('evosGateBar');
    if (g) g.remove();
    if (b) b.remove();
    document.documentElement.style.overflow = '';
    setInert(false);
  }

  function show(message) {
    var text = message || (label + ' is switched off for now. We have paused this service for a short while.' + (EXTRA[KEY] || '') + ' Please check back soon.');
    if (isAdmin) {   // admins can still open the page to test it
      if (!document.getElementById('evosGateBar')) {
        var bar = el('div', '', 'Admin preview: ' + label + ' is switched off for visitors, who see a greyed-out page.');
        bar.id = 'evosGateBar'; document.body.appendChild(bar);
      }
      return;
    }
    var g = document.getElementById('evosGate');
    if (!g) {
      g = el('div'); g.id = 'evosGate'; g.setAttribute('role', 'alertdialog'); g.setAttribute('aria-modal', 'true'); g.setAttribute('aria-labelledby', 'evosGateTitle');
      var card = el('div', 'eg-card');
      card.append(el('div', 'eg-ic', '\u23F8'));
      var h = el('h1', '', label + ' is switched off for now'); h.id = 'evosGateTitle';
      var p = el('p', 'eg-msg', '');
      var back = el('a', 'eg-btn', '\u2190 Back to EVOS Hub'); back.href = HUB;
      var help = el('a', 'eg-help', 'Need help? Contact support'); help.href = SUPPORT;
      card.append(h, p, back, help); g.appendChild(card); document.body.appendChild(g);
    }
    g.querySelector('.eg-msg').textContent = text;
    document.documentElement.style.overflow = 'hidden';
    setInert(true);
  }

  function check() {
    fetch(API + '/api/products/status', { credentials: 'omit' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var s = d && d.products && d.products[KEY];
        if (s && s.enabled === false) show(s.message); else remove();   // unknown / failed -> open normally
      })
      .catch(function () { /* fail open */ });
  }

  function start() { check(); setInterval(function () { if (document.visibilityState === 'visible') check(); }, 60000); }
  if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
})();
