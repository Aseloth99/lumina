import test from "node:test";
import assert from "node:assert/strict";
import { lib } from "./load.mjs";
const { WHOLE, LEAST, aspect, dragged, fitted, isWhole, moved, turned } = await lib("crop");
const near = (a, b, e = 1e-9) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) <= e, `${a} is not ${b}`));
const [W, H] = [4000, 3000];
const k = (r) => (aspect(r, W, H) * H) / W;

test("a ratio follows the picture: tall ones take the tall form", () => {
  assert.equal(aspect("free", W, H), null);
  assert.equal(aspect("16:9", W, H), 16 / 9);
  assert.equal(aspect("16:9", H, W), 9 / 16);
  assert.equal(aspect("16:9", W, H, true), 9 / 16);
  assert.equal(aspect("original", W, H, true), H / W);
  assert.equal(aspect("1:1", H, W), 1);
});

test("choosing a ratio keeps the frame inside and as big as it can be", () => {
  near(fitted(WHOLE, k("1:1")), [0.125, 0, 0.875, 1]);
  const f = fitted([0.8, 0.8, 1, 1], k("16:9"));
  assert.ok(f[0] >= 0 && f[2] <= 1 && f[3] <= 1);
  assert.ok(Math.abs(((f[2] - f[0]) * W) / ((f[3] - f[1]) * H) - 16 / 9) < 1e-9);
});

test("a dragged frame never leaves the picture, never gets thinner than its least, and keeps its ratio", () => {
  let seed = 7;
  const r = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 20000; i++) {
    const a = [r() * 0.6, r() * 0.6];
    const start = [a[0], a[1], a[0] + 0.1 + r() * (0.9 - a[0]), a[1] + 0.1 + r() * (0.9 - a[1])].map((v) => Math.min(1, v));
    const ratio = [null, k("1:1"), k("16:9"), k("original")][i % 4];
    const f0 = ratio ? fitted(start, ratio) : start;
    const at = ["n", "s", "e", "w", "ne", "nw", "se", "sw"][Math.floor(r() * 8)];
    const f = dragged(f0, at, r() * 1.6 - 0.3, r() * 1.6 - 0.3, ratio);
    assert.ok(f[0] >= -1e-9 && f[1] >= -1e-9 && f[2] <= 1 + 1e-9 && f[3] <= 1 + 1e-9, `${at} ${f}`);
    assert.ok(f[2] - f[0] >= LEAST * 0.5 && f[3] - f[1] >= LEAST * 0.5, `${at} ${f}`);
    if (ratio) assert.ok(Math.abs((f[2] - f[0]) / (f[3] - f[1]) - ratio) < 1e-6, `${at} ${f}`);
    // the side across from the handle does not move
    if (!ratio && at.includes("e")) assert.equal(f[0], f0[0]);
  }
});

test("moving stops at the edges; four quarter turns bring it back", () => {
  near(moved([0.2, 0.2, 0.5, 0.6], 5, -5), [0.7, 0, 1, 0.4]);
  let f = [0.1, 0.2, 0.5, 0.9];
  for (let i = 0; i < 4; i++) f = turned(f, 1);
  near(f, [0.1, 0.2, 0.5, 0.9]);
  near(turned(turned(f, 1), -1), f);
  assert.ok(isWhole(WHOLE) && !isWhole([0, 0, 0.9, 1]));
});
