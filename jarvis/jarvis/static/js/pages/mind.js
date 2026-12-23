// The way into Jarvis: his core and every part of him as places in space. Drag to look around, zoom, tap to fly in.
import { h } from "../dom.js";

const PLACES = [
  { id: "overview", name: "Kern", at: "Übersicht" },
  { id: "ai", name: "KI" },
  { id: "mics", name: "Mikrofone" },
  { id: "loxone", name: "Loxone" },
  { id: "agenda", name: "Abläufe" },
  { id: "help", name: "Sätze" },
  { id: "live", name: "Live" },
  { id: "logs", name: "Logs" },
];
const PHASES = { attention: "Hört hin", listening: "Hört zu", collecting: "Hört zu", thinking: "Denkt nach", speaking: "Spricht", followup: "Wartet auf Antwort" };
const HOUSE_EVERY_MS = 30000;
const lit = (state) => /^an\b|%$/.test(state) && !/^0 %$/.test(state);

export default function mind(view, ctx) {
  const scene = ctx.scene;
  const orbit = scene.orbit;
  document.body.classList.add("mind-mode");
  const field = h("div", { class: "mind-field" });
  const line = h("div", { class: "mind-line", "aria-live": "polite" }, "Ziehen zum Umsehen · Antippen zum Hineinfliegen");
  const root = h("div", { class: "mind" }, field, line);
  const spots = PLACES.map((place) => {
    const sub = h("span", { class: "sub" }, place.at || "");
    const el = h("button", { class: `mind-spot ${place.id === "overview" ? "core" : ""}`, type: "button", dataset: { place: place.id } }, h("span", { class: "name" }, place.name), sub);
    el.addEventListener("click", () => {
      if (!dragged) ctx.navigate(place.id);
    });
    if (place.id !== "overview") {
      for (const name of ["pointerenter", "focus"]) el.addEventListener(name, () => scene.setHover(place.id));
      for (const name of ["pointerleave", "blur"]) el.addEventListener(name, () => scene.setHover(null));
    }
    root.append(el);
    return { ...place, el, sub, shown: "" };
  });
  view.append(root);
  const say = (id, text) => {
    const spot = spots.find((s) => s.id === id);
    if (spot.sub.textContent !== text) spot.sub.textContent = text;
  };

  // -------------------------------------------------------------- the labels follow the picture
  scene.onframe = () => {
    const lens = Math.min(scene.css.w, scene.css.h);
    for (const spot of spots) {
      const p = spot.id === "overview" ? scene.project([0, 0, 0]) : scene.stationSpot(spot.id);
      if (!p) {
        spot.el.style.setProperty("visibility", "hidden");
        continue;
      }
      const near = Math.min(1, Math.max(0, (scene.far + 2.7 - p.w) / 5.4));
      // The name stands right under the figure, the space above it takes the tap.
      const under = spot.id === "overview" ? 0 : (0.56 * lens) / p.w;
      const at = `translate3d(${p.x.toFixed(1)}px, ${(p.y + under).toFixed(1)}px, 0) translate(-50%, ${under ? "-104px" : "-50%"}) scale(${(0.78 + near * 0.3).toFixed(3)})`;
      if (at === spot.shown) continue;
      spot.shown = at;
      spot.el.style.setProperty("transform", at);
      spot.el.style.setProperty("visibility", "visible");
      if (spot.id === "overview") continue;
      spot.el.style.setProperty("opacity", (0.4 + near * 0.6).toFixed(2));
      spot.sub.style.setProperty("opacity", lens < 600 && near < 0.45 ? "0" : "1"); // No room for it on a phone.
      spot.el.style.setProperty("z-index", String(10 + Math.round(near * 10)));
    }
  };

  // -------------------------------------------------------------- looking around
  const fingers = new Map();
  let dragged = false;
  let pinch = 0;
  let before = 0;
  const spread = () => {
    const [a, b] = [...fingers.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  const zoom = (factor) => {
    const next = orbit.zoom * factor;
    orbit.zoom = Math.min(1.35, Math.max(0.5, next));
    orbit.idle = 0;
    scene.kick();
    if (next < 0.46 && !leaving) dive();
  };
  // Zooming on and on ends in whatever is in the middle.
  let leaving = false;
  function dive() {
    leaving = true;
    const { w, h: hh } = scene.css;
    let best = "overview", least = Math.min(w, hh) * 0.22;
    for (const spot of spots.slice(1)) {
      const p = scene.stationSpot(spot.id);
      const off = p && p.w < scene.pose.d ? Math.hypot(p.x - w / 2, p.y - hh / 2) : Infinity;
      if (off < least) [best, least] = [spot.id, off];
    }
    ctx.navigate(best);
  }
  root.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (fingers.size === 1) dragged = false;
    pinch = fingers.size === 2 ? spread() : 0;
    orbit.held = true;
    orbit.vyaw = orbit.vpitch = 0;
    before = event.timeStamp;
    scene.kick();
  });
  const onMove = (event) => {
    const finger = fingers.get(event.pointerId);
    if (!finger) return;
    const dx = event.clientX - finger.x, dy = event.clientY - finger.y;
    if (!dragged && fingers.size === 1 && Math.hypot(dx, dy) < 7) return; // A tap is never perfectly still.
    dragged = true;
    finger.x = event.clientX;
    finger.y = event.clientY;
    if (fingers.size === 2) {
      const now = spread();
      if (pinch) zoom(pinch / Math.max(now, 1));
      pinch = now;
      return;
    }
    const dt = Math.max(0.008, (event.timeStamp - before) / 1000);
    before = event.timeStamp;
    const turn = 3.2 / Math.min(scene.css.w, scene.css.h);
    orbit.yaw -= dx * turn;
    orbit.pitch = Math.min(1.2, Math.max(-0.5, orbit.pitch + dy * turn));
    orbit.vyaw = orbit.vyaw * 0.6 - ((dx * turn) / dt) * 0.4;
    orbit.vpitch = orbit.vpitch * 0.6 + ((dy * turn) / dt) * 0.4;
    orbit.idle = 0;
    scene.kick();
  };
  const onUp = (event) => {
    if (!fingers.delete(event.pointerId)) return;
    pinch = 0;
    if (fingers.size) return;
    orbit.held = false;
    if (event.timeStamp - before > 80) orbit.vyaw = orbit.vpitch = 0; // Held still before letting go.
    scene.kick();
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  window.addEventListener("pointercancel", onUp);
  root.addEventListener("wheel", (event) => {
    event.preventDefault();
    zoom(Math.exp(Math.max(-60, Math.min(60, event.deltaY)) * 0.0022));
  }, { passive: false });
  const onKey = (event) => {
    const step = { ArrowLeft: [-0.9, 0], ArrowRight: [0.9, 0], ArrowUp: [0, 0.7], ArrowDown: [0, -0.7] }[event.key];
    if (step && !document.querySelector(".backdrop")) {
      event.preventDefault();
      [orbit.vyaw, orbit.vpitch] = step;
      orbit.idle = 0;
      scene.kick();
    } else if (event.key === "+" || event.key === "-") zoom(event.key === "+" ? 0.88 : 1.14);
  };
  window.addEventListener("keydown", onKey);
  orbit.pitch = scene.css.h > scene.css.w ? 0.85 : 0.3;
  orbit.zoom = 1;
  orbit.idle = 0;

  // -------------------------------------------------------------- what is going on in there
  function showStatus(status) {
    if (!status) return;
    const g = status.gemini;
    say("ai", !g.configured ? "Schlüssel fehlt" : g.error ? "Gestört" : "Bereit");
    scene.setStation("ai", g.configured && !g.error ? 1 : 0.45);
    say("mics", status.mics.total ? `${status.mics.online} von ${status.mics.total} online` : "Keins gekoppelt");
    scene.setStation("mics", status.mics.online ? 1 : 0.45);
    const linked = status.loxone.status === "verbunden";
    if (!linked) say("loxone", "Nicht verbunden");
    scene.setStation("loxone", linked ? 1 : 0.45);
    if (status.response_ms) say("logs", `Ø ${(status.response_ms / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 })} s`);
    showPhase();
  }
  function showPhase() {
    const [, phase] = Object.entries(ctx.phases).find(([, p]) => p !== "idle") || [];
    say("overview", PHASES[phase] || "Übersicht");
  }
  async function lookAtHouse() {
    if (document.hidden) return;
    const [house, plan] = await Promise.all([ctx.api("/loxone/controls").catch(() => null), ctx.api("/agenda").catch(() => null)]);
    if (gone) return;
    if (house) {
      const rooms = new Map();
      for (const c of house.controls) {
        if (!c.room || c.group === "sensor") continue;
        rooms.set(c.room, rooms.get(c.room) || (c.group === "light" && lit(c.state || "")));
      }
      scene.setRooms([...rooms.values()]);
      const bright = [...rooms].filter(([, on]) => on).map(([room]) => room);
      if (ctx.status && ctx.status.loxone.status === "verbunden") say("loxone", bright.length ? `Licht in ${bright.length} ${bright.length === 1 ? "Raum" : "Räumen"}` : "Alles dunkel");
      if (bright.length) line.textContent = `Licht an: ${bright.slice(0, 4).join(", ")}${bright.length > 4 ? ` und ${bright.length - 4} weitere` : ""}`;
    }
    if (plan) {
      const n = plan.rules.length + plan.timers.length;
      say("agenda", n ? `${n} geplant` : "Nichts geplant");
    }
  }
  let gone = false;
  showStatus(ctx.status);
  lookAtHouse();
  const every = setInterval(lookAtHouse, HOUSE_EVERY_MS);

  return {
    destroy() {
      gone = true;
      clearInterval(every);
      scene.onframe = null;
      scene.setHover(null);
      orbit.held = false;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      window.removeEventListener("keydown", onKey);
      document.body.classList.remove("mind-mode");
    },
    onLive(msg) {
      if (msg.type === "hello" || msg.type === "status") showStatus(msg.status);
      if (msg.type === "phase") showPhase();
      if (msg.type === "event") line.textContent = [msg.event?.title, msg.event?.detail].filter(Boolean).join(" · ") || line.textContent;
    },
  };
}
