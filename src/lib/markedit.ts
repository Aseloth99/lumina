/** Finding, moving and shaping marks that are on the picture already. Pure; tests/markedit.test.mjs. */
import { LINE, type Box, type Mark, type Point } from "./marks";

export const COLOURS = ["#ff3b30", "#ff9500", "#ffcc00", "#34c759", "#007aff", "#af52de", "#ffffff", "#000000"] as const;
export type Tool = Mark["tool"] | "select";
export const TOOLS: readonly { tool: Tool; key: string; icon: string; name: string }[] = [
  { tool: "select", key: "v", icon: "cursor", name: "select" },
  { tool: "pen", key: "p", icon: "pen", name: "pen" },
  { tool: "highlight", key: "h", icon: "highlighter", name: "highlight" },
  { tool: "arrow", key: "a", icon: "arrow", name: "arrow" },
  { tool: "line", key: "l", icon: "line", name: "line" },
  { tool: "rect", key: "r", icon: "rect", name: "rect" },
  { tool: "ellipse", key: "e", icon: "ellipse", name: "ellipse" },
  { tool: "text", key: "t", icon: "text", name: "textTool" },
  { tool: "number", key: "n", icon: "number", name: "number" },
  { tool: "spot", key: "s", icon: "spot", name: "spot" },
  { tool: "blur", key: "b", icon: "blur", name: "blur" },
];

/** How thick a line is and how big letters are, for the four sizes; `k` = pixels of the picture for one on the screen. */
export function lineWidth(level: number, long: number, k: number): number {
  const i = Math.max(0, Math.min(3, level));
  return Math.max([1.5, 2.5, 4, 6][i] * k, ([0.25, 0.5, 0.9, 1.5][i] / 100) * long);
}
export function letterSize(level: number, long: number, k: number): number {
  const i = Math.max(0, Math.min(3, level));
  return Math.max([12, 16, 22, 30][i] * k, ([2.2, 3.4, 5, 7.5][i] / 100) * long);
}

/** The corners of a box, whichever way it was drawn; `even`: a square. */
export function boxOf(a: Point, b: Point, even = false): Box {
  let [w, h] = [b[0] - a[0], b[1] - a[1]];
  if (even) {
    const s = Math.max(Math.abs(w), Math.abs(h));
    [w, h] = [(w < 0 ? -1 : 1) * s, (h < 0 ? -1 : 1) * s];
  }
  return { x: w < 0 ? a[0] + w : a[0], y: h < 0 ? a[1] + h : a[1], w: Math.abs(w), h: Math.abs(h) };
}
/** The end of a line held to steps of 45 degrees. */
export function stepped(a: Point, b: Point): Point {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const angle = (Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * Math.PI) / 4;
  const l = Math.abs(dx * Math.cos(angle) + dy * Math.sin(angle));
  return [a[0] + Math.cos(angle) * l, a[1] + Math.sin(angle) * l];
}

/** Fewer points with the same look (Douglas-Peucker). */
export function simplify(p: Point[], off: number): Point[] {
  if (p.length < 3) return p.slice();
  const keep = new Uint8Array(p.length);
  keep[0] = keep[p.length - 1] = 1;
  const todo: [number, number][] = [[0, p.length - 1]];
  while (todo.length) {
    const [a, b] = todo.pop()!;
    const far = { d: off, i: -1 };
    for (let i = a + 1; i < b; i++) {
      const d = distance(p[i], p[a], p[b]);
      if (d > far.d) [far.d, far.i] = [d, i];
    }
    if (far.i > 0) {
      keep[far.i] = 1;
      todo.push([a, far.i], [far.i, b]);
    }
  }
  return p.filter((_, i) => keep[i]);
}

/** From a point to a piece of a line. */
export function distance(p: Point, a: Point, b: Point): number {
  const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
  const l = dx * dx + dy * dy;
  const t = l ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l)) : 0;
  return Math.hypot(p[0] - a[0] - dx * t, p[1] - a[1] - dy * t);
}

/** The lines of a text and how much room they take; `wide` measures one line at size 1. */
export const textBox = (text: string, size: number, wide: (line: string) => number): Point => {
  const lines = text.split(/\r?\n/);
  return [Math.max(...lines.map(wide)) * size, lines.length * size * LINE];
};

export function bounds(m: Mark, wide: (line: string) => number = (l) => l.length * 0.55): Box {
  switch (m.tool) {
    case "pen":
    case "highlight": {
      const xs = m.points.map((p) => p[0]);
      const ys = m.points.map((p) => p[1]);
      const pad = m.width / 2;
      const [x, y] = [Math.min(...xs) - pad, Math.min(...ys) - pad];
      return { x, y, w: Math.max(...xs) + pad - x, h: Math.max(...ys) + pad - y };
    }
    case "line":
    case "arrow":
      return boxOf(m.from, m.to);
    case "text": {
      const [w, h] = m.plate ?? textBox(m.text, m.size, wide);
      return { x: m.x, y: m.y, w, h };
    }
    case "number":
      return { x: m.x - m.size * 0.85, y: m.y - m.size * 0.85, w: m.size * 1.7, h: m.size * 1.7 };
    default:
      return { x: m.x, y: m.y, w: m.w, h: m.h };
  }
}

