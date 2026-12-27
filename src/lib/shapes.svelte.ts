/**
 * How wide every file's picture is for its height: the gallery view lays its rows out with it. The app reads it from the
 * files' first bytes; what that does not tell (films, raw files) comes with the small picture.
 */
import type { Row } from "./api";
import { call } from "./backend";
import { pathOf } from "./gallery";

const PHOTO = 3 / 2;
const FILM = 16 / 9;
/** Files asked for at once. */
const PART = 300;
/** Files around the one in sight that come before the rows are shown. */
const NEAR = 2400;

const known = new Map<string, number>();
const keyOf = (path: string, modified: number) => `${modified}|${path}`;

class Shapes {
  /** Goes up when something new is known. */
  version = $state(0);
  #timer: ReturnType<typeof setTimeout> | undefined;

  of(rows: readonly Row[], folder: string | null): Float32Array {
    void this.version;
    return Float32Array.from(rows, (r) => known.get(keyOf(pathOf(r, folder), r[6])) ?? (r[1] === "film" ? FILM : PHOTO));
  }

  /** What a small picture tells. Several come one after the other: the rows move once. */
  learn(path: string, modified: number, ratio: number): void {
    const key = keyOf(path, modified);
    const old = known.get(key);
    if (!(ratio > 0) || (old && Math.abs(old / ratio - 1) < 0.02)) return;
    known.set(key, ratio);
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => this.version++, 180);
  }

  /** Asks for all that is not known yet. Resolves when the part around `at` is there. */
  async ask(rows: readonly Row[], folder: string | null, at: number, over: () => boolean): Promise<void> {
    const open = rows.map((r) => [pathOf(r, folder), r[6]] as const).filter(([p, m]) => !known.has(keyOf(p, m)));
    if (!open.length) return;
    const from = open.length <= NEAR ? 0 : Math.max(0, Math.min(open.length - NEAR, Math.round((at / Math.max(1, rows.length)) * open.length) - NEAR / 2));
    await this.#read(open.slice(from, from + NEAR), over);
    void this.#read([...open.slice(0, from), ...open.slice(from + NEAR)], over);
  }

  /** The rows move once, at the end. */
  async #read(files: (readonly [string, number])[], over: () => boolean): Promise<void> {
    let some = false;
    for (let from = 0; from < files.length && !over(); from += PART) {
      const part = files.slice(from, from + PART);
      try {
        const got = await call<(number | null)[]>("shapes", { paths: part.map((f) => f[0]) });
        part.forEach(([p, m], i) => got[i] && known.set(keyOf(p, m), got[i]));
        some = true;
      } catch {
        // the small pictures will tell
      }
    }
    if (some) this.version++;
  }
}
export const shapes = new Shapes();
