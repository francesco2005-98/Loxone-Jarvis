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

// In random order the first half of a list is a thinner picture and not half a picture: that is how a slow device draws less.
function shuffled(list) {
  for (let i = list.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [list[i], list[j]] = [list[j], list[i]];
  }
  return list;
}

// Currents of light that wind around the mind. Each thread is a piece of a circle or a spiral:
// [radius, growth, height, start], [length, speed, tilt x, tilt z], [width, heat, chance, how much it belongs to the rim].
export function threads(count, segments) {
  const all = [];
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
    const out = [];
    for (let i = 0; i < n; i++) for (const [t, side] of [[i, -1], [i, 1], [i + 1, -1], [i + 1, -1], [i, 1], [i + 1, 1]]) out.push(t / n, side, ...one, ...two, ...three);
    all.push(out);
  };
  const part = (share, make) => {
    for (let i = 0; i < count * share; i++) make(i);
  };
  // Brushed ribbons that wind towards the middle: many thin lines side by side.
  for (const [r, grow, start, length, tx, tz, speed, thick] of [[1.62, -0.16, 0.2, 3.3, 0.5, 0.35, 0.42, 0.16], [1.5, 0.14, 2.6, 2.8, 1.25, -0.45, -0.36, 0.14], [1.56, -0.12, 4.4, 3.4, 2.1, 0.6, 0.5, 0.12], [1.66, -0.05, 4.9, 1.7, 2.7, 0.1, 0.3, 0.1]]) {
    part(0.2, () => add([r + any(-thick, thick) * Math.random(), grow, any(-0.03, 0.03), start + any(0, length * 0.5)], [any(0.3, 0.6) * length, speed, tx, tz], [any(0.0015, 0.005), any(0.08, 0.5), Math.random(), 0]));
  }
  return new Float32Array(shuffled(all).flat());
}

// The paths from the core to the stations: xyz, place along the path, seed.
export function wires() {
  const out = [];
  STATIONS.forEach((_, index) => {
    const { pos } = stationAt(index);
    const at = (t) => {
      const s = 0.5 + t * 0.5 - 0.02, lift = Math.sin(t * Math.PI) * (index % 2 ? 0.3 : -0.3);
      return [pos[0] * s * 0.86 + pos[2] * 0.09 * Math.sin(t * Math.PI), pos[1] * s + lift, pos[2] * s * 0.86 - pos[0] * 0.09 * Math.sin(t * Math.PI)];
    };
    for (let k = 0; k < 24; k++) out.push(...at(k / 24), k / 24, index / 7, ...at((k + 1) / 24), (k + 1) / 24, index / 7);
  });
  return new Float32Array(out);
}

// The mind: a brain. How it is folded in a direction: 0 in the furrows, 1 and -1 on the ridges between them.
function folded([x, y, z]) {
  const side = x < 0 ? -1 : 1;
  const a = Math.abs(x) * 6.8 + 1.4 * Math.sin(y * 5.6 + side * 0.4), b = y * 7.4 + 1.5 * Math.sin(z * 5.1 + side), c = z * 8.2 + 1.3 * Math.sin(x * 5.2);
  return Math.sin(c + 1.9 * Math.sin(b * 0.8 + a * 0.45));
}

// From a direction and a depth to a place in it.
function brainAt(way, depth) {
  const [x, y, z] = way, side = x < 0 ? -1 : 1, fold = Math.abs(folded(way));
  const cleft = 0.34 * Math.exp(-((x / 0.14) ** 2)) * Math.min(1, Math.max(0, y + 0.45) * 1.6);
  const lobe = 0.12 * Math.exp(-(((y + 0.45) / 0.3) ** 2) - ((z - 0.35) / 0.4) ** 2);
  const r = (0.9 + 0.1 * fold - cleft + lobe) * depth;
  return [x * 0.74 * r + side * 0.035, y * (y > 0 ? 0.78 : 0.56) * r + 0.1, z * 0.98 * r, fold];
}

// The winding lines along its folds: from anywhere, always at the same height of the fold. Many
// lines at many heights lie side by side like brushed threads.
function windings(count, steps, put) {
  const unit = (p) => p.map((v) => v / Math.hypot(...p));
  for (let n = 0; n < count; n++) {
    const y = Math.random() * 1.75 - 0.75, a = Math.random() * Math.PI * 2, r = Math.sqrt(1 - y * y), level = Math.random() * 1.8 - 0.9;
    let p = [Math.cos(a) * r, y, Math.sin(a) * r], before = null;
    const slope = (q) => [0, 1, 2].map((k) => (folded(q.map((v, m) => v + (m === k ? 0.004 : 0))) - folded(q)) / 0.004);
    const settle = (q, times) => {
      for (let k = 0; k < times; k++) {
        const g = slope(q), far = g[0] ** 2 + g[1] ** 2 + g[2] ** 2 + 0.5, off = (level - folded(q)) / far;
        q = unit(q.map((v, m) => v + g[m] * off));
      }
      return q;
    };
    p = settle(p, 12);
    if (Math.abs(folded(p) - level) > 0.08) continue;
    for (let i = 0; i < steps; i++) {
      const g = slope(p);
      const on = unit([g[1] * p[2] - g[2] * p[1], g[2] * p[0] - g[0] * p[2], g[0] * p[1] - g[1] * p[0]]);
      const next = settle(unit(p.map((v, k) => v + on[k] * 0.055)), 1);
      if (Math.abs(next[0]) < 0.05 || next[0] * p[0] < 0) break;
      const here = brainAt(next, 1).slice(0, 3);
      if (before) put(before, here, n, i);
      before = here;
      p = next;
    }
  }
}