/** Is the mark there, give or take `near`? */
export function hits(m: Mark, p: Point, near: number, wide?: (line: string) => number): boolean {
  if (m.tool === "pen" || m.tool === "highlight") {
    if (m.points.length === 1) return Math.hypot(p[0] - m.points[0][0], p[1] - m.points[0][1]) < m.width / 2 + near;
    return m.points.some((q, i) => i > 0 && distance(p, m.points[i - 1], q) < m.width / 2 + near);
  }
  if (m.tool === "line" || m.tool === "arrow") return distance(p, m.from, m.to) < m.width * (m.tool === "arrow" ? 2 : 0.5) + near;
  const b = bounds(m, wide);
  const inside = (d: number) => p[0] > b.x - d && p[0] < b.x + b.w + d && p[1] > b.y - d && p[1] < b.y + b.h + d;
  if (!inside(near)) return false;
  // an empty frame is hit at its line only, so that what is inside can be reached
  if ((m.tool === "rect" || m.tool === "ellipse") && !m.fill) {
    const edge = m.width / 2 + near;
    if (m.tool === "rect") return !inside(-edge);
    const [rx, ry] = [b.w / 2, b.h / 2];
    const r = Math.hypot((p[0] - b.x - rx) / Math.max(rx, 1), (p[1] - b.y - ry) / Math.max(ry, 1));
    return Math.abs(r - 1) * Math.min(rx, ry) < edge;
  }
  return true;
}
/** The uppermost mark at a point; -1: none. */
export function markAt(all: readonly Mark[], p: Point, near: number, wide?: (line: string) => number): number {
  for (let i = all.length - 1; i >= 0; i--) if (hits(all[i], p, near, wide)) return i;
  return -1;
}

export function shifted(m: Mark, dx: number, dy: number): Mark {
  switch (m.tool) {
    case "pen":
    case "highlight":
      return { ...m, points: m.points.map((p): Point => [p[0] + dx, p[1] + dy]) };
    case "line":
    case "arrow":
      return { ...m, from: [m.from[0] + dx, m.from[1] + dy], to: [m.to[0] + dx, m.to[1] + dy] };
    default:
      return { ...m, x: m.x + dx, y: m.y + dy };
  }
}

export interface Grip {
  at: Point;
  id: "from" | "to" | "nw" | "ne" | "sw" | "se";
}
/** Where a chosen mark can be taken to change its shape. */
export function grips(m: Mark): Grip[] {
  if (m.tool === "line" || m.tool === "arrow") return [{ at: m.from, id: "from" }, { at: m.to, id: "to" }];
  if (m.tool === "rect" || m.tool === "ellipse" || m.tool === "spot" || m.tool === "blur")
    return [
      { at: [m.x, m.y], id: "nw" },
      { at: [m.x + m.w, m.y], id: "ne" },
      { at: [m.x, m.y + m.h], id: "sw" },
      { at: [m.x + m.w, m.y + m.h], id: "se" },
    ];
  return [];
}
export function reshaped(m: Mark, id: Grip["id"], to: Point, even = false): Mark {
  if (m.tool === "line" || m.tool === "arrow") {
    if (id === "from") return { ...m, from: even ? stepped(m.to, to) : to };
    return { ...m, to: even ? stepped(m.from, to) : to };
  }
  if (m.tool === "rect" || m.tool === "ellipse" || m.tool === "spot" || m.tool === "blur") {
    const anchor: Point = [id.includes("w") ? m.x + m.w : m.x, id.includes("n") ? m.y + m.h : m.y];
    return { ...m, ...boxOf(anchor, to, even) };
  }
  return m;
}
/** Another colour or size for a mark that is there. */
export function restyled(m: Mark, o: { colour?: string; width?: number; size?: number }, wide: (line: string) => number): Mark {
  const c = "colour" in m && o.colour ? { colour: o.colour } : {};
  if (m.tool === "pen" || m.tool === "line" || m.tool === "arrow" || m.tool === "rect" || m.tool === "ellipse") return { ...m, ...c, ...(o.width ? { width: o.width } : {}) };
  if (m.tool === "highlight") return { ...m, ...c, ...(o.width ? { width: o.width * 3.5 } : {}) };
  if (m.tool === "text") {
    const size = o.size ?? m.size;
    return { ...m, ...c, size, ...(m.plate ? { plate: textBox(m.text, size, wide) } : {}) };
  }
  if (m.tool === "number") return { ...m, ...c, size: o.size ?? m.size };
  return m;
}
export const nextNumber = (all: readonly Mark[]): number => 1 + all.reduce((n, m) => (m.tool === "number" ? Math.max(n, m.n) : n), 0);
