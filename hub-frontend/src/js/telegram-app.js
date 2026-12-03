// Telegram Mini App support. The Mini App is this same website opened inside Telegram, so there is nothing to
// rebuild: this file only (1) signs a returning, already-linked Telegram user straight into their EVOS account and
// (2) links the Telegram account to the EVOS account the first time that person signs in inside Telegram.
// Telegram puts its signed launch data in the URL hash (#tgWebAppData=...), so no external script is needed
// (the site's security policy only allows scripts from our own domain).
import { XERA_API } from './xera-public.js'
import { getToken, isLoggedIn, TOKEN_KEY, USER_KEY, notifyAuthChange } from './evos-session.js'

const API = `${XERA_API}/api/xera/auth/telegram`
const INIT_KEY = 'evoxera_tg_init'
const RELOAD_KEY = 'evoxera_tg_reloaded'
const LINKED_KEY = 'evoxera_tg_linked'

const ss = {
  get: (k) => { try { return sessionStorage.getItem(k) } catch (_e) { return null } },
  set: (k, v) => { try { sessionStorage.setItem(k, v) } catch (_e) { /* ignore */ } },
}

function launchData() {
  try {
    const fromHash = new URLSearchParams(location.hash.replace(/^#/, '')).get('tgWebAppData')
    if (fromHash) { ss.set(INIT_KEY, fromHash); return fromHash }
  } catch (_e) { /* ignore */ }
  return ss.get(INIT_KEY) || ''
}

export const inTelegram = () => !!launchData()

async function post(path, body, auth) {
  const res = await fetch(`${API}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(auth ? { Authorization: `Bearer ${getToken()}` } : {}) },
    body: JSON.stringify(body),
  })
  return { ok: res.ok, data: await res.json().catch(() => ({})) }
}

async function run() {
  const init = launchData()
  if (!init) return
  try {
    if (!isLoggedIn()) {
      const r = await post('/session', { init_data: init })
      if (r.ok && r.data.linked && r.data.token) {
        localStorage.setItem(TOKEN_KEY, r.data.token)
        localStorage.setItem(USER_KEY, JSON.stringify(r.data.user))
        notifyAuthChange()
        if (!ss.get(RELOAD_KEY)) { ss.set(RELOAD_KEY, '1'); location.reload() }
      }
      return
    }
    // signed in inside Telegram: connect this Telegram account once (safe to repeat; the server ignores repeats)
    if (!ss.get(LINKED_KEY)) {
      ss.set(LINKED_KEY, '1')
      await post('/link', { init_data: init }, true)
    }
  } catch (_e) { /* the app still works normally without Telegram sign-in */ }
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run()
