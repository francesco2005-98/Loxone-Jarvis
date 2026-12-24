import { api, ApiError, Live, sessionEnded } from "./api.js";
import { $, busy, calm, clear, h, modal, named, persona, rename, toast } from "./dom.js";
import { LANDING_MS, Scene } from "./scene.js";
import mind from "./pages/mind.js";
import overview from "./pages/overview.js";
import ai from "./pages/ai.js";
import mics from "./pages/mics.js";
import loxone from "./pages/loxone.js";
import livePage from "./pages/live.js";
import logs from "./pages/logs.js";
import agenda from "./pages/agenda.js";
import help from "./pages/help.js";

const PAGES = {
  mind: { module: mind, hash: "jarvis", footer: "01 / INSIDE JARVIS" },
  overview: { module: overview, hash: "uebersicht", footer: "02 / NEURAL COMMAND CENTER" },
  ai: { module: ai, hash: "ki", footer: "03 / INTELLIGENCE ENGINE" },
  mics: { module: mics, hash: "mikrofone", footer: "04 / VOICE IS THE INTERFACE" },
  loxone: { module: loxone, hash: "loxone", footer: "05 / CONNECTED TO YOUR WORLD" },
  agenda: { module: agenda, hash: "ablaeufe", footer: "06 / EVERYTHING IN ITS TIME" },
  help: { module: help, hash: "sagen", footer: "07 / JUST SAY IT" },
  live: { module: livePage, hash: "live", footer: "08 / LIVE" },
  logs: { module: logs, hash: "logs", footer: "09 / WHERE THE TIME GOES" },
};
const ORDER = ["mind", "overview", "ai", "mics", "loxone", "agenda", "help", "live", "logs"];
const GATE_TITLE = "Dein Zuhause denkt mit.";
const GATE_TAG = "DEINE KI. DEINE STIMME. DEINE KONTROLLE.";
const PHASE_RANK = { speaking: 5, listening: 4, collecting: 4, thinking: 3, followup: 2, idle: 0 };

const live = new Live();
const phases = {};
let scene;
let current = null;
let entered = false;
let routeToken = 0;
let arrived = false;
let livePhase = null;
const LEAVE_MS = 240;
// The cookie of a wall tablet that is never reloaded would run out after seven days.
const RENEW_MS = 12 * 3600 * 1000;

const ctx = {
  api,
  live,
  toast,
  status: null,
  navigate: (id) => {
    location.hash = PAGES[id].hash;
  },
  placeGlobe: (x, y, r, alpha, instant) => scene && scene.setGlobe(x, y, r, alpha, instant),
  // The Live page drives the globe itself while it is open; null hands it back to the house.
  livePhase: (phase) => {
    livePhase = phase;
    if (scene) scene.setPhase(phase ?? dominantPhase());
  },
  liveLevel: (level) => scene && scene.level(level),
  viewport: () => viewport(),
  setPersona: (key) => setPersona(key),
  get scene() {
    return scene;
  },
  installPrompt: null,
  httpsPort: null,
  phases,
};

const viewport = () => (scene ? scene.size() : { w: window.innerWidth, h: window.innerHeight });

function gateGlobe(instant = false) {
  const { w, h: hgt } = viewport();
  scene.setGlobe(w / 2, hgt * 0.4, Math.min(w, hgt) * 0.25, 1, instant);
}

function dominantPhase() {
  let best = "idle";
  for (const phase of Object.values(phases)) if ((PHASE_RANK[phase] || 0) > (PHASE_RANK[best] || 0)) best = phase;
  return best;
}

// Jarvis hands over to Friday or takes over again: name, colour and light change where they are, nothing is reloaded.
// A wall tablet in Live would lose its microphone with a reload and need a touch.
function setPersona(key) {
  if (!key || key === persona()) return;
  const root = document.documentElement;
  if (key === "friday") root.dataset.persona = key;
  else delete root.dataset.persona;
  scene.persona(key);
  const mark = key === "friday" ? "friday-" : "";
  $('link[rel="icon"]').href = `/static/img/${mark}icon.svg`;
  $('link[rel="apple-touch-icon"]').href = `/static/img/${mark}apple-touch-icon.png`;
  $('link[rel="manifest"]').href = `/manifest.webmanifest?${key}`;
  rename(document.head);
  if (current && current.id !== "live") {
    const { id } = current;
    if (current.instance.destroy) current.instance.destroy();
    current = { id, instance: PAGES[id].module(clear($("#view")), ctx) || {} };
  }
  rename(document.body);
}

