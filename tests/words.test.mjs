// Both languages say the same things, and every word the app sends is known.
import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import { lib, read, sentEvents } from "./load.mjs";
const { dict } = await lib("i18n");
const { COMMANDS, EVENTS } = await lib("backend");
const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join();
const rust = readdirSync(new URL("../src-tauri/src", import.meta.url)).filter((f) => f.endsWith(".rs")).map((f) => [f, read(`src-tauri/src/${f}`)]);
const ui = ["src/lib", "src/routes", "src/routes/menu"].flatMap((d) => readdirSync(new URL(`../${d}`, import.meta.url)).filter((f) => /\.(ts|svelte)$/.test(f) && f !== "i18n.ts").map((f) => read(`${d}/${f}`))).join("\n");

test("Turkish and English have the same words with the same gaps", () => {
  assert.deepEqual(Object.keys(dict.tr).sort(), Object.keys(dict.en).sort());
  for (const k of Object.keys(dict.en)) {
    assert.equal(holes(dict.tr[k]), holes(dict.en[k]), k);
    assert.ok(dict.tr[k].trim() && dict.en[k].trim(), k);
    assert.ok(!/[—–]/.test(dict.tr[k] + dict.en[k]), `a dash in ${k}`);
  }
});

test("page and app know the same commands and events", () => {
  const lib = rust.find(([f]) => f === "lib.rs")[1];
  const handler = lib.slice(lib.indexOf("generate_handler!["), lib.indexOf("]", lib.indexOf("generate_handler![") + 20));
  const known = [...handler.matchAll(/(?:commands|updater|tray|update)::(\w+)/g)].map((m) => m[1]).sort();
  assert.deepEqual([...COMMANDS].sort(), known);
  const sent = sentEvents("lu");
  for (const e of Object.values(EVENTS)) assert.ok(sent.has(e), e);
  // (the shared package's notice window, and its one main window that opens Settings: there are none here)
  const others = ["lu://toast", "lu://open-update", "lu://open-settings"];
  assert.deepEqual([...sent].filter((e) => !Object.values(EVENTS).includes(e) && !others.includes(e)), []);
});

test("every word of the app is in the dictionary", () => {
  const missing = [];
  // the picture engine's own words for what went wrong
  const engine = read("crates/lu-image/src/lib.rs");
  for (const m of engine.matchAll(/Error::\w+(?:\(_\))? => "(\w+)"/g)) assert.ok(m[1] in dict.en, m[1]);
  for (const [f, text] of rust) {
    const code = text.split("#[cfg(test)]")[0];
    for (const m of code.matchAll(/(?:\.say\(|say\(&\w+, )(?:"\w+", )?"(\w+)"|Err\("(\w+)"\.(?:into|to_string)\(\)\)|"key": "(\w+)"/g)) {
      const k = m[1] ?? m[2] ?? m[3];
      if (!(k in dict.en) && !["unknown", "no_offer"].includes(k)) missing.push(`${f}: ${k}`);
    }
  }
  assert.deepEqual(missing, []);
});

test("no word lies about unused", () => {
  const all = ui + rust.map(([, t]) => t).join("\n") + read("crates/lu-image/src/lib.rs");
  const unused = Object.keys(dict.en).filter((k) => !new RegExp(`\\b${k}\\b`).test(all) && !/^(accent_|keep_|sort_|fmt_|ratio_|kind_|err_|update_)/.test(k));
  assert.deepEqual(unused, []);
});
