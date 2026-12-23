// The world behind the interface: Jarvis as a place. His core floats in the middle, every part of him (KI, Mikrofone,
// Loxone ...) is a station around it, and changing the page means flying there, through the core.
// Plain WebGL 1, no libraries. Nothing is computed per point on the processor: the figures lie on the graphics chip
// and a dozen draw calls make a picture. How much is drawn follows from how fast the device really is (see TIERS).

import { STATIONS, armour, bands, dust, floor, globe, outlines, rings, skin, solids, stationAt, wires } from "./shapes.js";

const HIGH = "#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif\n";
const GOLD = "vec3(0.95, 0.69, 0.13)";
// View and lens. uLens is how many pixels one unit is wide at distance one.
// SAME: a value both shaders read must have one precision, and old chips have no high one for pixels.
const WORLD = `#ifdef GL_FRAGMENT_PRECISION_HIGH
#define SAME highp
#else
#define SAME mediump
#endif
uniform mat4 uView; uniform vec3 uEye; uniform float uLens; uniform SAME float uTime; uniform SAME float uDim; uniform SAME float uEnergy;
float nearby(float w) { return smoothstep(0.12, 0.7, w); }
`;
// Light for everything solid: one lamp up on the left of the camera, one gold one from the core, a bright rim.
const METAL = `const vec3 NIGHT = vec3(0.024, 0.031, 0.039);
vec3 metal(vec3 base, vec3 n, vec3 toEye, vec3 lamp, float shine) {
  float lit = max(dot(n, lamp), 0.0);
  float spot = pow(max(dot(n, normalize(lamp + toEye)), 0.0), 26.0);
  float rim = pow(1.0 - max(dot(n, toEye), 0.0), 3.0);
  return base * (0.3 + lit * 1.15) + vec3(1.0, 0.9, 0.68) * spot * shine + ${GOLD} * rim * 0.5;
}
`;

