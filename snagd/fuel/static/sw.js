/* PumpRadar service worker: price alerts only (no offline cache, prices must be live). */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("push", e => {
  let d = {}; try { d = e.data.json(); } catch { d = {title: "PumpRadar", body: e.data ? e.data.text() : ""}; }
  e.waitUntil(self.registration.showNotification(d.title || "PumpRadar", {
    body: d.body || "", icon: "/fuel/icon-192.png", badge: "/fuel/icon-192.png",
    tag: d.tag || undefined, renotify: true, data: {url: d.url || "/fuel/"}}));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil(clients.openWindow(e.notification.data?.url || "/fuel/"));
});
