/** Where every tile of the gallery stands, and what the arrow keys mean there. Pure; tests/gallery.test.mjs. */
import type { Row } from "./api";

export interface Tile {
  /** Its place in the list. */
  i: number;
  x: number;
  y: number;
}
export interface Head {
  y: number;
  /** Any moment of that day. */
  day: number;
  from: number;
  to: number;
}
export interface Grid {
  side: number;
  columns: number;
  tiles: Tile[];
  heads: Head[];
  height: number;
  /** The rows: the tiles from `from` to `to` (not included) lie at `y`. */
  lines: { y: number; from: number; to: number }[];
}
export const GAP = 8;
export const HEAD = 38;

const dayOf = (ms: number): string => {
  const d = new Date(ms);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

/** The columns fill the width; with `byDay` every day begins a new row under its own heading. */
export function grid(rows: readonly Row[], width: number, tile: number, byDay: boolean): Grid {
  const columns = Math.max(1, Math.floor((width + GAP) / (tile + GAP)));
  const side = Math.max(24, (width - GAP * (columns - 1)) / columns);
  const g: Grid = { side, columns, tiles: [], heads: [], height: 0, lines: [] };
  let y = 0;
  let from = 0;
  while (from < rows.length) {
    let to = rows.length;
    if (byDay) {
      const day = dayOf(rows[from][3]);
      to = from + 1;
      while (to < rows.length && dayOf(rows[to][3]) === day) to++;
      g.heads.push({ y, day: rows[from][3], from, to });
      y += HEAD;
    }
    for (let i = from; i < to; i += columns) {
      const end = Math.min(to, i + columns);
      g.lines.push({ y, from: i, to: end });
      for (let k = i; k < end; k++) g.tiles.push({ i: k, x: (k - i) * (side + GAP), y });
      y += side + GAP;
    }
    from = to;
    if (byDay) y += 6;
  }
  g.height = Math.max(0, y - GAP);
  return g;
}

/** The tiles between two heights (the lines are in order, so it is quick for any number of files). */
export function visible(g: Grid, top: number, bottom: number): [number, number] {
  let [lo, hi] = [0, g.lines.length];
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (g.lines[m].y + g.side < top) lo = m + 1;
    else hi = m;
  }
  let end = lo;
  while (end < g.lines.length && g.lines[end].y < bottom) end++;
  return lo >= end ? [0, 0] : [g.lines[lo].from, g.lines[end - 1].to];
}

const lineOf = (g: Grid, i: number): number => {
  let [lo, hi] = [0, g.lines.length - 1];
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if (g.lines[m].from <= i) lo = m;
    else hi = m - 1;
  }
  return lo;
};

export type Step = "left" | "right" | "up" | "down" | "first" | "last" | "pageUp" | "pageDown";
/** The tile an arrow key leads to. */
export function step(g: Grid, i: number, how: Step, pageHeight: number): number {
  const n = g.tiles.length;
  if (!n) return -1;
  if (i < 0) return 0;
  const clamp = (v: number) => Math.max(0, Math.min(n - 1, v));
  switch (how) {
    case "left":
      return clamp(i - 1);
    case "right":
      return clamp(i + 1);
    case "first":
      return 0;
    case "last":
      return n - 1;
    default: {
      const at = lineOf(g, i);
      const column = i - g.lines[at].from;
      const by = how === "up" ? -1 : how === "down" ? 1 : Math.max(1, Math.floor(pageHeight / (g.side + GAP)) - 1) * (how === "pageUp" ? -1 : 1);
      const l = g.lines[Math.max(0, Math.min(g.lines.length - 1, at + by))];
      return Math.min(l.from + column, l.to - 1);
    }
  }
}

/** What a click chooses: alone, one more or one less (Ctrl), everything up to it (Shift). */
export function choose(chosen: ReadonlySet<string>, order: readonly string[], anchor: string | null, at: string, ctrl: boolean, shift: boolean): Set<string> {
  if (shift && anchor) {
    const [a, b] = [order.indexOf(anchor), order.indexOf(at)];
    if (a >= 0 && b >= 0) {
      const range = order.slice(Math.min(a, b), Math.max(a, b) + 1);
      return new Set(ctrl ? [...chosen, ...range] : range);
    }
  }
  if (!ctrl) return new Set([at]);
  const s = new Set(chosen);
  if (!s.delete(at)) s.add(at);
  return s;
}

/** The whole path of a row (rows of a folder carry only the name). */
export const pathOf = (r: Row, folder: string | null): string => (folder && !/^([a-z]:)?[\\/]/i.test(r[0]) ? `${folder.replace(/[\\/]+$/, "")}\\${r[0]}` : r[0]);
export const nameOf = (r: Row): string => r[0].slice(Math.max(r[0].lastIndexOf("\\"), r[0].lastIndexOf("/")) + 1);
