// Haelt nur die Huelle der App bereit (Seite, Aussehen, Symbole). Dateien, Namen und alles unter
// /api/ kommen nie in den Zwischenspeicher. Erst das Netz, dann der Vorrat.
const VORRAT = "drive-__VERSION__";
const HUELLE = ["/", "/farbe.js", "/gemeinsam.js", "/app.js", "/app.css", "/manifest.webmanifest", "/logo.png", "/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VORRAT).then((c) => c.addAll(HUELLE)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((alle) => Promise.all(alle.filter((n) => n !== VORRAT).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin
      || !HUELLE.includes(url.pathname)) return;
  e.respondWith(fetch(e.request).then((antwort) => {
    if (antwort.ok) {
      const kopie = antwort.clone();
      e.waitUntil(caches.open(VORRAT).then((c) => c.put(url.pathname, kopie)));
    }
    return antwort;
  }).catch(() => caches.match(url.pathname).then((r) => r || Response.error())));
});
