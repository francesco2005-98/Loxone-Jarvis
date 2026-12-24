// The world behind the interface: Jarvis as a place. In the middle is his mind, a brain of light that thinks and changes
// its shape; every part of him (KI, Mikrofone, Loxone ...) is a station around it, and changing the page means flying there, through the core.
// Plain WebGL 1, no libraries. Nothing is computed per point on the processor: the figures lie on the graphics chip
// and a dozen draw calls make a picture. It is drawn into a texture first: that gives the light its glow, and lets the
// sharpness follow the speed of the device from one picture to the next without anyone seeing it (see STEPS).

import { STATIONS, bolts, dials, dust, mind, motes, outlines, plates, stationAt, strokes, threads, wires } from "./shapes.js";

const HIGH = "#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif\n";
const GOLD = "vec3(1.0, 0.52, 0.14)";
// View and lens. uLens is how many pixels one unit is wide at distance one.
// SAME: a value both shaders read must have one precision, and old chips have no high one for pixels.
const WORLD = `#ifdef GL_FRAGMENT_PRECISION_HIGH
#define SAME highp
#else
#define SAME mediump
#endif
uniform mat4 uView; uniform vec3 uEye; uniform float uLens; uniform SAME float uTime; uniform SAME float uDim; uniform SAME float uEnergy;
// uClock runs in seconds. A pulse goes out from the heart: uPulse is how far it is, uForce how strong. uOpen: he makes way for the camera.
uniform float uClock; uniform float uPulse; uniform float uForce; uniform float uOpen; uniform float uBoot;
float hit(float far) { float d = (far - uPulse) * 4.0; return exp(-d * d) * uForce; }
float nearby(float w) { return smoothstep(0.12, 0.7, w); }
`;
// Embers: dark orange where it is weak, yellow and nearly white where much comes together.
const HEAT = `vec3 ember(float h) { return mix(vec3(0.85, 0.26, 0.03), vec3(1.0, 0.68, 0.24), h) + vec3(0.0, 0.18, 0.2) * h * h; }
`;
// A thread as wide as its light reaches: a thin hot line in a soft skirt.
const ACROSS = `uniform vec2 uRes;
vec2 aside(vec4 p, vec4 q) {
  vec2 along = (q.xy / max(q.w, 0.05) - p.xy / max(p.w, 0.05)) * uRes;
  return normalize(vec2(-along.y, along.x) + vec2(0.0001));
}
`;

// The mind is never the same twice. It lives as a brain, winds itself into a whirl when it listens, and throws out
// arms when it speaks (uForm: how much of each); in between everything sways. A thought is a place that lights up and wanders.
const MIND = `uniform float uRot; uniform vec2 uForm;
float thought(vec3 p) {
  float a = sin(p.x * 4.1 + uTime * 1.9) + sin(p.y * 5.3 - uTime * 1.4 + p.z * 2.0) + sin(p.z * 4.6 + uTime * 1.1 + p.x * 2.5);
  return clamp(smoothstep(1.0 - uEnergy * 1.3, 2.5 - uEnergy * 1.0, a) + hit(length(p)), 0.0, 1.4);
}
vec3 form(vec3 p, float dice) {
  vec2 w = smoothstep(vec2(dice * 0.45), vec2(dice * 0.45 + 0.55), uForm);
  float r = length(p), t = uTime;
  vec3 n = p / max(r, 0.001);
  p += 0.035 * sin(p.yzx * 5.0 + t * vec3(1.3, 1.7, 1.1)) + n * 0.03 * sin(t * 1.5 - r * 5.0);
  float flat1 = length(p.xz), a = atan(p.z, p.x) + (1.1 - flat1) * 2.6 + t * 0.5, wide = 0.22 + flat1 * 1.0;
  vec3 whirl = vec3(cos(a) * wide, p.y * 0.3 + 0.13 * sin(a * 2.0 - t * 2.4 + wide * 5.0), sin(a) * wide);
  float arm = sin(n.x * 7.0 + n.y * 3.0 + t * 1.3) * sin(n.y * 7.5 - n.z * 2.0 - t * 1.1) * sin(n.z * 7.0 + n.x * 2.0 + t * 0.9 + 1.0);
  vec3 burst = n * (0.36 + r * 0.42 + 0.6 * arm * arm + uEnergy * 0.12 * sin(r * 14.0 - uClock * 9.0));
  p = mix(mix(p, whirl, w.x), burst, w.y);
  p *= 1.0 + 0.09 * hit(r) + uEnergy * 0.05 * sin(p.y * 8.0 - uClock * 7.0) + (uOpen * 0.45 + (1.0 - uBoot) * 1.3) * (0.4 + dice * 1.4);
  float c = cos(uRot), s = sin(uRot);
  return 1.5 * vec3(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
}
`;

const PLANE = `attribute vec2 aPos; varying vec2 vAt; void main() { vAt = aPos * 0.5 + 0.5; gl_Position = vec4(aPos, 0.0, 1.0); }`;
const SHOW = `${HIGH}varying vec2 vAt; uniform sampler2D uFrom; uniform sampler2D uGlow; uniform vec2 uPart; uniform vec2 uMiddle; uniform float uGain; uniform float uTint;
// Every light is mixed in the warm tones of Jarvis. For Friday the finished picture turns green; white stays white.
vec3 finish(vec3 c) {
  c = mix(c, vec3(c.b, c.r, c.g * 0.6 + c.b * 0.4), uTint);
  vec2 d = vAt - 0.5;
  c *= 1.0 - 0.55 * dot(d, d);
  float grain = fract(52.9829 * fract(dot(gl_FragCoord.xy, vec2(0.0671, 0.00584))));
  return c + (grain - 0.5) / 255.0;
}`;

