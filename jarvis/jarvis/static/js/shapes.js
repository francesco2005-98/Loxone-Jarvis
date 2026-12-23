// The things in the world of scene.js as plain numbers. Everything is built once and then only turned on the GPU.

export const STATIONS = ["ai", "mics", "loxone", "agenda", "help", "live", "logs"];
const ORBIT = 2.7;

// Where a station floats: on a ring around the core, alternately above and below it.
export function stationAt(index) {
  const a = (index / STATIONS.length) * Math.PI * 2;
  return { yaw: a, pos: [Math.sin(a) * ORBIT, index % 2 ? -0.42 : 0.42, Math.cos(a) * ORBIT] };
}

const circle = (n, r, put) => {
  const pts = [];
  for (let i = 0; i <= n; i++) pts.push(put(Math.cos((i / n) * Math.PI * 2) * r, Math.sin((i / n) * Math.PI * 2) * r));
  return pts;
};

// Every figure is a list of poly-lines inside a ball of radius one.
const FIGURES = {
  // A crystal inside a crystal.
  ai() {
    const t = (1 + Math.sqrt(5)) / 2;
    const v = [];
    for (const a of [-1, 1]) for (const b of [-t, t]) v.push([0, a, b], [a, b, 0], [b, 0, a]);
    const len = Math.hypot(1, t);
    const out = [];
    for (const size of [1, 0.5]) {
      const p = v.map(([x, y, z]) => (size === 1 ? [x / len, y / len, z / len] : [(z / len) * size, (x / len) * size, (y / len) * size]));
      for (let i = 0; i < 12; i++) for (let j = i + 1; j < 12; j++) {
        if (Math.hypot(v[i][0] - v[j][0], v[i][1] - v[j][1], v[i][2] - v[j][2]) < 2.01) out.push([p[i], p[j]]);
      }
    }
    return out;
  },
  // A microphone and the waves that reach it.
  mics() {
    const out = [];
    for (let k = 0; k < 4; k++) {
      const a = (k / 4) * Math.PI;
      const side = [];
      for (let i = 0; i <= 20; i++) {
        const b = (i / 20) * Math.PI * 2;
        const y = Math.sin(b) * 0.24 + Math.sign(Math.sin(b)) * 0.2 + 0.18;
        side.push([Math.cos(a) * Math.cos(b) * 0.24, y, Math.sin(a) * Math.cos(b) * 0.24]);
      }
      out.push(side);
    }
    for (const y of [0.02, 0.18, 0.34]) out.push(circle(20, 0.24, (x, z) => [x, y, z]));
    out.push([[0, -0.26, 0], [0, -0.7, 0]], circle(20, 0.28, (x, z) => [x, -0.7, z]));
    for (const r of [0.56, 0.78, 1]) for (const from of [-0.7, Math.PI - 0.7]) {
      const arc = [];
      for (let i = 0; i <= 14; i++) arc.push([Math.cos(from + i * 0.1) * r, 0.18 + Math.sin(from + i * 0.1) * r * 0.8, 0]);
      out.push(arc);
    }
    return out;
  },
  // The house.
  loxone() {
    const a = 0.62, low = -0.62, top = 0.16, ridge = 0.72;
    const floor = (y) => [[-a, y, -a], [a, y, -a], [a, y, a], [-a, y, a], [-a, y, -a]];
    const out = [floor(low), floor(top), floor((low + top) / 2)];
    for (const x of [-a, a]) for (const z of [-a, a]) out.push([[x, low, z], [x, top, z]]);
    for (const z of [-a, a]) out.push([[-a - 0.12, top - 0.1, z], [0, ridge, z], [a + 0.12, top - 0.1, z]]);
    out.push([[0, ridge, -a], [0, ridge, a]], [[-0.14, low, a], [-0.14, -0.26, a], [0.14, -0.26, a], [0.14, low, a]]);
    for (const x of [-0.4, 0.22]) out.push([[x, -0.14, a], [x + 0.2, -0.14, a], [x + 0.2, 0.06, a], [x, 0.06, a], [x, -0.14, a]]);
    return out;
  },
  // A clock inside its own orbit.
  agenda() {
    const out = [circle(48, 0.86, (x, y) => [x, y, 0]), circle(48, 1, (x, y) => [x, y * 0.3, y * 0.95])];
    for (let i = 0; i < 12; i++) {
      const c = Math.cos((i * Math.PI) / 6), s = Math.sin((i * Math.PI) / 6), r = i % 3 ? 0.76 : 0.66;
      out.push([[c * r, s * r, 0], [c * 0.86, s * 0.86, 0]]);
    }
    out.push([[0, 0, 0], [0, 0.6, 0]], [[0, 0, 0], [0.36, 0.2, 0]]);
    return out;
  },
  // Words winding up: two strands and their rungs.
  help() {
    const at = (k, side) => {
      const a = k * 0.42 + (side ? Math.PI : 0);
      return [Math.cos(a) * 0.46, -0.95 + k * 0.0594, Math.sin(a) * 0.46];
    };
    const out = [[], []];
    for (let k = 0; k <= 32; k++) {
      out[0].push(at(k, 0));
      out[1].push(at(k, 1));
      if (k % 2 === 0) out.push([at(k, 0), at(k, 1)]);
    }
    return out;
  },
  // A small Jarvis.
  live() {
    const out = [];
    for (const lat of [-0.9, -0.45, 0, 0.45, 0.9]) out.push(circle(28, Math.cos(lat) * 0.72, (x, z) => [x, Math.sin(lat) * 0.72, z]));
    for (let m = 0; m < 5; m++) {
      const a = (m / 5) * Math.PI;
      out.push(circle(28, 0.72, (x, y) => [x * Math.cos(a), y, x * Math.sin(a)]));
    }
    out.push(circle(48, 1, (x, z) => [x, x * 0.3, z]));
    return out;
  },
  // Every sentence a bar, in a ring.
  logs() {
    const out = [circle(36, 0.82, (x, z) => [x, -0.6, z])];
    for (let i = 0; i < 18; i++) {
      const a = (i / 18) * Math.PI * 2, c = Math.cos(a) * 0.82, s = Math.sin(a) * 0.82;
      const tall = 0.25 + 0.95 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.6));
      const w = 0.06;
      out.push([[c - s * w, -0.6, s + c * w], [c - s * w, tall - 0.6, s + c * w], [c + s * w, tall - 0.6, s - c * w], [c + s * w, -0.6, s - c * w]]);
    }
    return out;
  },
};

