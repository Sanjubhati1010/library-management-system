const CACHE_VERSION = '{{ sw_cache_version|default:"libraryhub-archive-v2"|escapejs }}';
const OFFLINE_URL = '/offline/';
const PRECACHE_ASSETS = [
  OFFLINE_URL,
  '/manifest.json',
  '/static/css/theme.css',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_VERSION).then(function (cache) {
      return cache.addAll(PRECACHE_ASSETS);
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys
          .filter(function (key) { return key !== CACHE_VERSION; })
          .map(function (key) { return caches.delete(key); })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

self.addEventListener('fetch', function (event) {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Navigation / HTML pages: always bypass HTTP cache to avoid serving stale pages after updates
  if (req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')) {
    event.respondWith(
      fetch(new Request(req, { cache: 'no-store' })).catch(function () {
        return caches.match(OFFLINE_URL);
      })
    );
    return;
  }

  // Versioned static assets & manifest: stale-while-revalidate within current CACHE_VERSION
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.json') {
    event.respondWith(
      caches.open(CACHE_VERSION).then(function (cache) {
        return cache.match(req).then(function (cached) {
          const networkFetch = fetch(req).then(function (networkResp) {
            if (networkResp && networkResp.ok) {
              cache.put(req, networkResp.clone());
            }
            return networkResp;
          });
          return cached || networkFetch;
        });
      })
    );
  }
});
