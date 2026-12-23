// Makes Jarvis installable as an app. Nothing is cached: the interface always comes from the house.
const OFFLINE = `<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Jarvis</title><body style="margin:0;height:100vh;display:grid;place-items:center;background:#06080a;color:#f2c21b;font:600 18px system-ui;letter-spacing:.2em">
<div style="text-align:center">JARVIS IST NICHT ERREICHBAR<p style="font:400 14px system-ui;letter-spacing:0;color:#a19d95">Es wird alle zehn Sekunden neu versucht.</p></div></body></html>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