// Its surface as points (xyz, brightness, seed), its cells as larger ones (brightness above one), and the nerves
// between neighbouring cells as strokes (both ends, place along it, side, seed). A seed above one is a winding of the
// surface: its light runs on from stroke to stroke.
export function mind(count, cells, near, lines) {
  const points = [], nerves = [], at = [];
  const any = (a, b) => a + Math.random() * (b - a);
  const way = () => {
    const y = any(-1, 1), a = any(0, Math.PI * 2), r = Math.sqrt(1 - y * y);
    return [Math.cos(a) * r, y, Math.sin(a) * r];
  };
  for (let i = 0; i < count; i++) {
    const seed = Math.random();
    if (seed < 0.13) {
      // The small brain below at the back, finely striped.
      const [x, y, z] = way(), leaf = Math.abs(Math.sin(y * 13));
      points.push([x * 0.42, -0.38 + y * 0.2, -0.56 + z * 0.27, 0.2 + 0.8 * leaf ** 2, Math.random()]);
    } else if (seed < 0.17) {
      const t = Math.random(), a = any(0, 6.28), r = 0.12 - 0.05 * t; // The stem.
      points.push([Math.cos(a) * r, -0.3 - 0.55 * t, -0.2 - 0.14 * t + Math.sin(a) * r, 0.7 * (1 - t), Math.random()]);
    } else {
      const [x, y, z, fold] = brainAt(way(), 1);
      if (fold < 0.35 && Math.random() < 0.75) i--; // Furrows stay dark, so that the folds can be seen.
      else points.push([x, y, z, 0.12 + 0.88 * fold ** 3, Math.random()]);
    }
  }
  for (let i = 0; i < cells; i++) {
    const [x, y, z] = brainAt(way(), any(0.35, 0.97));
    at.push([x, y, z]);
    points.push([x, y, z, any(1.2, 2), Math.random()]);
  }
  const seen = new Set();
  at.forEach((p, i) => {
    const around = at.map((q, j) => [Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]), j]).sort((a, b) => a[0] - b[0]);
    // Most nerves are short; some lead right across to the other side.
    const to = around.slice(1, near + 1).map(([, j]) => j);
    if (Math.random() < 0.22) to.push(around[Math.floor(cells * any(0.2, 0.6))][1]);
    for (const j of to) {
      const key = i < j ? `${i}-${j}` : `${j}-${i}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const seed = Math.random(), one = [];
      for (const [t, side] of [[0, -1], [0, 1], [1, -1], [1, -1], [0, 1], [1, 1]]) one.push(...p, ...at[j], t, side, seed);
      nerves.push(one);
    }
  });
  windings(lines, 34, (a, b, n, i) => {
    const one = [];
    for (const [t, side] of [[0, -1], [0, 1], [1, -1], [1, -1], [0, 1], [1, 1]]) one.push(...a, ...b, t, side, 2 + n + i / 36);
    nerves.push(one);
  });
  return { points: new Float32Array(shuffled(points).flat()), nerves: new Float32Array(shuffled(nerves).flat()) };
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

// The armour around him: a ball of hexagons (and the twelve pentagons no ball can do without). A geodesic ball is
// cut finely, and every corner of it becomes the middle of a plate. Per point: middle, way to the corner, seed, and
// how far across the frame of the plate it lies (0 to 1), or -1 for the pane inside it.
export function plates(cuts) {
  const g = (1 + Math.sqrt(5)) / 2;
  const v = [];
  for (const a of [-1, 1]) for (const b of [-g, g]) v.push([0, a, b], [a, b, 0], [b, 0, a]);
  const far = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  const unit = (p) => p.map((x) => x / Math.hypot(...p));
  const spots = new Map();
  const spot = (p) => {
    const n = unit(p), key = n.map((x) => Math.round(x * 1000) + 0).join();
    if (!spots.has(key)) spots.set(key, { at: n, round: [] });
    return spots.get(key);
  };
  for (let i = 0; i < 12; i++) for (let j = i + 1; j < 12; j++) for (let k = j + 1; k < 12; k++) {
    if (far(v[i], v[j]) > 2.01 || far(v[j], v[k]) > 2.01 || far(v[i], v[k]) > 2.01) continue;
    const at = (x, y) => spot([0, 1, 2].map((n) => (v[i][n] * (cuts - x - y) + v[j][n] * x + v[k][n] * y) / cuts));
    const cut = (a, b, c) => {
      const middle = unit([0, 1, 2].map((n) => a.at[n] + b.at[n] + c.at[n]));
      for (const s of [a, b, c]) s.round.push(middle);
    };
    for (let x = 0; x < cuts; x++) for (let y = 0; x + y < cuts; y++) {
      cut(at(x, y), at(x + 1, y), at(x, y + 1));
      if (x + y < cuts - 1) cut(at(x + 1, y), at(x + 1, y + 1), at(x, y + 1));
    }
  }
  const all = [];
  for (const { at, round } of spots.values()) {
    const side = unit(Math.abs(at[1]) < 0.9 ? [at[2], 0, -at[0]] : [0, -at[2], at[1]]);
    const up = [at[1] * side[2] - at[2] * side[1], at[2] * side[0] - at[0] * side[2], at[0] * side[1] - at[1] * side[0]];
    const angle = (p) => Math.atan2(p[0] * up[0] + p[1] * up[1] + p[2] * up[2], p[0] * side[0] + p[1] * side[1] + p[2] * side[2]);
    const corners = round.sort((a, b) => angle(a) - angle(b)).map((p) => p.map((x, n) => x - at[n]));
    const seed = Math.random(), out = [];
    const put = (corner, size, across) => out.push(...at, ...corner.map((x) => x * size), seed, across);
    corners.forEach((a, i) => {
      const b = corners[(i + 1) % corners.length];
      for (const [c, outer] of [[a, 0], [a, 1], [b, 0], [b, 0], [a, 1], [b, 1]]) put(c, outer ? 0.95 : 0.76, outer);
      put(a, 0, -1), put(a, 0.8, -1), put(b, 0.8, -1);
    });
    all.push(out);
  }
  return new Float32Array(shuffled(all).flat());
}

// Dials: flat rings whose pattern the graphics chip paints. Per point: place round the ring, side; radius, width,
// lean, roll; speed, marks, kind (0 scale, 1 blocks, 2 line with a comet), heat; middle; how fast it tumbles.
export function dials(corners) {
  const out = [];
  const ring = (r, wide, lean, roll, speed, marks, kind, heat, at = [0, 0, 0], tumble = 0) => {
    for (let i = 0; i < corners; i++) for (const [k, side] of [[i, -1], [i, 1], [i + 1, -1], [i + 1, -1], [i, 1], [i + 1, 1]]) out.push(k / corners, side, r, wide, lean, roll, speed, marks, kind, heat, ...at, tumble);
  };
  // Lying around him, one inside the other.
  ring(1.92, 0.075, 0, 0, 0.02, 180, 0, 0.55);
  ring(2.04, 0.05, 0, 0, -0.035, 42, 1, 0.4);
  ring(2.14, 0.02, 0, 0, 0.16, 1, 2, 0.8);
  ring(2.32, 0.1, 0, 0, -0.012, 24, 1, 0.12);
  // Tumbling through each other like a gyroscope.
  ring(1.66, 0.03, 0.5, 0.3, 0.22, 1, 2, 1, undefined, 0.33);
  ring(1.72, 0.055, 1.3, -0.4, -0.05, 120, 0, 0.6, undefined, -0.24);
  ring(1.78, 0.04, 2.2, 0.9, 0.06, 30, 1, 0.5, undefined, 0.17);
  STATIONS.forEach((_, i) => {
    const [x, y, z] = stationAt(i).pos;
    ring(0.36, 0.03, 0, 0, 0.06, 60, 0, 0.5, [x, y - 0.33, z]);
    ring(0.42, 0.014, 0, 0, i % 2 ? -0.3 : 0.3, 1, 2, 0.8, [x, y - 0.33, z]);
  });
  return new Float32Array(out);
}

// Everything that streams: four random numbers and what it is (0 disc, 1 falling in, 2 on the way to a station,
// 3 the sea below him).
export function motes(count) {
  const all = [];
  const any = Math.random;
  const part = (share, kind) => {
    for (let i = 0; i < count * share; i++) all.push([any(), any(), any(), any(), kind]);
  };
  part(0.38, 0);
  part(0.16, 1);
  part(0.12, 2);
  part(0.34, 3);
  return new Float32Array(shuffled(all).flat());
}

// Lightning: place along the bolt, side, number of the bolt.
export function bolts(count, corners) {
  const out = [];
  for (let b = 0; b < count; b++) for (let i = 0; i < corners; i++) for (const [k, side] of [[i, -1], [i, 1], [i + 1, -1], [i + 1, -1], [i, 1], [i + 1, 1]]) out.push(k / corners, side, b);
  return new Float32Array(out);
}
