/**
 * The small pictures of the strip and the gallery. They are fetched, not left to <img>: a tile that is scrolled away gives
 * its turn to one that is seen, and a film's length comes with its picture.
 */
import { picture } from "./backend";

export interface Small {
  url: string;
  /** Milliseconds, for films. */
  length: number | null;
  bytes: number;
}
/** Kept: so many, and not more than so much of them. */
const MOST = 1200;
const MOST_BYTES = 160 * 1024 * 1024;
let bytes = 0;
const AT_ONCE = 8;

const kept = new Map<string, Small | null>();
const waiting = new Map<string, { path: string; big: boolean; ask: Set<(s: Small | null) => void>; stop: AbortController | null }>();
let running = 0;

/** `big`: for a tile that is larger than the usual small picture. */
const keyOf = (path: string, modified: number, big: boolean) => `${big ? "b" : ""}${modified}|${path}`;

function next(): void {
  while (running < AT_ONCE) {
    // the newest wish first: that is what is in sight now
    const all = [...waiting.entries()].filter(([, w]) => !w.stop);
    const one = all[all.length - 1];
    if (!one) return;
    const [key, w] = one;
    w.stop = new AbortController();
    running++;
    void load(w.path, w.big, w.stop.signal)
      .then((s) => {
        kept.set(key, s);
        bytes += s?.bytes ?? 0;
        if (kept.size > MOST || bytes > MOST_BYTES) forget();
        w.ask.forEach((f) => f(s));
      })
      .catch(() => {}) // nobody waits for it any more
      .finally(() => {
        if (waiting.get(key) === w) waiting.delete(key);
        running--;
        next();
      });
  }
}

async function load(path: string, big: boolean, signal: AbortSignal): Promise<Small | null> {
  const r = await fetch(picture(`/thumb?p=${encodeURIComponent(path)}${big ? "&big=1" : ""}`), { signal });
  if (!r.ok) return null;
  const n = Number(r.headers.get("x-length"));
  const b = await r.blob();
  return { url: URL.createObjectURL(b), length: n > 0 ? n : null, bytes: b.size };
}

function forget(): void {
  for (const [k, s] of kept) {
    if (kept.size <= MOST * 0.8 && bytes <= MOST_BYTES * 0.8) return;
    kept.delete(k);
    bytes -= s?.bytes ?? 0;
    if (s) URL.revokeObjectURL(s.url);
  }
}

/** Calls back with the picture (at once when it is there), or with null when there is none. The answer ends the wish. */
export function small(path: string, modified: number, big: boolean, cb: (s: Small | null) => void): () => void {
  const key = keyOf(path, modified, big);
  const have = kept.get(key);
  if (have !== undefined) {
    // the last used are the last to go
    kept.delete(key);
    kept.set(key, have);
    cb(have);
    return () => {};
  }
  let w = waiting.get(key);
  if (!w) waiting.set(key, (w = { path, big, ask: new Set(), stop: null }));
  w.ask.add(cb);
  queueMicrotask(next);
  return () => {
    w.ask.delete(cb);
    if (w.ask.size) return;
    w.stop?.abort();
    if (waiting.get(key) === w) waiting.delete(key);
  };
}
/** The one that is there already, the big one before the other. */
export const have = (path: string, modified: number): Small | null => kept.get(keyOf(path, modified, true)) ?? kept.get(keyOf(path, modified, false)) ?? null;
