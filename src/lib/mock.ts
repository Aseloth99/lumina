/**
 * The app's answers without the app: for `npm run dev` in a browser and for screenshots. The scene comes from the URL
 * (?theme=dark&design=glass&lang=en&at=2&open=gallery…). Never part of a production build (backend.ts). A page element
 * stands in for the canvas: the picture, its movement and the glass.
 */
import type { Adjust, Boot, Desk, Film, Info, Kind, List, Now, Row, Settings, State, UpdateStatus, View } from "./api";
import type { Backend, EventName } from "./backend";
import type { Space } from "./stage.svelte";
import { menuStateFrom } from "./traymenu";

const settings = (q: URLSearchParams): Settings => ({
  lang: (q.get("lang") as Settings["lang"]) ?? "tr",
  theme: (q.get("theme") as Settings["theme"]) ?? "dark",
  accent: (q.get("accent") as Settings["accent"]) ?? "cyan",
  design: (q.get("design") as Settings["design"]) ?? "glass",
  view_fill: false,
  strip_open: q.get("strip") !== "0",
  gallery_thumb: Number(q.get("thumb")) || 176,
  favorites_only: false,
  sort_by: "date_asc",
  sort_fallback: "date_asc",
  autoplay_once: true,
  loop_video: false,
  resume_video: true,
  volume: 80,
  audio_device: "auto",
  auto_update_check: true,
  auto_update_install: true,
  dismissed_notice: "",
  export_fmt: "jpeg",
  export_size_mode: "original",
  export_long_edge: 2048,
  export_percent: 50,
  export_quality: 85,
  export_limit_on: false,
  export_limit_mb: 2,
  export_strip_location: false,
  wheel: "zoom",
  open_in: "new",
  keep_zoom: false,
  wrap: false,
  slide_seconds: 3.5,
  slide_shuffle: false,
  slide_drift: true,
  transparency: "stage",
  crop_ratio: "free",
  mark_tool: "arrow",
  mark_colour: "#ff3b30",
  mark_size: 2,
  gallery_group: q.get("group") !== "0",
  gallery_rows: q.get("rows") !== "0",
});