const SIZE = 0.35;

// Only the edges, for drawing without WebGL: local xyz, centre xyz, station number.
export function outlines() {
  const lines = [];
  STATIONS.forEach((id, index) => {
    const { pos } = stationAt(index);
    for (const path of FIGURES[id]()) for (let i = 1; i < path.length; i++) for (const p of [path[i - 1], path[i]]) lines.push(p[0] * SIZE, p[1] * SIZE, p[2] * SIZE, ...pos, index);
  });
  return new Float32Array(lines);
}

// ------------------------------------------------------------------ solid things
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = (a) => {
  const l = Math.hypot(...a) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
};

// Triangles as xyz, normal, station number, own light (0 metal, 1 glowing).
class Solid {
  constructor(index, size) {
    this.out = [];
    this.index = index;
    this.size = size;
  }

  put(p, n, glow) {
    this.out.push(p[0] * this.size, p[1] * this.size, p[2] * this.size, ...n, this.index, glow);
  }

  face(points, glow, normals) {
    const n = unit(cross(sub(points[1], points[0]), sub(points[2], points[0])));
    for (let i = 2; i < points.length; i++) for (const k of [0, i - 1, i]) this.put(points[k], normals ? normals[k] : n, glow);
  }

  // A square bar from a to b: every edge of a figure becomes metal.
  beam(a, b, width, glow) {
    const along = unit(sub(b, a));
    const side = unit(cross(along, Math.abs(along[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0])), up = cross(side, along);
    const corner = (p, k) => p.map((v, d) => v + (side[d] * [1, -1, -1, 1][k] + up[d] * [1, 1, -1, -1][k]) * width);
    for (let k = 0; k < 4; k++) this.face([corner(a, k), corner(b, k), corner(b, (k + 1) % 4), corner(a, (k + 1) % 4)].reverse(), glow);
  }

  box([x0, y0, z0], [x1, y1, z1], glow, turn = 0) {
    const c = Math.cos(turn), s = Math.sin(turn);
    const p = (x, y, z) => [c * x + s * z, y, -s * x + c * z];
    this.face([p(x0, y0, z1), p(x1, y0, z1), p(x1, y1, z1), p(x0, y1, z1)], glow);
    this.face([p(x1, y0, z0), p(x0, y0, z0), p(x0, y1, z0), p(x1, y1, z0)], glow);
    this.face([p(x1, y0, z1), p(x1, y0, z0), p(x1, y1, z0), p(x1, y1, z1)], glow);
    this.face([p(x0, y0, z0), p(x0, y0, z1), p(x0, y1, z1), p(x0, y1, z0)], glow);
    this.face([p(x0, y1, z1), p(x1, y1, z1), p(x1, y1, z0), p(x0, y1, z0)], glow);
  }

  // A turned body: [radius, height, glow] from the bottom to the top.
  lathe(profile, n) {
    for (let i = 1; i < profile.length; i++) {
      const [r0, y0, glow] = profile[i - 1], [r1, y1] = profile[i];
      const slope = unit([y1 - y0, r0 - r1, 0]);
      for (let k = 0; k < n; k++) {
        const a = (k / n) * Math.PI * 2, b = ((k + 1) / n) * Math.PI * 2;
        const at = (t, r, y) => [Math.sin(t) * r, y, Math.cos(t) * r], n3 = (t) => [Math.sin(t) * slope[0], slope[1], Math.cos(t) * slope[0]];
        this.face([at(a, r0, y0), at(b, r0, y0), at(b, r1, y1), at(a, r1, y1)], glow || 0, [n3(a), n3(b), n3(b), n3(a)]);
      }
    }
  }
}

const ball = (r, y, n, glow) => Array.from({ length: n + 1 }, (_, i) => [Math.max(0.001, Math.sin((i / n) * Math.PI) * r), y - Math.cos((i / n) * Math.PI) * r, glow]);

// What fills the figures out. The edges come on top as bars.
const BODIES = {
  ai(s) {
    s.lathe(ball(0.3, 0, 3, 0.9), 5);
  },
  mics(s, n) {
    s.lathe([[0.001, -0.14, 0], [0.17, -0.09, 0], [0.22, 0, 0], [0.22, 0.12, 0.8], [0.22, 0.17, 0], [0.22, 0.36, 0], [0.17, 0.46, 0], [0.001, 0.52, 0]], n);
    s.lathe([[0.035, -0.7, 0], [0.035, -0.12, 0]], 6);
  },
  loxone(s) {
    s.box([-0.59, -0.62, -0.59], [0.59, 0.14, 0.59], 0);
    s.box([-0.13, -0.6, 0.55], [0.13, -0.27, 0.61], 0.35);
    for (const x of [-0.4, 0.22]) for (const turn of [0, Math.PI]) s.box([x, -0.14, 0.55], [x + 0.18, 0.05, 0.61], 1, turn);
    for (const turn of [Math.PI / 2, -Math.PI / 2]) for (const x of [-0.42, -0.09, 0.24]) s.box([x, -0.14, 0.55], [x + 0.18, 0.05, 0.61], x < 0 ? 1 : 0.1, turn);
    for (const side of [-1, 1]) s.face([[side * 0.72, 0.06, -0.66], [side * 0.72, 0.06, 0.66], [0, 0.7, 0.66], [0, 0.7, -0.66]].slice()[side > 0 ? "reverse" : "slice"](), 0);
    for (const z of [-0.6, 0.6]) s.face([[-0.6, 0.12, z], [0.6, 0.12, z], [0, 0.68, z]][z > 0 ? "slice" : "reverse"](), 0);
  },
  agenda(s, n) {
    const start = s.out.length;
    s.lathe([[0.001, -0.05, 0], [0.84, -0.05, 0], [0.86, 0, 0], [0.84, 0.05, 0], [0.001, 0.05, 0]], n * 2);
    for (let i = start; i < s.out.length; i += 8) for (const k of [0, 3]) [s.out[i + k + 1], s.out[i + k + 2]] = [-s.out[i + k + 2], s.out[i + k + 1]]; // Upright.
  },
  help(s) {
    for (let k = 0; k <= 32; k += 4) s.box([-0.09, -0.99 + k * 0.0594, -0.09], [0.09, -0.91 + k * 0.0594, 0.09], 0.7, k * 0.42);
  },
  live(s, n) {
    s.lathe(ball(0.66, 0, 10, 0), n);
    s.lathe([[0.665, -0.05, 1], [0.665, 0.05, 1]], n);
  },
  logs(s) {
    for (let i = 0; i < 18; i++) {
      const a = (i / 18) * Math.PI * 2, tall = 0.25 + 0.95 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.6));
      s.box([-0.07, -0.6, 0.72], [0.07, tall - 0.66, 0.9], 0, a);
      s.box([-0.07, tall - 0.66, 0.72], [0.07, tall - 0.6, 0.9], 1, a);
    }
  },
};

