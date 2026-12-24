/** The crop frame's arithmetic, in shares of the picture (0…1). Pure; tests/crop.test.mjs. */
export type Frame = [number, number, number, number];
export const WHOLE: Frame = [0, 0, 1, 1];
/** At least this much of each side stays. */
export const LEAST = 0.03;
export const RATIOS = ["free", "original", "1:1", "4:3", "3:2", "16:9", "5:4"] as const;
export type Ratio = (typeof RATIOS)[number];

const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));

/** Width over height of a ratio for a picture of w × h; tall pictures take the tall form. null: free. */
export function aspect(r: Ratio, w: number, h: number, turned = false): number | null {
  if (r === "free" || !(w > 0 && h > 0)) return null;
  if (r === "original") return turned ? h / w : w / h;
  const [a, b] = r.split(":").map(Number);
  const wide = w >= h !== turned;
  return wide ? a / b : b / a;
}

export const isWhole = (f: Frame): boolean => f[0] < 0.002 && f[1] < 0.002 && f[2] > 0.998 && f[3] > 0.998;

/** The biggest frame with this ratio in the middle of the old one, or of the picture. `k` = ratio in shares (ratio * h / w). */
export function fitted(f: Frame, k: number | null): Frame {
  if (k === null) return f;
  const [cx, cy] = [(f[0] + f[2]) / 2, (f[1] + f[3]) / 2];
  // as big as the old frame's longer reach allows, but inside the picture
  let w = Math.max(f[2] - f[0], (f[3] - f[1]) * k);
  let h = w / k;
  const s = Math.min(1, 1 / w, 1 / h);
  [w, h] = [w * s, h * s];
  const x = clamp(cx - w / 2, 0, 1 - w);
  const y = clamp(cy - h / 2, 0, 1 - h);
  return [x, y, x + w, y + h];
}

export function moved(f: Frame, dx: number, dy: number): Frame {
  const [w, h] = [f[2] - f[0], f[3] - f[1]];
  const x = clamp(f[0] + dx, 0, 1 - w);
  const y = clamp(f[1] + dy, 0, 1 - h);
  return [x, y, x + w, y + h];
}

export type Handle = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
/** The frame after its handle was dragged to (x, y); the other side stays where it is. */
export function dragged(f: Frame, at: Handle, x: number, y: number, k: number | null): Frame {
  let [l, t, r, b] = f;
  const [px, py] = [clamp(x, 0, 1), clamp(y, 0, 1)];
  if (at.includes("w")) l = Math.min(px, r - LEAST);
  if (at.includes("e")) r = Math.max(px, l + LEAST);
  if (at.includes("n")) t = Math.min(py, b - LEAST);
  if (at.includes("s")) b = Math.max(py, t + LEAST);
  if (k === null) return [l, t, r, b];
  // the anchor is the corner or the middle of the side across from the handle
  const ax = at.includes("w") ? f[2] : at.includes("e") ? f[0] : (f[0] + f[2]) / 2;
  const ay = at.includes("n") ? f[3] : at.includes("s") ? f[1] : (f[1] + f[3]) / 2;
  const side = at.length === 1;
  let w = side && (at === "n" || at === "s") ? (b - t) * k : side ? r - l : Math.max(r - l, (b - t) * k);
  // room from the anchor to the picture's edges
  const roomX = at.includes("w") ? ax : at.includes("e") ? 1 - ax : 2 * Math.min(ax, 1 - ax);
  const roomY = at.includes("n") ? ay : at.includes("s") ? 1 - ay : 2 * Math.min(ay, 1 - ay);
  w = Math.min(w, roomX, roomY * k);
  w = Math.max(w, LEAST, LEAST * k);
  const h = w / k;
  const x0 = at.includes("w") ? ax - w : at.includes("e") ? ax : ax - w / 2;
  const y0 = at.includes("n") ? ay - h : at.includes("s") ? ay : ay - h / 2;
  return [x0, y0, x0 + w, y0 + h];
}

/** The frame in the picture after a quarter turn (1 = clockwise, -1 = back). */
export function turned(f: Frame, by: 1 | -1): Frame {
  const [l, t, r, b] = f;
  return by === 1 ? [1 - b, l, 1 - t, r] : [t, 1 - r, b, 1 - l];
}
