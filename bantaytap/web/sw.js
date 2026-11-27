// Bantay Tap service worker: lets the dashboard install like an app and open quickly.
// Attendance data is never cached: it always comes live from the school's Bantay Tap.
const SHELL = 'bt-shell-v1';
const FILES = ['/app', '/static/style.css', '/static/common.js', '/static/img/kleis-logo-dark.png',
  '/static/img/kleis-logo.png', '/static/img/icon-192.png', '/static/img/favicon.png'];

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(SHELL).then(function (c) { return c.addAll(FILES); }).then(function () { return self.skipWaiting(); }));
});
self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== SHELL; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});
self.addEventListener('fetch', function (e) {
  var url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.indexOf('/api/') === 0) { return; }
  // screens: try the network first so updates show at once; fall back to the saved copy when offline
  e.respondWith(fetch(e.request).then(function (r) {
    if (r.ok && FILES.indexOf(url.pathname) >= 0) { var copy = r.clone(); caches.open(SHELL).then(function (c) { c.put(e.request, copy); }); }
    return r;
  }).catch(function () { return caches.match(e.request); }));
});
