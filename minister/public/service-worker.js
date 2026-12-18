const CACHE = 'ministerienyt-v9.0.2';
const CACHE_PREFIX = 'ministerienyt-v';
const ROOT = new URL(self.registration.scope).pathname;
const SHELL = ['./', './manifest.webmanifest', './icon-192.png', './icon-512.png'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key.startsWith(CACHE_PREFIX) && key !== CACHE).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
async function networkFirst(request, key, year) {
  let response;
  try {
    response = await fetch(request);
    if (!response.ok) throw new Error('HTTP ' + response.status);
    if (year) {
      const data = await response.clone().json();
      if (data.year !== year || !Array.isArray(data.items) || !data.items.length ||
          data.items.length !== data.count || new Set(data.items.map(r => r.id)).size !== data.count ||
          !data.items.every(r => r.id && r.title && r.sources && r.search && Number.isFinite(Date.parse(r.published)) &&
            /^https?:\/\//i.test(r.url) && (!r.also || r.also.every(other => /^https?:\/\//i.test(other.url))))) {
        throw new Error('Ugyldigt arkiv');
      }
    } else {
      const text = await response.clone().text();
      if (!text.includes('id="updated-status"') || !text.includes('</html>')) throw new Error('Ugyldig side');
    }
    try {
      const cache = await caches.open(CACHE);
      await cache.put(key, response.clone());
    } catch (error) { /* Lagerplads må ikke blokere en gyldig visning. */ }
    return response;
  } catch (error) {
    const saved = await caches.match(key, {cacheName: CACHE});
    if (saved && year) {
      const headers = new Headers(saved.headers);
      headers.set('X-Saved-Archive', '1');
      return new Response(saved.body, {headers});
    }
    if (saved) return saved;
    if (response && !response.ok) return response;
    return Response.error();
  }
}
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow(self.registration.scope));
});
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(ROOT)) return;
  const relative = url.pathname.slice(ROOT.length);
  if (event.request.mode === 'navigate' && (relative === '' || relative === 'index.html')) {
    event.respondWith(networkFirst(event.request, './', 0));
    return;
  }
  const archive = relative.match(/^archive\/(\d{4})\.json$/);
  if (archive) {
    event.respondWith(networkFirst(event.request, event.request, Number(archive[1])));
    return;
  }
  if (/^(?:manifest\.webmanifest|icon-192\.png|icon-512\.png)$/.test(relative)) {
    event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request).then(response => {
      const copy = response.clone();
      caches.open(CACHE).then(cache => cache.put(event.request, copy));
      return response;
    })));
  }
});