const SHADERS = {
  // The surface of the mind and its cells.
  skin: [`${WORLD}${MIND}
attribute vec3 aPos; attribute vec2 aIs; uniform float uMost; uniform float uMore;
varying float vA; varying float vHeat;
void main() {
  vec3 p = form(aPos, aIs.y); float cell = step(1.1, aIs.x), think = thought(aPos);
  gl_Position = uView * vec4(p, 1.0);
  float front = smoothstep(-0.5, 0.6, dot(normalize(p + vec3(0.0001)), normalize(uEye - p)));
  float wide = mix(0.0085 + 0.003 * think, 0.013 + 0.022 * think, cell) * uLens / max(gl_Position.w, 0.2) * 1.9, px = clamp(wide, 1.6, uMost);
  gl_PointSize = px;
  vHeat = clamp(0.1 + 0.3 * aIs.x * (1.0 - cell) + 0.5 * think, 0.0, 1.0);
  vA = min(1.0, wide * wide / (px * px)) * mix(aIs.x * uMore, 0.7, cell) * mix(0.03, 1.0, front) * (0.62 + 0.8 * think + uEnergy * 0.2)
    * (0.8 + 0.2 * sin(uClock * (1.0 + aIs.y * 3.0) + aIs.y * 40.0)) * uBoot * nearby(gl_Position.w) * uDim;
}`, `${HIGH}${HEAT}varying float vA; varying float vHeat;
void main() {
  vec2 d = gl_PointCoord - 0.5; float r = max(0.0, 1.0 - 4.0 * dot(d, d));
  gl_FragColor = vec4(ember(vHeat), vA * r * (0.4 + 0.6 * r));
}`],

  // Its nerves. Where a thought is, signals race along them.
  nerves: [`${WORLD}${ACROSS}${MIND}
attribute vec3 aFrom; attribute vec3 aTo; attribute vec3 aIs;
varying float vT; varying float vD; varying float vA; varying float vSeed; varying float vThink;
void main() {
  vec3 u = form(aFrom, 0.5), v = form(aTo, 0.5);
  vec4 p = uView * vec4(u, 1.0), q = uView * vec4(v, 1.0);
  vec2 side = aside(p, q);
  vThink = max(thought(aFrom), thought(aTo));
  p = mix(p, q, aIs.x);
  float skin = step(1.5, aIs.z);
  float wide = (0.0022 + 0.0024 * vThink + 0.0002 * skin) * uLens / max(p.w, 0.3);
  p.xy += side * aIs.y * max(wide, 0.55) * 3.2 * 2.0 / uRes * p.w;
  gl_Position = p; vT = aIs.x; vD = aIs.y; vSeed = aIs.z;
  float front = smoothstep(-0.7, 0.6, dot(normalize(u + v + vec3(0.0001)), normalize(uEye)));
  vA = min(1.0, wide / 0.55) * mix(mix(0.25, 0.05, skin), 1.0, front) * (1.0 + uOpen) * uBoot * smoothstep(0.15, 0.8, p.w) * uDim;
}`, `${HIGH}${HEAT}varying float vT; varying float vD; varying float vA; varying float vSeed; varying float vThink; uniform float uClock; uniform float uEnergy;
void main() {
  float d = abs(vD), line = smoothstep(0.4, 0.08, d), skirt = (1.0 - d) * (1.0 - d);
  float head = fract(uClock * (0.7 + 0.8 * vSeed) + vSeed * 9.0) * 1.5 - 0.25, way = vSeed < 0.5 ? vT : 1.0 - vT;
  float gone = head - way, signal = step(0.0, gone) * exp(-gone * 9.0) + smoothstep(0.05, 0.0, abs(gone));
  float light = 0.07 + 0.2 * vThink + signal * (0.25 + 1.0 * vThink + uEnergy * 0.3);
  float heat = 0.15 + 0.3 * vThink + signal * 0.8;
  if (vSeed > 1.5) {
    float run = fract(floor(vSeed) * 0.317 + uClock * 0.22 - fract(vSeed) - vT / 36.0);
    signal = pow(run, 7.0);
    light = 0.4 + 0.4 * vThink + signal * (0.6 + uEnergy);
    heat = 0.08 + 0.36 * vThink + signal * 0.7;
  }
  gl_FragColor = vec4(ember(clamp(heat, 0.0, 1.0)), vA * light * (line * 0.8 + skirt * 0.25));
}`],

  wires: [`${WORLD}
attribute vec3 aPos; attribute float aAlong; attribute float aSeed; uniform float uStations;
varying float vAlong; varying float vSeed; varying float vA;
void main() {
  gl_Position = uView * vec4(aPos, 1.0);
  vAlong = aAlong; vSeed = aSeed; vA = uStations * uBoot * nearby(gl_Position.w) * uDim;
}`, `${HIGH}varying float vAlong; varying float vSeed; varying float vA; uniform float uTime;
void main() {
  float spark = smoothstep(0.12, 0.0, abs(vAlong - fract(uTime * 0.22 + vSeed * 7.0)));
  gl_FragColor = vec4(${GOLD}, vA * (0.13 + 0.8 * spark));
}`],

  threads: [`${WORLD}${ACROSS}
attribute vec2 aAt; attribute vec4 aOne; attribute vec4 aTwo; attribute vec4 aThree;
uniform float uShare;
varying vec2 vAt; varying float vA; varying float vHeat; varying float vThin;
vec3 on(float t) {
  float a = aOne.w + aTwo.x * t + uTime * aTwo.y;
  float r = aOne.x + aOne.y * t;
  vec3 p = vec3(cos(a) * r, aOne.z, sin(a) * r);
  float tx = aTwo.z + 0.12 * sin(uTime * 0.11 + aTwo.w * 5.0) * (1.0 - aThree.w);
  float c = cos(tx), s = sin(tx); p = vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
  c = cos(aTwo.w); s = sin(aTwo.w); p = vec3(c * p.x - s * p.y, s * p.x + c * p.y, p.z);
  // The voice runs through the ball as waves, and in flight it opens.
  float wave = sin(p.y * 7.0 - uTime * 7.0 + p.x * 3.0);
  return p * (1.0 + uEnergy * 0.07 * wave + 0.012 * sin(uTime * 1.3 + aThree.z * 40.0) + 0.06 * hit(length(p)) + (uOpen + (1.0 - uBoot) * 0.8) * (0.25 + aThree.z * 0.9));
}
void main() {
  vec3 at = on(aAt.x);
  vec4 p = uView * vec4(at, 1.0), q = uView * vec4(on(aAt.x + 0.05), 1.0);
  float wide = aThree.x * (1.0 + uEnergy * 0.4) * uLens / max(p.w, 0.3);
  float pixels = max(wide, 0.55);
  p.xy += aside(p, q) * aAt.y * pixels * 3.6 * 2.0 / uRes * p.w;
  gl_Position = p;
  vAt = aAt;
  float facing = dot(normalize(at), normalize(uEye - at)), seen = abs(facing);
  float rim = mix(uShare, mix(1.7, 0.16, smoothstep(0.1, 0.7, seen)) * sqrt(uShare), aThree.w * (1.0 - uOpen));
  float flicker = 0.6 + 0.4 * sin(uTime * (1.5 + aThree.z * 5.0) + aThree.z * 60.0);
  vHeat = clamp(aThree.y * (0.75 + uEnergy * 0.7), 0.0, 1.0);
  vA = min(1.0, wide / 0.55) * rim * flicker * (0.35 + 0.75 * aThree.y) * (0.7 + 0.5 * uEnergy + 0.6 * hit(length(at))) * mix(0.4, 1.15, smoothstep(-0.5, 0.5, facing)) * smoothstep(0.15, 0.8, p.w) * uDim * uBoot;
  vThin = aThree.z;
}`, `${HIGH}${HEAT}varying vec2 vAt; varying float vA; varying float vHeat; varying float vThin;
void main() {
  float d = abs(vAt.y);
  float skirt = (1.0 - d) * (1.0 - d), line = smoothstep(0.34, 0.1, d);
  float ends = smoothstep(0.0, 0.12, vAt.x) * smoothstep(1.0, 0.8, vAt.x);
  float torn = 0.45 + 0.55 * step(0.32, fract(vAt.x * (2.0 + 5.0 * vThin) + vThin * 9.0));
  gl_FragColor = vec4(ember(vHeat * (0.35 + 0.65 * line)), vA * ends * (skirt * 0.2 + line * torn * 0.85));
}`],

  strokes: [`${WORLD}${ACROSS}
attribute vec3 aFrom; attribute vec3 aTo; attribute vec3 aIs;
uniform float uState[7]; uniform vec3 uAt[7]; uniform float uStations;
varying float vD; varying float vA; varying float vHeat;
void main() {
  int i = int(aIs.z + 0.5); float state = uState[i];
  float a = uTime * 0.5 + aIs.z * 2.1, c = cos(a), s = sin(a);
  vec3 u = aFrom * (0.92 + 0.12 * min(state, 2.0)), v = aTo * (0.92 + 0.12 * min(state, 2.0));
  float bob = sin(uTime * 0.9 + aIs.z * 1.7) * 0.04;
  u = vec3(c * u.x + s * u.z, u.y + bob, -s * u.x + c * u.z) + uAt[i];
  v = vec3(c * v.x + s * v.z, v.y + bob, -s * v.x + c * v.z) + uAt[i];
  vec4 p = uView * vec4(u, 1.0), q = uView * vec4(v, 1.0);
  vec2 side = aside(p, q);
  p = mix(p, q, aIs.x);
  p.xy += side * aIs.y * max(0.0032 * uLens / max(p.w, 0.3), 0.6) * 3.6 * 2.0 / uRes * p.w;
  gl_Position = p; vD = aIs.y; vHeat = min(1.0, state * 0.45);
  float shimmer = 0.8 + 0.2 * sin(uTime * 3.0 + (aFrom.y + aFrom.x) * 30.0);
  vA = min(1.0, state * 0.6) * shimmer * uStations * smoothstep(0.2, 0.9, p.w) * mix(0.35, 1.0, smoothstep(12.0, 5.0, p.w)) * uDim;
}`, `${HIGH}${HEAT}varying float vD; varying float vA; varying float vHeat;
void main() {
  float d = abs(vD);
  gl_FragColor = vec4(ember(vHeat), vA * ((1.0 - d) * (1.0 - d) * 0.22 + smoothstep(0.34, 0.1, d) * 0.7));
}`],

  rooms: [`${WORLD}
attribute vec3 aRoom; uniform vec3 uHome; uniform float uStations; uniform float uMost;
varying float vA;
void main() {
  float a = aRoom.x + uTime * 0.25;
  vec3 p = uHome + vec3(cos(a) * aRoom.y, sin(a * 2.0 + aRoom.x) * 0.1, sin(a) * aRoom.y);
  gl_Position = uView * vec4(p, 1.0);
  gl_PointSize = min(uMost * 3.0, (0.022 + 0.07 * aRoom.z) * uLens / max(gl_Position.w, 0.2));
  vA = (0.25 + 0.75 * aRoom.z) * uStations * nearby(gl_Position.w) * uDim;
}`, `${HIGH}varying float vA;
void main() {
  vec2 d = gl_PointCoord - 0.5; float r = dot(d, d);
  gl_FragColor = vec4(mix(${GOLD}, vec3(1.0, 0.95, 0.8), smoothstep(0.05, 0.0, r)), vA * smoothstep(0.25, 0.0, r));
}`],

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

  // The light in the middle and its rays.
  glow: [`${WORLD}
attribute vec2 aPos; uniform vec2 uRes; uniform float uSize; varying vec2 vAt; varying float vA;
void main() {
  gl_Position = uView * vec4(0.0, 0.0, 0.0, 1.0);
  float w = gl_Position.w;
  vAt = aPos * uSize; vA = smoothstep(0.35, 1.6, w) * uDim * uBoot;
  gl_Position.xy += aPos * uSize * uLens * 2.0 / uRes;
}`, `${HIGH}varying vec2 vAt; varying float vA; uniform float uEnergy; uniform float uTime; uniform float uSize;
void main() {
  float l = length(vAt), r = max(0.0, 1.0 - l / uSize), r2 = r * r;
  float a = atan(vAt.y, vAt.x);
  float ray = 0.5 + 0.5 * sin(a * 7.0 + 2.0 * sin(a * 3.0 - uTime * 0.7) + uTime * 0.5);
  ray *= 0.5 + 0.5 * sin(a * 16.0 - uTime * 0.9 + 1.5 * sin(a * 5.0 + uTime * 0.4));
  vec3 color = vec3(1.0, 0.34, 0.05) * r2 * r * 0.2 + vec3(1.0, 0.5, 0.13) * r2 * r2 * ray * (0.08 + uEnergy * 0.3);
  gl_FragColor = vec4(color * smoothstep(0.0, 0.12, r), vA);
}`],

  // The heart: a small sun. The quad only knows its circle; depth, boiling surface and corona are worked out per pixel.
  heart: [`${WORLD}
attribute vec2 aPos; uniform vec2 uRes; uniform float uSize; varying vec2 vAt; varying float vA; varying float vBeat;
void main() {
  gl_Position = uView * vec4(0.0, 0.0, 0.0, 1.0);
  vAt = aPos * 1.7; vA = smoothstep(0.3, 1.1, gl_Position.w) * uDim * uBoot;
  vBeat = hit(0.0);
  gl_Position.xy += aPos * 1.7 * uSize * (1.0 + uEnergy * 0.35 + 0.12 * vBeat) * uLens * 2.0 / uRes;
}`, `${HIGH}varying vec2 vAt; varying float vA; varying float vBeat; uniform float uTime; uniform float uEnergy;
void main() {
  float l2 = dot(vAt, vAt);
  if (l2 > 2.89) discard;
  float l = sqrt(l2), z = sqrt(max(0.0, 1.0 - l2)), t = uTime * 1.6;
  vec3 p = vec3(vAt, z) * 2.6 + vec3(0.0, 0.0, t * 0.3);
  // Folding space through sines a few times looks like boiling plasma and needs no noise texture.
  p += 0.7 * sin(p.yzx * 1.7 + t * 0.7); p += 0.5 * sin(p.zxy * 2.6 - t); p += 0.3 * sin(p.yzx * 4.4 + t * 1.3);
  float boil = 1.0 - abs(sin(p.x + p.y * 0.6) * cos(p.z * 0.8));
  float vein = boil * boil * boil;
  float rim = 1.0 - z;
  vec3 body = vec3(0.55, 0.12, 0.01) + vec3(1.0, 0.46, 0.09) * vein * 1.1 + vec3(1.0, 0.85, 0.55) * (vein * vein * 0.8 + rim * rim * rim * 0.7);
  float out1 = max(0.0, 1.0 - (l - 1.0) / 0.7);
  vec3 corona = vec3(1.0, 0.45, 0.1) * out1 * out1 * out1 * (0.45 + 0.4 * vein);
  vec3 color = mix(body * z, corona, smoothstep(0.55, 1.0, l)) * (0.34 + uEnergy * 0.4 + vBeat * 0.3);
  gl_FragColor = vec4(color, vA);
}`],

  // A shield of plates. It cannot be seen until a pulse or a voice runs over it, and it flies apart for whoever comes in.
  plates: [`${WORLD}
attribute vec3 aAt; attribute vec3 aOut; attribute vec2 aIs; uniform float uRot;
varying float vAcross; varying float vA; varying float vHeat;
void main() {
  float a = uRot * -0.6, c = cos(a), s = sin(a);
  float field = sin(aAt.x * 3.1 + uTime * 0.9) + sin(aAt.y * 4.3 - uTime * 0.7 + aAt.z * 2.0) + sin(aAt.z * 3.7 + uTime * 0.5 + aAt.x * 2.0);
  float ripple = hit((1.0 - aAt.y) * 1.3 + 0.3);
  float lit = clamp(smoothstep(1.7, 2.8, field + uEnergy * 1.2) * 0.8 + ripple, 0.0, 1.3);
  float come = smoothstep(0.0, 0.4, uBoot * 1.4 - aIs.x);
  float away = uOpen * (0.5 + aIs.x * 1.5) + (1.0 - come) * (0.6 + aIs.x);
  float wave = uEnergy * 0.05 * sin(aAt.y * 8.0 - uTime * 8.0 + aAt.x * 4.0);
  vec3 p = aAt * (1.16 + 0.05 * lit + 0.09 * ripple + wave + away) + aOut * (0.3 + 0.7 * min(lit, 1.0));
  p = vec3(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
  vec3 n = vec3(c * aAt.x + s * aAt.z, aAt.y, -s * aAt.x + c * aAt.z);
  gl_Position = uView * vec4(p, 1.0);
  float facing = dot(n, normalize(uEye - p));
  float edge = 1.0 - abs(facing);
  vAcross = aIs.y; vHeat = clamp(0.25 + 0.5 * edge + ripple * 0.6, 0.0, 1.0);
  vA = lit * (0.16 + 0.95 * edge * edge) * (facing > 0.0 ? 1.0 : 0.35) * (0.8 + 0.2 * sin(uClock * 2.0 + aIs.x * 40.0)) * come * (0.8 + uEnergy * 0.8) * nearby(gl_Position.w) * uDim;
}`, `${HIGH}${HEAT}varying float vAcross; varying float vA; varying float vHeat;
void main() {
  float frame = 1.0 - abs(vAcross * 2.0 - 1.0);
  gl_FragColor = vec4(ember(vHeat), vA * (vAcross < -0.5 ? 0.1 : smoothstep(0.0, 0.7, frame) * 0.85));
}`],

  dials: [`${WORLD}
attribute vec2 aAt; attribute vec4 aOne; attribute vec4 aTwo; attribute vec4 aHome; uniform float uStations;
varying vec2 vAt; varying vec3 vIs; varying float vA; varying float vRun;
void main() {
  float a = aAt.x * 6.283185, mine = step(0.5, dot(aHome.xyz, aHome.xyz));
  float r = aOne.x * (1.0 + (1.0 - mine) * (uOpen * 1.6 + (1.0 - uBoot) * 1.4)) + aAt.y * aOne.y * 0.5;
  vec3 p = vec3(cos(a) * r, 0.0, sin(a) * r);
  float lean = aOne.z + uTime * aHome.w, c = cos(lean), s = sin(lean); p = vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
  lean = aOne.w + uTime * aHome.w * 0.6; c = cos(lean); s = sin(lean); p = vec3(c * p.x - s * p.y, s * p.x + c * p.y, p.z);
  p += aHome.xyz;
  gl_Position = uView * vec4(p, 1.0);
  vAt = aAt; vIs = aTwo.yzw; vRun = uTime * aTwo.x;
  float deep = mix(0.35, 1.0, smoothstep(length(uEye) + 1.3, length(uEye) - 1.3, gl_Position.w));
  vA = (mine > 0.5 ? uStations : uBoot * (1.0 + hit(aOne.x))) * (0.7 + uEnergy) * deep * nearby(gl_Position.w) * uDim;
}`, `${HIGH}${HEAT}varying vec2 vAt; varying vec3 vIs; varying float vA; varying float vRun;
void main() {
  float a = fract(vAt.x + vRun), v = vAt.y, at = a * vIs.x, k = floor(at), x = abs(fract(at) - 0.5), light;
  if (vIs.y < 0.5) {
    float ten = step(mod(k, 10.0), 0.5);
    light = smoothstep(0.24, 0.1, x) * step(v, mix(-0.1, 1.0, ten)) * (0.45 + 0.55 * ten) + smoothstep(0.2, 0.0, abs(v + 0.9)) * 0.6;
  } else if (vIs.y < 1.5) {
    float h = fract(sin(k * 12.9898 + vIs.x) * 437.585);
    light = step(0.42, h) * h * smoothstep(0.46, 0.42, x) * (0.35 + 0.65 * smoothstep(0.5, 0.9, abs(v)));
  } else {
    float comet = pow(a, 9.0);
    light = (1.0 - abs(v)) * (0.22 + 1.6 * comet);
  }
  gl_FragColor = vec4(ember(clamp(vIs.z * (0.5 + 0.5 * light), 0.0, 1.0)), vA * light * 0.62);
}`],

  motes: [`${WORLD}
attribute vec4 aDice; attribute float aKind; uniform float uStations; uniform float uMost; uniform float uMore; uniform vec3 uAt[7];
varying float vA; varying float vHeat;
void main() {
  vec3 p; float size = 0.011, light = 1.0; vHeat = aDice.w * aDice.w;
  if (aKind < 0.5) { // The disc: the closer, the faster.
    float r = 1.95 + 1.9 * aDice.x * aDice.x + 0.12 * aDice.z;
    float a = aDice.y * 6.283 + uTime * 0.75 / (r * sqrt(r)) + 0.35 * sin(r * 5.0);
    p = vec3(cos(a) * r, (aDice.z - 0.5) * 0.09 * r + 0.05 * sin(a * 3.0 + r * 4.0 - uTime), sin(a) * r);
    light = (0.25 + 0.5 * smoothstep(3.7, 1.6, r)) * (1.0 + 2.0 * hit(r));
    size *= 0.6 + 1.1 * aDice.w * aDice.w * aDice.w;
  } else if (aKind < 1.5) { // Falling into the heart.
    float t = fract(aDice.x + uTime * (0.09 + 0.08 * aDice.w)), r = 1.15 + 1.6 * (1.0 - t) * (1.0 - t);
    float a = aDice.y * 6.283 + 5.0 * t * t + uTime * 0.2;
    p = vec3(cos(a) * r, (aDice.z - 0.5) * 1.5 * (1.0 - t) * r, sin(a) * r);
    light = smoothstep(0.0, 0.2, t) * smoothstep(1.0, 0.7, t) * 0.4;
  } else if (aKind < 2.5) { // Data on its way to the stations and back.
    int i = int(floor(aDice.x * 6.999)); vec3 home = uAt[i];
    float t = fract(aDice.y + uTime * (0.12 + 0.08 * aDice.w)); if (aDice.z < 0.4) t = 1.0 - t;
    float bow = sin(t * 3.14159), s = 0.48 + t * 0.46, odd = mod(floor(aDice.x * 6.999), 2.0) * 2.0 - 1.0;
    p = vec3(home.x * s * 0.9 + home.z * 0.09 * bow, home.y * s + bow * 0.3 * odd, home.z * s * 0.9 - home.x * 0.09 * bow);
    p += (vec3(aDice.w, fract(aDice.w * 7.3), fract(aDice.w * 13.7)) - 0.5) * 0.05 * (0.4 + bow);
    light = 0.55 * uStations * smoothstep(0.0, 0.1, t) * smoothstep(1.0, 0.9, t); vHeat = 0.45; size *= 0.7;
  } else { // The sea below: rings of points that carry the waves outwards.
    float ring = floor(aDice.x * 34.0), r = 0.35 + ring * 0.155, n = 26.0 + ring * 9.0;
    float a = (floor(aDice.y * n) + 0.5) / n * 6.283;
    float wave = sin(r * 3.4 - uTime * 2.6) * 0.5 + sin(a * 4.0 + r * 1.7 + uTime * 0.7) * 0.5, crest = hit(r * 0.62);
    p = vec3(cos(a) * r, -1.62 + 0.09 * wave + 0.3 * crest + (uEnergy - 0.15) * 0.14 * sin(r * 7.0 - uTime * 9.0), sin(a) * r);
    light = (0.2 + 0.4 * smoothstep(0.1, 1.0, wave) + 1.6 * crest) * smoothstep(5.8, 2.4, r) * uStations; vHeat = 0.15 + 0.6 * crest; size = 0.012;
  }
  p *= 1.0 + uOpen * 0.5 * aDice.w + (1.0 - uBoot) * (0.5 + aDice.w);
  gl_Position = uView * vec4(p, 1.0);
  float wide = size * uLens / max(gl_Position.w, 0.2) * 2.6, px = clamp(wide, 1.6, uMost);
  gl_PointSize = px;
  vA = min(1.0, wide * wide / (px * px)) * light * uMore * mix(0.4, 1.0, uStations) * (0.75 + 0.25 * sin(uClock * (1.0 + 3.0 * aDice.w) + aDice.z * 50.0)) * uBoot * nearby(gl_Position.w) * uDim;
}`, `${HIGH}${HEAT}varying float vA; varying float vHeat;
void main() {
  vec2 d = gl_PointCoord - 0.5; float r = max(0.0, 1.0 - 4.0 * dot(d, d));
  gl_FragColor = vec4(ember(vHeat), vA * r * r);
}`],

  // Discharges from the heart to the armour. A bolt strikes somewhere else every time and burns out at once.
  bolts: [`${WORLD}${ACROSS}
attribute vec3 aIs; varying float vD; varying float vA;
float dice(float n) { return fract(sin(n * 78.233) * 437.5453); }
vec3 at(float t, float id) {
  float a = dice(id) * 6.283, y = dice(id + 0.37) * 1.7 - 0.85, r = sqrt(1.0 - y * y), jag = sin(t * 3.14159) * 0.13;
  vec3 to = vec3(cos(a) * r, y, sin(a) * r), side = normalize(cross(to, vec3(0.31, 0.83, 0.46)));
  float k = floor(t * 14.0 + 0.5), n = floor(uClock * 24.0);
  return to * (0.2 + 0.88 * t) + side * jag * (dice(k + id * 3.0 + n) * 2.0 - 1.0) + cross(side, to) * jag * (dice(k * 1.7 + id * 5.0 + n) * 2.0 - 1.0);
}
void main() {
  float run = uClock * (0.55 + 0.13 * aIs.z) + aIs.z * 0.37, id = floor(run) + aIs.z * 17.0, t = fract(run);
  vec3 u = at(aIs.x, id);
  vec4 p = uView * vec4(u, 1.0), q = uView * vec4(at(aIs.x + 1.0 / 14.0, id), 1.0);
  p.xy += aside(p, q) * aIs.y * max(0.006 * uLens / max(p.w, 0.3), 0.8) * 3.0 * 2.0 / uRes * p.w;
  gl_Position = p; vD = aIs.y;
  float strikes = step(dice(id + 0.71), 0.3 + uEnergy * 1.3);
  vA = strikes * smoothstep(0.28, 0.0, t) * (0.6 + 0.4 * dice(floor(uClock * 30.0) + aIs.z)) * (1.0 - 0.5 * aIs.x) * uBoot * (1.0 - uOpen) * smoothstep(0.2, 0.9, p.w) * uDim;
}`, `${HIGH}varying float vD; varying float vA;
void main() {
  float d = abs(vD);
  gl_FragColor = vec4(vec3(1.0, 0.6, 0.22) * (1.0 - d) * (1.0 - d) * 0.5 + vec3(1.0, 0.92, 0.75) * smoothstep(0.3, 0.08, d), vA);
}`],

  // From here on pictures instead of things: smaller and smaller, and back up again. That is the glow.
  shrink: [PLANE, `${HIGH}varying vec2 vAt; uniform sampler2D uFrom; uniform vec2 uStep; uniform vec2 uPart;
void main() {
  vec2 at = vAt * uPart, s = uStep;
  gl_FragColor = (texture2D(uFrom, at + s) + texture2D(uFrom, at - s) + texture2D(uFrom, at + vec2(s.x, -s.y)) + texture2D(uFrom, at + vec2(-s.x, s.y))) * 0.25;
}`],
  grow: [PLANE, `${HIGH}varying vec2 vAt; uniform sampler2D uFrom; uniform vec2 uStep; uniform float uGain;
void main() {
  vec2 s = uStep;
  vec4 c = texture2D(uFrom, vAt + vec2(s.x * 2.0, 0.0)) + texture2D(uFrom, vAt - vec2(s.x * 2.0, 0.0)) + texture2D(uFrom, vAt + vec2(0.0, s.y * 2.0)) + texture2D(uFrom, vAt - vec2(0.0, s.y * 2.0));
  c += 2.0 * (texture2D(uFrom, vAt + s) + texture2D(uFrom, vAt - s) + texture2D(uFrom, vAt + vec2(s.x, -s.y)) + texture2D(uFrom, vAt + vec2(-s.x, s.y)));
  gl_FragColor = c * uGain / 12.0;
}`],
  // The picture and its glow together on the screen. A grain finer than one shade keeps dark gradients free of steps.
  show: [PLANE, `${SHOW}
void main() {
  vec3 c = texture2D(uFrom, vAt * uPart).rgb + texture2D(uGlow, vAt).rgb * uGain;
  gl_FragColor = vec4(finish(c), 1.0);
}`],
  // The same in flight: light is drawn towards the edge and falls apart into its colours.
  warp: [PLANE, `${SHOW}uniform float uWarp;
void main() {
  vec2 off = (vAt - uMiddle) * uWarp;
  vec3 a = texture2D(uFrom, vAt * uPart).rgb, b = texture2D(uFrom, (vAt - off * 0.35) * uPart).rgb;
  vec3 d = texture2D(uFrom, (vAt - off * 0.7) * uPart).rgb, e = texture2D(uFrom, (vAt - off) * uPart).rgb;
  vec3 c = a * vec3(0.3, 0.5, 0.9) + b * vec3(0.35, 0.4, 0.3) + d * vec3(0.35, 0.25, 0.1) + e * vec3(0.35, 0.1, 0.0);
  gl_FragColor = vec4(finish(c * 1.15 + texture2D(uGlow, vAt).rgb * uGain), 1.0);
}`],
};

