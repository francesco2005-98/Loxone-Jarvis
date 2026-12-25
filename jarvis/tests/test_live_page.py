"""The Live page without a browser: dead lines, a lost microphone, an answer that never ends. Time runs fifty times faster."""

import json

from .test_interface import STATIC, module, node

STAGE = """
const slow = globalThis.setTimeout;
globalThis.setTimeout = (f, ms = 0) => slow(f, ms / 50);
const every = globalThis.setInterval;
globalThis.setInterval = (f, ms) => every(f, ms / 50);
const began = Date.now(), now = Date.now.bind(Date);
Date.now = () => began + (now() - began) * 50;
AbortSignal.timeout = (ms) => { const c = new AbortController(); setTimeout(() => c.abort(), ms); return c.signal; };
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const listeners = {};
const listen = { addEventListener: (n, f) => (listeners[n] = f), removeEventListener() {} };
"""

PAGE = """
const element = () => ({ dataset: {}, style: { setProperty() {} }, classList: { toggle() {}, add() {}, remove() {}, contains: () => false },
  append() {}, replaceChildren(...x) { this.shown = x; }, addEventListener(n, f) { this[n] = f; }, textContent: "" });
const notices = [];
const h = (tag, props, ...rest) => { const e = element(); if (props?.class === "page live-page") globalThis.root = e; if (props?.class === "big") notices.push(rest[0]); return e; };
globalThis.document = { ...listen, body: element(), querySelector: () => null, visibilityState: "visible", documentElement: {} };
globalThis.window = { ...listen, matchMedia: () => ({ matches: true }), isSecureContext: true };
globalThis.localStorage = { getItem: () => "", setItem() {} };
globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const tracks = [];
const media = { getUserMedia: async () => { if (globalThis.denied) throw new Error("weg"); const t = { stop() {} }; tracks.push(t); return { getTracks: () => [t], getAudioTracks: () => [t] }; } };
Object.defineProperty(globalThis, "navigator", { value: { userAgent: "", platform: "", mediaDevices: media }, configurable: true });
const part = () => ({ gain: {}, port: {}, connect() {}, start() {}, stop() {}, getFloatTimeDomainData() {} });
let microphone;
globalThis.AudioWorkletNode = class { constructor() { Object.assign(this, part()); microphone = this; } };
globalThis.AudioContext = class { state = "running"; audioWorklet = { addModule: async () => {} }; createGain = part; createMediaStreamSource = part;
  createBufferSource = part; createAnalyser = part; decodeAudioData = async () => ({ duration: 1 }); resume = async () => {}; close = async () => {}; };
const sockets = [];
globalThis.WebSocket = class { constructor() { this.readyState = 0; this.sent = []; sockets.push(this); setTimeout(() => { this.readyState = 1; this.onopen(); }, 20); }
  send(x) { if (typeof x !== "string") return; const m = JSON.parse(x); this.sent.push(m); if (m.type === "hello" && !this.dead) this.say({ type: "ready" }); }
  say(m) { setTimeout(() => this.onmessage({ data: JSON.stringify(m) }), 5); }
  close() { this.readyState = 2; } };  // on a dead line the browser says nothing for a long time
const socketUrl = async () => "ws://x", sessionEnded = async () => false;
class HttpVoice {}
const ctx = { api: async () => ({ areas: [] }), viewport: () => ({ w: 1, h: 1 }), placeGlobe() {}, livePhase() {}, liveLevel() {} };
"""


def page(scenario: str, before: str = "") -> str:
    source = (STATIC / "js" / "pages" / "live.js").read_text("utf-8")
    source = "\n".join(line for line in source.splitlines() if not line.startswith("import ")).replace("export default function live", "function live")
    return node(STAGE + PAGE + before + source + "\nconst view = live(element(), ctx);\n" + scenario + "\nview.destroy(); process.exit(0);")


def test_a_dead_line_is_replaced_within_seconds():
    """The phone left the WLAN: the old line stays "open" and swallows every word."""
    said = page("""await pause(12000); const calm = sockets.length; sockets[0].dead = true;
                   await pause(12000); console.log(calm, sockets.length, sockets[1]?.sent[0].type);""")
    assert said == "1 2 hello"


