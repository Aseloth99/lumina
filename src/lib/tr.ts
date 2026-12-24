import { fill, isKey, t, type Key } from "./i18n";
import { store } from "./store.svelte";

/** Translate in the language shown now (reactive inside components). */
export const tr = (key: Key): string => t(store.lang, key);

/** Translate and fill placeholders: trf("movedTo", { name }). */
export const trf = (key: Key, vars: Record<string, string | number>): string => fill(t(store.lang, key), vars);

/** Something the app sent: a key (`{arg}` is filled), or words of its own. */
export const tx = (key: string, arg = ""): string => (isKey(key) ? fill(t(store.lang, key), { arg }) : key);
