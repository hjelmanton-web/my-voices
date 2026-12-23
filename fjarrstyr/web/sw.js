// Lets the installed app open, and explain what is wrong, when the computer can't be reached.
const CACHE = 'fjarrstyr';
const FILES = ['/', '/app.js', '/style.css', '/manifest.json', '/icon-192.png'];
self.addEventListener('install', (e) => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)));
});
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (e) => {
  const path = new URL(e.request.url).pathname;
  if (e.request.method !== 'GET' || !FILES.includes(path)) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const fresh = fetch(e.request).then((r) => { if (r.ok) cache.put(path, r.clone()); return r; });
    fresh.catch(() => {});
    const saved = await cache.match(path);
    if (!saved) return fresh;
    const slow = new Promise((done) => setTimeout(done, 3000, saved));
    return Promise.race([fresh, slow]).catch(() => saved);
  })());
});
