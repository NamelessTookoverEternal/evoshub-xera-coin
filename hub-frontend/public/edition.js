/* EVOS Hub edition switch. Runs first on every page it is added to.
 * The Pi edition is the same app. It switches on inside the Pi Browser, on a Pi site address, or with ?edition=pi,
 * and it hides XERA until the XERA token exists on Pi. Show XERA again by setting SHOW_XERA to true. */
(function () {
  var SHOW_XERA = false;
  var PI_HOSTS = ['pi.evoshub.xyz'];
  var on = false;
  try {
    var q = new URLSearchParams(location.search).get('edition');
    if (q === 'pi') localStorage.setItem('evos_edition', 'pi');
    if (q === 'web') localStorage.removeItem('evos_edition');
    on = /PiBrowser/i.test(navigator.userAgent) || PI_HOSTS.indexOf(location.hostname) !== -1 || localStorage.getItem('evos_edition') === 'pi';
  } catch (e) { on = /PiBrowser/i.test(navigator.userAgent); }
  if (!on) return;
  var root = document.documentElement;
  root.setAttribute('data-edition', 'pi');
  root.setAttribute('data-xera', SHOW_XERA ? 'show' : 'hidden');
  var css = '';
  if (!SHOW_XERA) {
    css += 'html[data-edition=pi][data-xera=hidden] a[href="/xera"],html[data-edition=pi][data-xera=hidden] a[href^="/xera/"],' +
      'html[data-edition=pi][data-xera=hidden] #xeraStatusCard,html[data-edition=pi][data-xera=hidden] .ah-xera,' +
      'html[data-edition=pi][data-xera=hidden] [data-hide-pi]{display:none!important}';
  }
  css += '.evos-pi-badge{position:fixed;left:50%;transform:translateX(-50%);top:calc(4px + env(safe-area-inset-top));z-index:40;font:600 11px system-ui,sans-serif;' +
    'padding:2px 9px;border-radius:999px;background:#6f42c1;color:#fff;opacity:.85;pointer-events:none}';
  var st = document.createElement('style'); st.textContent = css; (document.head || root).appendChild(st);
  document.addEventListener('DOMContentLoaded', function () {
    var b = document.createElement('div'); b.className = 'evos-pi-badge'; b.textContent = 'Pi edition'; document.body.appendChild(b);
  });
})();
