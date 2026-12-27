import test from "node:test";
import assert from "node:assert/strict";
import { lib } from "./load.mjs";
const { GAP, choose, grid, nameOf, pathOf, stay, step, visible } = await lib("gallery");
const day = (d) => new Date(2026, 5, d, 12).getTime();
const rows = (...days) => days.map((d, i) => [`${i}.jpg`, "photo", 1, day(d), false, false, 0]);

test("the tiles fill the width, a day begins a new row", () => {
  const g = grid(rows(1, 1, 1, 1, 2, 3, 3), 500, 150, true);
  assert.equal(g.tiles[0].w, g.tiles[0].h);
  assert.ok(Math.abs(g.tiles[0].w * 3 + GAP * 2 - 500) < 1e-9);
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
    assert.ok(g.tiles[a].y + g.tiles[a].h >= top && g.tiles[b - 1].y < top + 700);
    assert.ok(a === 0 || g.tiles[a - 1].y + g.tiles[a - 1].h < top);
    assert.ok(b === g.tiles.length || g.tiles[b].y >= top + 700);
  }
  assert.deepEqual(visible(g, g.height + 999, g.height + 1999), [0, 0]);
});

// photos lying and standing, a very wide and a very narrow one
const FORMS = [1.5, 1.5, 0.67, 1.78, 1.5, 0.75, 9, 1, 0.1, 1.33, 1.5, 0.67, 1.5];
const forms = (n) => Float32Array.from({ length: n }, (_, i) => FORMS[(i * 7) % FORMS.length]);
const sameDay = (n) => rows(...Array(n).fill(1));

test("the gallery view: whole pictures, every row as wide as the page", () => {
  for (const [width, high] of [[1200, 176], [700, 96], [1900, 280], [430, 176]]) {
    const s = forms(200);
    const g = grid(sameDay(200), width, high, false, s);
    assert.deepEqual(g.tiles.map((t) => t.i), [...Array(200).keys()]);
    assert.deepEqual(g.lines.flatMap((l) => [l.from, l.to]).slice(1, -1).filter((_, i) => i % 2).map(Number), g.lines.slice(1).map((l) => l.from));
    g.lines.slice(0, -1).forEach((l, n) => {
      const last = g.tiles[l.to - 1];
      assert.ok(Math.abs(last.x + last.w - width) < 0.5, `${width} ${n}: ${last.x + last.w}`);
      assert.ok(l.h > high * 0.55 && l.h < high * 1.8, `${width} ${high} ${n}: ${l.h}`);
      assert.ok(Math.abs(g.lines[n + 1].y - l.y - l.h - GAP) < 1e-6);
    });
    for (const t of g.tiles) if (s[t.i] > 0.42 && s[t.i] < 3.4) assert.ok(Math.abs(t.w / t.h - s[t.i]) < 1e-3);
  }
});

test("the gallery view: a day's last row is not stretched, days stay apart", () => {
  const g = grid(rows(1, 2, 2), 1200, 176, true, [1.5, 1.5, 0.67]);
  assert.deepEqual(g.lines.map((l) => [l.from, l.to, l.h]), [[0, 1, 176], [1, 3, 176]]);
  assert.equal(g.heads.length, 2);
  assert.deepEqual(grid([], 1200, 176, true, []).tiles, []);
});

test("the gallery view: up and down go to the nearest one", () => {
  const g = grid(sameDay(60), 1000, 176, false, forms(60));
  for (const [a, b] of [["down", "up"], ["pageDown", "pageUp"]]) {
    let i = 3;
    for (let n = 0; n < 40; n++) {
      const to = step(g, i, a, 700);
      assert.ok(to >= i && to < 60);
      const [t, u] = [g.tiles[i], g.tiles[to]];
      if (u.y > t.y && a === "down" && to < 59) assert.ok(u.x <= t.x + t.w / 2 && u.x + u.w + GAP >= t.x + t.w / 2, `${i} -> ${to}`);
      i = to;
    }
    assert.ok(i >= g.lines.at(-1).from);
    for (let n = 0; n < 40; n++) i = step(g, i, b, 700);
    assert.ok(i < g.lines[0].to);
  }
  // a page is more than a row and less than what is seen
  const far = g.tiles[step(g, 0, "pageDown", 700)].y;
  assert.ok(far > g.lines[1].y && far < 700, `${far}`);
});

test("what is in sight stays there when the tiles are laid out anew", () => {
  const all = sameDay(3000);
  const [old, now] = [grid(all, 1200, 176, false), grid(all, 1200, 176, false, forms(3000))];
  const same = (i) => i;
  const top = old.height / 2;
  const at = visible(old, top, top + 700)[0] + 9;
  const to = stay(old, now, top, 700, at, same);
  assert.ok(Math.abs(now.tiles[at].y + now.tiles[at].h / 2 - to - (old.tiles[at].y + old.tiles[at].h / 2 - top)) < 1);
  // the one with the keys is far away: then the first in sight
  const other = stay(old, now, top, 700, 5, same);
  const [a, b] = visible(now, other, other + 700);
  assert.ok(a <= at && b > at - 9);
  assert.equal(stay(old, now, 0, 700, 5, same), 0);
  // it is gone from the list
  assert.equal(stay(old, now, top, 700, at, () => -1), top);
});

test("the gallery view is quick for very many files", () => {
  const [all, s] = [sameDay(50_000), forms(50_000)];
  const t = performance.now();
  const g = grid(all, 1600, 176, false, s);
  assert.equal(g.tiles.length, 50_000);
  assert.ok(performance.now() - t < 400);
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
