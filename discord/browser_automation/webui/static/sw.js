const CACHE_NAME = 'research-assistant-v1.4.6';
const ASSETS = [
  './',
  './index.html',
  './style.css',
  './app.js',
  './manifest.json',
  './icon.svg'
];

self.addEventListener('install', event => {
  // NOTE: no skipWaiting() here. The new worker installs and then WAITS so the
  // page can surface a "reload to update" banner. The page posts SKIP_WAITING
  // (below) when the user clicks reload, which activates this worker.
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(ASSETS))
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => {
      return Promise.all(
        keys.map(key => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

// The page calls this to promote a waiting worker without a manual hard reload.
self.addEventListener('message', event => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET' || event.request.url.includes('/api/')) {
    return;
  }

  const url = new URL(event.request.url);
  const isOwnAsset = url.origin === self.location.origin;

  // Cache-FIRST-but-revalidate is replaced by NETWORK-FIRST for our own core
  // assets (HTML/CSS/JS). Because the cache name is versioned per release, a new
  // deploy ships a fresh cache; serving network-first means the very first load
  // after activation already has the new logic, and we fall back to cache when
  // offline. Cross-origin assets (fonts, CDNs) keep stale-while-revalidate.
  if (isOwnAsset) {
    event.respondWith(
      fetch(event.request)
        .then(networkResponse => {
          if (networkResponse && networkResponse.status === 200) {
            const copy = networkResponse.clone();
            caches.open(CACHE_NAME).then(cache => cache.put(event.request, copy));
          }
          return networkResponse;
        })
        .catch(() => caches.match(event.request, { ignoreSearch: true }))
    );
    return;
  }

  // Cross-origin (CDN/fonts): stale-while-revalidate.
  event.respondWith(
    caches.match(event.request, { ignoreSearch: true }).then(cachedResponse => {
      if (cachedResponse) {
        fetch(event.request).then(networkResponse => {
          if (networkResponse.status === 200) {
            caches.open(CACHE_NAME).then(cache => cache.put(event.request, networkResponse));
          }
        }).catch(() => {});
        return cachedResponse;
      }
      return fetch(event.request);
    })
  );
});
