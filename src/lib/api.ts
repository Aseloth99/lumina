/** The shapes the app sends and takes (src-tauri: commands.rs, viewer.rs, film.rs, edit.rs, info.rs). */

export type ThemeMode = "system" | "dark" | "light";
export type Design = "neumorphic" | "glass";
export type LangPref = "auto" | "tr" | "en";
export type Accent = "cyan" | "blue" | "teal" | "indigo" | "violet" | "rose" | "orange" | "red" | "green" | "yellow";
export type SortKey = "explorer" | "date_asc" | "date_desc" | "name_asc" | "name_desc" | "size_asc" | "size_desc";
export type Kind = "photo" | "raw" | "vector" | "bundle" | "film";
export type Format = "jpeg" | "png" | "webp" | "avif" | "jxl" | "tiff" | "bmp";

export interface Settings {
  lang: LangPref;
  theme: ThemeMode;
  accent: Accent;
  design: Design;
  view_fill: boolean;
  strip_open: boolean;
  gallery_thumb: number;
  favorites_only: boolean;
  sort_by: SortKey;
  sort_fallback: Exclude<SortKey, "explorer">;
  autoplay_once: boolean;
  loop_video: boolean;
  resume_video: boolean;
  volume: number;
  audio_device: string;
  auto_update_check: boolean;
  auto_update_install: boolean;
  dismissed_notice: string;
  export_fmt: Format;
  export_size_mode: "original" | "long_edge" | "percent";
  export_long_edge: number;
  export_percent: number;
  export_quality: number;
  export_limit_on: boolean;
  export_limit_mb: number;
  export_strip_location: boolean;
  wheel: "zoom" | "files";
  open_in: "new" | "same";
  keep_zoom: boolean;
  wrap: boolean;
  slide_seconds: number;
  slide_shuffle: boolean;
  slide_drift: boolean;
  transparency: "stage" | "checks";
  crop_ratio: string;
  mark_tool: string;
  mark_colour: string;
  mark_size: number;
  gallery_group: boolean;
  gallery_rows: boolean;
  [other: string]: unknown;
}

export type Mode = "fit" | "fill" | "free";

