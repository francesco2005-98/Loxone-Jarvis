export class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

// How the interface calls a setting, for messages about a value the server refuses.
const FIELD_NAMES = {
  "assistant.persona": "Assistent", "deploy.url": "Deploy-Webhook",
  "gemini.model": "Modell", "gemini.fallback_model": "Ausweichmodell", "gemini.system_prompt": "System-Prompt",
  "voice.de": "Deutsche Stimme", "voice.en": "Englische Stimme", "voice.speed": "Tempo", "voice.end_silence_ms": "Satzende nach",
  "voice.followup_s": "Nachfrage-Fenster", "voice.conversation_s": "Gespräch endet nach", "brain.decline_hours": "Abgelehnte Vorschläge merken",
  "house.quiet_from": "Ruhezeit ab", "house.quiet_until": "Ruhezeit bis", "house.notice_areas": "Hinweisbereiche", "house.rain_contact": "Regenhinweis",
  "house.timezone": "Zeitzone", "house.notes": "Notizen", "house.location": "Standort", "house.lat": "Breitengrad", "house.lon": "Längengrad",
  "loxone.host": "Miniserver-Adresse", "loxone.user": "Miniserver-Benutzer", "audioserver.host": "Audioserver-Adressen", "mcp.url": "MCP-Adresse",
  "mics.wifi_ssid": "WLAN der Mikrofone", "mics.jarvis_address": "Jarvis im Hausnetz", "mic.sensitivity": "Empfindlichkeit",
  "announce.volume": "Ansage-Lautstärke", "announce.silence_ms": "Stille vor Ansage",
};

// A second click while the first one is still on its way gets the same answer instead of a second area or person.
const running = new Map();
export function api(path, options = {}) {
  if ((options.method || "GET") === "GET" || options.raw) return request(path, options);
  const key = `${options.method} ${path} ${JSON.stringify(options.body)}`;
  if (!running.has(key)) running.set(key, request(path, options).finally(() => running.delete(key)));
  return running.get(key);
}

// AbortSignal.timeout is missing on tablets with Safari below 16.
function abortAfter(ms) {
  const control = new AbortController();
  setTimeout(() => control.abort(), ms);
  return control.signal;
}

// onsize hears how many bytes are coming, before they are there.
async function request(path, { method = "GET", body, raw = false, timeout = 0, onsize } = {}) {
  const options = { method, headers: {}, credentials: "same-origin", cache: "no-store" };
  if (timeout) options.signal = abortAfter(timeout);
  if (method !== "GET") options.headers["X-Jarvis"] = "1";
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(`/api${path}`, options);
  } catch {
    throw new ApiError("Keine Verbindung zum Server.", 0);
  }
  if (onsize) onsize(Number(res.headers?.get("content-length")) || 0);
  if (res.status === 401 && !["/login", "/password"].includes(path)) {
    window.dispatchEvent(new CustomEvent("jarvis:logout"));
  }
  if (raw) {
    if (res.ok) return res;
    const failed = await res.json().catch(() => ({}));
    throw new ApiError(typeof failed.detail === "string" ? failed.detail : failed.error || `Fehler ${res.status}`, res.status, failed);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let message = data.detail || data.error || `Fehler ${res.status}`;
    if (Array.isArray(message)) message = "Eingabe ungültig";
    if (data.fields) message = Object.entries(data.fields).map(([key, why]) => `${FIELD_NAMES[key] || key}: ${why}`).join(", ");
    throw new ApiError(message, res.status, data);
  }
  return data;
}

// A closed channel means either no network or an ended session. The second one has to lead back to the login.
export async function sessionEnded() {
  try {
    const session = await api("/session");
    if (session.authenticated) return false;
  } catch {
    return false;
  }
  window.dispatchEvent(new CustomEvent("jarvis:logout"));
  return true;
}

