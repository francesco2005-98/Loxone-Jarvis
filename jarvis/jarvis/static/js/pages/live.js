import { sessionEnded } from "../api.js";
import { h } from "../dom.js";

// Live: this device is microphone and speaker. The microphone is only open while this page is.
const AREA_KEY = "jarvis.live.area";
const MENU_MS = 6000;
// Local voice detection on 100 ms packets: the globe notices a voice before the server has heard the wake word.
const VOICE_FLOOR = 0.012;
const VOICE_RATIO = 3.2;
const VOICE_ON_PACKETS = 2;
const VOICE_OFF_PACKETS = 8;
const LOST_MS = 3000;
const CAPTION_MS = 12000;

const installed = () =>
  window.matchMedia("(display-mode: fullscreen)").matches || window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const isIos = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

export default function live(view, ctx) {
  const root = h("div", { class: "page live-page" });
  view.append(root);
  document.body.classList.add("live-mode");

  const clockTime = h("div", { class: "t" });
  const clockDate = h("div", { class: "d" });
  const notice = h("div", { class: "live-notice" });
  const areaSelect = h("select", { class: "select" }, h("option", { value: "" }, "Kein Raum"));
  const installBtn = h("button", { class: "btn primary", type: "button" }, "Als App installieren");
  const installHint = h("p", { class: "hint" }, "");
  const installBox = h("div", { class: "stack live-install" }, installBtn, installHint);
  const panel = h(
    "div",
    { class: "live-panel" },
    h("span", { class: "label" }, "Raum für Sätze ohne Raumangabe"),
    areaSelect,
    installBox,
    ctx.httpsPort ? h("a", { class: "hint", href: "/jarvis-ca.crt" }, "Zertifikat für dieses Gerät laden") : null,
  );
  const heardLine = h("div", { class: "heard" });
  const replyLine = h("div", { class: "reply" });
  const caption = h("div", { class: "live-caption", "aria-live": "polite" }, heardLine, replyLine);
  const version = document.querySelector("#foot-left");
  root.append(
    h("div", { class: "live-version" }, version ? version.textContent : "JARVIS OS"),
    h("div", { class: "live-clock" }, clockTime, clockDate),
    caption,
    notice,
    panel,
  );

  let stopped = false;
  let started = false;
  let stream = null;
  let audio = null;
  let ws = null;
  let retry = 0;
  let muted = false;
  let phase = "connecting";
  let menuTimer = 0;
  let wakeLock = null;
  let playing = Promise.resolve();
  let sourceNode = null;
  let playGen = 0;
  let fullscreen = false;
  let noise = VOICE_FLOOR;
  let voicePackets = 0;
  let quietPackets = 0;
  let attention = false;
  let lost = 0;
  let captionTimer = 0;
  let captionTurn = null;

  // ------------------------------------------------------------ clock
  const tick = () => {
    const now = new Date();
    clockTime.textContent = now.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    clockDate.textContent = now.toLocaleDateString("de-DE", { weekday: "long", day: "2-digit", month: "long" });
  };
  tick();
  const clockTimer = setInterval(tick, 1000);

  // ------------------------------------------------------------- globe
  const place = (instant = false) => {
    const { w, h: hh } = ctx.viewport();
    const portrait = hh > w * 1.2;
    ctx.placeGlobe(w / 2, hh * (portrait ? 0.42 : 0.44), Math.min(w, hh) * (portrait ? 0.34 : 0.3), 1, instant);
  };
  place();

  function setPhase(next) {
    phase = next;
    root.dataset.phase = next;
    if (next !== "idle") attention = false;
    ctx.livePhase(next === "connecting" ? "idle" : attention ? "attention" : next);
  }

  function hearLocally(level) {
    const loud = level > Math.max(VOICE_FLOOR, noise * VOICE_RATIO);
    if (!loud) noise += (level - noise) * 0.05;
    voicePackets = loud ? voicePackets + 1 : 0;
    quietPackets = loud ? 0 : quietPackets + 1;
    if (phase !== "idle" || muted) return;
    if (!attention && voicePackets >= VOICE_ON_PACKETS) {
      attention = true;
      ctx.livePhase("attention");
    } else if (attention && quietPackets >= VOICE_OFF_PACKETS) {
      attention = false;
      ctx.livePhase("idle");
    }
    if (attention) ctx.liveLevel(level * 3);
  }

  function refreshInstall() {
    const canPrompt = !!ctx.installPrompt && !installed();
    installBtn.style.setProperty("display", canPrompt ? "" : "none");
    installHint.textContent = installed()
      ? ""
      : isIos()
        ? "Als App: in Safari auf Teilen tippen, dann „Zum Home-Bildschirm“."
        : canPrompt
          ? ""
          : "Als App: im Browsermenü „App installieren“ oder „Zum Startbildschirm hinzufügen“.";
    installBox.style.setProperty("display", installed() ? "none" : "");
  }
  refreshInstall();
  window.addEventListener("jarvis:installable", refreshInstall);
  installBtn.addEventListener("click", async (event) => {
    event.stopPropagation();
    const prompt = ctx.installPrompt;
    if (!prompt) return;
    ctx.installPrompt = null;
    prompt.prompt();
    await prompt.userChoice.catch(() => null);
    refreshInstall();
  });

  function showNotice(content) {
    notice.replaceChildren(...(Array.isArray(content) ? content : [content]));
    notice.classList.toggle("show", !!content);
  }

  // What was understood and answered, to read along. A new sentence starts a new caption.
  function showCaption({ heard, reply, turn }) {
    if (heard !== undefined) {
      heardLine.textContent = heard ? `„${heard}“` : "";
      replyLine.textContent = "";
      captionTurn = null;
    }
    if (reply) {
      const more = turn && turn === captionTurn;
      replyLine.textContent = more ? `${replyLine.textContent} ${reply}` : reply;
      captionTurn = turn || null;
    }
    caption.classList.add("show");
    clearTimeout(captionTimer);
    captionTimer = setTimeout(() => caption.classList.remove("show"), CAPTION_MS);
  }

  // -------------------------------------------------------------- menu
  function toggleMenu(force) {
    const open = force ?? !document.body.classList.contains("live-menu");
    document.body.classList.toggle("live-menu", open);
    clearTimeout(menuTimer);
    if (open) menuTimer = setTimeout(() => document.body.classList.remove("live-menu"), MENU_MS);
  }

  root.addEventListener("click", () => {
    if (!started) {
      start(true);
      return;
    }
    if (audio && audio.state !== "running") audio.resume();
    toggleMenu();
  });
  panel.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleMenu(true);
  });

  ctx.api("/areas").then((res) => {
    for (const area of res.areas) areaSelect.append(h("option", { value: area.id }, area.name));
    areaSelect.value = localStorage.getItem(AREA_KEY) || "";
  }).catch(() => {});
  areaSelect.addEventListener("change", () => {
    localStorage.setItem(AREA_KEY, areaSelect.value);
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "area", area: areaSelect.value }));
  });

  // ---------------------------------------------------------- microphone
  function httpsHint() {
    const port = ctx.httpsPort;
    const url = port ? `https://${location.hostname}:${port}/#live` : null;
    showNotice([
      h("div", { class: "big" }, "Mikrofon braucht HTTPS"),
      h(
        "p",
        {},
        url
          ? "Einmal pro Gerät: Zertifikat laden und als vertrauenswürdig installieren, dann Live über die sichere Adresse öffnen. Danach gibt es keine Warnung mehr und Jarvis lässt sich als App installieren."
          : "Der Browser gibt das Mikrofon nur über HTTPS frei. Bitte Jarvis über die Domain mit https:// öffnen.",
      ),
      url ? h("div", { class: "row wrap", style: { "justify-content": "center" } },
        h("a", { class: "btn", href: "/jarvis-ca.crt" }, "1 · Zertifikat laden"),
        h("a", { class: "btn primary", href: url, style: { "text-transform": "none" } }, `2 · ${url.replace("/#live", "")}`),
      ) : null,
    ]);
  }

  async function start(fromTap) {
    if (stopped) return;
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      httpsHint();
      return;
    }
    started = true;
    showNotice(null);
    if (fromTap && !installed() && document.documentElement.requestFullscreen && !document.fullscreenElement) {
      document.documentElement.requestFullscreen().then(() => (fullscreen = true)).catch(() => {});
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch (err) {
      started = false;
      showNotice([h("div", { class: "big" }, "Kein Zugriff auf das Mikrofon"), h("p", {}, `${err.message || err.name}. Tippen, um es erneut zu versuchen.`)]);
      return;
    }
    if (stopped) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    audio = new AudioContext();
    await audio.audioWorklet.addModule("/static/js/live-worklet.js");
    const source = audio.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(audio, "jarvis-mic");
    const sink = audio.createGain();
    sink.gain.value = 0;
    source.connect(node);
    node.connect(sink);
    sink.connect(audio.destination);
    node.port.onmessage = (event) => {
      const { pcm, level } = event.data;
      hearLocally(level);
      if (phase === "listening" || phase === "followup") ctx.liveLevel(level * 3);
      if (!muted && ws && ws.readyState === 1) ws.send(pcm);
    };
    await audio.resume().catch(() => {});
    if (audio.state !== "running") {
      showNotice([h("div", { class: "big" }, "Tippen, um Jarvis zu starten"), h("p", {}, "Der Browser verlangt einmal eine Berührung, bevor er Ton abspielt.")]);
      audio.onstatechange = () => audio.state === "running" && showNotice(null);
    }
    keepAwake();
    connect();
  }

  function connect() {
    if (stopped) return;
    setPhase("connecting");
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/api/live/voice`);
    ws.binaryType = "arraybuffer";
    let opened = false;
    ws.onopen = () => {
      opened = true;
      clearTimeout(lost);
      lost = 0;
      if (notice.dataset.kind === "lost") showNotice(null);
      delete notice.dataset.kind;
      ws.send(JSON.stringify({ type: "hello", area: localStorage.getItem(AREA_KEY) || "" }));
    };
    ws.onmessage = (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      onMessage(msg);
    };
    ws.onclose = async () => {
      if (stopped) return;
      setPhase("connecting");
      // A short break heals unnoticed, a longer one must be visible: a silent tablet looks like a deaf one.
      lost = lost || setTimeout(() => {
        notice.dataset.kind = "lost";
        showNotice([h("div", { class: "big" }, "Verbindung getrennt"), h("p", {}, "Jarvis ist gerade nicht erreichbar. Es wird weiter versucht.")]);
      }, LOST_MS);
      if ((await sessionEnded()) || stopped) return;
      if (!opened && ctx.status && !document.body.classList.contains("offline")) {
        // The page itself is connected, only the sound is not: that is the proxy, and trying on does not help.
        clearTimeout(lost);
        lost = 1;
        notice.dataset.kind = "lost";
        showNotice([h("div", { class: "big" }, "Kein Sprechen über diese Adresse"), h("p", {}, "Der Proxy vor dieser Domain lässt keine WebSockets durch. Dort „WebSockets“ einschalten, dann geht es hier von selbst weiter.")]);
      }
      retry = setTimeout(connect, 2000);
    };
  }

  function onMessage(msg) {
    if (msg.type === "state") {
      setPhase(msg.phase);
    } else if (msg.type === "stop") {
      stopPlayback();
    } else if (msg.type === "reply") {
      showCaption({ reply: msg.text, turn: msg.turn });
      if (msg.audio) enqueue(msg.audio, true, msg.turn);
    } else if (msg.type === "announce") {
      showCaption({ heard: "", reply: msg.text });
      if (msg.audio) enqueue(msg.audio, false);
    } else if (msg.type === "heard") {
      showCaption({ heard: msg.text });
    } else if (msg.type === "error") {
      showCaption({ reply: msg.text });
    }
  }

  // ----------------------------------------------------------- speaker
  function stopPlayback() {
    playGen += 1;
    muted = false;
    const src = sourceNode;
    sourceNode = null;
    if (!src) return;
    const done = src.onended;
    src.onended = null;
    try {
      src.stop();
    } catch {
      /* already stopped */
    }
    if (done) done();
  }

  function enqueue(b64, ack, turn) {
    const gen = playGen;
    playing = playing.catch(() => {}).then(() => play(b64, gen, turn)).catch(() => false).then((heard) => {
      if (ack && gen === playGen && ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "played", turn, heard: heard === true }));
    });
  }

  async function play(b64, gen, turn) {
    if (!audio || stopped || gen !== playGen) return;
    // The microphone stays open, so "Jarvis" during the answer cuts it off.
    // A short mute after the answer keeps the speaker's tail out of the next sentence.
    try {
      const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const buffer = await audio.decodeAudioData(bytes.buffer.slice(0));
      if (gen !== playGen) return;
      const src = audio.createBufferSource();
      const analyser = audio.createAnalyser();
      analyser.fftSize = 512;
      src.buffer = buffer;
      src.connect(analyser);
      analyser.connect(audio.destination);
      sourceNode = src;
      const data = new Float32Array(analyser.fftSize);
      let raf = 0;
      const meter = () => {
        analyser.getFloatTimeDomainData(data);
        let sum = 0;
        for (const v of data) sum += v * v;
        ctx.liveLevel(Math.sqrt(sum / data.length) * 2.2);
        raf = requestAnimationFrame(meter);
      };
      await new Promise((resolve) => {
        src.onended = resolve;
        src.start();
        if (turn && ws?.readyState === 1) ws.send(JSON.stringify({type: "playback_started", turn}));
        meter();
      });
      cancelAnimationFrame(raf);
      if (sourceNode === src) sourceNode = null;
      return gen === playGen;
    } finally {
      if (gen === playGen) {
        muted = true;
        await new Promise((r) => setTimeout(r, 200));
        if (gen === playGen) muted = false;
      }
    }
  }

  // ------------------------------------------------------------- awake
  async function keepAwake() {
    try {
      if ("wakeLock" in navigator && document.visibilityState === "visible") wakeLock = await navigator.wakeLock.request("screen");
    } catch {
      wakeLock = null;
    }
  }
  const onVisible = () => {
    if (document.visibilityState === "visible" && started) keepAwake();
  };
  document.addEventListener("visibilitychange", onVisible);

  setPhase("connecting");
  start(false);

  return {
    relayout: () => place(true),
    destroy() {
      stopped = true;
      clearInterval(clockTimer);
      clearTimeout(retry);
      clearTimeout(lost);
      clearTimeout(captionTimer);
      clearTimeout(menuTimer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("jarvis:installable", refreshInstall);
      if (ws) ws.close();
      if (stream) stream.getTracks().forEach((t) => t.stop());
      if (audio) audio.close().catch(() => {});
      if (wakeLock) wakeLock.release().catch(() => {});
      if (fullscreen && document.fullscreenElement) document.exitFullscreen().catch(() => {});
      document.body.classList.remove("live-mode", "live-menu");
      ctx.livePhase(null);
    },
  };
}
