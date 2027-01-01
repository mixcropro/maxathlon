// Minimal service worker: makes the app installable and caches static assets.
const CACHE = "maxathlon-static-v2";
self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(["/static/style.css", "/static/icon.svg"]))));
self.addEventListener("fetch", (e) => {
  if (e.request.method === "GET" && new URL(e.request.url).pathname.startsWith("/static/")) {
    e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
  }
});
