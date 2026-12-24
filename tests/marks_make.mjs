// Writes tests/marks.json from the window's own code; read it before keeping it.
import { writeFileSync } from "node:fs";
import { element, spots } from "../src/lib/marks.ts";
const c = "#ff3b30";
const marks = [
  { tool: "pen", points: [[1, 2]], colour: c, width: 3 },
  { tool: "pen", points: [[1, 2], [30.5, 40.25]], colour: "#007aff", width: 2.5 },
  { tool: "pen", points: [[1, 2], [11, 12], [21, 6], [40, 80.123]], colour: "bad\"", width: 4 },
  { tool: "highlight", points: [[0, 20], [50, 20], [100, 24]], colour: "#ffcc00", width: 20 },
  { tool: "line", from: [5, 5], to: [95, 5], colour: c, width: 4 },
  { tool: "arrow", from: [10, 10], to: [110, 10], colour: c, width: 4 },
  { tool: "arrow", from: [100, 100], to: [97, 96], colour: "#34c759", width: 6 },
  { tool: "rect", x: 5, y: 6, w: 70, h: 80, colour: c, width: 4 },
  { tool: "rect", x: 5, y: 6, w: 70, h: 80, colour: "#ffffff", width: 4, fill: true },
  { tool: "ellipse", x: 5, y: 6, w: 71, h: 80, colour: c, width: 4 },
  { tool: "text", x: 10, y: 20, text: "Işık <1> & ğ\n\nson", size: 24, colour: "#000000" },
  { tool: "text", x: 10, y: 20, text: "Merhaba", size: 24, colour: "#ffcc00", plate: [90.5, 30] },
  { tool: "number", x: 50, y: 60, n: 12, size: 30, colour: "#af52de" },
  { tool: "blur", x: 1, y: 2, w: 3, h: 4 },
  { tool: "spot", x: 10, y: 20, w: 100, h: 50 },
];
writeFileSync(new URL("marks.json", import.meta.url), JSON.stringify(marks.map((mark) => ({ mark, svg: mark.tool === "spot" ? spots([mark], 400, 300) : element(mark) })), null, 1) + "\n");
