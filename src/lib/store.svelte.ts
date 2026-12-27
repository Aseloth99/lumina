/**
 * The page's copy of what the app knows, and everything the page can do. The app owns the files, the picture and the
 * film; the page shows the last state it was told and sends wishes. A changed setting shows at once.
 */
import type { Adjust, Boot, Desk, ExportOptions, Film, Info, List, Now, OpenWish, Row, Say, Settings, State, View, Words } from "./api";
import { call, errorKey, on } from "./backend";
import { isKey, t, fill, type Key, type Lang } from "./i18n";
import { detectSystemLang, resolveAccent, resolveDesign, resolveLang, resolveTheme } from "./prefs";
import type { Mark } from "./marks";
import { WHOLE, isWhole, turned, type Frame, type Ratio } from "./crop";
import { nameOf, pathOf } from "./gallery";
import type { MenuRow } from "./menus";
import { seconds, placeText, size, clock } from "./format";

export type Sheet = "general" | "view" | "video" | "live" | "update" | "about";
export const SHEETS: readonly Sheet[] = ["general", "view", "video", "live", "update", "about"];

/** `of`: the question is about the file that is shown, and goes with it. */
export type Dialog =
  | { kind: "erase"; paths: string[]; name: string; count: number; pair: boolean; of?: string }
  | { kind: "rename"; path: string; name: string; of?: string }
  | { kind: "leave"; then: () => void }
  | { kind: "overwrite"; of?: string }
  | { kind: "export"; paths: string[] | null; of?: string }
  | { kind: "shortcuts" }
  | { kind: "reset" }
  | null;

export interface Toast {
  seq: number;
  kind: "info" | "success" | "warn" | "error";
  text: string;
  /** A button and what it does. */
  label: string;
  act: (() => void) | null;
  ms: number;
}
export interface MenuAt {
  x: number;
  y: number;
  rows: MenuRow[];
  /** Opened by a button: it opens upwards or downwards from there. */
  from: DOMRect | null;
  compact: boolean;
}
export const NOTHING: Adjust = {
  exposure: 0, contrast: 0, highlights: 0, shadows: 0, saturation: 0, vibrance: 0, temperature: 0, clarity: 0, vignette: 0, sharpness: 0, straighten: 0, rotation: 0, crop: null,
};
export const same = (a: Adjust, b: Adjust): boolean => JSON.stringify({ ...NOTHING, ...a }) === JSON.stringify({ ...NOTHING, ...b });

let seq = 1;

class Store {
  ready = $state(false);
  boot = $state.raw<Boot | null>(null);
  settings = $state.raw<Settings>({} as Settings);
  state = $state.raw<State | null>(null);
  view = $state.raw<View | null>(null);
  list = $state.raw<List>({ rev: 0, folder: null, rows: [] });
  /** Seconds in the film; comes many times a second. */
  time = $state(0);
  systemDark = $state(false);
  systemLang: Lang = detectSystemLang(typeof navigator !== "undefined" ? navigator.language : "");
  calm = $state(false);

  gallery = $state(false);
  /** Files chosen in the gallery (whole paths), and the one the keys stand on. */
  chosen = $state.raw<ReadonlySet<string>>(new Set());
  anchor = $state<string | null>(null);
  cursor = $state(-1);
  details = $state(false);
  info = $state.raw<Info | null>(null);
  sheet = $state<Sheet | null>(null);
  dialog = $state.raw<Dialog>(null);
  menu = $state.raw<MenuAt | null>(null);
  toast = $state.raw<Toast | null>(null);
  /** The big word in the middle for a moment. */
  osd = $state.raw<{ text: string; icon: string } | null>(null);
  dropping = $state(0);
  words = $state.raw<Words | null>(null);
  reading = $state(false);
  busy = $state("");
  slide = $state.raw<{ on: boolean; seq: number }>({ on: false, seq: 0 });
  /** The favourite's little burst. */
  burst = $state(0);

  // ---- the edit panel
  adjust = $state.raw<Adjust>(NOTHING);
  before = $state(false);
  crop = $state.raw<{ frame: Frame; ratio: Ratio; direct: boolean } | null>(null);
  past = $state.raw<Adjust[]>([]);
  future = $state.raw<Adjust[]>([]);

  // ---- marks
  marks = $state.raw<Mark[]>([]);
  marksPast = $state.raw<Mark[][]>([]);
  marksFuture = $state.raw<Mark[][]>([]);

