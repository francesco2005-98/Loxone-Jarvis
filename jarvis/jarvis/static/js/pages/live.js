import { HttpVoice, sessionEnded, socketUrl } from "../api.js";
import { h } from "../dom.js";

// Live: this device is microphone and speaker. The microphone is only open while this page is.
const AREA_KEY = "jarvis.live.area";
const MENU_MS = 6000;
// Local voice detection on 40 ms packets: the globe notices a voice before the server has heard the wake word.
const VOICE_FLOOR = 0.012;
const VOICE_RATIO = 3.2;
const VOICE_ON_PACKETS = 5;
const VOICE_OFF_PACKETS = 20;
const LOST_MS = 3000;
// A phone that changed from WLAN to mobile, a router that restarted: the browser calls such a line open for minutes.
// So after a silence the server is asked for a sign of life, and has this long to answer.
const SILENCE_MS = 5000;
const ANSWER_MS = 2500;
// While an answer is prepared or on its way the sign of life may be queued behind it.
const BUSY_MS = 10000;
const SLOWEST = 25; // bytes per ms, 200 kbit/s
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
  let hangUp = () => {};
  let asked = 0;
  let heardAt = 0;
  let arrivesUntil = 0; // sound announced by the server is still on its way
  let again = null; // tries the lost microphone at once
  let retry = 0;
  let phase = "connecting";
  let menuTimer = 0;
  let wakeLock = null;
  let playing = Promise.resolve();
  let sourceNode = null;
  let microphone = null;
  let playGen = 0;
  let fullscreen = false;
  let noise = VOICE_FLOOR;
  let voicePackets = 0;
  let quietPackets = 0;
  let attention = false;
  let lost = 0;
  let viaHttp = false; // the proxy in front lets no WebSocket through
  let sockets = 0; // how often a WebSocket has worked
  let failed = 0; // and how often in a row it has not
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
    if (!loud) noise += (level - noise) * 0.02;
    voicePackets = loud ? voicePackets + 1 : 0;
    quietPackets = loud ? 0 : quietPackets + 1;
    if (phase !== "idle") return;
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
    if (content) notice.replaceChildren(...(Array.isArray(content) ? content : [content]).filter(Boolean));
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
    if (again) {
      again();
      return;
    }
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
      await openMicrophone();
    } catch (err) {
      started = false;
      closeMicrophone();
      if (stopped) return;
      showNotice([h("div", { class: "big" }, "Kein Zugriff auf das Mikrofon"), h("p", {}, `${err.message || err.name}. Tippen, um es erneut zu versuchen.`)]);
      return;
    }
    if (stopped) {
      closeMicrophone();
      return;
    }
    await audio.resume().catch(() => {});
    if (audio.state !== "running") {
      showNotice([h("div", { class: "big" }, "Tippen, um Jarvis zu starten"), h("p", {}, "Der Browser verlangt einmal eine Berührung, bevor er Ton abspielt.")]);
      audio.onstatechange = () => audio.state === "running" && showNotice(null);
    }
    keepAwake();
    connect();
  }

  function closeMicrophone() {
    if (!stream) return;
    for (const track of stream.getTracks()) {
      track.onended = null;
      track.stop();
    }
    stream = null;
  }

  async function openMicrophone() {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    if (!audio) audio = new AudioContext();
    if (!microphone) {
      await audio.audioWorklet.addModule("/static/js/live-worklet.js");
      microphone = new AudioWorkletNode(audio, "jarvis-mic");
      const sink = audio.createGain();
      sink.gain.value = 0;
      microphone.connect(sink);
      sink.connect(audio.destination);
      microphone.port.onmessage = (event) => {
        const { pcm, level } = event.data;
        hearLocally(level);
        if (phase === "listening" || phase === "followup") ctx.liveLevel(level * 3);
        if (ws && ws.readyState === 1) ws.send(pcm);
      };
    }
    audio.createMediaStreamSource(stream).connect(microphone);
    stream.getAudioTracks()[0].onended = microphoneGone;
  }

  // Unplugged, or taken by a call. The page would go on looking awake and hear nothing.
  async function microphoneGone() {
    closeMicrophone();
    for (let tries = 0; !stopped && !stream; tries++) {
      try {
        await openMicrophone();
        if (notice.dataset.kind === "mic") showNotice(null);
      } catch (err) {
        closeMicrophone();
        // iOS may ask for the permission at every try, and a refusal does not change by itself: then a tap decides.
        const tap = isIos() || (err && err.name === "NotAllowedError");
        notice.dataset.kind = "mic";
        showNotice([h("div", { class: "big" }, "Mikrofon nicht mehr verfügbar"), h("p", {}, tap ? "Tippen, um es erneut zu versuchen." : "Es wird weiter versucht.")]);
        await new Promise((done) => {
          again = done;
          if (!tap) setTimeout(done, Math.min(2000 * 2 ** Math.max(0, tries - 1), 30000));
        });
        again = null;
      }
    }
    if (stopped) closeMicrophone();
  }

  // Back from the background, or in another network: is anybody still there?
  function checkLine() {
    if (!ws || ws.readyState !== 1 || asked) return;
    ws.send(JSON.stringify({ type: "hello", area: localStorage.getItem(AREA_KEY) || "" }));
    expectAnswer();
  }

  function expectAnswer() {
    clearTimeout(asked);
    const busy = phase === "thinking" || phase === "speaking" ? BUSY_MS : ANSWER_MS;
    asked = setTimeout(hangUp, Math.max(busy, arrivesUntil - Date.now()));
  }

  function answered() {
    clearTimeout(asked);
    asked = 0;
  }

  function arriving(bytes) {
    arrivesUntil = Date.now() + ANSWER_MS + bytes / SLOWEST;
    if (asked) expectAnswer();
  }

  async function connect() {
    if (stopped) return;
    setPhase("connecting");
    const url = viaHttp ? "" : await socketUrl("/live/voice").catch(() => "");
    if (stopped) return;
    const line = (ws = url ? new WebSocket(url) : new HttpVoice());
    ws.binaryType = "arraybuffer";
    let opened = false;
    let ended = false;
    const patience = setTimeout(() => !opened && hangUp(), 5000);
    ws.onopen = () => {
      opened = true;
      failed = 0;
      if (url) sockets += 1;
      clearTimeout(lost);
      lost = 0;
      if (notice.dataset.kind === "lost") showNotice(null);
      delete notice.dataset.kind;
      ws.send(JSON.stringify({ type: "hello", area: localStorage.getItem(AREA_KEY) || "" }));
    };
    ws.onsize = (bytes) => bytes > 20000 && arriving(bytes);
    ws.onmessage = (event) => {
      heardAt = Date.now();
      arrivesUntil = 0;
      answered(); // Whatever it is, the line lives.
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      onMessage(msg);
    };
    hangUp = () => {
      line.close(); // On a dead line the browser tells the end of it only much later.
      gone();
    };
    const gone = (ws.onclose = async () => {
      if (ended) return;
      ended = true;
      clearTimeout(patience);
      answered();
      arrivesUntil = 0;
      if (stopped) return;
      setPhase("connecting");
      // A short break heals unnoticed, a longer one must be visible: a silent tablet looks like a deaf one.
      lost = lost || setTimeout(() => {
        notice.dataset.kind = "lost";
        showNotice([h("div", { class: "big" }, "Verbindung getrennt"), h("p", {}, "Jarvis ist gerade nicht erreichbar. Es wird weiter versucht.")]);
      }, LOST_MS);
      if ((await sessionEnded()) || stopped) return;
      if (!opened) {
        // One failure of a WebSocket that has worked here before is a restart of the server, not a proxy without them.
        failed += url ? 1 : 0;
        viaHttp = !viaHttp && !!url && (!sockets || failed > 2);
        if (viaHttp) {
          connect();
          return;
        }
      } else if (sockets) {
        viaHttp = false;
      }
      retry = setTimeout(connect, opened ? 300 : 2000);
    });
  }

  function onMessage(msg) {
    if (msg.type === "sending") {
      arriving(msg.bytes);
    } else if (msg.type === "state") {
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
    // The microphone stays open, so "Jarvis" during the answer cuts it off, and an answer may follow at once.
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
    const ended = await new Promise((resolve) => {
      src.onended = () => resolve(true);
      // A page in the background may stand still. An answer that never ends would hold back all the following ones.
      setTimeout(() => resolve(false), buffer.duration * 1000 + 3000);
      src.start();
      if (turn && ws?.readyState === 1) ws.send(JSON.stringify({type: "playback_started", turn}));
      meter();
    });
    cancelAnimationFrame(raf);
    if (!ended) {
      src.onended = null;
      src.stop();
    }
    if (sourceNode === src) sourceNode = null;
    return ended && gen === playGen;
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
    if (document.visibilityState !== "visible" || !started) return;
    keepAwake();
    if (audio && audio.state !== "running") audio.resume().catch(() => {});
    checkLine();
  };
  window.addEventListener("online", checkLine);
  const pulse = setInterval(() => Date.now() - heardAt > SILENCE_MS && checkLine(), SILENCE_MS);
  navigator.connection?.addEventListener?.("change", checkLine);
  document.addEventListener("visibilitychange", onVisible);

  setPhase("connecting");
  start(false);

  return {
    relayout: () => place(true),
    destroy() {
      stopped = true;
      if (again) again();
      clearInterval(clockTimer);
      clearInterval(pulse);
      clearTimeout(retry);
      clearTimeout(lost);
      clearTimeout(captionTimer);
      clearTimeout(menuTimer);
      clearTimeout(asked);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", checkLine);
      navigator.connection?.removeEventListener?.("change", checkLine);
      window.removeEventListener("jarvis:installable", refreshInstall);
      if (ws) ws.close();
      closeMicrophone();
      if (audio) audio.close().catch(() => {});
      if (wakeLock) wakeLock.release().catch(() => {});
      if (fullscreen && document.fullscreenElement) document.exitFullscreen().catch(() => {});
      document.body.classList.remove("live-mode", "live-menu");
      ctx.livePhase(null);
    },
  };
}