export function solids(round) {
  let out = [];
  STATIONS.forEach((id, index) => {
    const s = new Solid(index, SIZE);
    BODIES[id](s, round);
    if (id !== "logs") for (const path of FIGURES[id]()) for (let i = 1; i < path.length; i++) s.beam(path[i - 1], path[i], id === "ai" ? 0.022 : 0.013, 0.32);
    // What it stands on.
    s.lathe([[0.55, -1.34, 0], [0.98, -1.26, 0], [1.02, -1.2, 0.9], [1.02, -1.17, 0], [0.9, -1.12, 0], [0.7, -1.12, 0.75], [0.66, -1.12, 0], [0.001, -1.1, 0]], round);
    out = out.concat(s.out);
  });
  return new Float32Array(out);
}

// The armour of the core: single plates with thickness, some left out so that one can look inside.
// Direction xyz, middle of the plate xyz, place on the plate (0..1, 0..1), chance number, 0 outside / 1 inside / 2 edge outside / 3 edge inside.
export function armour(rows, fine) {
  const out = [];
  const at = (lon, lat) => [Math.sin(lon) * Math.cos(lat), Math.sin(lat), Math.cos(lon) * Math.cos(lat)];
  let count = 0;
  for (let row = 0; row < rows; row++) {
    const low = (row / rows - 0.5) * Math.PI, high = ((row + 1) / rows - 0.5) * Math.PI, mid = (low + high) / 2;
    const cols = Math.max(4, Math.round((Math.cos(mid) * Math.PI * 2) / ((high - low) * 1.45)));
    for (let col = 0; col < cols; col++) {
      count++;
      const chance = (Math.sin(count * 127.1) * 43758.5453) % 1, luck = Math.abs(chance);
      if (luck > 0.86 && Math.abs(mid) < 1.1) continue;
      const shift = (row % 2) * 0.5, gap = 0.014;
      const lon = (u) => ((col + shift + u) / cols) * Math.PI * 2 + (u < 0.5 ? gap : -gap) / Math.cos(mid) * Math.abs(1 - 2 * u);
      const lat = (v) => low + v * (high - low) + gap * (1 - 2 * v);
      const middle = at(lon(0.5), mid);
      const put = (u, v, kind) => out.push(...at(lon(u), lat(v)), ...middle, u, v, luck, kind);
      const nu = fine + 1, nv = fine;
      for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
        const [a, b, c, d] = [i / nu, (i + 1) / nu, j / nv, (j + 1) / nv];
        for (const [u, v] of [[a, c], [b, c], [b, d], [a, c], [b, d], [a, d]]) put(u, v, 0);
      }
      const rim = [];
      for (let i = 0; i < nu; i++) rim.push([i / nu, 0]);
      for (let j = 0; j < nv; j++) rim.push([1, j / nv]);
      for (let i = nu; i > 0; i--) rim.push([i / nu, 1]);
      for (let j = nv; j > 0; j--) rim.push([0, j / nv]);
      rim.forEach(([u, v], k) => {
        const [x, y] = rim[(k + 1) % rim.length];
        for (const [a, b, kind] of [[u, v, 2], [u, v, 3], [x, y, 3], [u, v, 2], [x, y, 3], [x, y, 2]]) put(a, b, kind);
      });
    }
  }
  return new Float32Array(out);
}

