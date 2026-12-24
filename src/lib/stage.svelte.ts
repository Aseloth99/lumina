/**
 * What the canvas under the page has to know: where the picture may lie, and which parts of the page are glass. The
 * canvas draws the glass itself (the page cannot see what is under it), so every pane reports where it is, also while it
 * moves.
 */
import type { Attachment } from "svelte/attachments";
import { call } from "./backend";
import { store } from "./store.svelte";

interface Pane {
  id: number;
  el: HTMLElement;
  radius: number;
}
const panes = new Map<number, Pane>();
let nextId = 1;
let until = 0;
let frame = 0;
let last = "";

/** `{@attach pane(18)}`: this element is glass, with corners of that radius. */
export function pane(radius: number): Attachment<HTMLElement> {
  return (el) => {
    const id = nextId++;
    panes.set(id, { id, el, radius });
    const size = new ResizeObserver(() => settle());
    size.observe(el);
    settle();
    return () => {
      size.disconnect();
      panes.delete(id);
      settle();
    };
  };
}

/** Something moves for a while: the canvas follows it on every frame until it rests. */
export function settle(ms = 420): void {
  until = Math.max(until, performance.now() + (store.calm ? 60 : ms));
  if (!frame) frame = requestAnimationFrame(follow);
}

function follow(): void {
  frame = 0;
  report();
  if (performance.now() < until) frame = requestAnimationFrame(follow);
}

/** Set by the page: the space of the picture. */
export const space = $state.raw<{ now: Space; glide: boolean }>({
  now: { left: 10, top: 10, right: 10, bottom: 10, radius: 14, in_left: 8, in_top: 52, in_right: 8, in_bottom: 76, edge: 10, round: 14 },
  glide: false,
});
export interface Space {
  left: number;
  top: number;
  right: number;
  bottom: number;
  radius: number;
  in_left: number;
  in_top: number;
  in_right: number;
  in_bottom: number;
  edge: number;
  round: number;
}
let wanted: { now: Space; glide: boolean } = { now: { ...space.now }, glide: false };

export function setSpace(now: Space, glide: boolean): void {
  wanted = { now, glide: glide && !store.calm };
  settle();
}

/** The glass: what is behind it, blurred; dark or light enough for every text on it, whatever the picture is. */
function tone(): { blur: number; saturation: number; keep: number; add: [number, number, number] } {
  const k = window.devicePixelRatio || 1;
  return store.theme === "dark" ? { blur: 22 * k, saturation: 1.6, keep: 0.27, add: [0.052, 0.052, 0.055] } : { blur: 22 * k, saturation: 1.5, keep: 0.3, add: [0.69, 0.69, 0.695] };
}

function report(): void {
  if (!store.ready) return;
  const glass = store.design === "glass";
  const out: { id: number; x: number; y: number; w: number; h: number; radius: number }[] = [];
  if (glass)
    for (const p of panes.values()) {
      const r = p.el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1 || r.bottom < 0 || r.top > window.innerHeight || Number(getComputedStyle(p.el).opacity) < 0.02) continue;
      out.push({ id: p.id, x: r.left, y: r.top, w: r.width, h: r.height, radius: Math.min(p.radius, r.height / 2) });
    }
  const layout = { space: wanted.now, glide: wanted.glide, panes: out, tone: glass ? tone() : null, away: store.gallery };
  const text = JSON.stringify(layout);
  if (text === last) return;
  last = text;
  void call("layout", { layout }).catch(() => {});
}
/** The canvas was made anew, or the window has another scale. */
export function again(): void {
  last = "";
  settle();
}
