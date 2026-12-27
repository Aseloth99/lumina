/** The menus as data (docs/lumina1_spec.md 7.5); Menu.svelte draws them. */
import type { Accent, SortKey, Track } from "./api";
import { call } from "./backend";
import type { Key } from "./i18n";
import { shortcut, type Action } from "./keys";
import { ACCENTS, ACCENT_ORDER, DESIGNS, LANG_PREFS, THEME_MODES, langChoiceLabel } from "./prefs";
import { store } from "./store.svelte";
import { tr, trf } from "./tr";
import { run } from "./actions";

export interface MenuItem {
  kind: "item";
  label: string;
  icon?: string;
  /** What stands at the right end. */
  keys?: string;
  check?: boolean;
  disabled?: boolean;
  /** Why it is not there now. */
  tip?: string;
  danger?: boolean;
  strong?: boolean;
  /** A colour instead of an icon. */
  dot?: string;
  rows?: MenuRow[];
  act?: () => void;
  /** The menu stays open (a check mark changes). */
  stays?: boolean;
}
export type MenuRow = MenuItem | { kind: "sep" };

const SEP: MenuRow = { kind: "sep" };
const item = (key: Key, icon: string, action: Action | null, o: Partial<MenuItem> = {}): MenuItem => ({
  kind: "item", label: tr(key), icon, keys: action ? shortcut(action, store.lang === "tr") : "", act: action ? () => run(action) : undefined, ...o,
});
/** No separator at the ends, never two together. */
export function tidy(rows: (MenuRow | false | null | undefined)[]): MenuRow[] {
  const out: MenuRow[] = [];
  for (const r of rows) if (r && (r.kind !== "sep" || (out.length && out[out.length - 1].kind !== "sep"))) out.push(r);
  if (out.at(-1)?.kind === "sep") out.pop();
  return out;
}

export const SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
export const speedText = (s: number): string => `${String(s).replace(".", store.lang === "tr" ? "," : ".")}×`;
export const speedRows = (): MenuRow[] => SPEEDS.map((s) => ({ kind: "item", label: s === 1 ? `1×  ·  ${tr("normalSpeed")}` : speedText(s), check: store.film?.speed === s, act: () => store.speed(s) }));

const CODES: Record<string, string> = { tur: "tr", eng: "en", ger: "de", deu: "de", fre: "fr", fra: "fr", spa: "es", ita: "it", rus: "ru", ara: "ar", jpn: "ja", kor: "ko", chi: "zh", zho: "zh", por: "pt", dut: "nl", nld: "nl" };
export function trackName(t: Track, n: number): string {
  let lang = "";
  if (t.lang && t.lang !== "und") {
    try {
      lang = new Intl.DisplayNames([store.lang], { type: "language" }).of(CODES[t.lang] ?? t.lang) ?? t.lang;
    } catch {
      lang = t.lang;
    }
    lang = lang.charAt(0).toLocaleUpperCase(store.lang) + lang.slice(1);
  }
  const ch = t.channels ? (t.channels === 6 ? "5.1" : t.channels === 8 ? "7.1" : t.channels === 2 ? "Stereo" : t.channels === 1 ? "Mono" : `${t.channels}`) : "";
  return [lang || trf("trackN", { n }), t.title, [t.codec?.toUpperCase(), ch].filter(Boolean).join(" ")].filter(Boolean).join(" · ");
}
export function trackRows(): MenuRow[] {
  const f = store.film;
  if (!f) return [];
  const [audio, subs] = [f.audio ?? [], f.subs ?? []];
  return tidy([
    ...(audio.length > 1 ? audio.map((t, i): MenuRow => ({ kind: "item", icon: "sound", label: trackName(t, i + 1), check: t.on, act: () => void store.filmDo("audio", t.id) })) : []),
    SEP,
    ...(subs.length ? [{ kind: "item", icon: "subtitles", label: tr("subtitlesOff"), check: !subs.some((t) => t.on), act: () => void store.filmDo("sub", null) } as MenuRow] : []),
    ...subs.map((t, i): MenuRow => ({ kind: "item", icon: "subtitles", label: trackName(t, i + 1), check: t.on, act: () => void store.filmDo("sub", t.id) })),
    SEP,
    !f.live && { kind: "item", icon: "plus", label: tr("openSubtitle"), act: () => void store.cmd("add_subtitle") },
  ]);
}

const SORTS: SortKey[] = ["date_asc", "date_desc", "name_asc", "name_desc", "size_asc", "size_desc"];
export function sortRows(): MenuRow[] {
  const by = store.settings.sort_by;
  const order = store.state?.order;
  const name = (k: SortKey) => tr(`sort_${k}` as Key);
  return [
    { kind: "item", label: tr("sort_explorer") + (by === "explorer" && order ? `  ·  ${name(order)}` : ""), check: by === "explorer", act: () => void store.set({ sort_by: "explorer" }) },
    SEP,
    ...SORTS.map((k): MenuRow => ({ kind: "item", label: name(k), check: by === k, act: () => void store.set({ sort_by: k }) })),
  ];
}
const sortItem = (): MenuItem => ({ kind: "item", icon: "sort", label: tr("sorting"), rows: sortRows() });
const onlyStars = (): MenuItem => ({ kind: "item", icon: "star", label: tr("onlyStars"), check: !!store.settings.favorites_only, act: () => void store.set({ favorites_only: !store.settings.favorites_only }) });