function setStatus(status) {
  if (!status) return;
  setPersona(status.persona);
  ctx.status = status;
  const ok = status.loxone.status === "verbunden" && status.gemini.configured && !status.gemini.error;
  const pill = $("#system-pill");
  pill.className = `pill ${ok ? "live" : "dim"}`;
  $("#system-text").textContent = ok ? "System online" : "Eingeschränkt";
  for (const [area, phase] of Object.entries(status.phases || {})) phases[area] = phase;
  if (!livePhase) scene.setPhase(dominantPhase());
}

function onLive(msg) {
  if (msg.type === "connection") {
    document.body.classList.toggle("offline", !msg.online);
    if (!msg.online) {
      $("#system-pill").className = "pill bad";
      $("#system-text").textContent = "Keine Verbindung";
      for (const area of Object.keys(phases)) phases[area] = "idle";
      if (!livePhase) scene.setPhase("idle");
    }
  }
  if (msg.type === "hello" || msg.type === "status") setStatus(msg.status);
  if (msg.type === "persona") setPersona(msg.persona);
  if (msg.type === "phase") {
    phases[msg.area] = msg.phase;
    if (!livePhase) scene.setPhase(dominantPhase());
  }
  if (msg.type === "level" && !livePhase) scene.level(msg.level);
  if (current && current.instance.onLive) current.instance.onLive(msg);
}

function moveUnderline(button) {
  const bar = $("#nav-underline");
  if (!button) return;
  bar.style.setProperty("width", `${button.offsetWidth}px`);
  bar.style.setProperty("transform", `translateX(${button.offsetLeft}px)`);
}

async function route() {
  const hash = location.hash.replace("#", "") || "jarvis";
  const id = ORDER.find((key) => PAGES[key].hash === hash) || "mind";
  if (current && current.id === id) return;
  const token = ++routeToken;
  for (const btn of document.querySelectorAll("#nav button")) {
    btn.classList.toggle("active", btn.dataset.page === id);
    if (btn.dataset.page === id) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }
  const button = document.querySelector(`#nav button[data-page="${id}"]`);
  moveUnderline(button);
  const nav = $("#nav"); // On a phone the row of pages is wider than the screen.
  nav.scrollTo({ left: button.offsetLeft - (nav.clientWidth - button.offsetWidth) / 2, behavior: calm.matches ? "auto" : "smooth" });
  $("#foot-center").textContent = named(PAGES[id].footer);
  $("#foot-progress").style.setProperty("width", `${((ORDER.indexOf(id) + 1) / ORDER.length) * 100}%`);
  scene.fly(id === "mind" ? "map" : id);
  const landed = new Promise((done) => setTimeout(done, calm.matches || !arrived ? 0 : LANDING_MS));
  arrived = true;
  const leaving = current;
  current = null;
  if (leaving) {
    if (leaving.instance.destroy) leaving.instance.destroy();
    const old = $("#view").firstElementChild;
    if (old) {
      old.classList.add("leaving");
      await new Promise((r) => setTimeout(r, LEAVE_MS));
    }
  }
  if (id !== "mind") await landed; // The way there is part of it, and building a page would make the flight stutter.
  if (token !== routeToken) return;
  const view = clear($("#view"));
  const instance = PAGES[id].module(view, ctx) || {};
  current = { id, instance };
  window.scrollTo({ top: 0, behavior: calm.matches ? "auto" : "smooth" });
}

function clock() {
  const now = new Date();
  $("#foot-clock").textContent = `${now.toLocaleDateString("de-DE")} · ${now.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}`;
}

async function enter(short) {
  if (entered) return;
  entered = true;
  const gate = $("#gate");
  $("#gate-form").style.setProperty("display", "none");
  $("#gate-title").textContent = "Dein Zuhause. Ein Bewusstsein.";
  $("#gate-tag").textContent = "INTELLIGENCE, CONNECTED.";
  gate.classList.remove("hidden");
  await new Promise((r) => setTimeout(r, short ? 900 : 1500));
  gate.classList.add("hidden");
  $("#app").classList.add("visible");
  live.on(onLive);
  live.connect();
  route();
  clock();
  setInterval(clock, 30000);
  let renewed = Date.now();
  const renew = () => {
    if (document.hidden || Date.now() - renewed < RENEW_MS) return;
    renewed = Date.now();
    sessionEnded();
  };
  setInterval(renew, 600000);
  document.addEventListener("visibilitychange", renew);
}