// What a device is given at most. It starts by its data; from there STEPS adapt it to how fast it really is.
const TIERS = [
  { name: "sparsam", dpr: 1, threads: 260, segments: 3, skin: 1500, cells: 110, windings: 110, dust: 120, plates: 5, motes: 2500, bolts: 3, restMs: 40 },
  { name: "mittel", dpr: 1.35, threads: 450, segments: 5, skin: 3500, cells: 180, windings: 230, dust: 220, plates: 7, motes: 7000, bolts: 5, restMs: 32 },
  { name: "voll", dpr: 2, threads: 1100, segments: 7, skin: 8000, cells: 280, windings: 440, dust: 400, plates: 9, motes: 16000, bolts: 7, restMs: 30 },
];
// How sharp the world is painted, how much of everything, and how sharp the screen itself is. The first two cost
// nothing to change: a smaller part of the same texture is painted.
const STEPS = [[1, 1, 1], [0.86, 1, 1], [0.74, 0.85, 1], [0.63, 0.7, 0.75], [0.54, 0.55, 0.75], [0.46, 0.4, 0.6]];
const SMOOTH_S = 0.0215; // A picture that takes longer missed its turn (screens show 50 a second or more).
const RETRY_S = 25; // This long without trouble, and the next better step gets a chance.
const GLOW_LEVELS = 4;
const HOUSE_AT = stationAt(STATIONS.indexOf("loxone")).pos;
const STATIONS_AT = new Float32Array(STATIONS.flatMap((_, i) => stationAt(i).pos));
const TIER_KEY = "jarvis.scene.3";
const TIER_AGE_MS = 7 * 86400 * 1000; // Then a remembered device may prove itself again.
const STILL_AFTER_MS = 20000; // On a weak device a page nobody touches gets a still background.
const EASE_AFTER_MS = 180000; // A tablet on the wall that nobody touched for minutes draws half as often and stays cool.
const BEAT_S = 6.5; // The heart beats by itself this often.
const BOOT_S = 2.4;
const CHANGE_S = 16; // At rest he becomes something else for a moment this often.

