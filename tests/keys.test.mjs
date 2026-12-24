import test from "node:test";
import assert from "node:assert/strict";
import { lib } from "./load.mjs";
const { actionOf, SHORTCUT, shortcut } = await lib("keys");
const { dict } = await lib("i18n");

/** "Ctrl+Shift+x" -> what the window hears. */
const press = (text) => {
  const parts = text.split("+").filter(Boolean);
  const key = text.endsWith("+") ? "+" : parts.pop();
  return { key, ctrl: text.includes("Ctrl+"), shift: text.includes("Shift+"), alt: text.includes("Alt+") };
};
const act = (text, place = "view") => actionOf(press(text), place);

test("the keys of Lumina 1.x still do what they did", () => {
  const all = {
    ArrowLeft: "left", ArrowRight: "right", "Shift+ArrowLeft": "seekBack", "Shift+ArrowRight": "seekForward", "Ctrl+ArrowLeft": "frameBack", a: "previous", D: "next", PageDown: "next", Home: "first",
    " ": "play", ",": "frameBack", ".": "frameForward", "[": "slower", ">": "faster", Backspace: "speedOne", "Ctrl+l": "loop", k: "ab", m: "mute", ArrowUp: "louder", v: "nextSubtitle", b: "nextAudio", s: "saveFrame",
    g: "gallery", f: "star", r: "turnRight", l: "turnLeft", 0: "fit", 1: "actual", 2: "fill", "+": "zoomIn", "-": "zoomOut", F11: "full", F5: "slideshow", e: "edit", p: "marks", c: "crop", t: "readText",
    "Ctrl+c": "copyFile", "Ctrl+Shift+C": "copyImage", "Ctrl+s": "saveAs", "Ctrl+p": "print", F2: "rename", Delete: "trash", "Shift+Delete": "erase", "Ctrl+z": "undo", "Ctrl+o": "openFile", "Ctrl+Shift+O": "openFolder",
    "Ctrl+e": "explorer", "Ctrl+,": "settings", F1: "about", "Shift+?": "shortcuts", "Ctrl+w": "close", "Ctrl+q": "quit", "Alt+Enter": "details", "Ctrl+Shift+X": "export", "Ctrl+Shift+R": "turnLeft",
  };
  for (const [k, a] of Object.entries(all)) assert.equal(act(k), a, k);
});

test("the Turkish keyboard's i, and keys that mean nothing", () => {
  for (const key of ["i", "I", "ı", "İ"]) assert.equal(actionOf({ key, ctrl: false, shift: false, alt: false }, "view"), "details", key);
  for (const k of ["x", "Ctrl+f", "Ctrl+g", "F3", "F7", "Alt+c", "Tab"]) assert.equal(act(k), null, k);
});

test("while something is being done, keys that would spoil it are quiet", () => {
  for (const k of ["Delete", "e", "ArrowRight", "F5", "Ctrl+s"]) assert.equal(act(k, "crop"), null, k);
  assert.equal(act("Enter", "crop"), "enter");
  assert.equal(act("r", "crop"), "turnRight");
  for (const k of ["ArrowRight", "g", "0"]) assert.equal(act(k, "marks"), null, k);
  assert.equal(act("Delete", "marks"), "trash");
  for (const k of [" ", "t", "f", "F5"]) assert.equal(act(k, "edit"), null, k);
  assert.equal(act("o", "edit"), "before");
  for (const k of [" ", "e", "c", "r", "1"]) assert.equal(act(k, "gallery"), null, k);
  assert.equal(act("Ctrl+a", "gallery"), "selectAll");
});

test("every shortcut a menu shows really does that", () => {
  const names = { Space: " ", Del: "Delete", "←": "ArrowLeft", "→": "ArrowRight", "−": "-" };
  for (const [a, text] of Object.entries(SHORTCUT)) {
    const keys = text.split("+");
    const last = text === "+" ? "+" : keys.pop();
    const p = { key: names[last] ?? last, ctrl: text.includes("Ctrl"), shift: text.includes("Shift"), alt: false };
    const got = actionOf(p, a === "selectAll" ? "gallery" : "view");
    assert.ok(got === a || (a === "previous" && got === "left") || (a === "next" && got === "right"), `${text} -> ${got}, not ${a}`);
  }
  assert.equal(shortcut("play", true), "Boşluk");
  assert.equal(shortcut("play", false), "Space");
  assert.equal(shortcut("quit", true), "Ctrl+Q");
  assert.ok(dict);
});