const SHADERS = {
  skin: [`${WORLD}
attribute vec3 aPos; attribute float aSeed;
uniform float uRot; uniform float uPoint; uniform float uMost;
varying float vA;
void main() {
  float c = cos(uRot), s = sin(uRot);
  vec3 p = vec3(c * aPos.x + s * aPos.z, aPos.y, -s * aPos.x + c * aPos.z);
  // While somebody speaks, waves run over the skin.
  float wave = sin(p.y * 9.0 - uTime * 7.0 + p.x * 3.0) * 0.5 + sin(uTime * 4.0 + aSeed * 6.28) * 0.5;
  p *= 1.05 + 0.13 * aSeed * aSeed + uEnergy * 0.05 * wave;
  gl_Position = uView * vec4(p, 1.0);
  float front = clamp(dot(normalize(p), normalize(uEye - p)) * 0.5 + 0.5, 0.0, 1.0);
  gl_PointSize = min(uMost, (0.0045 + 0.0065 * front) * uPoint * uLens / max(gl_Position.w, 0.2) * (1.0 + uEnergy * 0.25));
  float glint = 0.72 + 0.28 * sin(uTime * (1.8 + aSeed * 4.0) + aSeed * 40.0);
  vA = mix(0.14, 1.0, front * front) * glint * (0.85 + uEnergy * 0.5) * nearby(gl_Position.w) * uDim;
}`, `${HIGH}varying float vA; uniform float uSoft;
void main() {
  vec2 d = gl_PointCoord - 0.5; float r = dot(d, d);
  gl_FragColor = vec4(${GOLD}, vA * uSoft * smoothstep(0.25, 0.03, r));
}`],

  wires: [`${WORLD}
attribute vec3 aPos; attribute float aAlong; attribute float aSeed; attribute float aKind;
uniform float uRot; uniform float uStations;
varying float vAlong; varying float vSeed; varying float vA; varying float vKind;
void main() {
  float turn = uRot * (1.0 - aKind); float c = cos(turn), s = sin(turn);
  gl_Position = uView * vec4(c * aPos.x + s * aPos.z, aPos.y, -s * aPos.x + c * aPos.z, 1.0);
  vAlong = aAlong; vSeed = aSeed; vKind = aKind;
  vA = mix(0.5 + uEnergy * 0.7, uStations, aKind) * nearby(gl_Position.w) * uDim;
}`, `${HIGH}varying float vAlong; varying float vSeed; varying float vA; varying float vKind; uniform float uTime;
void main() {
  // A spark runs along every nerve, back and forth on the way to the stations.
  float head = fract(uTime * mix(0.35, 0.22, vKind) + vSeed * 7.0);
  float spark = smoothstep(mix(0.45, 0.12, vKind), 0.0, abs(vAlong - head));
  gl_FragColor = vec4(${GOLD}, vA * (0.13 + 0.8 * spark));
}`],

  rings: [`${WORLD}
attribute vec2 aAt; attribute vec4 aRing; attribute vec4 aArc;
uniform vec2 uRes; uniform float uDpr; uniform float uSpread;
varying float vT; varying float vA; varying float vArc;
vec4 on(float a) {
  vec3 p = vec3(cos(a), 0.0, sin(a)) * mix(1.0, aRing.x, uSpread);
  float c = cos(aRing.y), s = sin(aRing.y); p = vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
  c = cos(aRing.z); s = sin(aRing.z); p = vec3(c * p.x - s * p.y, s * p.x + c * p.y, p.z);
  return uView * vec4(p, 1.0);
}
void main() {
  float a = aArc.x + aAt.x * aArc.y + uTime * aRing.w * 1.6;
  vec4 p = on(a), q = on(a + 0.02);
  vec2 along = (q.xy / max(q.w, 0.05) - p.xy / max(p.w, 0.05)) * uRes;
  vec2 across = normalize(vec2(-along.y, along.x) + vec2(0.0001));
  p.xy += across * aAt.y * aArc.z * uDpr * (1.0 + uEnergy * 0.5) / uRes * p.w;
  gl_Position = p;
  vT = aAt.x; vArc = step(0.001, abs(aRing.w));
  vA = aArc.w * (0.75 + uEnergy * 0.5) * nearby(p.w) * uDim;
}`, `${HIGH}varying float vT; varying float vA; varying float vArc;
void main() { gl_FragColor = vec4(${GOLD}, vA * mix(1.0, smoothstep(0.0, 0.5, vT) * smoothstep(1.0, 0.94, vT), vArc)); }`],

  // The plates of the core. Each one moves for itself: with the voice, and out of the way when the camera comes through.
  armour: [`${WORLD}
attribute vec3 aPos; attribute vec3 aMid; attribute vec4 aPlate;
uniform float uRot; uniform float uOpen;
varying vec3 vN; varying vec3 vTo; varying vec3 vPlate; varying float vEdge; varying float vFade; varying float vLift;
void main() {
  float c = cos(uRot), s = sin(uRot);
  float wave = sin(aMid.y * 6.0 - uTime * 6.0 + aMid.x * 4.0);
  float lift = 0.012 * aPlate.z + uEnergy * 0.045 * max(0.0, wave) + 0.05 * smoothstep(0.75, 1.0, sin(uTime * 0.7 + aPlate.z * 61.0)) * step(0.7, aPlate.z);
  lift += uOpen * (0.5 + 0.9 * aPlate.z);
  float inside = step(0.5, mod(aPlate.w, 2.0));
  vec3 p = (aMid + (aPos - aMid) * (1.0 - uOpen * 0.45)) * (1.0 - inside * 0.055) + aMid * lift;
  p = vec3(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
  vN = vec3(c * aPos.x + s * aPos.z, aPos.y, -s * aPos.x + c * aPos.z);
  vTo = uEye - p; vPlate = aPlate.xyz; vEdge = step(1.5, aPlate.w); vLift = lift * 9.0;
  gl_Position = uView * vec4(p, 1.0);
  vFade = uDim * smoothstep(0.1, 0.5, gl_Position.w);
}`, `${HIGH}${METAL}varying vec3 vN; varying vec3 vTo; varying vec3 vPlate; varying float vEdge; varying float vFade; varying float vLift;
uniform vec3 uLamp; uniform float uTime; uniform float uEnergy;
void main() {
  vec3 to = normalize(vTo), n = normalize(vN);
  float outside = step(0.0, dot(n, to));
  vec2 at = vPlate.xy, off = min(at, 1.0 - at);
  float rim = min(off.x * 1.45, off.y), kind = vPlate.z;
  // Bevelled edge, then a face that differs from plate to plate: bare, slotted, dotted or with a lit frame.
  n = normalize(n + (1.0 - smoothstep(0.03, 0.1, rim)) * 0.35 * vec3(at.x - 0.5, at.y - 0.5, 0.0));
  float frame = smoothstep(0.13, 0.145, rim) * smoothstep(0.185, 0.17, rim);
  float slots = step(0.3, kind) * step(kind, 0.5) * step(0.25, rim) * step(0.5, fract(at.y * 7.0));
  float dots = step(0.62, kind) * smoothstep(0.32, 0.2, length(fract(at * vec2(8.0, 5.0)) - 0.5)) * step(0.22, rim);
  float beat = 0.55 + 0.45 * sin(uTime * (0.8 + kind * 2.0) + kind * 50.0);
  vec3 base = mix(vec3(0.085, 0.09, 0.1), vec3(0.2, 0.16, 0.085), step(0.55, fract(kind * 9.0)));
  vec3 color = metal(base * (1.0 - 0.6 * slots), n, to, uLamp, 0.55);
  float light = frame * step(0.45, fract(kind * 5.0)) * beat * 0.8 + dots * beat * 0.8 + slots * 0.12;
  color += ${GOLD} * light * (0.8 + uEnergy * 1.3);
  // The inner side and the edges catch the glow of the reactor.
  vec3 within = ${GOLD} * (0.16 + 0.3 * uEnergy + 0.3 * frame);
  color = mix(within, color, outside);
  color = mix(color, ${GOLD} * (0.42 + uEnergy * 0.8 + min(vLift, 0.6)), vEdge);
  gl_FragColor = vec4(mix(NIGHT, color, vFade), 1.0);
}`],

  // The reactor behind the plates.
  heart: [`${WORLD}
attribute vec3 aPos; varying vec3 vAt; varying vec3 vTo; varying float vFade;
void main() {
  vec3 p = aPos * (0.7 + 0.02 * uEnergy * sin(uTime * 5.0));
  vAt = aPos; vTo = uEye - p; gl_Position = uView * vec4(p, 1.0); vFade = uDim * smoothstep(0.1, 0.5, gl_Position.w);
}`, `${HIGH}varying vec3 vAt; varying vec3 vTo; varying float vFade; uniform float uTime; uniform float uEnergy;
void main() {
  vec3 p = vAt * 3.2; float t = uTime * 0.9;
  p += sin(p.yzx * 1.7 + t); p += 0.5 * sin(p.zxy * 2.9 - t * 1.3);
  float flow = 0.5 + 0.5 * sin(p.x + p.y + p.z);
  float veins = pow(1.0 - abs(2.0 * flow - 1.0), 5.0);
  float face = max(dot(normalize(vAt), normalize(vTo)), 0.0);
  float heat = 0.18 + 0.4 * flow * face + veins * 0.75 + face * face * face * (0.35 + uEnergy * 0.9);
  vec3 color = mix(vec3(0.35, 0.14, 0.01), vec3(1.0, 0.74, 0.2), heat) * heat + vec3(1.0, 0.95, 0.75) * max(0.0, heat - 0.95) * 0.8;
  gl_FragColor = vec4(mix(vec3(0.024, 0.031, 0.039), color, vFade), 1.0);
}`],

  bands: [`${WORLD}
attribute vec3 aPos; attribute vec3 aNormal; attribute vec4 aTurn; uniform float uOpen;
varying vec3 vN; varying vec3 vTo; varying float vGlow; varying float vFade;
vec3 lean(vec3 p) {
  float a = uTime * aTurn.z, c = cos(a), s = sin(a); p = vec3(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
  float tx = aTurn.x + sin(uTime * 0.13 + aTurn.y) * 0.25; c = cos(tx); s = sin(tx); p = vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
  c = cos(aTurn.y); s = sin(aTurn.y); return vec3(c * p.x - s * p.y, s * p.x + c * p.y, p.z);
}
void main() {
  vec3 p = lean(aPos) * (1.0 + uOpen * 0.9);
  vN = lean(aNormal); vTo = uEye - p; vGlow = aTurn.w;
  gl_Position = uView * vec4(p, 1.0); vFade = uDim * smoothstep(0.15, 0.8, gl_Position.w);
}`, `${HIGH}${METAL}varying vec3 vN; varying vec3 vTo; varying float vGlow; varying float vFade; uniform vec3 uLamp; uniform float uEnergy;
void main() {
  vec3 color = metal(vec3(0.24, 0.18, 0.08), normalize(vN), normalize(vTo), uLamp, 0.8);
  color = mix(color, vec3(1.0, 0.71, 0.17) * (0.8 + uEnergy * 0.4), vGlow * 0.85);
  gl_FragColor = vec4(mix(NIGHT, color, vFade), 1.0);
}`],

  solids: [`${WORLD}
attribute vec3 aPos; attribute vec3 aNormal; attribute vec2 aIs;
uniform float uState[7]; uniform vec3 uAt[7]; uniform float uStations;
varying vec3 vN; varying vec3 vTo; varying float vGlow; varying float vFade; varying float vState;
void main() {
  int i = int(aIs.x + 0.5);
  float base = step(aPos.y, -0.38);
  float a = uTime * 0.5 * (1.0 - 1.4 * base) + aIs.x * 2.1, c = cos(a), s = sin(a);
  vState = uState[i];
  vec3 p = aPos * (0.92 + 0.12 * min(vState, 2.0));
  p = vec3(c * p.x + s * p.z, p.y + (1.0 - base) * sin(uTime * 0.9 + aIs.x * 1.7) * 0.03, -s * p.x + c * p.z);
  p *= smoothstep(0.0, 0.9, uStations); p += uAt[i];
  vN = vec3(c * aNormal.x + s * aNormal.z, aNormal.y, -s * aNormal.x + c * aNormal.z);
  vTo = uEye - p; vGlow = aIs.y;
  gl_Position = uView * vec4(p, 1.0);
  vFade = uDim * smoothstep(0.15, 0.9, gl_Position.w) * mix(0.45, 1.0, smoothstep(12.0, 5.0, gl_Position.w));
}`, `${HIGH}${METAL}varying vec3 vN; varying vec3 vTo; varying float vGlow; varying float vFade; varying float vState; uniform vec3 uLamp;
void main() {
  vec3 color = metal(mix(vec3(0.1, 0.105, 0.115), vec3(0.3, 0.22, 0.08), step(0.2, vGlow)), normalize(vN), normalize(vTo), uLamp, 0.6);
  color = mix(color, vec3(1.0, 0.71, 0.17) * min(1.15, 0.35 + vState * 0.6), smoothstep(0.25, 1.0, vGlow) * 0.9);
  color += ${GOLD} * step(0.2, vGlow) * max(0.0, vState - 1.0) * 0.35;
  gl_FragColor = vec4(mix(NIGHT, color, vFade), 1.0);
}`],

  rooms: [`${WORLD}
attribute vec3 aRoom; uniform vec3 uHome; uniform float uStations; uniform float uMost;
varying float vA;
void main() {
  float a = aRoom.x + uTime * 0.25;
  vec3 p = uHome + vec3(cos(a) * aRoom.y, sin(a * 2.0 + aRoom.x) * 0.1, sin(a) * aRoom.y);
  gl_Position = uView * vec4(p, 1.0);
  gl_PointSize = min(uMost * 3.0, (0.022 + 0.07 * aRoom.z) * uLens / max(gl_Position.w, 0.2));
  vA = (0.4 + 0.6 * aRoom.z) * uStations * nearby(gl_Position.w) * uDim;
}`, `${HIGH}varying float vA;
void main() {
  vec2 d = gl_PointCoord - 0.5; float r = dot(d, d);
  gl_FragColor = vec4(mix(${GOLD}, vec3(1.0, 0.95, 0.8), smoothstep(0.05, 0.0, r)), vA * smoothstep(0.25, 0.0, r));
}`],

  floor: [`${WORLD}
attribute vec2 aPos; varying vec2 vAt;
void main() { gl_Position = uView * vec4(aPos.x, -2.1, aPos.y, 1.0); vAt = aPos; }`,
  `${HIGH}varying vec2 vAt; uniform float uDim;
void main() { gl_FragColor = vec4(${GOLD}, 0.26 * uDim * smoothstep(13.0, 1.0, length(vAt))); }`],

  dust: [`${WORLD}
attribute vec4 aPos; uniform vec3 uStreak; varying float vA;
void main() {
  // The same few grains surround the camera wherever it goes; in flight they are drawn out into streaks.
  vec3 p = mod(aPos.xyz * 12.0 - uEye + 6.0, 12.0) - 6.0;
  float edge = smoothstep(6.0, 4.0, length(p));
  p += uEye - uStreak * aPos.w;
  p.y += aPos.w * 0.012;
  gl_Position = uView * vec4(p, 1.0);
  vA = edge * (0.5 + 0.3 * sin(uTime * (1.0 + aPos.x * 2.0) + aPos.y * 50.0)) * (1.0 - aPos.w * 0.8) * smoothstep(0.1, 0.6, gl_Position.w) * uDim;
}`, `${HIGH}varying float vA; void main() { gl_FragColor = vec4(${GOLD}, vA); }`],

  // The light in the middle.
  glow: [`${WORLD}
attribute vec2 aPos; uniform vec2 uRes; uniform float uSize; varying vec2 vAt; varying float vA;
void main() {
  gl_Position = uView * vec4(0.0, 0.0, 0.0, 1.0);
  vAt = aPos; vA = smoothstep(0.35, 1.6, gl_Position.w) * uDim;
  gl_Position.xy += aPos * uSize * uLens * 2.0 / uRes;
}`, `${HIGH}varying vec2 vAt; varying float vA; uniform float uEnergy;
void main() {
  float r = 1.0 - min(1.0, length(vAt));
  gl_FragColor = vec4(${GOLD}, vA * r * r * (0.3 + uEnergy * 0.55));
}`],
};

