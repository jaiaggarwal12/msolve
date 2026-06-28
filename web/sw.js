/* Minimal service worker: caches the app shell so it launches instantly and
 * works as an installed PWA. API calls (/solve, /solve_batch) are never cached. */
const CACHE = "mcq-voter-v2";
const SHELL = ["/", "/index.html", "/style.css", "/app.js", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  // Never cache API or non-GET.
  if (e.request.method !== "GET" || url.pathname.startsWith("/solve") || url.pathname === "/health") {
    return;
  }
  e.respondWith(
    caches.match(e.request).then((hit) => hit || fetch(e.request))
  );
});
