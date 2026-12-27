/** Where every tile of the gallery stands, and what the arrow keys mean there. Pure; tests/gallery.test.mjs. */
import type { Row } from "./api";

export interface Tile {
  /** Its place in the list. */
  i: number;
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface Head {
  y: number;
  /** Any moment of that day. */
  day: number;
  from: number;
  to: number;
}
export interface Grid {
  tiles: Tile[];
  heads: Head[];
  height: number;
  /** The rows: the tiles from `from` to `to` (not included) lie at `y`. */
  lines: { y: number; h: number; from: number; to: number }[];
}
export const GAP = 8;
export const HEAD = 38;
/** Narrower or wider pictures are cut to this in the gallery view. */
const [SLIM, WIDE] = [0.42, 3.4];

const dayOf = (ms: number): string => {
  const d = new Date(ms);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

/**
 * With `byDay` every day begins a new row under its own heading. Squares in columns; or, with `shapes` (width by height of
 * every file), the gallery view: whole pictures in rows about `tile` high, each row as wide as the page.
 */
export function grid(rows: readonly Row[], width: number, tile: number, byDay: boolean, shapes: ArrayLike<number> | null = null): Grid {
  const columns = Math.max(1, Math.floor((width + GAP) / (tile + GAP)));
  const side = Math.max(24, (width - GAP * (columns - 1)) / columns);
  const g: Grid = { tiles: [], heads: [], height: 0, lines: [] };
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
    for (let i = from; i < to; ) {
      const [end, h] = shapes ? row(shapes, i, to, width, tile) : [Math.min(to, i + columns), side];
      g.lines.push({ y, h, from: i, to: end });
      let x = 0;
      for (let k = i; k < end; k++) {
        const w = shapes ? h * shape(shapes, k) : side;
        g.tiles.push({ i: k, x, y, w, h });
        x += w + GAP;
      }
      y += h + GAP;
      i = end;
    }
    from = to;
    if (byDay) y += 6;
  }
  g.height = Math.max(0, y - GAP);
  return g;
}

const shape = (shapes: ArrayLike<number>, i: number): number => Math.max(SLIM, Math.min(WIDE, shapes[i] || 1));

/** The files from `from` that share a row, and how high it is: as near to `high` as possible. */
function row(shapes: ArrayLike<number>, from: number, to: number, width: number, high: number): [number, number] {
  let sum = 0;
  let [end, before] = [from, Infinity];
  while (end < to) {
    sum += shape(shapes, end);
    end++;
    const h = (width - GAP * (end - from - 1)) / sum;
    if (h <= high) {
      // with the last one the row is lower than wished, without it higher
      if (end - from > 1 && before / high < high / h) return [end - 1, before];
      return [end, Math.max(24, h)];
    }
    before = h;
  }
  // the last row of a day is not stretched
  return [end, high];
}

/** The tiles between two heights (the lines are in order, so it is quick for any number of files). */
export function visible(g: Grid, top: number, bottom: number): [number, number] {
  let [lo, hi] = [0, g.lines.length];
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (g.lines[m].y + g.lines[m].h < top) lo = m + 1;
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
      const back = how === "up" || how === "pageUp";
      let to = Math.max(0, Math.min(g.lines.length - 1, at + (back ? -1 : 1)));
      if (how === "pageUp" || how === "pageDown") {
        // as far as the page is high, less one row
        const far = pageHeight - g.lines[at].h - GAP;
        const next = to + (back ? -1 : 1);
        for (let n = next; n >= 0 && n < g.lines.length && Math.abs(g.lines[n].y - g.lines[at].y) <= far + 1; n += back ? -1 : 1) to = n;
      }
      const l = g.lines[to];
      if (to === at) return how === "pageUp" ? l.from : how === "pageDown" ? l.to - 1 : i;
      // the one under its middle, or over it
      const middle = g.tiles[i].x + g.tiles[i].w / 2;
      let k = l.from;
      while (k < l.to - 1 && g.tiles[k].x + g.tiles[k].w + GAP / 2 < middle) k++;
      return k;
    }
  }
}

/** Where to scroll so that what is in sight stays there in a new layout. `at`: a tile that has to stay, if it is in sight. */
export function stay(old: Grid, now: Grid, top: number, height: number, at: number, same: (i: number) => number): number {
  if (top <= 0 || !old.tiles.length || !now.tiles.length) return top;
  const [from, to] = visible(old, top, top + height);
  const seen = (i: number) => i >= from && i < to && old.tiles[i].y + old.tiles[i].h / 2 > top;
  let i = seen(at) ? at : from;
  while (i < to - 1 && !seen(i)) i++;
  const [a, b] = [old.tiles[i], now.tiles[same(i)]];
  return a && b ? Math.max(0, b.y + b.h / 2 - (a.y + a.h / 2 - top)) : top;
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