function showGate(setup) {
  const gate = $("#gate");
  const form = $("#gate-form");
  const pw = $("#gate-password");
  const pw2 = $("#gate-password2");
  const err = $("#gate-error");
  gate.classList.remove("hidden");
  if (setup) {
    $("#gate-title").textContent = named("Willkommen, Jarvis ist bereit.");
    $("#gate-tag").textContent = "ERSTES PASSWORT FESTLEGEN · MINDESTENS 10 ZEICHEN";
    pw.autocomplete = "new-password";
    pw2.style.setProperty("display", "block");
    pw2.required = true;
    $("#gate-submit").textContent = "Passwort festlegen";
  }
  pw.focus();
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    err.textContent = "";
    if (setup && pw.value !== pw2.value) {
      err.textContent = "Die Passwörter stimmen nicht überein.";
      return;
    }
    if ($("#gate-submit").disabled) return;
    await busy($("#gate-submit"), async () => {
      try {
        await api(setup ? "/setup" : "/login", { method: "POST", body: { password: pw.value } });
        pw.value = "";
        pw2.value = "";
        enter(false);
      } catch (e) {
        err.textContent = e.message;
        pw.select();
      }
    });
  });
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  ctx.installPrompt = event;
  window.dispatchEvent(new CustomEvent("jarvis:installable"));
});

function changePassword() {
  const field = (label, name) => h("input", { class: "input", type: "password", autocomplete: name, maxlength: 200, "aria-label": label, placeholder: label });
  const old = field("Aktuelles Passwort", "current-password");
  const fresh = field("Neues Passwort, mindestens 10 Zeichen", "new-password");
  const again = field("Neues Passwort wiederholen", "new-password");
  const error = h("div", { class: "error-text", role: "alert" });
  modal({
    title: "Passwort ändern",
    body: h("div", { class: "stack" }, old, fresh, again, h("p", { class: "hint" }, "Alle anderen Geräte werden dabei abgemeldet."), error),
    actions: [
      { label: "Abbrechen", onClick: (close) => close() },
      {
        label: "Ändern",
        kind: "primary",
        onClick: async (close) => {
          if (fresh.value !== again.value) {
            error.textContent = "Die neuen Passwörter stimmen nicht überein.";
            return;
          }
          try {
            await api("/password", { method: "POST", body: { current: old.value, password: fresh.value } });
            close();
            toast("Passwort geändert");
          } catch (e) {
            error.textContent = e.message;
          }
        },
      },
    ],
  });
}

// Whatever a page did not handle itself still reaches the person in front of it.
window.addEventListener("unhandledrejection", (event) => {
  if (event.reason instanceof ApiError && event.reason.status !== 401) {
    event.preventDefault();
    toast(event.reason.message, "bad");
  }
});

async function boot() {
  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
  scene = new Scene($("#scene"));
  gateGlobe(true);
  for (const btn of document.querySelectorAll("#nav button")) {
    btn.addEventListener("click", () => ctx.navigate(btn.dataset.page));
  }
  window.addEventListener("hashchange", route);
  $("#home").addEventListener("click", () => ctx.navigate("mind"));
  window.addEventListener("keydown", (event) => {
    const typing = event.target instanceof Element && event.target.closest("input, textarea, select");
    if (event.key === "Escape" && entered && !typing && !$(".backdrop")) ctx.navigate("mind");
  });
  window.addEventListener("resize", () => {
    moveUnderline(document.querySelector("#nav button.active"));
    if (!entered) gateGlobe(true);
    if (current && current.instance.relayout) current.instance.relayout();
  });
  window.addEventListener("jarvis:logout", () => {
    if (entered) location.reload();
  });
  $("#password").addEventListener("click", changePassword);
  $("#logout").addEventListener("click", async () => {
    await api("/logout", { method: "POST" }).catch(() => {});
    location.reload();
  });
  let session = null;
  while (!session) {
    try {
      session = await api("/session");
    } catch {
      // Asking for the password now would be wrong: nobody can check it. Usually Jarvis is just restarting.
      $("#gate").classList.remove("hidden");
      $("#gate-form").style.setProperty("display", "none");
      $("#gate-title").textContent = named("Jarvis ist gerade nicht erreichbar.");
      $("#gate-tag").textContent = "ES WIRD WEITER VERSUCHT";
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  $("#gate-form").style.removeProperty("display");
  if (!session.authenticated) {
    $("#gate-title").textContent = GATE_TITLE;
    $("#gate-tag").textContent = GATE_TAG;
  }
  setPersona(session.persona);
  $("#gate-version").textContent = named(`JARVIS OS ${session.version || ""}`);
  $("#foot-left").textContent = named(`JARVIS OS / ${session.version || ""}`);
  ctx.httpsPort = session.https_port || null;
  if (session.authenticated) enter(true);
  else showGate(session.setup_required);
}

boot();
