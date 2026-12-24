/**
 * The small pictures of the strip and the gallery. They are fetched, not left to <img>: a tile that is scrolled away gives
 * its turn to one that is seen, and a film's length comes with its picture.
 */
import { picture } from "./backend";

export interface Small {
  url: string;
  /** Milliseconds, for films. */
  length: number | null;
}
const MOST = 1200;
const AT_ONCE = 8;

const kept = new Map<string, Small | null>();
const waiting = new Map<string, { path: string; ask: Set<(s: Small | null) => void>; stop: AbortController | null }>();
let running = 0;

const keyOf = (path: string, modified: number) => `${modified}|${path}`;

function next(): void {
  while (running < AT_ONCE) {
    // the newest wish first: that is what is in sight now
    const all = [...waiting.entries()].filter(([, w]) => !w.stop);
    const one = all[all.length - 1];
    if (!one) return;
    const [key, w] = one;
    w.stop = new AbortController();
    running++;
    void load(w.path, w.stop.signal)
      .then((s) => {
        kept.set(key, s);
        if (kept.size > MOST) forget();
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

async function load(path: string, signal: AbortSignal): Promise<Small | null> {
  const r = await fetch(picture(`/thumb?p=${encodeURIComponent(path)}`), { signal });
  if (!r.ok) return null;
  const n = Number(r.headers.get("x-length"));
  return { url: URL.createObjectURL(await r.blob()), length: n > 0 ? n : null };
}

function forget(): void {
  for (const [k, s] of kept) {
    if (kept.size <= MOST * 0.8) return;
    kept.delete(k);
    if (s) URL.revokeObjectURL(s.url);
  }
}

/** Calls back with the picture (at once when it is there), or with null when there is none. The answer ends the wish. */
export function small(path: string, modified: number, cb: (s: Small | null) => void): () => void {
  const key = keyOf(path, modified);
  const have = kept.get(key);
  if (have !== undefined) {
    // the last used are the last to go
    kept.delete(key);
    kept.set(key, have);
    cb(have);
    return () => {};
  }
  let w = waiting.get(key);
  if (!w) waiting.set(key, (w = { path, ask: new Set(), stop: null }));
  w.ask.add(cb);
  queueMicrotask(next);
  return () => {
    w.ask.delete(cb);
    if (w.ask.size) return;
    w.stop?.abort();
    if (waiting.get(key) === w) waiting.delete(key);
  };
}
export const have = (path: string, modified: number): Small | null => kept.get(keyOf(path, modified)) ?? null;