// What a device is given. It starts by its data and moves down when pictures take too long; the result is remembered.
const TIERS = [
  { name: "sparsam", dpr: 0.85, skin: 500, nodes: 40, plates: 11, fine: 1, round: 10, parts: 48, globe: 10, dust: 110, segments: 40, restMs: 62 },
  { name: "mittel", dpr: 1.25, skin: 1200, nodes: 80, plates: 14, fine: 2, round: 16, parts: 72, globe: 16, dust: 220, segments: 64, restMs: 40 },
  { name: "voll", dpr: 2, skin: 2600, nodes: 130, plates: 18, fine: 3, round: 28, parts: 120, globe: 26, dust: 420, segments: 96, restMs: 30 },
];
const STATIONS_AT = new Float32Array(STATIONS.flatMap((_, i) => stationAt(i).pos));
const TIER_KEY = "jarvis.scene";
const TIER_AGE_MS = 7 * 86400 * 1000; // Then a remembered device may prove itself again.
const STILL_AFTER_MS = 20000; // On a weak device a page nobody touches gets a still background.

const TEMPO_REST = 0.3;
const TEMPO_ACTIVE = 0.5;
const IDLE_ENERGY = 0.15;
// Energy per phase: enough to see that Jarvis is listening, thinking or speaking without turning hectic.
const RESTING = { attention: 0.3, listening: 0.45, collecting: 0.45, followup: 0.32, thinking: 0.36, speaking: 0.5 };
const FLIGHT_S = 1.15;
export const LANDING_MS = 620; // From here on the page may appear: the camera is only settling.

