import test from "node:test";
import assert from "node:assert/strict";
import { lib } from "./load.mjs";
const { GAP, choose, grid, nameOf, pathOf, step, visible } = await lib("gallery");
const day = (d) => new Date(2026, 5, d, 12).getTime();
const rows = (...days) => days.map((d, i) => [`${i}.jpg`, "photo", 1, day(d), false, false, 0]);

test("the tiles fill the width, a day begins a new row", () => {
  const g = grid(rows(1, 1, 1, 1, 2, 3, 3), 500, 150, true);
  assert.equal(g.columns, 3);
  assert.ok(Math.abs(g.side * 3 + GAP * 2 - 500) < 1e-9);
  assert.deepEqual(g.heads.map((h) => [h.from, h.to]), [[0, 4], [4, 5], [5, 7]]);
  assert.deepEqual(g.lines.map((l) => [l.from, l.to]), [[0, 3], [3, 4], [4, 5], [5, 7]]);
  assert.equal(grid(rows(1, 2, 3), 500, 150, false).heads.length, 0);
  assert.equal(grid([], 500, 150, true).height, 0);
});

test("the arrow keys go where the eye expects", () => {
  const g = grid(rows(1, 1, 1, 1, 2, 3, 3), 500, 150, true);
  assert.equal(step(g, 1, "down", 400), 3); // the row below is shorter: its last tile
  assert.equal(step(g, 3, "down", 400), 4);
  assert.equal(step(g, 5, "up", 400), 4);
  assert.equal(step(g, 0, "up", 400), 0);
  assert.equal(step(g, 6, "right", 400), 6);
  assert.equal(step(g, 2, "last", 400), 6);
  assert.equal(step(g, -1, "down", 400), 0);
  assert.equal(step(grid([], 500, 150, true), 0, "down", 400), -1);
});

test("only what is in sight is made, however many there are", () => {
  const g = grid(Array.from({ length: 50_000 }, (_, i) => [`${i}`, "photo", 1, day(1) + Math.floor(i / 37) * 86_400_000, false, false, 0]), 1200, 176, true);
  for (const top of [0, 5000, g.height / 2, g.height - 700]) {
    const [a, b] = visible(g, top, top + 700);
    assert.ok(b - a > 0 && b - a < 60, `${a} ${b}`);
    assert.ok(g.tiles[a].y + g.side >= top && g.tiles[b - 1].y < top + 700);
    assert.ok(a === 0 || g.tiles[a - 1].y + g.side < top);
    assert.ok(b === g.tiles.length || g.tiles[b].y >= top + 700);
  }
  assert.deepEqual(visible(g, g.height + 999, g.height + 1999), [0, 0]);
});

test("Ctrl adds and takes away, Shift takes everything between", () => {
  const all = ["a", "b", "c", "d", "e"];
  assert.deepEqual([...choose(new Set(["a"]), all, "a", "c", false, false)], ["c"]);
  assert.deepEqual([...choose(new Set(["a"]), all, "a", "c", true, false)], ["a", "c"]);
  assert.deepEqual([...choose(new Set(["a", "c"]), all, "a", "c", true, false)], ["a"]);
  assert.deepEqual([...choose(new Set(["d"]), all, "d", "b", false, true)], ["b", "c", "d"]);
  assert.deepEqual([...choose(new Set(["a"]), all, "gone", "b", false, true)], ["b"]);
});

test("the whole path of a row", () => {
  assert.equal(pathOf(["a.jpg"], "D:\\Foto\\"), "D:\\Foto\\a.jpg");
  assert.equal(pathOf(["E:\\b\\a.jpg"], "D:\\Foto"), "E:\\b\\a.jpg");
  assert.equal(pathOf(["\\\\nas\\f\\a.jpg"], null), "\\\\nas\\f\\a.jpg");
  assert.equal(nameOf(["E:\\b\\a.jpg"]), "a.jpg");
});
