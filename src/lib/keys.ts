/** Which key does what (docs/lumina1_spec.md 7.6). Pure: tests/keys.test.mjs goes through the whole table. */
export type Action =
  | "left" | "right" | "seekBack" | "seekForward" | "previous" | "next" | "first" | "last"
  | "play" | "frameBack" | "frameForward" | "slower" | "faster" | "speedOne" | "loop" | "ab" | "mute" | "louder" | "quieter" | "nextSubtitle" | "nextAudio" | "saveFrame"
  | "gallery" | "star" | "turnRight" | "turnLeft" | "fit" | "actual" | "fill" | "zoomIn" | "zoomOut" | "full" | "slideshow" | "details" | "edit" | "marks" | "crop" | "export" | "readText"
  | "copyFile" | "copyImage" | "saveAs" | "print" | "rename" | "trash" | "erase" | "undo" | "redo" | "selectAll"
  | "openFile" | "openFolder" | "explorer" | "settings" | "about" | "shortcuts" | "newWindow" | "close" | "quit" | "enter" | "escape" | "before";

export interface Press {
  key: string;
  ctrl: boolean;
  shift: boolean;
  alt: boolean;
}
/** What the window is doing: some keys mean another thing then, or nothing. */
export type Place = "view" | "gallery" | "edit" | "crop" | "marks";

const PLAIN: Record<string, Action> = {
  a: "previous", d: "next", pageup: "previous", pagedown: "next", home: "first", end: "last",
  g: "gallery", " ": "play", ",": "frameBack", ".": "frameForward", "[": "slower", "<": "slower", "]": "faster", ">": "faster", backspace: "speedOne",
  m: "mute", arrowup: "louder", arrowdown: "quieter", v: "nextSubtitle", b: "nextAudio", s: "saveFrame", k: "ab", f: "star", r: "turnRight", l: "turnLeft",
  "0": "fit", "1": "actual", "2": "fill", "+": "zoomIn", "=": "zoomIn", "-": "zoomOut", "−": "zoomOut", f11: "full", f5: "slideshow", i: "details", e: "edit", p: "marks", c: "crop", t: "readText", o: "before",
  f2: "rename", delete: "trash", f1: "about", "?": "shortcuts", enter: "enter", escape: "escape", arrowleft: "left", arrowright: "right",
};
const CTRL: Record<string, Action> = {
  arrowleft: "frameBack", arrowright: "frameForward", arrowdown: "slower", arrowup: "faster", l: "loop", r: "turnRight", "0": "fit", "1": "actual", "2": "fill", "+": "zoomIn", "=": "zoomIn", "-": "zoomOut",
  i: "details", c: "copyFile", s: "saveAs", p: "print", z: "undo", y: "redo", a: "selectAll", o: "openFile", e: "explorer", ",": "settings", n: "newWindow", w: "close", q: "quit",
};
const CTRL_SHIFT: Record<string, Action> = { r: "turnLeft", x: "export", c: "copyImage", s: "saveAs", o: "openFolder", e: "explorer", z: "redo" };
const SHIFT: Record<string, Action> = { arrowleft: "seekBack", arrowright: "seekForward", delete: "erase" };

const IN_GALLERY: ReadonlySet<Action> = new Set([
  "gallery", "star", "trash", "erase", "undo", "full", "rename", "copyFile", "openFile", "openFolder", "explorer", "settings", "quit", "close", "about", "shortcuts", "escape", "enter", "selectAll", "newWindow", "zoomIn", "zoomOut", "export",
  "left", "right", "louder", "quieter", "first", "last", "previous", "next",
]);
const IN_MARKS: ReadonlySet<Action> = new Set(["full", "quit", "close", "escape", "undo", "redo", "saveAs", "copyFile", "copyImage", "trash"]);
const IN_CROP: ReadonlySet<Action> = new Set(["enter", "escape", "full", "turnRight", "turnLeft"]);
/** Not while a picture is being edited: they would leave it or need it whole. */
const NOT_IN_EDIT: ReadonlySet<Action> = new Set(["play", "saveFrame", "readText", "copyImage", "print", "star", "slideshow", "slower", "faster", "speedOne", "loop", "ab", "mute", "louder", "quieter", "nextSubtitle", "nextAudio", "frameBack", "frameForward"]);

/** The action of a key press; null: none. Letters work in both cases and with the Turkish layout. */
export function actionOf(p: Press, place: Place): Action | null {
  let k = p.key.toLowerCase();
  // Turkish capital I and dotless ı on the key of "i"
  if (p.key === "İ" || p.key === "ı" || p.key === "I") k = "i";
  let a: Action | undefined;
  if (p.alt) a = k === "enter" ? "details" : k === "f4" ? "close" : undefined;
  else if (p.ctrl && p.shift) a = CTRL_SHIFT[k] ?? (k === "+" || k === "=" ? "zoomIn" : undefined);
  else if (p.ctrl) a = CTRL[k];
  // Shift changes the characters themselves ("?", "+", "<"), so only a few keys mean something else with it
  else a = (p.shift ? SHIFT[k] : undefined) ?? PLAIN[k];
  if (!a) return null;
  if (place === "gallery") return IN_GALLERY.has(a) ? a : null;
  if (place === "marks") return IN_MARKS.has(a) ? a : null;
  if (place === "crop") return IN_CROP.has(a) ? a : null;
  if (place === "edit") return NOT_IN_EDIT.has(a) ? null : a;
  return a;
}

/** The name of a shortcut as the menus write it. `Space` is the only one with a Turkish name. */
export const SHORTCUT: Partial<Record<Action, string>> = {
  play: "Space", loop: "Ctrl+L", frameBack: ",", frameForward: ".", saveFrame: "S", star: "F", copyFile: "Ctrl+C", copyImage: "Ctrl+Shift+C", readText: "T", saveAs: "Ctrl+S", export: "Ctrl+Shift+X", rename: "F2",
  crop: "C", edit: "E", marks: "P", print: "Ctrl+P", explorer: "Ctrl+E", turnRight: "R", turnLeft: "L", full: "F11", slideshow: "F5", fit: "0", actual: "1", fill: "2", trash: "Del", erase: "Shift+Del", undo: "Ctrl+Z", redo: "Ctrl+Y",
  details: "I", openFile: "Ctrl+O", openFolder: "Ctrl+Shift+O", gallery: "G", settings: "Ctrl+,", about: "F1", shortcuts: "?", newWindow: "Ctrl+N", close: "Ctrl+W", quit: "Ctrl+Q", zoomIn: "+", zoomOut: "−", mute: "M", ab: "K",
  previous: "←", next: "→", selectAll: "Ctrl+A", nextSubtitle: "V", nextAudio: "B", slower: "[", faster: "]", speedOne: "Backspace",
};
export const shortcut = (a: Action, turkish: boolean): string => (a === "play" && turkish ? "Boşluk" : (SHORTCUT[a] ?? ""));