const NEAR = 0.08, FAR = 40;
const DEEP = [(FAR + NEAR) / (NEAR - FAR), (2 * FAR * NEAR) / (NEAR - FAR)];

const still = window.matchMedia("(prefers-reduced-motion: reduce)");
const mix = (a, b, t) => a + (b - a) * t;
const clamp = (v, low, high) => Math.min(high, Math.max(low, v));

function compile(gl, [vs, fs]) {
  const p = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(sh));
    gl.attachShader(p, sh);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(p));
  const u = {};
  const a = {};
  for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
    const { name } = gl.getActiveUniform(p, i);
    u[name.replace("[0]", "")] = gl.getUniformLocation(p, name);
  }
  for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES); i++) {
    const { name } = gl.getActiveAttrib(p, i);
    a[name] = gl.getAttribLocation(p, name);
  }
  return { p, u, a };
}

export class Scene {
  constructor(canvas) {
    this.canvas = canvas;
    this.time = 40;
    this.rot = 0;
    this.energy = 0;
    this.energyTarget = IDLE_ENERGY;
    this.phase = "idle";
    this.view = new Float32Array(16);
    this.eye = [0, 0, 5];
    this.streak = [0, 0, 0];
    this.states = new Float32Array(7).fill(1);
    this.hover = -1;
    this.rooms = [];
    this.orbit = { yaw: 0.35, pitch: 0.3, zoom: 1, vyaw: 0, vpitch: 0, held: false, idle: 0 };
    this.place = { kind: "core", x: 0, y: 0, r: 0, alpha: 0 };
    this.pose = null;
    this.flight = null;
    this.onframe = null;
    this.frame = 0;
    this.last = 0;
    this.touched = performance.now();
    this.avg = 1 / 60;
    this.frames = 0;
    this.tier = this.firstTier();
    if (!this.initGl()) this.initFlat();
    if (!this.mode) return;
    this.applyTier();
    const refit = () => {
      this.resize();
      this.kick();
    };
    window.addEventListener("resize", refit);
    window.addEventListener("orientationchange", refit);
    if (window.ResizeObserver) new ResizeObserver(refit).observe(this.canvas);
    document.addEventListener("visibilitychange", () => (document.hidden ? this.stop() : this.kick()));
    this.kick();
  }

