// Makes Jarvis installable as an app. Nothing is cached: the interface always comes from the house.
const OFFLINE = `<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Jarvis</title><body style="margin:0;height:100vh;display:grid;place-items:center;background:#06080a;color:#f2c21b;font:600 18px system-ui;letter-spacing:.2em">
<div style="text-align:center">JARVIS IST NICHT ERREICHBAR<p style="font:400 14px system-ui;letter-spacing:0;color:#a19d95">Es wird alle zehn Sekunden neu versucht.</p>
<button id="direct" style="font:600 14px system-ui;padding:12px 18px;border:1px solid #f2c21b;border-radius:10px;background:none;color:#f2c21b;cursor:pointer">Direkt öffnen</button>
<p style="font:400 13px system-ui;letter-spacing:0;color:#a19d95">Hilft, wenn Jarvis läuft und nur das Zertifikat neu bestätigt werden muss.</p></div>
<script>document.getElementById("direct").onclick = async () => {
  for (const r of await navigator.serviceWorker.getRegistrations()) await r.unregister();
  location.reload();
};</script></body></html>`;

// A certificate the browser no longer trusts looks like a server that is down from in here, and this page would hide the
// browser's own warning for good. The button takes this script out of the way; the next good visit brings it back.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