const TEMPO_REST = 0.42;
const TEMPO_ACTIVE = 0.95;
const IDLE_ENERGY = 0.15;
// Energy per phase: enough to see that Jarvis is listening, thinking or speaking without turning hectic.
const RESTING = { attention: 0.3, listening: 0.45, collecting: 0.45, followup: 0.32, thinking: 0.36, speaking: 0.5 };
const FLIGHT_S = 1.15;
export const LANDING_MS = 620; // From here on the page may appear: the camera is only settling.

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
    this.tint = this.tintTo = document.documentElement.dataset.persona === "friday" ? 1 : 0;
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
    this.frames = this.sum = this.slow = 0;
    this.clock = 0;
    this.form = [0, 0];
    this.boot = still.matches ? 1 : 0;
    this.pulse = { t: 9, force: 0 };
    this.step = 0;
    this.good = 0;
    this.trials = [];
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
      if (kept && TIERS[kept.tier] && Date.now() - kept.at < TIER_AGE_MS) {
        this.step = STEPS[kept.step] ? kept.step : 0;
        return kept.tier;
      }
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

  remember() {
    try {
      localStorage.setItem(TIER_KEY, JSON.stringify({ tier: this.tier, step: this.step, at: Date.now() }));
    } catch {
      // Then it is found out again next time.
    }
  }

  setStep(step) {
    this.step = step;
    this.good = 0;
    this.resize();
    if (!this.gl || !this.pose) return;
    this.aim(0);
    this.draw(); // A canvas of another size is empty until it is painted.
  }

  lower() {
    // Drawing less only helps when drawing is what takes long. A tablet that saves power and shows 30 pictures at
    // most would otherwise lose its beauty for nothing.
    this.trials.push(this.avg);
    if (this.trials.length === 4 && this.trials[3] > this.trials[0] * 0.9) {
      this.capped = true;
      if (this.tier !== this.trialFrom.tier) {
        this.tier = this.trialFrom.tier;
        this.applyTier();
      }
      this.setStep(this.trialFrom.step);
      this.remember();
      return;
    }
    if (this.trials.length === 1) this.trialFrom = { tier: this.tier, step: this.step };
    if (this.step < STEPS.length - 1) {
      this.setStep(this.step + 1);
    } else if (this.tier > 0) {
      this.tier--;
      this.step = 2;
      this.applyTier();
    } else return;
    this.remember();
  }

  watch(raw, throttled) {
    // Only what runs freely says something, and one long pause (a page being built) is not a slow device.
    if (throttled || this.capped || raw <= 0 || raw > 0.12) return;
    this.sum += raw;
    this.good += raw;
    if (raw > SMOOTH_S) this.slow++;
    if (++this.frames < 30) return;
    this.avg = this.sum / this.frames;
    const often = this.slow > 8; // A hiccup now and then is the browser and not the picture.
    this.frames = this.sum = this.slow = 0;
    if (often) this.lower();
    else {
      this.trials = [];
      if (this.step > 0 && this.good > RETRY_S && !this.retried) {
        this.retried = true; // Once per visit: whoever swings back and forth between two steps is seen doing it.
        this.setStep(this.step - 1);
        this.remember();
      }
    }
  }

  // ------------------------------------------------------------------ setting up
  initGl() {
    const gl = this.canvas.getContext("webgl", { antialias: false, alpha: false, depth: false, powerPreference: this.tier === 2 ? "high-performance" : "default" });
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
      this.layers = null;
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
    const { points, nerves } = mind(t.skin, t.cells, 3, t.windings);
    put("skin", points, 5);
    put("nerves", nerves, 9);
    put("wires", wires(), 5);
    put("threads", threads(t.threads, t.segments), 14);
    put("strokes", strokes(), 9);
    put("dust", dust(t.dust), 4);
    put("glow", new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), 2);
    put("plates", plates(t.plates), 8);
    put("dials", dials(this.tier ? 96 : 56), 14);
    put("motes", motes(t.motes), 5);
    put("bolts", bolts(t.bolts, 14), 3);
    this.setRooms(this.rooms);
  }

  // Without WebGL the same world is drawn with the 2D canvas, only sparser.
  initFlat() {
    this.flat = this.canvas.getContext("2d");
    if (!this.flat) return;
    this.tier = 0;
    const { points, nerves } = mind(500, 50, 2, 70);
    this.figures = { points, nerves, wires: wires(), lines: outlines() };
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
    const [sharp, , screen] = STEPS[this.step];
    this.dpr = Math.min(window.devicePixelRatio || 1, this.dprCap) * (this.gl ? screen : 1);
    const W = Math.max(1, Math.round(w * this.dpr)), H = Math.max(1, Math.round(h * this.dpr));
    if (this.canvas.width !== W || this.canvas.height !== H) {
      this.canvas.width = W;
      this.canvas.height = H;
    }
    this.px = (this.dpr / screen) * sharp;
    if (this.gl) this.makeLayers(W, H);
  }

  // The texture the world is painted into, and the ever smaller ones for its glow.
  makeLayers(W, H) {
    const gl = this.gl;
    if (this.layers && this.layers[0].w === W && this.layers[0].h === H) return;
    for (const l of this.layers || []) {
      gl.deleteTexture(l.tex);
      gl.deleteFramebuffer(l.fb);
    }
    const short = Math.min(W, H);
    this.layers = [];
    for (let i = 0; i <= GLOW_LEVELS; i++) {
      // The glow is the same size on every screen: its first texture is 270 points high.
      const k = i ? Math.min(1, (270 / short) * 0.5 ** (i - 1)) : 1;
      const w = Math.max(2, Math.round(W * k)), h = Math.max(2, Math.round(H * k));
      const tex = gl.createTexture(), fb = gl.createFramebuffer();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const key of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, key, gl.LINEAR);
      for (const key of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, key, gl.CLAMP_TO_EDGE);
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      this.layers.push({ tex, fb, w, h });
    }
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
    this.beat(0.8);
    if (this.time > 4000) this.time = 40; // A wall tablet runs for months, and large numbers make motion jerk.
    if (to === "map" && from.kind === "station") this.orbit.yaw = stationAt(from.index).yaw + 0.35;
    if (!this.pose || still.matches) this.pose = this.wanted();
    else this.flight = { from: { ...this.pose, at: [...this.pose.at] }, t: 0, through: from.kind === "station" && this.place.kind === "station" };
    this.kick();
  }

  setPhase(phase) {
    const news = phase !== this.phase;
    this.phase = phase;
    if (news && phase !== "idle") this.beat(1);
    this.energyTarget = RESTING[phase] ?? IDLE_ENERGY;
    this.kick(news); // The house reports its state every few seconds; that wakes nobody.
  }

  // What the mind looks like: a whirl while he listens, arms of light while he speaks, a brain while he thinks. At rest
  // he is mostly a brain and tries out the others.
  shape() {
    if (still.matches) return [0, 0];
    if (this.phase === "speaking") return [0, 0.8];
    if (this.phase === "thinking") return [0, 0];
    if (this.phase !== "idle") return [0.85, 0];
    const at = this.clock % (CHANGE_S * 2), now = at % CHANGE_S > CHANGE_S - 4.5 ? 1 : 0;
    return at < CHANGE_S ? [now, 0] : [0, now * 0.8];
  }

  // A wave from the heart through the armour, the rings and the sea below.
  beat(force) {
    if (!still.matches) this.pulse = { t: 0, force };
  }

  level(value) {
    this.energyTarget = Math.max(this.energyTarget, Math.min(0.9, value * 1.2));
    this.kick();
  }

  // Jarvis is made of warm light, Friday of green. The change runs through the whole picture like a wave of light.
  persona(key) {
    const to = key === "friday" ? 1 : 0;
    if (to === this.tintTo) return;
    this.tintTo = to;
    if (still.matches) this.tint = to;
    this.beat(1);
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
      return { at: [0, 0, 0], yaw: o.yaw, pitch: o.pitch, d: far * o.zoom, sx: 0, sy: w > h ? 0.08 : 0.05, stations: 1, dim: 1 };
    }
    if (p.kind === "station") {
      const s = stationAt(p.index);
      const wide = w > 900;
      return { at: s.pos, yaw: s.yaw + 0.42, pitch: 0.16, d: wide ? 2.1 : 2.5, sx: wide ? 0.5 : 0.3, sy: wide ? -0.02 : 0.3, stations: 1, dim: 0.62 };
    }
    return { at: [0, 0, 0], yaw: this.pose ? this.pose.home ?? 0.2 : 0.2, pitch: 0.3, d: Math.sqrt((1.5 * lens / Math.max(p.r, 1)) ** 2 + 1), sx: (2 * p.x) / w - 1, sy: 1 - (2 * p.y) / h, stations: 0, dim: p.alpha };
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
      return { at: from.at.map((v, i) => mix(v, goal.at[i], k)), yaw: mix(start, yaw, k), ...Object.fromEntries(["pitch", "d", "sx", "sy", "stations", "dim"].map((key) => [key, mix(from[key], goal[key], k)])) };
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
      this.pose.open = f.through ? arc : 0; // He makes way.
      this.pose.warp = arc * Math.min(1, this.streakLength || 0);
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
    // The camera breathes, and at the very start it comes in from afar.
    const sway = still.matches ? 0 : 1, late = (1 - this.boot) ** 3;
    const yaw = q.yaw + sway * 0.035 * Math.sin(this.clock * 0.31) - late * 1.4, pitch = q.pitch + sway * 0.03 * Math.sin(this.clock * 0.23) + late * 0.5, d = q.d * (1 + late * 0.9);
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const back = [sy * cp, sp, cy * cp], right = [cy, 0, -sy], up = [-sy * sp, cp, -cy * sp];
    const eye = q.at.map((v, i) => v + back[i] * d);
    const v = eye.map((x, i) => (dt > 0 ? (x - this.eye[i]) / dt : 0));
    const fast = Math.hypot(...v), pull = fast > 1.5 ? Math.min(0.05, 0.6 / fast) : 0;
    this.streak = v.map((x) => -x * pull);
    this.streakLength = fast * 0.25;
    this.eye = eye;
    this.lens = lens * this.px;
    const fx = (2 * lens) / w, fy = (2 * lens) / h, m = this.view;
    const dot = (a) => a[0] * eye[0] + a[1] * eye[1] + a[2] * eye[2];
    for (let i = 0; i < 3; i++) {
      m[i * 4] = right[i] * fx - back[i] * q.sx;
      m[i * 4 + 1] = up[i] * fy - back[i] * q.sy;
      m[i * 4 + 2] = 0; // No depth buffer: everything is light, nothing hides anything.
      m[i * 4 + 3] = -back[i];
    }
    m[12] = -dot(right) * fx + dot(back) * q.sx;
    m[13] = -dot(up) * fy + dot(back) * q.sy;
    m[14] = 0;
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
    const resting = this.calm && !moving && this.boot >= 1 && this.phase === "idle" && Math.abs(this.energy - IDLE_ENERGY) < 0.03; // Sway and change go on while he rests.
    const t = TIERS[this.tier];
    // In his room every picture counts. Behind a page, or when nobody has been there for minutes, half of them do.
    const eased = resting && (this.place.kind !== "map" || now - this.touched > EASE_AFTER_MS);
    if (eased && now - this.last < t.restMs - 6) {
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
    this.clock = (this.clock + dt) % 600;
    this.boot = Math.min(1, this.boot + dt / BOOT_S);
    this.pulse.t += dt;
    const goal = this.shape();
    this.form = this.form.map((v, i) => v + clamp(goal[i] - v, -dt * 0.75, dt * 0.75));
    if (this.pulse.t > BEAT_S) this.beat(0.45);
    this.rot = (this.rot + dt * tempo * (0.24 + this.energy * 0.3)) % (Math.PI * 2);
    this.energy += (this.energyTarget - this.energy) * (1 - Math.exp(-dt * (this.energyTarget > this.energy ? 13 : 4))); // A voice jumps in and rings out.
    this.energyTarget += ((RESTING[this.phase] ?? IDLE_ENERGY) - this.energyTarget) * (1 - Math.exp(-dt * 1.8));
    this.tint += clamp(this.tintTo - this.tint, -dt * 0.9, dt * 0.9);
    this.calm = this.settled(this.move(dt));
    if (this.mode === "gl") this.draw();
    else this.drawFlat();
    if (this.onframe) this.onframe();
    this.watch(raw, eased || this.wasEased || this.boot < 0.3);
    this.wasEased = eased;
  }

  // ------------------------------------------------------------------ drawing
  draw() {
    const gl = this.gl, q = this.pose, [sharp, share, screen] = STEPS[this.step], [world, ...glow] = this.layers;
    const W = Math.max(1, Math.round((world.w * sharp) / screen)), H = Math.max(1, Math.round((world.h * sharp) / screen));
    const most = Math.min(this.most, 22 * this.px);
    const easeIn = this.boot * this.boot * (3 - 2 * this.boot), t = TIERS[this.tier];
    const pulse = { far: this.pulse.t * 1.9, force: this.pulse.force * Math.max(0, 1 - this.pulse.t / 2.6) };
    gl.bindFramebuffer(gl.FRAMEBUFFER, world.fb);
    gl.viewport(0, 0, W, H);
    gl.clearColor(0.012, 0.012, 0.014, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
    const use = (name, values = {}) => {
      const { p, u } = this.programs[name];
      gl.useProgram(p);
      for (const key in values) {
        const v = values[key];
        if (!u[key]) continue;
        if (typeof v === "number") gl.uniform1f(u[key], v);
        else if (v.length === 2) gl.uniform2f(u[key], v[0], v[1]);
        else if (v.length === 3) gl.uniform3f(u[key], v[0], v[1], v[2]);
        else if (v.length === 16) gl.uniformMatrix4fv(u[key], false, v);
      }
    };
    const run = (name, from, layout, mode, part = 1, chunk = 1) => {
      const { a } = this.programs[name], b = this.buffers[from];
      gl.bindBuffer(gl.ARRAY_BUFFER, b.id);
      let at = 0;
      for (const [key, n] of layout) {
        if (a[key] >= 0) {
          gl.enableVertexAttribArray(a[key]);
          gl.vertexAttribPointer(a[key], n, gl.FLOAT, false, b.stride, at);
        }
        at += n * 4;
      }
      gl.drawArrays(mode, 0, part < 1 ? Math.floor((b.count * part) / chunk) * chunk : b.count);
      for (const [key] of layout) if (a[key] >= 0) gl.disableVertexAttribArray(a[key]);
    };
    const all = {
      uView: this.view, uEye: this.eye, uRes: [W, H], uLens: this.lens, uTime: this.time, uClock: this.clock, uDim: q.dim, uEnergy: this.energy, uRot: this.rot,
      uForm: this.form, uStations: q.stations, uMost: most, uOpen: q.open || 0, uBoot: easeIn, uPulse: pulse.far, uForce: pulse.force,
    };
    const pass = (name, layout, mode, more, part, chunk, from = name) => {
      if (!this.buffers[from]?.count) return;
      use(name, more ? { ...all, ...more } : all);
      run(name, from, layout, mode, part, chunk);
    };
    const { u: motesAt } = this.programs.motes;
    pass("dust", [["aPos", 4]], gl.LINES, { uStreak: this.streak });
    if (q.d > 0.5) {
      pass("glow", [["aPos", 2]], gl.TRIANGLE_STRIP, { uSize: 1.75 });
      pass("heart", [["aPos", 2]], gl.TRIANGLE_STRIP, { uSize: 0.1 }, 1, 1, "glow");
    }
    use("motes");
    gl.uniform3fv(motesAt.uAt, STATIONS_AT);
    pass("motes", [["aDice", 4], ["aKind", 1]], gl.POINTS, { uMore: Math.min(1.6, (7000 / (t.motes * share)) ** 0.5) }, share);
    if (q.stations > 0.02) {
      const { p, u } = this.programs.strokes;
      pass("wires", [["aPos", 3], ["aAlong", 1], ["aSeed", 1]], gl.LINES);
      gl.useProgram(p);
      gl.uniform1fv(u.uState, this.states.map((v, i) => (i === this.hover ? 2 : v)));
      gl.uniform3fv(u.uAt, STATIONS_AT);
      pass("strokes", [["aFrom", 3], ["aTo", 3], ["aIs", 3]], gl.TRIANGLES);
      pass("rooms", [["aRoom", 3]], gl.POINTS, { uHome: HOUSE_AT });
    }
    pass("dials", [["aAt", 2], ["aOne", 4], ["aTwo", 4], ["aHome", 4]], gl.TRIANGLES);
    pass("nerves", [["aFrom", 3], ["aTo", 3], ["aIs", 3]], gl.TRIANGLES);
    pass("skin", [["aPos", 3], ["aIs", 2]], gl.POINTS, { uMore: Math.min(1.6, (3500 / (t.skin * share)) ** 0.5) }, share);
    // Many threads must not add up to a yellow patch.
    pass("threads", [["aAt", 2], ["aOne", 4], ["aTwo", 4], ["aThree", 4]], gl.TRIANGLES, { uShare: Math.min(0.32, 110 / (t.threads * share)) }, share, 6);
    pass("bolts", [["aIs", 3]], gl.TRIANGLES);
    pass("plates", [["aAt", 3], ["aOut", 3], ["aIs", 2]], gl.TRIANGLES);

    gl.disable(gl.BLEND);
    const plane = (name, values, from, to) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, to ? to.fb : null);
      gl.viewport(0, 0, to ? to.w : world.w, to ? to.h : world.h);
      gl.bindTexture(gl.TEXTURE_2D, from.tex);
      use(name, values);
      run(name, "glow", [["aPos", 2]], gl.TRIANGLE_STRIP);
    };
    const part = [W / world.w, H / world.h];
    let from = world;
    glow.forEach((to, i) => {
      plane("shrink", { uPart: i ? [1, 1] : part, uStep: i ? [0.5 / from.w, 0.5 / from.h] : [(0.25 / to.w) * part[0], (0.25 / to.h) * part[1]] }, from, to);
      from = to;
    });
    // Back up: every size adds its own ring of light to the next.
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    for (let i = glow.length - 1; i > 0; i--) plane("grow", { uStep: [0.5 / glow[i].w, 0.5 / glow[i].h], uGain: 0.8 }, glow[i], glow[i - 1]);
    gl.disable(gl.BLEND);
    const warp = this.step < 4 && q.warp > 0.03 ? q.warp * 0.16 : 0, name = warp ? "warp" : "show";
    const pr = this.programs[name];
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, glow[0].tex);
    gl.activeTexture(gl.TEXTURE0);
    gl.useProgram(pr.p);
    gl.uniform1i(pr.u.uGlow, 1);
    plane(name, { uPart: part, uGain: 0.34 + this.energy * 0.2, uWarp: warp, uTint: this.tint, uMiddle: [0.5 + q.sx / 2, 0.5 + q.sy / 2] }, world, null);
  }

  drawFlat() {
    const c = this.flat, { w, h } = this.css, q = this.pose, color = this.tintTo ? "47, 224, 138" : "255, 140, 40";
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
    c.strokeStyle = `rgba(${color}, ${0.22 * q.dim})`;
    if (q.stations > 0.1) lines(this.figures.wires, 5, (d, i) => this.project([d[i], d[i + 1], d[i + 2]]));
    // Of the six corners of a nerve the first knows both ends.
    c.beginPath();
    for (let i = 0, d = this.figures.nerves; i < d.length; i += 54) {
      const a = turned(d[i], d[i + 1], d[i + 2], this.rot), b = turned(d[i + 3], d[i + 4], d[i + 5], this.rot);
      if (a && b) c.moveTo(a.x, a.y), c.lineTo(b.x, b.y);
    }
    c.stroke();
    if (q.stations > 0.1) {
      c.strokeStyle = `rgba(${color}, ${0.7 * q.dim * q.stations})`;
      lines(this.figures.lines, 7, (d, i) => turned(d[i], d[i + 1], d[i + 2], this.time * 0.5 + d[i + 6] * 2.1, [d[i + 3], d[i + 4], d[i + 5]]));
    }
    c.fillStyle = `rgba(${color}, ${0.7 * q.dim})`;
    for (let i = 0, d = this.figures.points; i < d.length; i += 5) {
      const p = turned(d[i], d[i + 1], d[i + 2], this.rot);
      if (p) c.fillRect(p.x, p.y, 1.6, 1.6);
    }
  }
}