  // ------------------------------------------------------------------ what this device can do
  firstTier() {
    try {
      const kept = JSON.parse(localStorage.getItem(TIER_KEY));
      if (kept && TIERS[kept.tier] && Date.now() - kept.at < TIER_AGE_MS) return kept.tier;
    } catch {
      // No storage: decide by the device alone.
    }
    const cores = navigator.hardwareConcurrency || 4;
    const memory = navigator.deviceMemory || 8;
    if (memory <= 2) return 0;
    return memory <= 4 || cores <= 4 || matchMedia("(pointer: coarse)").matches ? 1 : 2;
  }

  applyTier() {
    // Shadows that pulse and glass that blurs cost a weak device more than the whole world behind them.
    document.documentElement.classList.toggle("lite", this.tier < 2);
    document.documentElement.classList.toggle("spare", this.tier === 0);
    this.dprCap = TIERS[this.tier].dpr;
    if (this.gl) this.build();
    this.resize();
  }

  lower() {
    const now = Math.min(window.devicePixelRatio || 1, this.dprCap);
    if (this.tier > 0) this.tier--;
    else if (now > 0.5) this.dprCap = now - 0.15;
    else return;
    try {
      localStorage.setItem(TIER_KEY, JSON.stringify({ tier: this.tier, at: Date.now() }));
    } catch {
      // Then it is found out again next time.
    }
    if (now > 0.5 && this.dprCap < TIERS[0].dpr) this.resize();
    else this.applyTier();
  }

  watch(raw, wanted) {
    if (raw <= 0 || raw > 0.5) return;
    this.avg += (raw - this.avg) * 0.08;
    if (++this.frames < 45) return;
    this.frames = 0;
    if (this.avg > wanted * 1.7) this.lower();
    this.avg = Math.min(this.avg, wanted);
  }

