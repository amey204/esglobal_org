/* Kitchen screen service worker: keeps the app shell so the screen opens without internet.
   API calls always go to the network; the page keeps its own copy of the data and queue. */
const SHELL = 'ecs-kitchen-shell-v6';
const FILES = ['/kitchen', '/kitchen/manifest.webmanifest', '/kitchen/icon.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key.startsWith('ecs-kitchen-') && key !== SHELL).map((key) => caches.delete(key))
  )).then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/kitchen/api/')) {
    return;
  }
  const path = url.pathname === '/kitchen/' ? '/kitchen' : url.pathname;
  if (!FILES.includes(path)) {
    return;
  }
  // Network first so a new version arrives when online; the cached copy when offline.
  event.respondWith(
    fetch(event.request).then((response) => {
      if (response.ok) {
        const copy = response.clone();
        caches.open(SHELL).then((cache) => cache.put(path, copy));
      }
      return response;
    }).catch(() => caches.match(path))
  );
});