// The address of a live channel. The ticket proves that a page of Jarvis asks, also behind a proxy that hides the name.
export async function socketUrl(path) {
  const { ticket } = await api("/live/ticket");
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api${path}?ticket=${ticket}`;
}

// In a dead network a request neither succeeds nor fails for minutes. The server answers a waiting one within 20 s.
const POST_MS = 5000;
const WAIT_MS = 25000;
const MAX_WAITING = 125; // packets, 5 s of sound
const GATHER_MS = 60;

// Behaves like the WebSocket of the Live page but uses ordinary requests, for proxies that let no WebSocket through.
export class HttpVoice {
  constructor() {
    this.readyState = 0;
    this.waiting = [];
    this.busy = false;
    this.start();
  }

  async start() {
    try {
      this.id = (await api("/live/voice", { method: "POST", timeout: POST_MS })).id;
      if (this.readyState === 3) {
        this.post(JSON.stringify({ type: "bye" })).catch(() => {});
        return;
      }
      this.readyState = 1;
      if (this.onopen) this.onopen();
      while (this.readyState === 1) {
        const { messages } = await api(`/live/voice/${this.id}`, { timeout: WAIT_MS + POST_MS, onsize: (bytes) => this.onsize && this.onsize(bytes) });
        for (const msg of messages) if (this.readyState === 1 && this.onmessage) this.onmessage({ data: JSON.stringify(msg) });
      }
    } catch {
      this.end();
    }
  }

  async post(data) {
    const res = await fetch(`/api/live/voice/${this.id}`, {
      method: "POST", body: data, credentials: "same-origin", cache: "no-store", keepalive: typeof data === "string",
      signal: abortAfter(POST_MS),
      headers: { "X-Jarvis": "1", "Content-Type": typeof data === "string" ? "application/json" : "application/octet-stream" },
    });
    if (!res.ok) throw new Error(String(res.status));
  }

  // One request at a time keeps the sound in order. What gathers meanwhile goes out together.
  async send(data) {
    this.waiting.push(data);
    if (this.waiting.length > MAX_WAITING) {
      this.end();
      return;
    }
    if (this.busy) return;
    this.busy = true;
    try {
      while (this.waiting.length && this.readyState === 1) {
        if (typeof this.waiting[0] === "string") {
          await this.post(this.waiting.shift());
          continue;
        }
        const end = this.waiting.findIndex((item) => typeof item === "string");
        await this.post(new Blob(this.waiting.splice(0, Math.min(end < 0 ? this.waiting.length : end, 60))));
        await new Promise((done) => setTimeout(done, GATHER_MS)); // A request per packet would keep the server busy.
      }
    } catch {
      this.end();
    } finally {
      this.busy = false;
    }
  }

  end() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    if (this.onclose) this.onclose();
  }

  close() {
    if (this.readyState === 1) this.post(JSON.stringify({ type: "bye" })).catch(() => {});
    this.end();
  }
}

// Live channel with automatic reconnect. Messages are dispatched by type.
export class Live {
  constructor() {
    this.handlers = new Set();
    this.ws = null;
    this.delay = 1000;
    this.closed = false;
  }

  on(handler) {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  emit(msg) {
    for (const handler of this.handlers) {
      try {
        handler(msg);
      } catch (err) {
        console.error(err);
      }
    }
  }

  async connect() {
    this.closed = false;
    const url = await socketUrl("/live").catch(() => null);
    if (this.closed) return;
    if (!url) {
      this.emit({ type: "connection", online: false });
      if (await sessionEnded()) return;
      setTimeout(() => !this.closed && this.connect(), this.delay);
      this.delay = Math.min(this.delay * 2, 15000);
      return;
    }
    const ws = new WebSocket(url);
    this.ws = ws;
    let opened = false;
    // A proxy that knows no WebSocket may also just never answer.
    const patience = setTimeout(() => !opened && ws.close(), 6000);
    // The server says something every 20 seconds. Longer silence is a dead line the browser has not noticed.
    let quiet = 0;
    const heard = () => {
      clearTimeout(quiet);
      quiet = setTimeout(() => ended(), 45000);
    };
    ws.onmessage = (event) => {
      heard();
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      this.emit(msg);
    };
    ws.onopen = () => {
      opened = true;
      heard();
      this.delay = 1000;
      this.emit({ type: "connection", online: true });
    };
    const ended = (ws.onclose = async () => {
      ws.onclose = ws.onmessage = null;
      ws.close();
      clearTimeout(patience);
      clearTimeout(quiet);
      if (this.closed) return;
      if (!opened && (await this.poll())) return;
      if (this.closed) return;
      this.emit({ type: "connection", online: false });
      if (await sessionEnded()) return;
      setTimeout(() => this.connect(), this.delay);
      this.delay = Math.min(this.delay * 2, 15000);
    });
  }

  // The way around a proxy without WebSocket: the same messages by ordinary requests, each waiting for news.
  // False when that does not work either. Otherwise it goes on until it breaks, and then starts from the front.
  async poll() {
    const run = (this.run = {});
    const going = () => !this.closed && this.run === run;
    let id = "";
    let online = false;
    while (going()) {
      let answer;
      try {
        answer = await api(`/live/poll?id=${encodeURIComponent(id)}`, { timeout: WAIT_MS + POST_MS });
      } catch {
        if (!online) return false;
        break;
      }
      if (!going()) return true;
      if (!online) {
        online = true;
        this.delay = 1000;
        this.emit({ type: "connection", online: true });
      }
      id = answer.id;
      for (const msg of answer.messages) this.emit(msg);
    }
    if (going()) {
      this.emit({ type: "connection", online: false });
      setTimeout(() => going() && this.connect(), this.delay);
    }
    return true;
  }

  close() {
    this.closed = true;
    if (this.ws) this.ws.close();
  }
}
