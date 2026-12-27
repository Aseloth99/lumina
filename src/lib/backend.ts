/**
 * The only door to the Rust app. Inside the app it is Tauri's `invoke` and the "lu://..." events; in the vite dev
 * server without Tauri (screenshots, layout work) a mock answers instead. The mock is imported dynamically behind
 * `import.meta.env.DEV`, so a production build does not contain it.
 */
import type { TrayMenuState, UpdateStatus } from "./api";

/** Every command the app offers (tests/commands.test.mjs checks that both sides agree). */
export const COMMANDS = [
  "boot",
  "list",
  "set_setting",
  "reset_settings",
  "recent",
  "clear_recent",
  "layout",
  "view",
  "go",
  "go_index",
  "arrow",
  "film",
  "film_devices",
  "add_subtitle",
  "page",
  "window",
  "open",
  "open_dialog",
  "open_stars",
  "close_file",
  "trash",
  "erase",
  "undo",
  "rename",
  "move_to",
  "copy_to",
  "save_as",
  "star",
  "copy",
  "drag_out",
  "outside",
  "link",
  "open_with_list",
  "details",
  "work_on",
  "adjust",
  "auto",
  "marks",
  "save_work",
  "work_over",
  "copy_marked",
  "save_turns",
  "save_frame",
  "export_try",
  "export_end",
  "export",
  "read_text",
  "shapes",
  "pair_photos",
  "pair_stop",
  "tray_menu_state",
  "tray_menu_action",
  "tray_menu_size",
  "tray_menu_hide",
  "page_error",
  "get_update",
  "check_update_now",
  "start_update",
  "install_update_now",
  "cancel_update",
  "decline_update",
  "notice",
] as const;
export type Command = (typeof COMMANDS)[number];

export const EVENTS = {
  state: "lu://state",
  view: "lu://view",
  time: "lu://time",
  say: "lu://say",
  open: "lu://open",
  drop: "lu://drop",
  settings: "lu://settings",
  ended: "lu://film-ended",
  update: "lu://update",
  notice: "lu://notice",
  export: "lu://export",
  pair: "lu://pair",
  menuState: "lu://menu-state",
  menuShown: "lu://menu-shown",
} as const;
export type EventName = keyof typeof EVENTS;

export type Off = () => void;
export interface Backend {
  call(cmd: Command, args?: Record<string, unknown>): Promise<unknown>;
  on(name: EventName, cb: (payload: never) => void): Promise<Off>;
  /** The address of a small picture (`/thumb`, `/peep`). */
  picture(path: string): string;
}

export const inTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let chosen: Promise<Backend> | null = null;
let now: Backend | null = null;

function backend(): Promise<Backend> {
  if (chosen) return chosen;
  if (inTauri()) {
    chosen = (async () => {
      const { invoke } = await import("@tauri-apps/api/core");
      const { getCurrentWebview } = await import("@tauri-apps/api/webview");
      const me = getCurrentWebview();
      return {
        call: (cmd, args) => invoke(cmd, args ?? {}),
        // only what is meant for this window (or for all of them)
        on: (name, cb) => me.listen(EVENTS[name], (e) => cb(e.payload as never)),
        picture: (path) => `http://lumina.localhost${path}`,
      } satisfies Backend;
    })();
  } else if (import.meta.env?.DEV) {
    chosen = import("./mock").then((m) => m.createMock(window.location.search));
  } else {
    chosen = Promise.reject(new Error("The Lumina UI runs inside the Lumina app only"));
  }
  void chosen.then((b) => (now = b)).catch(() => {});
  return chosen;
}

/** Run a command of the app. */
export async function call<T = unknown>(cmd: Command, args?: Record<string, unknown>): Promise<T> {
  return (await (await backend()).call(cmd, args)) as T;
}
export async function on<T>(name: EventName, cb: (payload: T) => void): Promise<Off> {
  return (await backend()).on(name, cb as (p: never) => void);
}
export const onUpdate = (cb: (u: UpdateStatus) => void): Promise<Off> => on<UpdateStatus>("update", cb);
/** (The tray's "Güncelle · vX" opens Settings through the "command" event here.) */
export const onOpenUpdate = async (_cb: () => void): Promise<Off> => () => {};
/** The tray menu's page: a new state, or (`shown`) that it is on the screen now. */
export async function onMenu(cb: (state: TrayMenuState, shown: boolean) => void): Promise<Off> {
  const offs = [await on<TrayMenuState>("menuState", (s) => cb(s, false)), await on<TrayMenuState>("menuShown", (s) => cb(s, true))];
  return () => offs.forEach((f) => f());
}
/** The address of a small picture; "" before the first command was answered. */
export const picture = (path: string): string => now?.picture(path) ?? "";

/** The error word a failed command threw (the app throws dictionary keys as strings). */
export function errorKey(e: unknown): string {
  return typeof e === "string" ? e : e instanceof Error ? e.message : String(e);
}