export function globe(n) {
  const out = [];
  const at = (i, j) => {
    const lat = (j / n - 0.5) * Math.PI, lon = (i / (n * 2)) * Math.PI * 2;
    return [Math.sin(lon) * Math.cos(lat), Math.sin(lat), Math.cos(lon) * Math.cos(lat)];
  };
  for (let i = 0; i < n * 2; i++) for (let j = 0; j < n; j++) for (const [a, b] of [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]]) out.push(...at(i + a, j + b));
  return new Float32Array(out);
}

// The heavy rings around the core, built from blocks: xyz, normal, [tilt x, tilt z, speed, own light].
export function bands(parts) {
  const out = [];
  for (const [radius, half, thick, tx, tz, speed, skip] of [[1.2, 0.034, 0.02, 0.5, 0.25, 0.22, 9], [1.36, 0.024, 0.02, -0.42, 0.55, -0.16, 6], [1.54, 0.042, 0.016, 1.35, 0.1, 0.12, 12]]) {
    const n = Math.round((parts * radius) / 12) * 12;
    for (let i = 0; i < n; i++) {
      const tooth = i % skip === 0, gap = tooth ? 0.12 : 0, h = tooth ? half * 1.7 : half, glow = tooth ? 1 : 0;
      const a = ((i + gap) / n) * Math.PI * 2, b = ((i + 1 - gap) / n) * Math.PI * 2;
      const p = (t, r, y) => [Math.cos(t) * r, y, Math.sin(t) * r];
      const put = (points, normal) => {
        for (const k of [0, 1, 2, 0, 2, 3]) out.push(...points[k], ...normal(k), tx, tz, speed, glow);
      };
      const inner = radius - thick, outer = radius + thick;
      const way = (k, sign) => p(k === 0 || k === 3 ? a : b, sign, 0);
      put([p(a, outer, -h), p(b, outer, -h), p(b, outer, h), p(a, outer, h)], (k) => way(k, 1));
      put([p(a, inner, -h), p(b, inner, -h), p(b, inner, h), p(a, inner, h)], (k) => way(k, -1));
      put([p(a, inner, h), p(b, inner, h), p(b, outer, h), p(a, outer, h)], () => [0, 1, 0]);
      put([p(a, inner, -h), p(b, inner, -h), p(b, outer, -h), p(a, outer, -h)], () => [0, -1, 0]);
    }
  }
  return new Float32Array(out);
}

