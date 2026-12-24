/**
 * The tray icon's right-click menu as data (routes/menu/+page.svelte draws it, tests/traymenu.test.mjs checks it).
 *
 * The same entries, in the same order, as the native menu Lumina falls back to (src-tauri/src/tray.rs `rows`), in
 * the family's skeleton:
 *   [Güncelle · vX  ·  --]  ·  Göster / Gizle  ·  Dosya Aç…  ·  --  ·  Ayarlar  ·  Tema ▸  ·  --  ·  Çıkış
 * The theme list (Sistem, Koyu, Açık) opens in place: this menu is a small page of its own, not a native menu with
 * sub-menus.
 */
import type { Settings, TrayMenuState } from "./api";
import { firstRows, quitRow, type Row, SEP, settingsRow, themeRows } from "./menurows";

export type MenuRow = Row<"open">;

export function menuRows(s: TrayMenuState, themeOpen: boolean): MenuRow[] {
  const rows: MenuRow[] = firstRows(s);
  rows.push({ kind: "item", id: "open", icon: "image", key: "menuOpen", tone: "accent" });
  rows.push(SEP);
  rows.push(settingsRow("menuSettings"));
  rows.push(...themeRows(s.theme, themeOpen), SEP, quitRow);
  return rows;
}

/**
 * The menu's state from the app state, the way the backend builds it (tray.rs `menu_state`). The backend sends it
 * ready made; this copy feeds the mock (screenshots) and the tests.
 */
export function menuStateFrom(s: Pick<Settings, "theme" | "design" | "lang" | "accent">, windowVisible: boolean, offer: string | null): TrayMenuState {
  return {
    windowVisible,
    offer: offer || null,
    theme: s.theme,
    style: s.design === "neumorphic" ? "neumorphic" : "glass",
    lang: s.lang,
    accent: s.accent,
  };
}
