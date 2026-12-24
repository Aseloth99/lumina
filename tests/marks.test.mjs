import test from "node:test";
import assert from "node:assert/strict";
import { lib, read } from "./load.mjs";
const { element, spots } = await lib("marks");
const e = await lib("markedit");

test("the window draws a mark exactly as the saved file does (tests/marks.json is shared with the app)", () => {
  for (const { mark, svg } of JSON.parse(read("tests/marks.json"))) assert.equal(mark.tool === "spot" ? spots([mark], 400, 300) : element(mark), svg);
});

const pen = { tool: "pen", points: [[0, 0], [10, 0], [10, 10]], colour: "#ff3b30", width: 2 };
const rect = { tool: "rect", x: 10, y: 10, w: 100, h: 60, colour: "#ff3b30", width: 4 };
const arrow = { tool: "arrow", from: [0, 0], to: [100, 0], colour: "#ff3b30", width: 4 };

test("a click finds the upper mark, an empty rectangle only at its line", () => {
  assert.equal(e.hits(rect, [60, 40], 3), false);
  assert.equal(e.hits({ ...rect, fill: true }, [60, 40], 3), true);
  assert.equal(e.hits(rect, [10, 40], 3), true);
  assert.equal(e.hits(pen, [5, 1], 3), true);
  assert.equal(e.hits(pen, [5, 9], 2), false);
  assert.equal(e.markAt([arrow, { ...arrow }], [50, 0], 3), 1);
  assert.equal(e.markAt([arrow], [50, 40], 3), -1);
});

test("moving and reshaping leave the old mark alone", () => {
  const before = JSON.stringify([pen, rect, arrow]);
  assert.deepEqual(e.shifted(pen, 5, 7).points[0], [5, 7]);
  assert.deepEqual([e.shifted(rect, 5, 7).x, e.shifted(rect, 5, 7).y], [15, 17]);
  for (const g of e.grips(rect)) {
    const r = e.reshaped(rect, g.id, [200, 200]);
    assert.ok(r.w > 0 && r.h > 0, g.id);
  }
  assert.deepEqual(e.reshaped(arrow, e.grips(arrow)[1].id, [50, 50]).to, [50, 50]);
  assert.equal(JSON.stringify([pen, rect, arrow]), before);
});

test("with Shift: squares, and lines in steps of 15 degrees", () => {
  const b = e.boxOf([10, 10], [-40, 30], true);
  assert.equal(b.w, b.h);
  assert.deepEqual([b.x + b.w, b.y], [10, 10]);
  const [x, y] = e.stepped([0, 0], [100, 4]);
  assert.ok(Math.abs(y) < 1e-9 && x > 99);
});

test("a hand-drawn line loses points, not its shape", () => {
  const p = Array.from({ length: 400 }, (_, i) => [i, 40 * Math.sin(i / 30) + (i % 2) * 0.2]);
  const s = e.simplify(p, 0.6);
  assert.ok(s.length < 120 && s.length > 10, String(s.length));
  assert.deepEqual([s[0], s.at(-1)], [p[0], p.at(-1)]);
  for (const q of p) assert.ok(Math.min(...s.slice(1).map((b, i) => e.distance(q, s[i], b))) < 0.9);
});

test("numbers count on, sizes grow with the level and never vanish", () => {
  assert.equal(e.nextNumber([]), 1);
  assert.equal(e.nextNumber([{ tool: "number", n: 4 }, rect, { tool: "number", n: 2 }]), 5);
  for (const f of [e.lineWidth, e.letterSize]) for (const long of [40, 4000, 12000]) {
    const l = [0, 1, 2, 3].map((n) => f(n, long, 1));
    assert.ok(l[0] > 0 && l.every((v, i) => !i || v > l[i - 1]), String(l));
  }
});
