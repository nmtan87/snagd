/* Snagd service worker: push alerts + offline app shell. */
const SHELL = "snagd-shell-v4";  // bump on every release so phones drop the old copy
const FILES = ["/", "/app.js", "/styles.css", "/manifest.webmanifest", "/icons/icon-192.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// App shell: network first (always fresh), cache as fallback. API calls are never cached.
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/") || url.pathname.startsWith("/go/")) return;
  e.respondWith(
    fetch(e.request).then(res => {
      const copy = res.clone();
      caches.open(SHELL).then(c => c.put(e.request, copy));
      return res;
    }).catch(() => caches.match(e.request).then(r => r || caches.match("/")))
  );
});

self.addEventListener("push", e => {
  let d = {};
  try { d = e.data.json(); } catch { d = { title: "Snagd", body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "Snagd", {
    body: d.body || "",
    icon: "/icons/icon-192.png",
    badge: "/icons/badge-72.png",
    image: d.image || undefined,
    tag: d.tag || undefined,
    renotify: true,
    data: { url: d.url || "/#/alerts" },
  }));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = e.notification.data?.url || "/#/alerts";
  e.waitUntil(clients.openWindow(url));
});