// Nerves inside the core and the paths from it to the stations: xyz, place along the path, seed, kind (0 inside, 1 outside).
export function wires(nodes) {
  const out = [];
  const pts = [];
  for (let i = 0; i < nodes; i++) {
    const y = 1 - (2 * (i + 0.5)) / nodes, r = Math.sqrt(1 - y * y), a = i * 2.39996, d = 0.66 + 0.28 * Math.random();
    pts.push([Math.cos(a) * r * d, y * d, Math.sin(a) * r * d]);
  }
  for (let i = 0; i < nodes; i++) {
    const near = pts.map((p, j) => [Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1], p[2] - pts[i][2]), j]).sort((a, b) => a[0] - b[0]);
    for (const [, j] of near.slice(1, 3)) {
      const seed = Math.random();
      out.push(...pts[i], 0, seed, 0, ...pts[j], 1, seed, 0);
    }
  }
  STATIONS.forEach((_, index) => {
    const { pos } = stationAt(index);
    const at = (t) => {
      const s = 0.5 + t * 0.5 - 0.02, lift = Math.sin(t * Math.PI) * (index % 2 ? 0.3 : -0.3);
      return [pos[0] * s * 0.86 + pos[2] * 0.09 * Math.sin(t * Math.PI), pos[1] * s + lift, pos[2] * s * 0.86 - pos[0] * 0.09 * Math.sin(t * Math.PI)];
    };
    for (let k = 0; k < 24; k++) out.push(...at(k / 24), k / 24, index / 7, 1, ...at((k + 1) / 24), (k + 1) / 24, index / 7, 1);
  });
  return new Float32Array(out);
}

