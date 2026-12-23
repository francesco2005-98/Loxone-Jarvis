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

const SIZE = 0.3;

// Only the edges, for drawing without WebGL: local xyz, centre xyz, station number.
export function outlines() {
  const lines = [];
  STATIONS.forEach((id, index) => {
    const { pos } = stationAt(index);
    for (const path of FIGURES[id]()) for (let i = 1; i < path.length; i++) for (const p of [path[i - 1], path[i]]) lines.push(p[0] * SIZE, p[1] * SIZE, p[2] * SIZE, ...pos, index);
  });
  return new Float32Array(lines);
}

// The same edges as soft strokes: both ends, place along the stroke, side, station number.
export function strokes() {
  const lines = outlines(), out = [];
  for (let i = 0; i < lines.length; i += 14) {
    const a = lines.slice(i, i + 3), b = lines.slice(i + 7, i + 10), id = lines[i + 6];
    for (const [t, side] of [[0, -1], [0, 1], [1, -1], [1, -1], [0, 1], [1, 1]]) out.push(...a, ...b, t, side, id);
  }
  return new Float32Array(out);
}

// Jarvis himself: thousands of short threads of light. Each is a piece of a circle or a spiral:
// [radius, growth, height, start], [length, speed, tilt x, tilt z], [width, heat, chance, how much it belongs to the rim].
export function threads(count, segments) {
  const out = [];
  const any = (a, b) => a + Math.random() * (b - a);
  // Light gathers in clouds along the circle instead of being spread evenly.
  const cloud = () => {
    for (;;) {
      const a = any(0, Math.PI * 2);
      if (Math.random() < 0.25 + 0.75 * Math.max(0, Math.sin(a * 2 + 0.6) * 0.5 + Math.sin(a * 5 + 2) * 0.35 + 0.3)) return a;
    }
  };
  const add = (one, two, three) => {
    const n = Math.max(1, Math.ceil(Math.abs(two[0]) * segments)); // Long ones need more corners to look round.
    for (let i = 0; i < n; i++) for (const [t, side] of [[i, -1], [i, 1], [i + 1, -1], [i + 1, -1], [i, 1], [i + 1, 1]]) out.push(t / n, side, ...one, ...two, ...three);
  };
  const part = (share, make) => {
    for (let i = 0; i < count * share; i++) make(i);
  };
  // The hull: dashes on parallels of a ball. Seen from anywhere its rim shines, because there one looks along it.
  part(0.46, () => {
    const y = any(-0.97, 0.97), r = 1 + any(-0.12, 0.1) * Math.random();
    add([Math.sqrt(1 - y * y) * r, 0, y * r, cloud()], [any(0.03, 0.22), 0.1, any(-0.12, 0.12), any(-0.12, 0.12)], [any(0.003, 0.011), any(0.35, 1), Math.random(), 1]);
  });
  // Splinters across it.
  part(0.12, () => {
    const y = any(-0.9, 0.9);
    add([Math.sqrt(1 - y * y) * 0.96, any(0.03, 0.12), y, cloud()], [any(-0.03, 0.03), 0.1, 0, 0], [any(0.002, 0.005), any(0.4, 1), Math.random(), 1]);
  });
  // Two bent, frayed belts outside, with spokes like a torn scale.
  for (const [tx, tz, r, from, to] of [[1.25, 0.25, 1.19, 0.3, 2.5], [0.9, -0.5, 1.14, 3.4, 5.2]]) {
    part(0.05, () => add([r + any(-0.02, 0.02), 0, any(-0.015, 0.015), any(from, to)], [any(0.05, 0.28), 0.05, tx, tz], [any(0.002, 0.005), any(0.4, 0.9), Math.random(), 0]));
    part(0.02, (i) => add([1.03, any(0.08, 0.2), 0, from + ((to - from) * i) / (count * 0.02)], [0, 0.05, tx, tz], [0.0025, any(0.3, 0.8), Math.random(), 0]));
  }
  // Brushed ribbons that wind towards the middle: many thin lines side by side.
  for (const [r, grow, start, length, tx, tz, speed, thick] of [[0.66, -0.2, 0.2, 3.3, 1.2, 0.2, 0.24, 0.13], [0.5, 0.18, 2.6, 2.8, 0.75, -0.35, -0.2, 0.1], [0.36, -0.14, 4.4, 3.4, 1.5, 0.6, 0.34, 0.08], [0.78, -0.05, 4.9, 1.7, 0.3, 0.1, 0.16, 0.07]]) {
    part(0.032, () => add([r + any(-thick, thick) * Math.random(), grow, any(-0.03, 0.03), start + any(0, length * 0.5)], [any(0.3, 0.6) * length, speed, tx, tz], [any(0.0015, 0.005), any(0.08, 0.5), Math.random(), 0]));
  }
  // Lines of data through the middle.
  part(0.12, () => {
    const h = any(-1, 1) ** 3 * 0.5;
    add([any(0.16, 0.8), 0, h, any(0, 6.28)], [any(0.04, 0.22), any(0.1, 0.25), any(-0.08, 0.08), 0], [any(0.0015, 0.004), any(0.2, 0.7), Math.random(), 0]);
  });
  // The knot of light in the centre.
  part(0.03, () => add([any(0.05, 0.22), any(-0.05, 0.05), any(-0.03, 0.03), any(0, 6.28)], [any(1, 3.4), any(0.5, 1.1), any(0, 3.1), any(0, 3.1)], [any(0.003, 0.008), any(0.6, 1), Math.random(), 0]));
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

// Dust: a random place and 0 or 1 for the head and the tail of its streak.
export function dust(count) {
  const out = [];
  for (let i = 0; i < count; i++) {
    const p = [Math.random(), Math.random(), Math.random()];
    out.push(...p, 0, ...p, 1);
  }
  return new Float32Array(out);
}