/** Where the picture lies in the page and how big it is. */
export interface View {
  id: number;
  scale: number;
  fit: number;
  mode: Mode;
  /** Where a zoom is on its way to: fitted, filled, or a size of the user's own. */
  place: Mode;
  moving: boolean;
  canPan: boolean;
  turned: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Now {
  id: number;
  path: string;
  name: string;
  folder: string | null;
  kind: Kind;
  size: number;
  modified: number;
  taken: number | null;
  full: [number, number] | null;
  format: string | null;
  quick: boolean;
  torn: boolean;
  pages: number;
  page: number;
  moves: boolean;
  hdr: boolean;
  vector: boolean;
  error: [string, string] | null;
  live: boolean;
  /** Its film is a file of its own beside it. */
  pair: boolean;
  slow: boolean;
  view: View | null;
}

export interface Track {
  id: number;
  lang: string | null;
  title: string | null;
  codec: string | null;
  channels: number | null;
  on: boolean;
  external: boolean | null;
}
export interface Chapter {
  title: string | null;
  at: number;
}
export interface Film {
  live: boolean;
  open: boolean;
  paused: boolean;
  ended: boolean;
  length: number;
  at: number;
  size: [number, number] | null;
  soundOnly: boolean;
  slow: boolean;
  hasSound: boolean;
  audio: Track[] | null;
  subs: Track[] | null;
  chapters: Chapter[] | null;
  speed: number;
  muted: boolean;
  volume: number;
  loop: boolean;
  a: number | null;
  b: number | null;
  resumed: number | null;
  cover: boolean | null;
}

export interface Adjust {
  exposure: number;
  contrast: number;
  highlights: number;
  shadows: number;
  saturation: number;
  vibrance: number;
  temperature: number;
  clarity: number;
  vignette: number;
  sharpness: number;
  straighten: number;
  rotation: number;
  crop: [number, number, number, number] | null;
}
export interface Desk {
  what: "light" | "marks";
  ready: boolean;
  saving: boolean;
  changed: boolean;
  size: [number, number] | null;
  start: Adjust;
  adjust: Adjust;
  /** Why the original cannot be written over; "" = it can; null = not known yet. */
  keep: string | null;
  failed: string | null;
  path: string;
}

export interface State {
  now: Now | null;
  star: boolean;
  index: number;
  count: number;
  all: number;
  listRev: number;
  source: "folder" | "files" | "stars";
  folder: string | null;
  order: Exclude<SortKey, "explorer"> | null;
  fromExplorer: boolean;
  film: Film | null;
  desk: Desk | null;
  undo: { what: "trash" | "move" | "rename"; name: string | null } | null;
  max: boolean;
  full: boolean;
  focus: boolean;
  factor: number;
}

/** [name or whole path, kind, bytes, date, film beside it, favourite, modified] */
export type Row = [string, Kind, number, number, boolean, boolean, number];
export interface List {
  rev: number;
  folder: string | null;
  rows: Row[];
}

export interface Boot {
  n: number;
  version: string;
  settings: Settings;
  state: State;
  list: List;
  update: UpdateStatus;
  turkish: boolean;
  calm: boolean;
  dark: boolean;
  factor: number;
  dev: boolean;
}

/** A message for the toast: a dictionary key and what goes into it. */
export interface Say {
  key: string;
  arg?: string;
  kind?: "info" | "success" | "warn" | "error";
}
/** Something the app wants opened. */
export type OpenWish = "settings" | "update" | "about" | "close" | { ask: "leave"; paths: string[] };

export interface Place {
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface Words {
  language: string;
  w: number;
  h: number;
  text: string;
  lines: ({ text: string; words: ({ text: string } & Place)[] } & Place)[];
  angle: number | null;
}

export interface PhotoInfo {
  camera: string | null;
  lens: string | null;
  taken: string | null;
  iso: number | null;
  aperture: number | null;
  exposure: number | null;
  bias: number | null;
  focal: number | null;
  focal35: number | null;
  flash: boolean | null;
  colours: string | null;
  gps: [number, number] | null;
  altitude: number | null;
  software: string | null;
  artist: string | null;
  copyright: string | null;
  text: string | null;
}
export interface Info {
  path: string;
  name: string;
  folder: string | null;
  ext: string;
  kind: Kind;
  size: number;
  created: number | null;
  modified: number;
  beside: string | null;
  photo?: PhotoInfo | null;
  histogram?: { r: number[]; g: number[]; b: number[]; y: number[] } | null;
  film?: { w: number | null; h: number | null; fps: number | null; length: number | null; video_rate: number | null; audio_rate: number | null; sample_rate: number | null; channels: number | null } | null;
  player?: {
    video: string | null;
    videoFormat: string | null;
    size: [number, number] | null;
    fps: number | null;
    length: number | null;
    videoRate: number | null;
    hw: string | null;
    audio: string | null;
    audioFormat: string | null;
    audioRate: number | null;
    channels: number | null;
    sampleRate: number | null;
    gamma: string | null;
    primaries: string | null;
    depth: string | null;
    container: string | null;
  } | null;
}

export interface ExportOptions {
  format: Format;
  size: { kind: "original" } | { kind: "edge"; value: number } | { kind: "percent"; value: number };
  quality: number;
  limit: number | null;
  strip_location: boolean;
}
export interface ExportGuess {
  bytes: number;
  w: number;
  h: number;
  quality: number;
  from: [number, number];
}

/** What putting the halves of Live Photos together did. */
export interface Pairs {
  folder: string;
  photos: number;
  films: number;
  already: number;
  paired: [string, string][];
  failed: [string, string][];
}

export interface TrayMenuState {
  windowVisible: boolean;
  offer: string | null;
  theme: ThemeMode;
  style: Design;
  lang: LangPref;
  accent: Accent;
}

// ------------------------------------------------------------------- updates (updatestate.rs, the family's shape)

export interface UpdateOffer {
  version: string;
  /** Plain text as the server wrote it; may hold several versions as "version\nnote" blocks (updates.ts splitNotes). */
  notes: string;
  size: number | null;
  mandatory: boolean;
}
export type UpdatePhaseState = "idle" | "downloading" | "ready" | "installing" | "failed";
/** The publisher's announcement (remote_notice.rs). */
export interface Notice {
  id: string;
  text: string;
  url: string;
  level: "info" | "warn";
}

export interface UpdateStatus {
  current: string;
  offer: UpdateOffer | null;
  phase: { state: UpdatePhaseState; error?: string };
  done: number;
  total: number;
  /** "session" = unsaved work is open; "window" = a window is open (automatic install). */
  waitingFor: "" | "session" | "window";
  updatedFrom: string;
  dev: boolean;
}