// The skin of the core: parallels, meridians and an even scatter. xyz and a seed.
export function skin(count) {
  const pts = [];
  const push = (x, y, z) => pts.push(x, y, z, Math.random());
  const parallels = Math.round(Math.sqrt(count) * 0.3);
  for (let k = 1; k < parallels; k++) {
    const lat = (k / parallels - 0.5) * Math.PI, r = Math.cos(lat), n = Math.max(8, Math.round(r * Math.sqrt(count) * 1.7));
    for (let i = 0; i < n; i++) push(Math.cos((i / n) * Math.PI * 2) * r, Math.sin(lat), Math.sin((i / n) * Math.PI * 2) * r);
  }
  const meridians = Math.round(Math.sqrt(count) * 0.3), steps = Math.round(Math.sqrt(count) * 0.95);
  for (let m = 0; m < meridians; m++) for (let k = 0; k <= steps; k++) {
    const a = (m / meridians) * Math.PI * 2, lat = (k / steps - 0.5) * Math.PI;
    push(Math.cos(a) * Math.cos(lat), Math.sin(lat), Math.sin(a) * Math.cos(lat));
  }
  const fill = Math.max(200, count - pts.length / 4);
  for (let i = 0; i < fill; i++) {
    const y = 1 - (2 * (i + 0.5)) / fill, r = Math.sqrt(1 - y * y);
    push(Math.cos(i * 2.39996) * r, y, Math.sin(i * 2.39996) * r);
  }
  return new Float32Array(pts);
}

// Rings around the core as one ribbon: place, side, [radius, tilt x, tilt z, speed], [start, length, width, strength].
export function rings(segments) {
  const full = Math.PI * 2;
  const list = [
    [1.28, 0.2, -0.3, 0, 0, full, 1.1, 0.22], [1.28, 0.2, -0.3, 0.3, 0.4, 1.3, 2.6, 0.9], [1.28, 0.2, -0.3, 0.3, 3.5, 0.6, 2.6, 0.75],
    [1.45, -0.9, 0.3, 0, 0, full, 1, 0.14], [1.45, -0.9, 0.3, -0.2, 1, 1.5, 2, 0.7],
    [1.74, 1.1, -0.75, 0, 0, full, 0.9, 0.1], [1.74, 1.1, -0.75, -0.09, 0.8, 1.1, 1.6, 0.5],
  ];
  const out = [];
  for (const r of list) {
    for (let i = 0; i < segments; i++) {
      const a = i / segments, b = (i + 1) / segments;
      for (const [t, side] of [[a, -1], [a, 1], [b, -1], [b, -1], [a, 1], [b, 1]]) out.push(t, side, ...r);
    }
  }
  return new Float32Array(out);
}

export function floor(reach) {
  const out = [];
  for (let i = -reach; i <= reach; i++) out.push(i, -reach, i, reach, -reach, i, reach, i);
  // Circles under the core, like a landing place.
  for (const r of [1.4, 1.5, 2.7, 2.78, 4.2]) for (let i = 0; i < 64; i++) for (const k of [i, i + 1]) out.push(Math.cos((k / 64) * Math.PI * 2) * r, Math.sin((k / 64) * Math.PI * 2) * r);
  return new Float32Array(out);
}

// Dust: a random place and 0 or 1 for the head and the tail of its streak.
export function dust(count) {
  const out = [];
  for (let i = 0; i < count; i++) {
    const p = [Math.random(), Math.random(), Math.random()];
    out.push(...p, 0, ...p, 1);
  }
  return new Float32Array(out);
}
