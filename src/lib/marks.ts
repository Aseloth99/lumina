// Marks drawn on a photo, as SVG. `crates/lu-image/src/markup.rs` builds the same text for the saved picture; `tests/marks.json`
// holds both to it.
export type Point = [number, number];
export type Box = { x: number; y: number; w: number; h: number };
export type Mark =
  | { tool: "pen" | "highlight"; points: Point[]; colour: string; width: number }
  | { tool: "line" | "arrow"; from: Point; to: Point; colour: string; width: number }
  | ({ tool: "rect" | "ellipse"; colour: string; width: number; fill?: boolean } & Box)
  | { tool: "text"; x: number; y: number; text: string; size: number; colour: string; plate?: Point }
  | { tool: "number"; x: number; y: number; n: number; size: number; colour: string }
  | ({ tool: "spot" | "blur" } & Box);

const FONT = "Segoe UI";
export const LINE = 1.25;

const n = (v: number): string => {
  const s = (Number.isFinite(v) ? v : 0).toFixed(2).replace(/\.?0+$/, "");
  return s === "-0" ? "0" : s;
};
const good = (c: string): string => (/^#[0-9a-f]{6}$/i.test(c) ? c : "#ff3b30");

/** Black or white, whichever can be read on it. */
export const ink = (c: string): string => {
  const v = (i: number) => parseInt(good(c).slice(i, i + 2), 16);
  return v(1) * 299 + v(3) * 587 + v(5) * 114 > 160_000 ? "#000000" : "#ffffff";
};
// eslint-disable-next-line no-control-regex
const escape = (s: string): string => s.replace(/[\u0000-\u001f\u007f-\u009f]/g, "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const at = (p: Point): string => `${n(p[0])} ${n(p[1])}`;
const mid = (a: Point, b: Point): Point => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];

export function path(p: Point[]): string {
  if (!p.length) return "M0 0";
  if (p.length === 1) return `M${at(p[0])}l0.01 0`;
  if (p.length === 2) return `M${at(p[0])}L${at(p[1])}`;
  let d = `M${at(p[0])}L${at(mid(p[0], p[1]))}`;
  for (let i = 1; i < p.length - 1; i++) d += `Q${at(p[i])} ${at(mid(p[i], p[i + 1]))}`;
  return `${d}L${at(p[p.length - 1])}`;
}

/** The elements for one mark; nothing for `blur` and `spot`. */
export function element(m: Mark): string {
  switch (m.tool) {
    case "pen":
      return `<path d="${path(m.points)}" fill="none" stroke="${good(m.colour)}" stroke-width="${n(m.width)}" stroke-linecap="round" stroke-linejoin="round"/>`;
    case "highlight":
      return `<path d="${path(m.points)}" fill="none" stroke="${good(m.colour)}" stroke-width="${n(m.width)}" stroke-opacity="0.5" stroke-linecap="round" stroke-linejoin="round" style="mix-blend-mode:multiply"/>`;
    case "line":
      return `<path d="${path([m.from, m.to])}" fill="none" stroke="${good(m.colour)}" stroke-width="${n(m.width)}" stroke-linecap="round"/>`;
    case "arrow": {
      const c = good(m.colour);
      const [dx, dy] = [m.to[0] - m.from[0], m.to[1] - m.from[1]];
      const len = Math.max(Math.hypot(dx, dy), 0.01);
      const head = Math.min(m.width * 4.5, len * 0.6);
      const [ux, uy] = [dx / len, dy / len];
      const half = head * 0.55;
      const base: Point = [m.to[0] - ux * head, m.to[1] - uy * head];
      const neck: Point = [m.to[0] - ux * head * 0.8, m.to[1] - uy * head * 0.8];
      return (
        `<path d="M${at(m.from)}L${at(neck)}" fill="none" stroke="${c}" stroke-width="${n(m.width)}" stroke-linecap="round"/>` +
        `<path d="M${at(m.to)}L${at([base[0] - uy * half, base[1] + ux * half])}L${at(neck)}L${at([base[0] + uy * half, base[1] - ux * half])}Z" fill="${c}" stroke="${c}" stroke-width="${n(m.width * 0.4)}" stroke-linejoin="round"/>`
      );
    }
    case "rect":
    case "ellipse": {
      const paint = m.fill ? `fill="${good(m.colour)}"` : `fill="none" stroke="${good(m.colour)}" stroke-width="${n(m.width)}"`;
      return m.tool === "rect"
        ? `<rect x="${n(m.x)}" y="${n(m.y)}" width="${n(m.w)}" height="${n(m.h)}" rx="${n(m.width)}" ${paint}/>`
        : `<ellipse cx="${n(m.x + m.w / 2)}" cy="${n(m.y + m.h / 2)}" rx="${n(m.w / 2)}" ry="${n(m.h / 2)}" ${paint}/>`;
    }
    case "text": {
      let s = "";
      let fill = good(m.colour);
      if (m.plate) {
        const pad = m.size * 0.35;
        s += `<rect x="${n(m.x - pad)}" y="${n(m.y - pad * 0.6)}" width="${n(m.plate[0] + pad * 2)}" height="${n(m.plate[1] + pad * 1.2)}" rx="${n(m.size * 0.3)}" fill="${fill}"/>`;
        fill = ink(m.colour);
      }
      m.text.split(/\r?\n/).forEach((line, i) => {
        if (line.trim()) s += `<text x="${n(m.x)}" y="${n(m.y + m.size * (0.98 + LINE * i))}" font-family="${FONT}" font-weight="600" font-size="${n(m.size)}" fill="${fill}" xml:space="preserve">${escape(line)}</text>`;
      });
      return s;
    }
    case "number":
      return `<circle cx="${n(m.x)}" cy="${n(m.y)}" r="${n(m.size * 0.85)}" fill="${good(m.colour)}"/><text x="${n(m.x)}" y="${n(m.y + m.size * 0.36)}" text-anchor="middle" font-family="${FONT}" font-weight="600" font-size="${n(m.size)}" fill="${ink(m.colour)}">${m.n}</text>`;
    default:
      return "";
  }
}

/** All the lit places in one piece: they do not darken each other. */
export function spots(marks: Mark[], w: number, h: number): string {
  const holes = marks.flatMap((m) => (m.tool === "spot" ? [`M${n(m.x)} ${n(m.y)}h${n(m.w)}v${n(m.h)}h${n(-m.w)}Z`] : [])).join("");
  return holes && `<path d="M0 0H${n(w)}V${n(h)}H0Z${holes}" fill="#000000" fill-opacity="0.55" fill-rule="evenodd"/>`;
}

/** The side of the squares a blurred part is made of. */
export const block = (w: number, h: number): number => Math.max(8, Math.floor(Math.min(w, h) / 40));