  // ------------------------------------------------------------------ setting up
  initGl() {
    const gl = this.canvas.getContext("webgl", { antialias: this.tier > 0, alpha: false, depth: true, powerPreference: this.tier === 2 ? "high-performance" : "default" });
    if (!gl) return false;
    try {
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      if (info && /swiftshader|llvmpipe|softpipe|software|basic render/i.test(String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)))) this.tier = 0;
      this.most = gl.getParameter(gl.ALIASED_POINT_SIZE_RANGE)[1];
      this.gl = gl;
      this.compileAll();
    } catch (err) {
      console.error("scene", err);
      this.gl = null;
      // A canvas that already handed out a WebGL context cannot give a 2D one.
      const fresh = this.canvas.cloneNode(false);
      this.canvas.replaceWith(fresh);
      this.canvas = fresh;
      return false;
    }
    // Weak tablets take the graphics chip away when memory runs short, and give it back.
    this.canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      this.stop();
      this.lost = true;
    });
    this.canvas.addEventListener("webglcontextrestored", () => {
      this.lost = false;
      this.compileAll();
      this.buffers = null;
      this.applyTier();
      this.kick();
    });
    this.mode = "gl";
    return true;
  }

  compileAll() {
    this.programs = {};
    for (const [name, source] of Object.entries(SHADERS)) this.programs[name] = compile(this.gl, source);
  }

  build() {
    const gl = this.gl;
    const t = TIERS[this.tier];
    for (const b of Object.values(this.buffers || {})) gl.deleteBuffer(b.id);
    this.buffers = {};
    const put = (name, data, stride) => {
      const id = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, id);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      this.buffers[name] = { id, stride: stride * 4, count: data.length / stride };
    };
    put("skin", skin(t.skin), 4);
    put("wires", wires(t.nodes), 6);
    put("rings", rings(t.segments), 10);
    put("armour", armour(t.plates, t.fine), 10);
    put("heart", globe(t.globe), 3);
    put("bands", bands(t.parts), 10);
    put("solids", solids(t.round), 8);
    put("floor", floor(16), 2);
    put("dust", dust(t.dust), 4);
    put("glow", new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), 2);
    this.setRooms(this.rooms);
  }

  // Without WebGL the same world is drawn with the 2D canvas, only sparser.
  initFlat() {
    this.flat = this.canvas.getContext("2d");
    if (!this.flat) return;
    this.tier = 0;
    this.figures = { skin: skin(700), wires: wires(30), lines: outlines() };
    this.mode = "flat";
  }

  size() {
    const r = this.canvas.getBoundingClientRect();
    return { w: r.width || window.innerWidth, h: r.height || window.innerHeight };
  }

  resize() {
    if (!this.mode) return;
    const { w, h } = this.size();
    this.css = { w, h };
    this.dpr = Math.min(window.devicePixelRatio || 1, this.dprCap);
    const W = Math.max(1, Math.round(w * this.dpr)), H = Math.max(1, Math.round(h * this.dpr));
    if (this.canvas.width !== W || this.canvas.height !== H) {
      this.canvas.width = W;
      this.canvas.height = H;
    }
    if (this.gl) this.gl.viewport(0, 0, W, H);
  }

  // ------------------------------------------------------------------ what the pages say
  // The core at this place of the screen, in CSS pixels. Used by the gate, the overview and the Live page.
  setGlobe(x, y, r, alpha, instant = false) {
    this.place = { kind: "core", x, y, r, alpha };
    if (instant || !this.pose) {
      this.pose = this.wanted();
      this.flight = null;
    }
    this.kick();
  }

  // Off to another part of Jarvis: "map", "core" or a station.
  fly(to) {
    const from = this.place;
    const { w, h } = this.css;
    if (to === "map") this.place = { kind: "map" };
    else if (STATIONS.includes(to) && to !== "live") this.place = { kind: "station", id: to, index: STATIONS.indexOf(to) };
    else this.place = { kind: "core", x: w / 2, y: h * 0.44, r: Math.min(w, h) * 0.3, alpha: 1 };
    this.orbit.vyaw = this.orbit.vpitch = 0;
    if (this.time > 4000) this.time = 40; // A wall tablet runs for months, and large numbers make motion jerk.
    if (to === "map" && from.kind === "station") this.orbit.yaw = stationAt(from.index).yaw + 0.35;
    if (!this.pose || still.matches) this.pose = this.wanted();
    else this.flight = { from: { ...this.pose, at: [...this.pose.at] }, t: 0, through: from.kind === "station" && this.place.kind === "station" };
    this.kick();
  }

  setPhase(phase) {
    const news = phase !== this.phase;
    this.phase = phase;
    this.energyTarget = RESTING[phase] ?? IDLE_ENERGY;
    this.kick(news); // The house reports its state every few seconds; that wakes nobody.
  }

  level(value) {
    this.energyTarget = Math.max(this.energyTarget, Math.min(0.9, value * 1.2));
    this.kick();
  }

  // How bright a station is: 1 in order, less when something is missing there.
  setStation(id, state) {
    this.states[STATIONS.indexOf(id)] = state;
    this.kick(false);
  }

  setHover(id) {
    this.hover = id ? STATIONS.indexOf(id) : -1;
    this.kick();
  }

  // The rooms of the house circle the Loxone station; where light is on they shine.
  setRooms(rooms) {
    this.rooms = rooms.slice(0, 40);
    if (!this.gl || !this.buffers) return;
    const gl = this.gl;
    const data = new Float32Array(this.rooms.flatMap((lit, i) => [(i / this.rooms.length) * Math.PI * 2, 0.56 + (i % 3) * 0.09, lit ? 1 : 0]));
    if (this.buffers.rooms) gl.deleteBuffer(this.buffers.rooms.id);
    const id = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, id);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    this.buffers.rooms = { id, stride: 12, count: this.rooms.length };
    this.kick();
  }

  // Where a point of the world is on the screen, in CSS pixels, and how far away.
  project([x, y, z]) {
    const m = this.view;
    const w = m[3] * x + m[7] * y + m[11] * z + m[15];
    if (w < 0.05) return null;
    return { x: ((m[0] * x + m[4] * y + m[8] * z + m[12]) / w + 1) * 0.5 * this.css.w, y: (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / w) * 0.5 * this.css.h, w };
  }

  stationSpot(id) {
    return this.project(stationAt(STATIONS.indexOf(id)).pos);
  }

  // ------------------------------------------------------------------ camera
  // A pose: what is looked at, from which side, how far away, where that lands on the screen.
  wanted() {
    const { w, h } = this.css;
    const lens = Math.min(w, h);
    const p = this.place;
    if (p.kind === "map") {
      const o = this.orbit;
      const far = Math.max((lens * (w > h ? 3.3 : 3.8)) / (w / 2), (lens * (w > h ? 1.9 : 3)) / (h / 2)) + 1.7;
      this.far = far;
      return { at: [0, 0, 0], yaw: o.yaw, pitch: o.pitch, d: far * o.zoom, sx: 0, sy: w > h ? 0.08 : 0.05, stations: 1, dim: 1, spread: 1 };
    }
    if (p.kind === "station") {
      const s = stationAt(p.index);
      const wide = w > 900;
      return { at: s.pos, yaw: s.yaw + 0.42, pitch: 0.16, d: wide ? 2.1 : 2.5, sx: wide ? 0.5 : 0.3, sy: wide ? -0.02 : 0.3, stations: 1, dim: 0.62, spread: 1 };
    }
    return { at: [0, 0, 0], yaw: this.pose ? this.pose.home ?? 0.2 : 0.2, pitch: 0.3, d: Math.sqrt((lens / Math.max(p.r, 1)) ** 2 + 1), sx: (2 * p.x) / w - 1, sy: 1 - (2 * p.y) / h, stations: 0, dim: p.alpha, spread: 1 };
  }

  move(dt) {
    const o = this.orbit;
    if (this.place.kind === "map" && !o.held) {
      const slow = Math.exp(-dt * 2.8);
      o.yaw += o.vyaw * dt;
      o.pitch = clamp(o.pitch + o.vpitch * dt, -0.5, 1.2);
      o.vyaw *= slow;
      o.vpitch *= slow;
      o.idle += dt;
      if (o.idle > 2.5 && !still.matches) o.yaw += dt * 0.07 * Math.min(1, (o.idle - 2.5) / 2);
    }
    const goal = this.wanted();
    // The shorter way round.
    const turn = (a) => goal.yaw + Math.PI * 2 * Math.round((a - goal.yaw) / (Math.PI * 2));
    if (!this.pose) this.pose = goal;
    const near = (from, k) => {
      const yaw = turn(goal.yaw) + 0;
      const start = from.yaw - Math.PI * 2 * Math.round((from.yaw - yaw) / (Math.PI * 2));
      return { at: from.at.map((v, i) => mix(v, goal.at[i], k)), yaw: mix(start, yaw, k), ...Object.fromEntries(["pitch", "d", "sx", "sy", "stations", "dim", "spread"].map((key) => [key, mix(from[key], goal[key], k)])) };
    };
    if (this.flight) {
      const f = this.flight;
      f.t = Math.min(1, f.t + dt / FLIGHT_S);
      const e = f.t < 0.5 ? 4 * f.t ** 3 : 1 - (2 - 2 * f.t) ** 3 / 2;
      const arc = Math.sin(e * Math.PI);
      this.pose = near(f.from, e);
      if (f.through) {
        // From one station to the next the way leads through the middle.
        this.pose.at = this.pose.at.map((v) => v * (1 - arc * 0.95));
        this.pose.d *= 1 - arc * 0.78;
        this.pose.sx *= 1 - arc;
        this.pose.sy *= 1 - arc;
        this.pose.dim = mix(this.pose.dim, 1, arc);
      }
      this.pose.wide = 1 - arc * 0.22;
      this.pose.open = f.through ? arc : 0; // The plates make way.
      if (f.t >= 1) this.flight = null;
    } else {
      this.pose = near(this.pose, this.place.kind === "map" ? 1 - Math.exp(-dt * 14) : 1 - Math.exp(-dt * 5));
    }
    this.aim(dt);
    return goal;
  }

  aim(dt) {
    const { w, h } = this.css;
    const q = this.pose;
    const lens = Math.min(w, h) * (q.wide ?? 1);
    const cy = Math.cos(q.yaw), sy = Math.sin(q.yaw), cp = Math.cos(q.pitch), sp = Math.sin(q.pitch);
    const back = [sy * cp, sp, cy * cp], right = [cy, 0, -sy], up = [-sy * sp, cp, -cy * sp];
    const eye = q.at.map((v, i) => v + back[i] * q.d);
    const v = eye.map((x, i) => (dt > 0 ? (x - this.eye[i]) / dt : 0));
    const fast = Math.hypot(...v), pull = fast > 1.5 ? Math.min(0.05, 0.6 / fast) : 0;
    this.streak = v.map((x) => -x * pull);
    this.eye = eye;
    this.lens = lens * this.dpr;
    this.lamp = [0, 1, 2].map((i) => (-right[i] * 0.5 + up[i] * 0.68 + back[i] * 0.54));
    const fx = (2 * lens) / w, fy = (2 * lens) / h, m = this.view;
    const dot = (a) => a[0] * eye[0] + a[1] * eye[1] + a[2] * eye[2];
    for (let i = 0; i < 3; i++) {
      m[i * 4] = right[i] * fx - back[i] * q.sx;
      m[i * 4 + 1] = up[i] * fy - back[i] * q.sy;
      m[i * 4 + 2] = DEEP[0] * back[i];
      m[i * 4 + 3] = -back[i];
    }
    m[12] = -dot(right) * fx + dot(back) * q.sx;
    m[13] = -dot(up) * fy + dot(back) * q.sy;
    m[14] = -DEEP[0] * dot(back) + DEEP[1];
    m[15] = dot(back);
  }

  // ------------------------------------------------------------------ loop
  kick(touched = true) {
    if (touched) this.touched = performance.now();
    if (!this.mode || this.lost || document.hidden || this.frame) return;
    this.last = performance.now();
    this.frame = requestAnimationFrame((t) => this.loop(t));
  }

  stop() {
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  settled(goal) {
    const q = this.pose;
    return !this.flight && Math.abs(q.d - goal.d) < 0.004 && Math.abs(q.sx - goal.sx) < 0.002 && Math.abs(q.sy - goal.sy) < 0.002 && Math.abs(q.dim - goal.dim) < 0.01
      && Math.abs(q.pitch - goal.pitch) < 0.002 && Math.hypot(...q.at.map((v, i) => v - goal.at[i])) < 0.004;
  }

  loop(now) {
    const o = this.orbit;
    const moving = this.flight || o.held || Math.abs(o.vyaw) + Math.abs(o.vpitch) > 0.02;
    const resting = this.calm && !moving && this.phase === "idle" && Math.abs(this.energy - IDLE_ENERGY) < 0.03;
    const t = TIERS[this.tier];
    if (resting && now - this.last < t.restMs - 6) {
      this.frame = requestAnimationFrame((n) => this.loop(n));
      return;
    }
    const raw = (now - this.last) / 1000;
    const dt = Math.min(0.05, Math.max(0, raw));
    this.last = now;
    // Whoever asked for less motion gets a still picture; so does a weak tablet on a page nobody touches.
    const sleep = resting && (still.matches || (this.tier === 0 && this.place.kind !== "map" && now - this.touched > STILL_AFTER_MS));
    this.frame = sleep ? 0 : requestAnimationFrame((n) => this.loop(n));
    const tempo = TEMPO_REST + this.energy * TEMPO_ACTIVE;
    this.time += dt * tempo;
    this.rot = (this.rot + dt * tempo * (0.24 + this.energy * 0.3)) % (Math.PI * 2);
    this.energy += (this.energyTarget - this.energy) * (1 - Math.exp(-dt * 4));
    this.energyTarget += ((RESTING[this.phase] ?? IDLE_ENERGY) - this.energyTarget) * (1 - Math.exp(-dt * 1.8));
    this.calm = this.settled(this.move(dt));
    if (this.mode === "gl") this.draw();
    else this.drawFlat();
    if (this.onframe) this.onframe();
    this.watch(raw, resting ? Math.max(t.restMs / 1000, 1 / 60) : 1 / 50);
  }

  // ------------------------------------------------------------------ drawing
  draw() {
    const gl = this.gl, q = this.pose, W = this.canvas.width, H = this.canvas.height;
    const t = TIERS[this.tier];
    const most = Math.min(this.most, 26 * this.dpr);
    gl.clearColor(0.024, 0.031, 0.039, 1);
    gl.depthMask(true);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
    const pass = (name, from, layout, mode, set, count) => {
      const pr = this.programs[name], b = this.buffers[from];
      if (!b || !b.count) return;
      gl.useProgram(pr.p);
      const u = pr.u;
      const one = (key, v) => u[key] && gl.uniform1f(u[key], v);
      if (u.uView) gl.uniformMatrix4fv(u.uView, false, this.view);
      if (u.uEye) gl.uniform3fv(u.uEye, this.eye);
      if (u.uRes) gl.uniform2f(u.uRes, W, H);
      one("uLens", this.lens);
      one("uTime", this.time);
      one("uDim", q.dim);
      one("uEnergy", this.energy);
      one("uRot", this.rot);
      one("uStations", q.stations);
      one("uDpr", this.dpr);
      one("uMost", most);
      one("uSpread", q.spread);
      one("uOpen", q.open || 0);
      if (u.uLamp) gl.uniform3fv(u.uLamp, this.lamp);
      gl.bindBuffer(gl.ARRAY_BUFFER, b.id);
      let at = 0;
      const used = [];
      for (const [key, n] of layout) {
        if (pr.a[key] !== undefined && pr.a[key] >= 0) {
          gl.enableVertexAttribArray(pr.a[key]);
          gl.vertexAttribPointer(pr.a[key], n, gl.FLOAT, false, b.stride, at);
          used.push(pr.a[key]);
        }
        at += n * 4;
      }
      for (const values of set.length ? set : [{}]) {
        for (const [key, v] of Object.entries(values)) one(key, v);
        gl.drawArrays(mode, 0, count || b.count);
      }
      for (const loc of used) gl.disableVertexAttribArray(loc);
    };
    // First what is solid, front things first so that hidden pixels are never painted.
    gl.disable(gl.BLEND);
    if (q.stations > 0.02) {
      const pr = this.programs.solids;
      gl.useProgram(pr.p);
      gl.uniform1fv(pr.u.uState, this.states.map((v, i) => (i === this.hover ? 1.9 : v)));
      gl.uniform3fv(pr.u.uAt, STATIONS_AT);
      pass("solids", "solids", [["aPos", 3], ["aNormal", 3], ["aIs", 2]], gl.TRIANGLES, []);
    }
    if (q.dim > 0.02) {
      pass("bands", "bands", [["aPos", 3], ["aNormal", 3], ["aTurn", 4]], gl.TRIANGLES, []);
      pass("armour", "armour", [["aPos", 3], ["aMid", 3], ["aPlate", 4]], gl.TRIANGLES, []);
      gl.enable(gl.CULL_FACE); // From within, the reactor is not in the way.
      pass("heart", "heart", [["aPos", 3]], gl.TRIANGLES, []);
      gl.disable(gl.CULL_FACE);
    }
    // Then light, which hides nothing.
    gl.enable(gl.BLEND);
    gl.depthMask(false);
    pass("floor", "floor", [["aPos", 2]], gl.LINES, []);
    gl.useProgram(this.programs.dust.p);
    gl.uniform3fv(this.programs.dust.u.uStreak, this.streak);
    pass("dust", "dust", [["aPos", 4]], gl.LINES, []);
    pass("glow", "glow", [["aPos", 2]], gl.TRIANGLE_STRIP, [{ uSize: 1.75 + this.energy * 0.35 }]);
    pass("wires", "wires", [["aPos", 3], ["aAlong", 1], ["aSeed", 1], ["aKind", 1]], gl.LINES, []);
    pass("rings", "rings", [["aAt", 2], ["aRing", 4], ["aArc", 4]], gl.TRIANGLES, []);
    if (q.stations > 0.02) {
      gl.useProgram(this.programs.rooms.p);
      gl.uniform3fv(this.programs.rooms.u.uHome, stationAt(STATIONS.indexOf("loxone")).pos);
      pass("rooms", "rooms", [["aRoom", 3]], gl.POINTS, []);
    }
    pass("skin", "skin", [["aPos", 3], ["aSeed", 1]], gl.POINTS, [{ uPoint: 1.3, uSoft: 1 }]);
  }

  drawFlat() {
    const c = this.flat, { w, h } = this.css, q = this.pose;
    c.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    c.fillStyle = "#06080a";
    c.fillRect(0, 0, w, h);
    const turned = (x, y, z, a, o = [0, 0, 0]) => this.project([Math.cos(a) * x + Math.sin(a) * z + o[0], y + o[1], -Math.sin(a) * x + Math.cos(a) * z + o[2]]);
    const lines = (data, stride, at) => {
      c.beginPath();
      for (let i = 0; i < data.length; i += stride * 2) {
        const a = at(data, i), b = at(data, i + stride);
        if (!a || !b) continue;
        c.moveTo(a.x, a.y);
        c.lineTo(b.x, b.y);
      }
      c.stroke();
    };
    c.lineWidth = 1;
    c.strokeStyle = `rgba(242, 194, 27, ${0.22 * q.dim})`;
    lines(this.figures.wires, 6, (d, i) => (d[i + 5] && q.stations < 0.1 ? null : turned(d[i], d[i + 1], d[i + 2], d[i + 5] ? 0 : this.rot)));
    if (q.stations > 0.1) {
      c.strokeStyle = `rgba(242, 194, 27, ${0.7 * q.dim * q.stations})`;
      lines(this.figures.lines, 7, (d, i) => turned(d[i], d[i + 1], d[i + 2], this.time * 0.5 + d[i + 6] * 2.1, [d[i + 3], d[i + 4], d[i + 5]]));
    }
    c.fillStyle = `rgba(242, 194, 27, ${0.7 * q.dim})`;
    for (let i = 0; i < this.figures.skin.length; i += 4) {
      const p = turned(this.figures.skin[i], this.figures.skin[i + 1], this.figures.skin[i + 2], this.rot);
      if (p) c.fillRect(p.x, p.y, 1.6, 1.6);
    }
  }
}