// ------------------------------------------------------------------------------------------------- the pictures
const SKIES = [
  ["#1d2b53", "#7e4a78", "#f3a26d", "#ffd9a0", "#2a2140"],
  ["#3f7fc4", "#8fc1e8", "#d9eef8", "#fff6d8", "#24543f"],
  ["#0b1026", "#1b2a55", "#3d4f86", "#f5f0dc", "#0a0f1f"],
  ["#f2c9a0", "#e88f66", "#b44e52", "#ffe9b8", "#4b2233"],
  ["#93b7c4", "#c8d8d6", "#efe9dc", "#ffffff", "#3c5560"],
  ["#205072", "#329d9c", "#7be495", "#f5ffe0", "#12343b"],
];
function noise(seed: number): () => number {
  let s = (seed * 9301 + 49297) % 233280;
  return () => (s = (s * 9301 + 49297) % 233280) / 233280;
}
/** A landscape, made of nothing: no real photo is needed for a screenshot. */
function scenery(seed: number, w: number, h: number): string {
  const [a, b, c, sun, land] = SKIES[seed % SKIES.length];
  const r = noise(seed + 3);
  const ridge = (base: number, high: number, steps: number) => {
    let d = `M0 ${h}L0 ${h * base}`;
    for (let i = 0; i <= steps; i++) d += `L${((w * i) / steps).toFixed(0)} ${(h * (base - high * r())).toFixed(0)}`;
    return `${d}L${w} ${h}Z`;
  };
  const far = [0.62, 0.7, 0.79, 0.9].map((at, i) => `<path d="${ridge(at, 0.2 - i * 0.035, 9 + i * 5)}" fill="${land}" fill-opacity="${0.34 + i * 0.2}"/>`).join("");
  const x = w * (0.25 + 0.5 * r());
  const stars = seed % 6 === 2 ? Array.from({ length: 90 }, () => `<circle cx="${(w * r()).toFixed(0)}" cy="${(h * 0.6 * r()).toFixed(0)}" r="${(h * 0.0016 * (0.5 + r())).toFixed(1)}" fill="#fff" opacity="${(0.3 + 0.7 * r()).toFixed(2)}"/>`).join("") : "";
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${a}"/><stop offset=".45" stop-color="${b}"/><stop offset=".72" stop-color="${c}"/></linearGradient><radialGradient id="g"><stop offset="0" stop-color="${sun}" stop-opacity=".95"/><stop offset=".25" stop-color="${sun}" stop-opacity=".5"/><stop offset="1" stop-color="${sun}" stop-opacity="0"/></radialGradient></defs><rect width="100%" height="100%" fill="url(#s)"/>${stars}<circle cx="${x}" cy="${h * 0.5}" r="${h * 0.5}" fill="url(#g)"/><circle cx="${x}" cy="${h * 0.5}" r="${h * 0.055}" fill="${sun}"/>${far}</svg>`)}`;
}

const DAY = 86_400_000;
const base = Math.floor(new Date(2026, 7, 14, 17, 20).getTime());
const NAMES: [string, Kind, number, number, number, boolean?, boolean?][] = [
  ["IMG_2041.HEIC", "photo", 4032, 3024, 0, true, true],
  ["IMG_2042.JPG", "photo", 4032, 3024, 0.02],
  ["IMG_2044.JPG", "photo", 3024, 4032, 0.05],
  ["IMG_2047.MOV", "film", 3840, 2160, 0.07],
  ["DSC00218.ARW", "raw", 6000, 4000, 1, false, true],
  ["DSC00219.ARW", "raw", 6000, 4000, 1.01],
  ["sahil yürüyüşü.jpg", "photo", 5472, 3648, 1.1],
  ["gün batımı.jpg", "photo", 5472, 3078, 2, false, true],
  ["yıldızlar.png", "photo", 3840, 2160, 2.2],
  ["logo.svg", "vector", 1600, 1600, 9],
  ["IMG_2101.HEIC", "photo", 4032, 3024, 9.1, true],
  ["IMG_2102.HEIC", "photo", 4032, 3024, 9.12, true],
  ["orman.webp", "photo", 4000, 2667, 9.3],
  ["dron_0007.mp4", "film", 3840, 2160, 9.5],
  ["panorama.jpg", "photo", 12000, 3000, 20],
  ["köy yolu.jpg", "photo", 4000, 3000, 20.2],
];
const many = (n: number) => Array.from({ length: n }, (_, i) => NAMES[i % NAMES.length]);

const flat: Adjust = { exposure: 0, contrast: 0, highlights: 0, shadows: 0, saturation: 0, vibrance: 0, temperature: 0, clarity: 0, vignette: 0, sharpness: 0, straighten: 0, rotation: 0, crop: null };

export const UPDATE_SCENES = ["none", "offer", "downloading", "ready", "failed", "installing", "updated", "mandatory"] as const;
export type UpdateScene = (typeof UPDATE_SCENES)[number];
const NOTES = ["2.0.2", "- Galeride kaydırma daha akıcı.", "- AVIF fotoğraflar daha hızlı açılıyor.", "", "2.0.1", "- Çok uzun videolarda ileri sarma daha hızlı.", "", "2.0.0", "- Yeni tasarım."].join("\n");
const MB = 1024 * 1024;

/** The update status of a scene; `busy` = something unsaved is open (what a downloaded update then waits for). */
export function updateState(scene: UpdateScene, busy: boolean): UpdateStatus {
  const u: UpdateStatus = { current: "2.0.0", offer: { version: "2.0.2", notes: NOTES, size: 24 * MB, mandatory: scene === "mandatory" }, phase: { state: "idle" }, done: 0, total: 0, waitingFor: "", updatedFrom: "", dev: false };
  if (scene === "none") u.offer = null;
  if (scene === "updated") Object.assign(u, { offer: null, current: "2.0.2", updatedFrom: "2.0.0" });
  if (scene === "downloading") Object.assign(u, { phase: { state: "downloading" }, done: 9 * MB, total: 24 * MB, waitingFor: busy ? "session" : "" });
  if (scene === "ready") Object.assign(u, { phase: { state: "ready" }, waitingFor: busy ? "session" : "window" });
  if (scene === "installing") u.phase = { state: "installing" };
  if (scene === "failed") u.phase = { state: "failed", error: "checksum" };
  return u;
}

export function createMock(search: string): Backend {
  const q = new URLSearchParams(search);
  const s = settings(q);
  const listeners = new Map<EventName, Set<(p: never) => void>>();
  const emit = (name: EventName, p: unknown) => listeners.get(name)?.forEach((f) => f(p as never));
  const names = q.get("empty") !== null ? [] : many(Number(q.get("many")) || NAMES.length);
  /** `&dense=9`: so many files a day. */
  const dense = Number(q.get("dense")) || 0;
  const rows: Row[] = names.map(([name, kind, w, h, day, live, star], i) => [i < NAMES.length ? name : `${i} ${name}`, kind, Math.round(w * h * (kind === "film" ? 9 : kind === "raw" ? 2 : 0.42)), base + Math.round((dense ? Math.floor(i / dense) * 2 : day + Math.floor(i / NAMES.length) * 31) * DAY) + i * 1000, !!live, !!star, base + i * 1000]);
  let index = Math.min(Number(q.get("at")) || 0, Math.max(0, rows.length - 1));
  let id = 1;
  let desk: Desk | null = null;
  let full = false;
  let film: Film | null = null;
  let undo: State["undo"] = null;
  const sizes = () => names[index % Math.max(1, names.length)];

  // ------------------------------------------------------------------------------------------ the stand-in canvas
  const root = document.createElement("div");
  root.style.cssText = "position:fixed;inset:0;z-index:-1;overflow:hidden;pointer-events:none";
  const body = root.appendChild(document.createElement("div"));
  const stage = body.appendChild(document.createElement("div"));
  const img = stage.appendChild(document.createElement("img"));
  const glass = root.appendChild(document.createElement("div"));
  document.documentElement.style.background = q.get("desk") ?? "linear-gradient(135deg,#5b6b7d,#2c3440)";
  body.style.cssText = "position:absolute;overflow:hidden";
  stage.style.cssText = "position:absolute;overflow:hidden";
  img.style.cssText = "position:absolute;left:0;top:0;transform-origin:0 0;max-width:none";
  document.body.prepend(root);
  let space: Space | null = null;
  let turned = 0;
  let cam = { scale: 1, x: 0, y: 0, mode: "fit" as View["mode"] };

  const dims = (): [number, number] => {
    const [, , w, h] = sizes() ?? ["", "photo", 1, 1];
    const c = desk?.adjust.crop;
    const [a, b] = c ? [w * (c[2] - c[0]), h * (c[3] - c[1])] : [w, h];
    return turned % 2 ? [b, a] : [a, b];
  };
  const box = () => {
    const p = space!;
    return { l: p.left + p.in_left, t: p.top + p.in_top, w: innerWidth - p.left - p.right - p.in_left - p.in_right, h: innerHeight - p.top - p.bottom - p.in_top - p.in_bottom };
  };
  const fit = () => Math.min(box().w / dims()[0], box().h / dims()[1]);
  const fill = () => Math.max((innerWidth - space!.left - space!.right) / dims()[0], (innerHeight - space!.top - space!.bottom) / dims()[1]);
  function place(glide = true) {
    if (!space || !rows.length) return;
    const b = box();
    const [w, h] = dims();
    if (cam.mode !== "free") {
      cam.scale = cam.mode === "fill" ? fill() : fit();
      cam.x = b.l + (b.w - w * cam.scale) / 2;
      cam.y = b.t + (b.h - h * cam.scale) / 2;
    }
    const hold = (at: number, size: number, from: number, len: number) => (size <= len ? from + (len - size) / 2 : Math.min(from, Math.max(from + len - size, at)));
    cam.x = hold(cam.x, w * cam.scale, b.l, b.w);
    cam.y = hold(cam.y, h * cam.scale, b.t, b.h);
    img.style.transition = glide ? "transform .18s ease-out" : "";
    const [px, py] = [cam.x - space.left, cam.y - space.top];
    img.style.transform = turned % 4 ? `translate(${px + (w * cam.scale) / 2}px,${py + (h * cam.scale) / 2}px) rotate(${turned * 90}deg) scale(${cam.scale}) translate(-50%,-50%)` : `translate(${px}px,${py}px) scale(${cam.scale})`;
    emit("view", view());
  }
  const view = (): View => ({ id, scale: cam.scale, fit: fit(), mode: cam.mode, place: cam.mode === "free" && cam.scale === fill() ? "fill" : cam.mode, moving: false, canPan: cam.scale > fit() * 1.001, turned, x: cam.x, y: cam.y, w: dims()[0] * cam.scale, h: dims()[1] * cam.scale });

  function show() {
    const one = sizes();
    if (!one) return;
    id++;
    turned = 0;
    cam.mode = "fit";
    const [, kind, w, h, , live] = one;
    img.src = scenery(index, w, h);
    film =
      kind === "film" || (live && q.get("live") !== null)
        ? { live: kind !== "film", open: true, paused: q.get("play") === null, ended: false, length: kind === "film" ? 83.4 : 2.9, at: kind === "film" ? 31.2 : 0.8, size: [w, h], soundOnly: false, slow: q.get("slow") !== null, hasSound: true, audio: [{ id: 1, lang: "tur", title: null, codec: "aac", channels: 2, on: true, external: false }], subs: [{ id: 1, lang: "tur", title: "Türkçe", codec: "subrip", channels: null, on: false, external: false }], chapters: q.get("chapters") === null ? [] : [{ title: "Giriş", at: 0 }, { title: "Sahil", at: 24 }, { title: "Akşam", at: 58 }], speed: 1, muted: false, volume: s.volume, loop: false, a: null, b: null, resumed: null, cover: null }
        : null;
    space && place(false);
  }
  const now = (): Now | null => {
    const one = sizes();
    if (!one) return null;
    const [, kind, w, h, , live] = one;
    const r = rows[index];
    return { id, path: `D:\\Fotoğraflar\\Yaz 2026\\${r[0]}`, name: r[0], folder: "D:\\Fotoğraflar\\Yaz 2026", kind, size: r[2], modified: r[6], taken: r[3], full: [w, h], format: r[0].split(".").pop()!.toUpperCase(), quick: false, torn: false, pages: Number(q.get("pages")) || 1, page: 0, moves: false, hdr: kind === "film", vector: kind === "vector", error: q.get("error") !== null ? ["cannot_open", ""] : null, live: !!live, pair: !!live, slow: false, view: space ? view() : null };
  };
  const state = (): State => ({ now: now(), star: !!rows[index]?.[5], index, count: rows.length, all: rows.length, listRev: 1, source: "folder", folder: "D:\\Fotoğraflar\\Yaz 2026", order: null, fromExplorer: true, film, desk, undo, max: false, full, focus: true, factor: devicePixelRatio });
  const tell = () => emit("state", state());
  const list = (): List => ({ rev: 1, folder: "D:\\Fotoğraflar\\Yaz 2026", rows });
  const wanted = q.get("update") ?? (q.get("offer") !== null ? "offer" : "none");
  const update = updateState((UPDATE_SCENES as readonly string[]).includes(wanted) ? (wanted as UpdateScene) : "none", q.get("busy") !== null);

  function layout(l: { space: Space; panes: { x: number; y: number; w: number; h: number; radius: number }[]; tone: { blur: number; saturation: number; keep: number; add: number[] } | null; away: boolean }) {
    const moved = JSON.stringify(space) !== JSON.stringify(l.space);
    space = l.space;
    const p = space;
    body.style.inset = `${p.edge}px`;
    body.style.borderRadius = `${p.round}px`;
    const css = getComputedStyle(document.documentElement);
    const dark = document.documentElement.dataset.theme === "dark";
    body.style.background = l.tone ? (dark ? "#0f0f0f" : "#ececec") : css.getPropertyValue("--bg");
    stage.style.cssText += `;left:${p.left - p.edge}px;top:${p.top - p.edge}px;width:${innerWidth - p.left - p.right}px;height:${innerHeight - p.top - p.bottom}px;border-radius:${p.radius}px;background:${full ? "#000" : l.tone ? (dark ? "#0f0f0f" : "#ececec") : dark ? "#1b1b1b" : "#d2d2d2"}`;
    glass.replaceChildren(
      ...l.panes.map((g) => {
        const d = document.createElement("div");
        const t = l.tone!;
        const c = t.add.map((v) => Math.round((v / (1 - t.keep)) * 255));
        d.style.cssText = `position:absolute;left:${g.x}px;top:${g.y}px;width:${g.w}px;height:${g.h}px;border-radius:${g.radius}px;backdrop-filter:blur(${t.blur / devicePixelRatio}px) saturate(${t.saturation});background:rgba(${c},${1 - t.keep})`;
        return d;
      }),
    );
    stage.style.visibility = l.away ? "hidden" : "";
    if (moved) place(true);
  }

  const info = (): Info => {
    const r = rows[index];
    const bump = (at: number, wide: number, high: number) => Array.from({ length: 256 }, (_, i) => Math.round(high * Math.exp(-(((i - at) / wide) ** 2)) + high * 0.25 * Math.exp(-(((i - at * 1.7) / (wide * 0.6)) ** 2))));
    return {
      path: now()!.path,
      name: r[0],
      folder: "D:\\Fotoğraflar\\Yaz 2026",
      ext: r[0].split(".").pop()!,
      kind: r[1],
      size: r[2],
      created: r[3],
      modified: r[6],
      beside: r[4] ? r[0].replace(/\w+$/, "MOV") : null,
      photo: r[1] === "film" ? null : { camera: "Sony ILCE-7M4", lens: "FE 24-70mm F2.8 GM II", taken: "2026-08-14T19:52:10", iso: 200, aperture: 5.6, exposure: 0.004, bias: -0.3, focal: 35, focal35: 35, flash: false, colours: "Display P3", gps: [36.8121, 34.6415], altitude: 12, software: null, artist: null, copyright: null, text: null },
      histogram: r[1] === "film" ? null : { r: bump(150, 48, 900), g: bump(118, 44, 1000), b: bump(86, 40, 950), y: bump(120, 46, 1100) },
      film: r[1] === "film" ? { w: 3840, h: 2160, fps: 59.94, length: 83.4, video_rate: 72_000_000, audio_rate: 192_000, sample_rate: 48_000, channels: 2 } : null,
      player: r[1] === "film" ? { video: "HEVC", videoFormat: "hevc", size: [3840, 2160], fps: 59.94, length: 83.4, videoRate: 72_000_000, hw: "d3d11va", audio: "AAC", audioFormat: "aac", audioRate: 192_000, channels: 2, sampleRate: 48_000, gamma: "hlg", primaries: "bt.2020", depth: "10 bit", container: "mov" } : null,
    };
  };

  const went = (to: number) => {
    const old = index;
    index = Math.max(0, Math.min(rows.length - 1, to));
    if (old === index) return false;
    show();
    tell();
    return true;
  };
  const anyone = (p: unknown) => p as Record<string, never> & Record<string, unknown>;

  const answers: Record<string, (a: Record<string, unknown>) => unknown> = {
    shapes: ({ paths }) => (paths as unknown as string[]).map((p) => names[rows.findIndex((r) => p.endsWith(`\\${r[0]}`))]).map((n) => (n && n[1] !== "film" ? n[2] / n[3] : null)),
    boot: (): Boot => ({ n: 1, version: "2.0.0", settings: { ...s }, state: state(), list: list(), update, turkish: true, calm: q.get("calm") !== null, dark: matchMedia("(prefers-color-scheme: dark)").matches, factor: devicePixelRatio, dev: false }),
    list,
    set_setting: (a) => {
      Object.assign(s, { [String(a.key)]: a.value });
      emit("settings", { ...s });
      return true;
    },
    reset_settings: () => {
      Object.assign(s, settings(new URLSearchParams()));
      emit("settings", { ...s });
    },
    recent: () => (q.get("empty") === "new" ? [] : [["D:\\Fotoğraflar\\Yaz 2026", true], ["D:\\Fotoğraflar\\Yaz 2026\\gün batımı.jpg", false], ["D:\\Videolar\\dron_0007.mp4", false]].map(([p]) => p)),
    layout: (a) => layout(a.layout as Parameters<typeof layout>[0]),
    view: (a) => {
      const [v, x, y] = [Number(a.value ?? 0), a.x as number | undefined, a.y as number | undefined];
      const to = (scale: number) => {
        const next = Math.max(Math.min(fit(), 1), Math.min(32, scale));
        const [ax, ay] = [x ?? box().l + box().w / 2, y ?? box().t + box().h / 2];
        cam.x = ax - ((ax - cam.x) / cam.scale) * next;
        cam.y = ay - ((ay - cam.y) / cam.scale) * next;
        cam.scale = next;
        cam.mode = next <= fit() * 1.001 ? "fit" : "free";
      };
      // the canvas stops at these when it passes by (lu-core view.rs)
      const stop = [fit(), 1, fill()].filter((s) => (cam.scale < s * 0.999 && cam.scale * v > s) || (cam.scale > s * 1.001 && cam.scale * v < s)).sort((p, q) => Math.abs(p - cam.scale) - Math.abs(q - cam.scale))[0];
      if (a.what === "zoom") to(stop ?? cam.scale * v);
      else if (a.what === "scale") to(v);
      else if (a.what === "actual") to(1);
      else if (a.what === "fit" || a.what === "fill") cam.mode = a.what;
      else if (a.what === "turn") turned = (turned + v + 4) % 4;
      else if (a.what === "pan") [cam.x, cam.y, cam.mode] = [cam.x + (x ?? 0), cam.y + (y ?? 0), "free"];
      else return;
      place(a.what !== "pan");
    },
    go: (a) => went(index + Number(a.by)),
    go_index: (a) => went(Number(a.index)),
    arrow: (a) => went(index + (a.forward ? 1 : -1)),
    film: (a) => {
      if (!film) return false;
      const v = a.value;
      if (a.what === "toggle") film = { ...film, paused: !film.paused };
      else if (a.what === "play") film = { ...film, paused: false };
      else if (a.what === "pause") film = { ...film, paused: true };
      else if (["seek", "drag", "rest"].includes(String(a.what))) film = { ...film, at: Number(v) };
      else if (a.what === "speed") film = { ...film, speed: Number(v) };
      else if (a.what === "volume") film = { ...film, volume: Number(v), muted: false };
      else if (a.what === "mute") film = { ...film, muted: !film.muted };
      else if (a.what === "loop") film = { ...film, loop: !film.loop };
      tell();
      return true;
    },
    film_devices: () => [{ name: "auto", description: "Autoselect device" }, { name: "wasapi/a", description: "Hoparlör (USB Audio)" }, { name: "wasapi/b", description: "Kulaklık" }],
    window: (a) => {
      if (a.what === "full") full = !full;
      else if (a.what === "window") full = false;
      tell();
    },
    star: (a) => {
      const paths = a.paths as string[];
      for (const r of rows) if (paths.some((p) => p.endsWith(r[0]))) r[5] = !!a.on;
      tell();
      emit("state", state());
      return a.on;
    },
    details: info,
    work_on: (a) => {
      const [, , w, h] = sizes();
      desk = { what: a.what as Desk["what"], ready: true, saving: false, changed: false, size: [w, h], start: { ...flat }, adjust: { ...flat }, keep: "", failed: null, path: now()!.path };
      tell();
      return true;
    },
    adjust: (a) => {
      if (!desk) return;
      desk = { ...desk, adjust: anyone(a.adjust) as unknown as Adjust, changed: JSON.stringify(a.adjust) !== JSON.stringify(desk.start) };
      img.style.filter = `brightness(${1 + desk.adjust.exposure / 200}) contrast(${1 + desk.adjust.contrast / 200}) saturate(${1 + desk.adjust.saturation / 100})`;
      tell();
    },
    auto: () => ({ ...flat, exposure: 14, contrast: 9, highlights: -22, shadows: 18, vibrance: 12 }),
    work_over: () => {
      desk = null;
      img.style.filter = "";
      tell();
    },
    export_try: () => ({ bytes: 1_840_000, w: 2048, h: 1536, quality: 85, from: [4032, 3024] }),
    read_text: () => ({ language: "tr", w: 4032, h: 3024, text: "Sahil Yolu\n2 km", angle: 0, lines: [{ text: "Sahil Yolu", x: 1200, y: 1500, w: 1500, h: 210, words: [{ text: "Sahil", x: 1200, y: 1500, w: 700, h: 210 }, { text: "Yolu", x: 2050, y: 1500, w: 650, h: 210 }] }, { text: "2 km", x: 1200, y: 1800, w: 700, h: 200, words: [{ text: "2", x: 1200, y: 1800, w: 140, h: 200 }, { text: "km", x: 1440, y: 1800, w: 460, h: 200 }] }] }),
    trash: () => {
      undo = { what: "trash", name: rows[index][0] };
      tell();
      return { done: 1, failed: 0 };
    },
    open_with_list: (a) => a.on ?? true,
    pair_photos: () => ({ folder: "D:\\Fotoğraflar\\Yaz 2026", photos: 214, films: 61, already: 57, paired: [["IMG_1180.HEIC", "IMG_9914.MOV"], ["IMG_1184.HEIC", "IMG_9917.MOV"]], failed: [] }),
    get_update: () => update,
    notice: () => (q.get("notice") !== null ? { id: "n1", text: "Yeni sürümde fotoğraflar daha hızlı açılıyor.", url: "https://macik.com.tr", level: q.get("notice") === "warn" ? "warn" : "info" } : null),
    check_update_now: () => (update.offer ? `offer:${update.offer.version}` : "up_to_date"),
    tray_menu_state: () => menuStateFrom(s, q.get("hidden") === null, update.offer?.version ?? null),
  };

  show();
  if (q.get("play") !== null)
    setInterval(() => {
      if (!film || film.paused) return;
      film = { ...film, at: (film.at + 0.25) % film.length };
      emit("time", film.at);
    }, 250);
  addEventListener("resize", () => space && place(false));

  return {
    call: async (cmd, args = {}) => {
      const f = answers[cmd];
      return f ? f(args) : null;
    },
    on: async (name, cb) => {
      let set = listeners.get(name);
      if (!set) listeners.set(name, (set = new Set()));
      set.add(cb);
      return () => set.delete(cb);
    },
    picture: (path) => {
      const p = new URLSearchParams(path.split("?")[1]).get("p") ?? "";
      const i = rows.findIndex((r) => p.endsWith(r[0]));
      const [, , w, h] = names[Math.max(0, i)] ?? NAMES[0];
      return path.startsWith("/thumb") ? scenery(Math.max(0, i), Math.round((w / Math.max(w, h)) * 320), Math.round((h / Math.max(w, h)) * 320)) : scenery(index, 320, 180);
    },
  };
}
