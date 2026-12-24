/** What the keys and the menus do. */
import type { Action } from "./keys";
import { call } from "./backend";
import { pathOf, step, type Grid, type Step } from "./gallery";
import { store } from "./store.svelte";

/** The gallery lays itself out; the arrow keys need to know how. */
export const galleryNow: { grid: Grid | null; page: number } = { grid: null, page: 600 };

function walk(how: Step, shift: boolean): void {
  const g = galleryNow.grid;
  if (!g) return;
  const i = step(g, store.cursor, how, galleryNow.page);
  const row = store.list.rows[i];
  if (!row) return;
  const p = pathOf(row, store.list.folder);
  store.cursor = i;
  if (shift && store.anchor) {
    const order = store.list.rows.map((r) => pathOf(r, store.list.folder));
    const [a, b] = [order.indexOf(store.anchor), i];
    store.chosen = new Set(order.slice(Math.min(a, b), Math.max(a, b) + 1));
  } else {
    store.chosen = new Set([p]);
    store.anchor = p;
  }
}

const VOLUME = 5;

/** In the gallery these need something chosen: the picture behind it is not meant. */
const CHOSEN: ReadonlySet<Action> = new Set(["trash", "erase", "star", "rename", "copyFile", "explorer", "export"]);

/** `held`: the key is held down; `shift` matters only in the gallery. */
export function run(a: Action, held = false, shift = false): void {
  const s = store;
  if (s.gallery) {
    const walks: Partial<Record<Action, Step>> = { left: "left", right: "right", louder: "up", quieter: "down", first: "first", last: "last", previous: "pageUp", next: "pageDown" };
    const w = walks[a];
    if (w) return walk(w, shift);
    if (a === "zoomIn" || a === "zoomOut") return void s.set({ gallery_thumb: Math.round(Math.max(96, Math.min(280, s.settings.gallery_thumb * (a === "zoomIn" ? 1.15 : 1 / 1.15)))) });
    if (a === "selectAll") return void (s.chosen = new Set(s.list.rows.map((r) => pathOf(r, s.list.folder))));
    if (a === "enter") return s.toggleGallery(false);
  }
  const picked = s.picked();
  if (picked && !picked.length && CHOSEN.has(a)) return;
  const film = !!s.film?.open;
  switch (a) {
    case "left":
    case "right":
      return void s.arrow(a === "right", held);
    case "seekBack":
      return s.seekBy(-5);
    case "seekForward":
      return s.seekBy(5);
    case "previous":
      return s.go(-1, held);
    case "next":
      return s.go(1, held);
    case "first":
      return s.goIndex(0);
    case "last":
      return s.goIndex(Math.max(0, (s.state?.count ?? 1) - 1));
    case "play":
      return s.playPause();
    case "frameBack":
    case "frameForward":
      return void (film && s.filmDo("frame", a === "frameBack" ? -1 : 1));
    case "slower":
    case "faster":
      return s.speed(a);
    case "speedOne":
      return film && s.film!.speed !== 1 ? s.speed(1) : undefined;
    case "loop":
      if (film) void s.filmDo("loop").then(() => setTimeout(() => s.film && s.flash(s.text(s.film.loop ? "loopOn" : "loopOff"), "loop"), 60));
      return;
    case "ab":
      if (film && !s.film!.live) void s.filmDo("ab").then(() => setTimeout(() => s.film && s.flash(s.text(s.film.b !== null ? "abOn" : s.film.a !== null ? "abStart" : "abOff"), "loop"), 60));
      return;
    case "mute":
      if (film && s.film!.hasSound) {
        s.flash(s.text(s.film!.muted ? "unmuted" : "muted"), s.film!.muted ? "sound" : "mute");
        void s.filmDo("mute");
      }
      return;
    case "louder":
      return s.volume(VOLUME);
    case "quieter":
      return s.volume(-VOLUME);
    case "nextSubtitle":
      return void ((s.film?.subs?.length ?? 0) && s.filmDo("next_sub"));
    case "nextAudio":
      return void ((s.film?.audio?.length ?? 0) > 1 && s.filmDo("next_audio"));
    case "saveFrame":
      return void s.saveFrame();
    case "gallery":
      return s.toggleGallery();
    case "star":
      return void ((s.now || picked?.length) && s.star(picked));
    case "turnRight":
      return s.turn(1);
    case "turnLeft":
      return s.turn(-1);
    case "fit":
    case "fill":
    case "actual":
      return s.look(a);
    case "zoomIn":
      return s.zoom(1.2);
    case "zoomOut":
      return s.zoom(1 / 1.2);
    case "full":
      return s.win("full");
    case "slideshow":
      return s.slide.on ? s.stopSlides() : s.startSlides();
    case "details":
      return s.toggleDetails();
    case "edit":
      return void s.work("light");
    case "marks":
      return void s.work("marks");
    case "crop":
      return void s.work("light", true);
    case "export":
      return s.openExport(picked);
    case "readText":
      return void s.readText();
    case "copyFile":
      return s.marking ? void s.cmd("copy_marked", { marks: s.marks }).then((r) => r !== undefined && s.say("success", "copiedImage", { ms: 2200 })) : void ((s.now || picked?.length) && s.copy("files", picked));
    case "copyImage":
      return void (s.now && s.copy("image"));
    case "saveAs":
      return s.desk ? void (s.desk.changed && s.saveWork(false)) : void s.saveAs();
    case "print":
      return void (s.now && s.now.kind !== "film" && s.outside("print"));
    case "rename":
      return s.leave(() => s.askRename(picked?.length === 1 ? picked[0] : null));
    case "trash":
      return s.marking ? undefined : s.leave(() => void ((s.now || picked?.length) && s.trash(picked)));
    case "erase":
      return s.leave(() => s.askErase(picked));
    case "undo":
      return s.marking ? s.undoMark() : s.desk ? s.undoEdit() : void s.undo();
    case "redo":
      return s.marking ? s.redoMark() : s.desk ? s.redoEdit() : undefined;
    case "openFile":
    case "openFolder":
      return s.leave(() => void s.cmd("open_dialog", { folder: a === "openFolder" }));
    case "explorer":
      return s.outside("explorer", picked?.[0]);
    case "settings":
      return void (s.sheet = s.sheet ? null : "general");
    case "about":
      return void (s.sheet = "about");
    case "shortcuts":
      return void (s.dialog = s.dialog?.kind === "shortcuts" ? null : { kind: "shortcuts" });
    case "newWindow":
      return s.win("new");
    case "close":
      return s.win("close");
    case "quit":
      return s.win("quit");
    case "enter":
      return s.crop ? s.applyCrop() : undefined;
    case "before":
      return s.showBefore(true);
    case "escape":
      return escape();
  }
}

/** Esc undoes the last thing that was opened (4.8). */
export function escape(): void {
  const s = store;
  if (s.menu) return void (s.menu = null);
  if (s.crop) return s.cancelCrop();
  if (s.words) return void (s.words = null);
  if (s.desk) return s.leave(() => {});
  if (s.gallery) return s.toggleGallery(false);
  if (s.slide.on) {
    s.stopSlides();
    return s.full ? s.win("window") : undefined;
  }
  if (s.full) return s.win("window");
  if (s.details) return void (s.details = false);
  if (s.film?.live) return void call("film", { what: "pause", value: null });
  if (s.film?.open && !s.film.paused) return void s.filmDo("pause");
}
