/* Evos Hub service worker.
   - HTML pages: network-first (so deploys are never served stale), cached copy as offline fallback.
   - Static assets (/assets/*): stale-while-revalidate.
   - Never touches non-GET, cross-origin, or /api requests (auth, payments, Supabase stay live). */
const VERSION = 'evoshub-v2'
const SHELL = ['/appevoxera', '/assets/images/evoxera.png', '/assets/icons/icon-192.png']

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(VERSION)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/') || url.pathname === '/sw.js') return

  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)) }
          return res
        })
        .catch(() => caches.match(req).then((hit) => hit || caches.match('/appevoxera')))
    )
    return
  }

  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(
      caches.open(VERSION).then((cache) =>
        cache.match(req).then((hit) => {
          const network = fetch(req)
            .then((res) => { if (res.ok) cache.put(req, res.clone()); return res })
            .catch(() => hit)
          return hit || network
        })
      )
    )
  }
})

/* ---- Evoxera Technology notifications (web push) ---- */
self.addEventListener('push', (event) => {
  let d = {}
  try { d = event.data ? event.data.json() : {} } catch (_e) { d = { title: 'Evoxera Technology', body: event.data ? event.data.text() : '' } }
  const title = d.title || 'Evoxera Technology'
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    // tell any open page so it can play the chime and refresh its bell
    wins.forEach((w) => w.postMessage({ type: 'evoxera-push', kind: d.kind || '' }))
    await self.registration.showNotification(title, {
      body: d.body || '',
      icon: '/assets/icons/icon-192.png',
      badge: '/assets/icons/icon-192.png',
      tag: d.kind ? `evoxera-${d.kind}` : 'evoxera',
      renotify: true,
      silent: false,
      vibrate: [120, 60, 120],
      data: { url: d.url || '/hub/' },
    })
  })())
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = (event.notification.data && event.notification.data.url) || '/hub/'
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const w of wins) {
      if ('focus' in w) { await w.focus(); if ('navigate' in w) { try { await w.navigate(target) } catch (_e) {} } return }
    }
    if (self.clients.openWindow) await self.clients.openWindow(target)
  })())
})
