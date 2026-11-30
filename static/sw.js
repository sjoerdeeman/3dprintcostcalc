// Service worker voor de geïnstalleerde app (scope /app).
// Pagina en bestanden: eerst het netwerk (altijd de nieuwste versie), zonder verbinding de
// laatst bewaarde versie. De API wordt nooit bewaard: prijzen komen altijd vers van de server.
const CACHE = "printkosten-v1";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  e.respondWith(
    fetch(e.request).then(r => {
      if (r.ok) { const kopie = r.clone(); caches.open(CACHE).then(c => c.put(e.request, kopie)); }
      return r;
    }).catch(() => caches.match(e.request))
  );
});
