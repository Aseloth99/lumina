// The word over the picture while zooming: fitted and filled by name, and one bubble that stays where it is.
import test from "node:test";
import assert from "node:assert/strict";
import { lib, read } from "./load.mjs";
const { placeText } = await lib("format");

test("fitted and filled have a name, other sizes are a percentage", () => {
  const say = (place, scale, lang = "tr") => placeText({ place, scale }, lang);
  assert.deepEqual([say("fit", 0.37), say("fill", 0.52), say("free", 0.9)], ["Sığdır", "Doldur", "%90"]);
  assert.deepEqual([say("fit", 0.37, "en"), say("fill", 0.52, "en"), say("free", 0.9, "en")], ["Fit", "Fill", "90%"]);
  assert.equal(say("free", 0.001), "%1");
});

test("the bubble is not made anew with every step of a zoom (it trembled)", () => {
  const page = read("src/routes/+page.svelte");
  const at = page.indexOf('class="osd"');
  assert.ok(at > 0 && !page.slice(at - 60, at).includes("{#key"));
  assert.ok(!/animation/.test(page.slice(page.indexOf("  .osd {"), page.indexOf("}", page.indexOf("  .osd {")))));
});