def test_an_answer_that_never_ends_does_not_hold_back_the_next_one():
    said = page("""await pause(500); const s = sockets[0]; s.say({ type: "reply", text: "a", audio: "AAAA", turn: "1" });
                   s.say({ type: "reply", text: "b", audio: "AAAA", turn: "2" }); await pause(12000);
                   console.log(JSON.stringify(s.sent.filter((m) => m.type === "played")));""")
    assert json.loads(said) == [{"type": "played", "turn": turn, "heard": False} for turn in "12"]


def test_a_lost_microphone_is_opened_again():
    said = page("""await pause(500); globalThis.denied = true; tracks[0].onended(); await pause(3000);
                   globalThis.denied = false; await pause(3000); console.log(tracks.length, notices.join());""")
    assert said.startswith("2 Mikrofon nicht mehr verfügbar")


def test_speaking_over_http_ends_with_a_dead_network():
    said = node(STAGE + f"""
      globalThis.window = listen;
      let hang = false;
      globalThis.fetch = (url, o) => hang ? new Promise((_, no) => o.signal.addEventListener('abort', () => no(new Error('abort'))))
        : pause(50).then(() => ({{ ok: true, status: 200, json: async () => ({{ id: 'x', messages: [] }}) }}));
      const {{ HttpVoice }} = {module('api.js')};
      const line = new HttpVoice(); let closed = 0; line.onclose = () => closed++;
      await pause(500); line.send(new Uint8Array(3200)); await pause(500);
      const before = closed; hang = true; line.send(new Uint8Array(3200)); await pause(8000);
      console.log(before, closed, line.readyState); process.exit(0);
    """)
    assert said == "0 1 3"


SLOW = """
await pause(500); const s = sockets[0], say = s.say.bind(s); let free = 0;
s.say = (m) => setTimeout(() => say(m), Math.max(0, free - Date.now()));  // one after the other
"""


def test_a_slow_line_is_not_a_dead_one():
    """Four seconds of an answer on its way: the sign of life waits behind it."""
    said = page(SLOW + """s.say({ type: "state", phase: "thinking" }); await pause(8600); free = Date.now() + 4000;
                s.say({ type: "reply", text: "a", audio: "AAAA", turn: "1" }); await pause(9000);
                console.log(sockets.length, s.sent.some((m) => m.type === "played"));""")
    assert said == "1 true"


def test_a_long_announcement_on_a_slow_line_arrives():
    """Nobody asked, so only the word of the server says that sound is coming."""
    said = page(SLOW + """await pause(3000); s.say({ type: "sending", bytes: 300000 }); await pause(100); free = Date.now() + 11000;
                s.say({ type: "announce", text: "a", audio: "AAAA" }); await pause(14000); console.log(sockets.length);""")
    assert said == "1"


def test_a_line_that_dies_while_he_thinks_is_replaced_as_well():
    said = page("""await pause(500); sockets[0].say({ type: "state", phase: "thinking" }); await pause(500); sockets[0].dead = true;
                   await pause(22000); console.log(sockets.length > 1);""")
    assert said == "true"


def test_an_ipad_is_not_asked_for_the_microphone_again_and_again():
    said = page("""await pause(500); let asked = 0; const get = media.getUserMedia; media.getUserMedia = () => (asked++, get());
                   globalThis.denied = true; tracks[0].onended(); await pause(20000); const alone = asked;
                   globalThis.denied = false; root.click(); await pause(500); console.log(alone, asked, tracks.length);""",
                before='navigator.userAgent = "iPad";')
    assert said == "1 2 2"


def test_speaking_over_http_works_without_abortsignal_timeout():
    """Safari below 16, as on old wall tablets."""
    said = node(STAGE + f"""
      delete AbortSignal.timeout; globalThis.window = listen;
      globalThis.fetch = () => pause(50).then(() => ({{ ok: true, status: 200, json: async () => ({{ id: 'x', messages: [] }}) }}));
      const {{ HttpVoice }} = {module('api.js')};
      const line = new HttpVoice(); let opened = 0, closed = 0; line.onopen = () => opened++; line.onclose = () => closed++;
      await pause(500); line.send(new Uint8Array(3200)); await pause(1000); console.log(opened, closed); process.exit(0);
    """)
    assert said == "1 0"