/** The right-click menu of the picture and the film. */
export function pictureRows(): MenuRow[] {
  const [n, f, s] = [store.now, store.film, store.state];
  if (!n || !s) return startRows();
  const light = !!store.desk;
  const film = n.kind === "film";
  const playable = film || n.live || !!f?.open;
  const first = { disabled: light, tip: light ? tr("editCloseFirst") : undefined };
  const still = store.still;
  return tidy([
    playable && !light && item(f?.open && !f.paused && !f.ended ? "pause" : n.live && !film ? "playLive" : "play", f?.open && !f.paused && !f.ended ? "pause" : "play", "play"),
    f?.open && film && item("loop", "loop", "loop", { check: f.loop }),
    f?.open && { kind: "item", icon: "gauge", label: tr("playSpeed"), rows: speedRows() },
    f?.open && film && item("frameBack", "stepBack", "frameBack"),
    f?.open && film && item("frameForward", "step", "frameForward"),
    f?.open && item("saveFrame", "camera", "saveFrame"),
    f?.open && film && { kind: "item", icon: "subtitles", label: tr("tracks"), rows: trackRows() },
    SEP,
    item(s.star ? "starOff" : "starOn", s.star ? "starFull" : "star", "star", first),
    {
      kind: "item", icon: "copy", label: tr("copyMenu"),
      rows: tidy([item("copyTheFile", "file", "copyFile"), item("copyTheImage", "image", "copyImage", first), !film && item("copyTheText", "text", "readText", first)]),
    },
    item("saveAs", "save", light ? null : "saveAs", { act: () => run("saveAs") }),
    !film && item("export", "upload", "export"),
    item("rename", "edit", "rename"),
    { kind: "item", icon: "folder", label: tr("moveTo"), act: () => store.leave(() => void store.moveTo()) },
    { kind: "item", icon: "folderPlus", label: tr("copyTo"), act: () => void store.copyTo() },
    SEP,
    still && item("crop", "crop", "crop"),
    still && item("edit", "sliders", "edit"),
    still && item("marksMenu", "pen", "marks"),
    !film && !n.error && { kind: "item", icon: "monitor", label: tr("wallpaper"), act: () => store.outside("wallpaper"), ...first },
    !film && !n.error && item("print", "print", "print", first),
    { kind: "item", icon: "external", label: tr("openWith"), act: () => store.outside("open_with") },
    item("showInExplorer", "folder", "explorer"),
    SEP,
    sortItem(),
    onlyStars(),
    SEP,
    {
      kind: "item", icon: "turnRight", label: tr("turn"),
      rows: tidy([item("turnRight", "turnRight", "turnRight"), item("turnLeft", "turnLeft", "turnLeft"), SEP, still && !!store.view?.turned && !light && { kind: "item", icon: "save", label: tr("saveTurn"), act: () => void store.saveTurns() }]),
    },
    {
      kind: "item", icon: "eye", label: tr("viewMenu"),
      rows: tidy([
        item(store.full ? "fullOff" : "full", "full", "full"), item("slideshow", "slides", "slideshow", { disabled: s.count < 2 }), SEP,
        item("fit", "fit", "fit", { check: store.view?.mode === "fit" }), item("fill", "fillView", "fill", { check: store.view?.place === "fill" }), item("actual", "actual", "actual"),
      ]),
    },
    SEP,
    item("trash", "trash", "trash", { danger: true }),
    item("eraseMenu", "x", "erase", { danger: true }),
    !!s.undo && item("undoMenu", "undo", "undo"),
    SEP,
    item("details", "info", "details", { check: store.details }),
  ]);
}

/** Nothing is open. */
export function startRows(): MenuRow[] {
  return tidy([item("openFile", "image", "openFile"), item("openFolder", "folder", "openFolder"), SEP, { kind: "item", icon: "star", label: tr("allStars"), act: () => void store.cmd("open_stars") }, item("settings", "gear", "settings")]);
}