  lang = $derived<Lang>(resolveLang(this.settings.lang ?? "auto", this.systemLang));
  theme = $derived<"dark" | "light">(resolveTheme(this.settings.theme ?? "system", this.systemDark));
  design = $derived(resolveDesign(this.settings.design));
  accent = $derived(resolveAccent(this.settings.accent));
  now = $derived<Now | null>(this.state?.now ?? null);
  film = $derived<Film | null>(this.state?.film ?? null);
  desk = $derived<Desk | null>(this.state?.desk ?? null);
  full = $derived(this.state?.full ?? false);
  editing = $derived(this.desk?.what === "light" && !this.crop?.direct);
  marking = $derived(this.desk?.what === "marks");
  /** A still picture that can be worked on. */
  still = $derived(!!this.now && !this.now.error && this.now.kind !== "film" && this.now.kind !== "vector" && this.now.kind !== "bundle" && !this.now.moves);
  chosenRows = $derived(this.list.rows.filter((r) => this.chosen.has(pathOf(r, this.list.folder))));

  #toastTimer: ReturnType<typeof setTimeout> | undefined;
  #osdTimer: ReturnType<typeof setTimeout> | undefined;
  #sending: Partial<Settings> = {};
  #seek = { sum: 0, at: 0 };

  async init(): Promise<void> {
    await on<State>("state", (s) => this.take(s));
    await on<View>("view", (v) => (this.view = v));
    await on<number>("time", (t) => (this.time = t));
    await on<Settings>("settings", (s) => (this.settings = { ...s, ...this.#sending }));
    await on<Say>("say", (s) => this.say(s.kind ?? "info", s.key, { arg: s.arg }));
    await on<OpenWish>("open", (w) => this.wished(w));
    await on<number>("drop", (n) => (this.dropping = n));
    await on<null>("ended", () => this.filmEnded());
    const b = await call<Boot>("boot");
    if (typeof window !== "undefined") {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      this.systemDark = b.dark;
      mq.addEventListener("change", (e) => (this.systemDark = e.matches));
    }
    this.boot = b;
    this.calm = b.calm;
    this.settings = b.settings;
    this.list = b.list;
    this.take(b.state);
    this.ready = true;
  }

  take(s: State): void {
    const old = this.state;
    this.state = s;
    if (s.now?.view && s.now.view.id !== this.view?.id) this.view = s.now.view;
    if (!s.now) this.view = null;
    if (s.film && !old?.film) this.time = s.film.at;
    if (s.film?.paused) this.time = s.film.at;
    if (s.listRev !== this.list.rev) void this.pull();
    if (s.now?.path !== old?.now?.path) {
      this.words = null;
      this.info = this.details ? this.info : null;
      if (this.details) void this.readInfo();
    } else if (this.details && s.now && old?.now && s.now.modified !== old.now.modified) void this.readInfo();
    else if (this.details && s.film?.open && !old?.film?.open) void this.readInfo();
    const wish = this.#wish;
    if (wish && (s.now?.path !== wish.path || s.now.error || s.now.full)) {
      this.#wish = null;
      if (s.now?.path === wish.path && s.now.full) wish.then();
    }
    if (s.desk && !old?.desk) this.began(s.desk);
    if (!s.desk && old?.desk) this.ended();
    if (s.film?.resumed && !old?.film?.resumed) this.say("info", "resumed", { arg: clock(s.film.resumed), label: "startOver", act: () => void this.filmDo("restart"), ms: 5000 });
  }

  /** What was asked for while the picture was still on its way; another picture forgets it. */
  #wish: { path: string; then: () => void } | null = null;
  private whenSeen(then: () => void): void {
    if (this.now && !this.now.full && !this.now.error) this.#wish = { path: this.now.path, then };
    else then();
  }

  #pulling = false;
  async pull(): Promise<void> {
    if (this.#pulling) return;
    this.#pulling = true;
    try {
      do this.list = await call<List>("list");
      while (this.state && this.state.listRev > this.list.rev);
    } catch {
      /* the window is closing */
    } finally {
      this.#pulling = false;
    }
    if (this.chosen.size) {
      const there = new Set(this.list.rows.map((r) => pathOf(r, this.list.folder)));
      const left = [...this.chosen].filter((p) => there.has(p));
      if (left.length !== this.chosen.size) this.chosen = new Set(left);
    }
    this.cursor = Math.min(this.cursor, this.list.rows.length - 1);
  }

  // ------------------------------------------------------------------------------------------ settings, messages

  async set(values: Partial<Settings>): Promise<void> {
    this.settings = { ...this.settings, ...values };
    this.#sending = { ...this.#sending, ...values };
    for (const [key, value] of Object.entries(values)) {
      try {
        await call("set_setting", { key, value });
      } catch {
        /* the next state tells what is so */
      }
      if (this.#sending[key] === value) {
        const { [key]: _, ...rest } = this.#sending;
        this.#sending = rest;
      }
    }
  }

  text(key: string, arg: string | number = ""): string {
    return isKey(key) ? fill(t(this.lang, key), { arg }) : key;
  }

  say(kind: Toast["kind"], key: string, o: { arg?: string | number; label?: Key; act?: () => void; ms?: number } = {}): void {
    clearTimeout(this.#toastTimer);
    this.toast = { seq: seq++, kind, text: this.text(key, o.arg), label: o.label ? t(this.lang, o.label) : "", act: o.act ?? null, ms: o.ms ?? (kind === "error" ? 6000 : o.act ? 5000 : 3200) };
    this.#arm();
  }
  #arm(): void {
    clearTimeout(this.#toastTimer);
    const n = this.toast?.seq;
    this.#toastTimer = setTimeout(() => this.toast?.seq === n && (this.toast = null), this.toast?.ms ?? 3200);
  }
  holdToast(hold: boolean): void {
    if (hold) clearTimeout(this.#toastTimer);
    else this.#arm();
  }
  hideToast(): void {
    clearTimeout(this.#toastTimer);
    this.toast = null;
  }
  /** A word over the picture for a moment. While one is there, only what it says changes: it stays where it is. */
  flash(text: string, icon = ""): void {
    if (this.osd?.text !== text || this.osd.icon !== icon) this.osd = { text, icon };
    clearTimeout(this.#osdTimer);
    this.#osdTimer = setTimeout(() => (this.osd = null), 760);
  }

  /** Runs a command; what went wrong becomes a message. `undefined`: it failed. */
  async cmd<T = unknown>(cmd: Parameters<typeof call>[0], args?: Record<string, unknown>): Promise<T | undefined> {
    try {
      return await call<T>(cmd, args);
    } catch (e) {
      this.say("error", errorKey(e));
      return undefined;
    }
  }
  win(what: string): void {
    void call("window", { what }).catch(() => {});
  }

  private wished(w: OpenWish): void {
    if (typeof w === "object") return this.leave(() => void this.cmd("open", { paths: w.paths, newWindow: false }));
    if (w === "close") return this.leave(() => this.win("close_now"));
    this.gallery = false;
    this.sheet = w === "update" || w === "about" ? w : "general";
  }

  // ------------------------------------------------------------------------------------------------- the picture

  /** Unsaved work asks first; nothing unsaved is just put away. */
  leave(then: () => void): void {
    const d = this.desk;
    if (d?.saving) return this.say("info", "saving");
    if (d?.changed) {
      this.dialog = { kind: "leave", then };
      return;
    }
    if (d) void call("work_over").catch(() => {});
    then();
  }

  go(by: number, held = false): void {
    if (this.slide.on) this.slide = { on: true, seq: this.slide.seq + 1 };
    this.leave(() => void this.#go(by, held));
  }
  async #go(by: number, held: boolean): Promise<void> {
    const moved = await call<boolean>("go", { by, round: !!this.settings.wrap || this.slide.on, fast: held }).catch(() => true);
    if (!moved && !held) this.edge(by);
  }
  edge(by: number): void {
    const n = this.state?.count ?? 0;
    if (n > 1) this.flash(t(this.lang, by > 0 ? "lastFile" : "firstFile"));
  }
  async arrow(forward: boolean, held: boolean): Promise<void> {
    if (this.desk) return this.go(forward ? 1 : -1, held);
    const at = this.time;
    const f = this.film;
    const moved = await call<boolean>("arrow", { forward, held }).catch(() => true);
    if (!moved) return held ? undefined : this.edge(forward ? 1 : -1);
    if (f?.open && !f.live && this.film?.at !== at) this.#seekShown(forward ? 5 : -5);
  }
  goIndex(index: number): void {
    this.leave(() => void call("go_index", { index }).catch(() => {}));
  }

  zoom(factor: number, x?: number, y?: number, quiet = false): void {
    if (!this.view || this.desk?.what === "marks") return;
    void call("view", { what: "zoom", value: factor, x, y });
    if (quiet) return;
    this.#showZoom();
    // it cannot get smaller: nothing moves, so nothing would answer
    if (factor < 1 && this.view.place === "fit" && this.view.fit <= 1 && !this.view.moving) this.flash(t(this.lang, "fit"));
  }
  #zoomUntil = 0;
  #showZoom(): void {
    this.#zoomUntil = performance.now() + 500;
  }
  /** The size appears while the user zooms, not when the window or the picture changes. */
  zoomed(): void {
    if (!this.view || performance.now() > this.#zoomUntil) return;
    this.flash(placeText(this.view, this.lang));
    if (this.view.moving) this.#showZoom();
    else this.#zoomUntil = 0;
  }
  look(what: "fit" | "fill" | "actual"): void {
    if (!this.view) return;
    void call("view", { what });
    if (what === "actual") this.#showZoom();
    else this.flash(t(this.lang, what === "fit" ? "fit" : "fill"));
  }
  scale(to: number): void {
    if (!this.view) return;
    void call("view", { what: "scale", value: to });
    this.#showZoom();
  }
  turn(by: 1 | -1): void {
    if (this.crop || this.desk?.what === "light") return this.turnEdit(by);
    if (!this.view) return;
    void call("view", { what: "turn", value: by });
    const n = this.now;
    if (n && this.still && n.pages === 1 && ["jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp"].includes(n.path.split(".").pop()!.toLowerCase()) && (((this.view.turned + by) % 4) + 4) % 4)
      this.say("info", "turned", { label: "save", act: () => void this.saveTurns(), ms: 4500 });
    else if (this.toast?.act) this.hideToast();
  }
  async saveTurns(): Promise<void> {
    if ((await this.cmd("save_turns")) !== undefined) this.say("success", "saved");
  }

  async star(paths: string[] | null = null): Promise<void> {
    const onNow = await this.cmd<boolean>("star", { paths });
    if (onNow === undefined) return;
    if (onNow) this.burst++;
    if (paths) this.say("success", onNow ? "starAdded" : "starRemoved");
    void this.pull();
  }

  toggleGallery(on = !this.gallery): void {
    if (on && !this.state?.count) return;
    if (!on) {
      const row = this.list.rows[this.cursor];
      this.gallery = false;
      if (row && this.cursor !== this.state?.index) this.goIndex(this.cursor);
      return;
    }
    this.leave(() => {
      this.stopSlides();
      this.details = false;
      this.cursor = this.state?.index ?? 0;
      const row = this.list.rows[this.cursor];
      this.chosen = new Set(row ? [pathOf(row, this.list.folder)] : []);
      this.anchor = row ? pathOf(row, this.list.folder) : null;
      this.gallery = true;
      if (this.film && !this.film.paused) void this.filmDo("pause");
    });
  }

  toggleDetails(): void {
    if (!this.now) return;
    if (this.desk) return this.leave(() => this.toggleDetails());
    this.details = !this.details;
    if (this.details) void this.readInfo();
  }
  async readInfo(): Promise<void> {
    const path = this.now?.path;
    try {
      const i = await call<Info>("details");
      if (path === this.now?.path) this.info = i;
    } catch {
      this.info = null;
    }
  }

  // ----------------------------------------------------------------------------------------------------- the film

  async filmDo(what: string, value?: unknown): Promise<boolean> {
    return (await call<boolean>("film", { what, value: value ?? null }).catch(() => false)) ?? false;
  }
  playPause(): void {
    if (!this.film && !this.now?.live) return;
    void this.filmDo("toggle");
  }
  seekBy(s: number): void {
    if (!this.film?.open) return;
    void this.filmDo("by", s);
    this.#seekShown(s);
  }
  #seekShown(s: number): void {
    const n = performance.now();
    this.#seek = n - this.#seek.at < 900 && Math.sign(this.#seek.sum) === Math.sign(s) ? { sum: this.#seek.sum + s, at: n } : { sum: s, at: n };
    this.flash(`${this.#seek.sum > 0 ? "+" : "−"}${seconds(Math.abs(this.#seek.sum), this.lang)}`, this.#seek.sum > 0 ? "forward" : "rewind");
  }
  volume(by: number): void {
    if (!this.film?.hasSound) return;
    const v = Math.max(0, Math.min(100, Math.round((this.film.volume + by) / 5) * 5));
    void this.filmDo("volume", v);
    this.flash(v ? `${v}` : t(this.lang, "muted"), v ? "sound" : "mute");
  }
  speed(what: "faster" | "slower" | number): void {
    if (!this.film?.open) return;
    void (typeof what === "number" ? this.filmDo("speed", what) : this.filmDo(what)).then(() => {
      setTimeout(() => this.film && this.flash(`${String(this.film.speed).replace(".", this.lang === "tr" ? "," : ".")}×`, "gauge"), 60);
    });
  }
  async saveFrame(): Promise<void> {
    if (!this.film?.open) return;
    const p = await this.cmd<string>("save_frame");
    if (p) this.saved(p, "frameSaved");
  }
  private saved(path: string, key: Key = "saved", arg = ""): void {
    this.say("success", key, { arg, label: "show", act: () => void call("outside", { what: "explorer", path }), ms: 5000 });
  }

  // ----------------------------------------------------------------------------------------------------- slideshow

  startSlides(): void {
    if ((this.state?.count ?? 0) < 2) return;
    this.leave(() => {
      this.gallery = this.details = false;
      this.slide = { on: true, seq: this.slide.seq + 1 };
      if (!this.full) this.win("full");
      this.flash(t(this.lang, "slideshow"), "slides");
    });
  }
  stopSlides(): void {
    if (this.slide.on) this.slide = { on: false, seq: this.slide.seq + 1 };
  }
  nextSlide(): void {
    const n = this.state?.count ?? 0;
    if (this.settings.slide_shuffle && n > 2) {
      let to = Math.floor(Math.random() * (n - 1));
      if (to >= (this.state?.index ?? 0)) to++;
      void call("go_index", { index: to }).catch(() => {});
    } else void call("go", { by: 1, round: true, fast: false }).catch(() => {});
    this.slide = { on: true, seq: this.slide.seq + 1 };
  }
  private filmEnded(): void {
    if (this.slide.on) this.nextSlide();
  }

  // --------------------------------------------------------------------------------------------------------- files

  async trash(paths: string[] | null = null): Promise<void> {
    const r = await this.cmd<{ count: number; name: string }>("trash", { paths });
    if (r) this.say("info", r.count > 1 ? "trashedMany" : "trashed", { arg: r.count > 1 ? r.count : r.name, label: "undo", act: () => void this.undo(), ms: 6000 });
  }
  askErase(paths: string[] | null = null): void {
    if (!this.now && !paths?.length) return;
    // the file that is named is the one that goes, whatever is shown by the time of the answer
    const own = !paths?.length;
    const l = own ? [this.now!.path] : paths!;
    this.dialog = { kind: "erase", paths: l, count: l.length, name: l[0].split("\\").pop()!, pair: own ? this.now!.pair : this.chosenRows.some((r) => r[4]), of: own ? l[0] : undefined };
  }
  async erase(paths: string[]): Promise<void> {
    this.dialog = null;
    const r = await this.cmd<{ count: number; name: string }>("erase", { paths });
    if (r) this.say("info", r.count > 1 ? "erasedMany" : "erased", { arg: r.count > 1 ? r.count : r.name });
  }
  async undo(): Promise<void> {
    if (!this.state?.undo) return;
    const n = await this.cmd<string>("undo");
    if (n) this.say("success", "broughtBack", { arg: n });
  }
  askRename(path: string | null = null): void {
    const p = path ?? this.now?.path;
    if (p) this.dialog = { kind: "rename", path: p, name: p.split("\\").pop()!, of: path ? undefined : p };
  }
  async moveTo(paths: string[] | null = null): Promise<void> {
    const r = await this.cmd<{ count: number; name: string; folder: string } | null>("move_to", { paths, folder: null });
    if (r) this.say("success", r.count > 1 ? "movedMany" : "moved", { arg: r.folder, label: "undo", act: () => void this.undo(), ms: 6000 });
  }
  async copyTo(paths: string[] | null = null): Promise<void> {
    const r = await this.cmd<{ count: number; folder: string; path: string | null } | null>("copy_to", { paths, folder: null });
    if (r) this.say("success", "copiedTo", { arg: r.folder, ...(r.path ? { label: "show" as Key, act: () => void call("outside", { what: "explorer", path: r.path }) } : {}) });
  }
  async saveAs(): Promise<void> {
    if (!this.now) return;
    const p = await this.cmd<string | null>("save_as");
    if (p) this.saved(p);
  }
  async copy(what: "files" | "image" | "name" | "path" | "text", paths: string[] | null = null, text?: string): Promise<void> {
    if ((await this.cmd("copy", { what, paths, text })) === undefined) return;
    const n = paths?.length ?? 1;
    this.say("success", what === "files" ? (n > 1 ? "copiedFiles" : "copiedFile") : what === "image" ? "copiedImage" : what === "text" ? "copiedText" : what === "name" ? "copiedName" : "copiedPath", { arg: n, ms: 2200 });
  }
  outside(what: string, path?: string): void {
    void this.cmd<boolean | null>("outside", { what, path }).then((r) => {
      if (what === "wallpaper" && r !== undefined) this.say("success", "wallpaperSet");
    });
  }

  async readText(): Promise<void> {
    if (this.words) return void (this.words = null);
    if (!this.now || this.now.kind === "film" || this.reading) return;
    if (!this.now.full && !this.now.error) return this.whenSeen(() => void this.readText());
    this.reading = true;
    try {
      const w = await call<Words | null>("read_text");
      if (w && !w.text.trim()) this.say("info", "ocr_nothing");
      else this.words = w;
    } catch (e) {
      this.say("error", errorKey(e));
    } finally {
      this.reading = false;
    }
  }

  // ------------------------------------------------------------------------------------------------------- editing

  /** The panel, the crop frame alone, or the pens. */
  async work(what: "light" | "marks", crop = false): Promise<void> {
    if (!this.still || !this.now) return this.say("info", this.now ? "notEditable" : "nothing_open");
    if (this.desk?.what === what) {
      if (crop) return this.openCrop(false);
      return this.leave(() => {});
    }
    this.leave(() => {
      this.stopSlides();
      this.details = false;
      this.words = null;
      void (async () => {
        if (this.view?.mode !== "fit") await call("view", { what: "fit" }).catch(() => {});
        this.whenSeen(() => {
          this.#cropNext = crop;
          void this.cmd("work_on", { what });
        });
      })();
    });
  }
  #cropNext = false;
  private began(d: Desk): void {
    this.adjust = d.start;
    this.past = [];
    this.future = [];
    this.marks = [];
    this.marksPast = [];
    this.marksFuture = [];
    this.before = false;
    if (this.#cropNext) this.openCrop(true);
    this.#cropNext = false;
  }
  private ended(): void {
    this.crop = null;
    this.adjust = NOTHING;
    this.marks = [];
    this.before = false;
    if (this.dialog?.kind === "overwrite") this.dialog = null;
  }

  /** Shows what was changed; `keep` puts the state before it into the history. */
  change(part: Partial<Adjust>, keep: Adjust | null = null): void {
    if (keep) {
      this.past = [...this.past.slice(-60), keep];
      this.future = [];
    }
    this.adjust = { ...this.adjust, ...part };
    this.send();
  }
  send(): void {
    void call("adjust", { adjust: this.crop ? { ...this.adjust, crop: null } : this.adjust, framing: !!this.crop, before: this.before }).catch(() => {});
  }
  showBefore(on: boolean): void {
    if (this.before === on || !this.desk) return;
    this.before = on;
    this.send();
  }
  undoEdit(): void {
    const a = this.past.at(-1);
    if (!a) return;
    this.future = [...this.future, this.adjust];
    this.past = this.past.slice(0, -1);
    this.adjust = a;
    this.send();
  }
  redoEdit(): void {
    const a = this.future.at(-1);
    if (!a) return;
    this.past = [...this.past, this.adjust];
    this.future = this.future.slice(0, -1);
    this.adjust = a;
    this.send();
  }
  turnEdit(by: 1 | -1): void {
    const rotation = (this.adjust.rotation + by + 4) % 4;
    if (this.crop) {
      this.crop = { ...this.crop, frame: turned(this.crop.frame, by) };
      return this.change({ rotation, crop: this.adjust.crop && turned(this.adjust.crop, by) }, this.adjust);
    }
    this.change({ rotation, crop: this.adjust.crop && turned(this.adjust.crop, by) }, this.adjust);
  }
  async auto(): Promise<void> {
    const a = await this.cmd<Adjust>("auto");
    if (!a) return;
    const next = { exposure: a.exposure, contrast: a.contrast, highlights: a.highlights, shadows: a.shadows };
    if (same(this.adjust, { ...this.adjust, ...next })) return this.say("info", "autoNothing");
    this.change(next, this.adjust);
  }
  resetEdit(): void {
    if (this.desk && !same(this.adjust, this.desk.start)) this.change({ ...this.desk.start }, this.adjust);
  }

  openCrop(direct: boolean): void {
    this.crop = { frame: this.adjust.crop ?? WHOLE, ratio: (this.settings.crop_ratio as Ratio) || "free", direct };
    this.send();
  }
  applyCrop(): void {
    const c = this.crop;
    if (!c) return;
    const frame = isWhole(c.frame) ? null : c.frame;
    this.crop = null;
    // (the frame opened and closed as it was is no step)
    this.change({ crop: frame }, same({ ...this.adjust, crop: frame }, this.adjust) ? null : this.adjust);
    if (c.direct) void (this.desk?.start && same(this.adjust, this.desk.start) ? call("work_over").catch(() => {}) : this.saveWork(false));
  }
  cancelCrop(): void {
    const direct = this.crop?.direct;
    this.crop = null;
    if (direct) void call("work_over").catch(() => {});
    else this.send();
  }

  /** Writes a copy, or over the original. */
  async saveWork(over: boolean, then?: () => void): Promise<boolean> {
    this.dialog = null;
    const p = await this.cmd<string>("save_work", { over, marks: this.marks });
    if (!p) return false;
    this.saved(p, over ? "savedOver" : "savedCopy", p.split("\\").pop());
    then?.();
    return true;
  }

  setMarks(next: Mark[], keep = true): void {
    if (keep) {
      this.marksPast = [...this.marksPast, this.marks];
      this.marksFuture = [];
    }
    this.marks = next;
    this.sendMarks();
  }
  sendMarks(): void {
    void call("marks", { count: this.marks.length, under: this.marks.filter((m) => m.tool === "blur") }).catch(() => {});
  }
  undoMark(): void {
    const m = this.marksPast.at(-1);
    if (!m) return;
    this.marksFuture = [...this.marksFuture, this.marks];
    this.marksPast = this.marksPast.slice(0, -1);
    this.marks = m;
    this.sendMarks();
  }
  redoMark(): void {
    const m = this.marksFuture.at(-1);
    if (!m) return;
    this.marksPast = [...this.marksPast, this.marks];
    this.marksFuture = this.marksFuture.slice(0, -1);
    this.marks = m;
    this.sendMarks();
  }

  // ------------------------------------------------------------------------------------------------------- export

  openExport(paths: string[] | null = null): void {
    const films = paths ? this.chosenRows.every((r) => r[1] === "film") : this.now?.kind === "film";
    if ((!this.now && !paths) || films) return this.say("info", "notExportable");
    if (this.desk?.changed) return this.say("info", "exportEditFirst");
    this.leave(() => (this.dialog = { kind: "export", paths, of: paths ? undefined : this.now?.path }));
  }
  async export(options: ExportOptions, paths: string[] | null): Promise<"done" | "stay"> {
    const r = await this.cmd<{ count: number; of?: number; path: string | null; name?: string; bytes: number; failed?: [string, string][] } | null>("export", { options, paths });
    if (!r) return "stay";
    this.dialog = null;
    if (!r.count) this.say("error", "exportFailed");
    else {
      const act = r.path ? () => void call("outside", { what: "explorer", path: r.path }) : undefined;
      this.say(r.failed?.length ? "warn" : "success", r.failed?.length ? "exportedSome" : r.count > 1 ? "exportedMany" : "exported", {
        arg: r.count > 1 || r.failed?.length ? `${r.count}${r.failed?.length ? ` / ${r.of}` : ""} · ${size(r.bytes, this.lang)}` : `${r.name} · ${size(r.bytes, this.lang)}`,
        label: act && "show", act, ms: 5000,
      });
    }
    return "done";
  }

  /** The files a gallery action is meant for: the chosen ones. */
  picked(): string[] | null {
    return this.gallery ? [...this.chosen] : null;
  }
  rowName(i: number): string {
    const r = this.list.rows[i];
    return r ? nameOf(r as Row) : "";
  }
}

export const store = new Store();