/** Of the chosen files in the gallery. */
export function galleryRows(): MenuRow[] {
  const paths = [...store.chosen];
  const n = paths.length;
  const one = n === 1;
  const rows = store.chosenRows;
  const films = rows.length > 0 && rows.every((r) => r[1] === "film");
  if (!n) return tidy([sortItem(), onlyStars(), SEP, groupItem(), rowsItem()]);
  return tidy([
    one && { kind: "item", icon: "eye", label: tr("show"), strong: true, act: () => store.toggleGallery(false) },
    item(rows.every((r) => r[5]) ? "starOff" : "starOn", "star", "star"),
    item(one ? "copyTheFile" : "copyTheFiles", "copy", "copyFile"),
    !films && item("export", "upload", "export"),
    one && item("rename", "edit", "rename"),
    { kind: "item", icon: "folder", label: tr("moveTo"), act: () => void store.moveTo(paths) },
    { kind: "item", icon: "folderPlus", label: tr("copyTo"), act: () => void store.copyTo(paths) },
    one && { kind: "item", icon: "external", label: tr("openWith"), act: () => store.outside("open_with", paths[0]) },
    one && { kind: "item", icon: "plus", label: tr("openInNew"), act: () => void store.cmd("open", { paths, newWindow: true }) },
    one && item("showInExplorer", "folder", "explorer"),
    SEP,
    sortItem(),
    onlyStars(),
    groupItem(),
    rowsItem(),
    SEP,
    item("trash", "trash", "trash", { danger: true }),
    item("eraseMenu", "x", "erase", { danger: true }),
    !!store.state?.undo && item("undoMenu", "undo", "undo"),
  ]);
}
const rowsItem = (): MenuItem => ({ kind: "item", icon: "album", label: tr("galleryRows"), check: !!store.settings.gallery_rows, act: () => void store.set({ gallery_rows: !store.settings.gallery_rows }) });
const groupItem = (): MenuItem => ({ kind: "item", icon: "calendar", label: tr("groupByDay"), check: !!store.settings.gallery_group, act: () => void store.set({ gallery_group: !store.settings.gallery_group }) });

/** The file's name in the middle of the top row. */
export function chipRows(): MenuRow[] {
  const folder = store.state?.folder;
  return tidy([
    item("showInExplorer", "folder", "explorer"),
    !!folder && { kind: "item", icon: "folder", label: tr("openItsFolder"), act: () => store.outside("program", folder) },
    { kind: "item", icon: "copy", label: tr("copyName"), act: () => void store.copy("name") },
    { kind: "item", icon: "copy", label: tr("copyPath"), act: () => void store.copy("path") },
    SEP,
    sortItem(),
    onlyStars(),
  ]);
}

/** The three dots. */
export function moreRows(recent: string[], openWith: boolean, offer: string | null): MenuRow[] {
  const s = store.settings;
  const THEME: Record<string, Key> = { system: "themeSystem", dark: "themeDark", light: "themeLight" };
  const ICON: Record<string, string> = { system: "monitor", dark: "moon", light: "sun" };
  return tidy([
    item("openFile", "image", "openFile"),
    item("openFolder", "folder", "openFolder"),
    {
      kind: "item", icon: "clock", label: tr("recent"), disabled: !recent.length,
      rows: tidy([
        ...recent.map((p): MenuRow => ({ kind: "item", label: p.split("\\").filter(Boolean).pop() ?? p, tip: p, act: () => store.leave(() => void store.cmd("open", { paths: [p], newWindow: false })) })), SEP,
        { kind: "item", icon: "x", label: tr("clearRecent"), act: () => void store.cmd("clear_recent") },
      ]),
    },
    { kind: "item", icon: "star", label: tr("allStars"), act: () => store.leave(() => void store.cmd("open_stars")) },
    item("newWindow", "squares", "newWindow"),
    SEP,
    !!store.now && item("slideshow", "slides", "slideshow", { disabled: (store.state?.count ?? 0) < 2 }),
    !!store.now && { kind: "item", icon: "x", label: tr("closeFile"), act: () => store.leave(() => void store.cmd("close_file")) },
    SEP,
    { kind: "item", icon: "contrast", label: tr("theme"), rows: THEME_MODES.map((m): MenuRow => ({ kind: "item", icon: ICON[m], label: tr(THEME[m]), check: s.theme === m, act: () => void store.set({ theme: m }), stays: true })) },
    { kind: "item", icon: "panel", label: tr("design"), rows: DESIGNS.map((d): MenuRow => ({ kind: "item", label: tr(d === "glass" ? "designGlass" : "designNeu"), check: store.design === d, act: () => void store.set({ design: d }), stays: true })) },
    { kind: "item", icon: "palette", label: tr("accent"), rows: ACCENT_ORDER.map((a: Accent): MenuRow => ({ kind: "item", dot: ACCENTS[a][store.theme].accent, label: tr(`accent_${a}` as Key), check: store.accent === a, act: () => void store.set({ accent: a }), stays: true })) },
    { kind: "item", icon: "globe", label: tr("language"), rows: LANG_PREFS.map((l): MenuRow => ({ kind: "item", label: langChoiceLabel(l, tr("langAuto"), store.systemLang), check: s.lang === l, act: () => void store.set({ lang: l }) })) },
    item("settings", "gear", "settings"),
    SEP,
    { kind: "item", icon: "app", label: tr(openWith ? "openWithRemove" : "openWithAdd"), act: () => void call<boolean>("open_with_list", { on: !openWith }).then((on) => store.say(on !== openWith ? "success" : "error", on ? "openWithOn" : openWith ? "openWithOff" : "openWithFailed")).catch(() => store.say("error", "openWithFailed")) },
    item("shortcuts", "keyboard", "shortcuts"),
    item("about", "info", "about"),
    { kind: "item", icon: "update", label: offer ? trf("menuUpdate", { v: offer }) : tr("checkUpdates"), strong: !!offer, act: () => (store.sheet = "update") },
    SEP,
    item("quit", "power", "quit"),
  ]);
}
