//! What the tray's menu holds: (when an update is on offer, first and with its own separator) "Güncelle · vX", then
//! Göster/Gizle, Dosya Aç…, Ayarlar, Tema, and Çıkış. Labels follow the language setting ("auto" = the Windows display
//! language). The icon and the menu's window themselves are app-shell's; the window is made when the pointer first comes
//! near the icon (shellhost.rs).
use app_shell::tray::{Icons, Look, Row, first_rows};
use serde::Serialize;

use crate::lang::t;

/// The tray icon.
const ICONS: &Icons = &[
    (16, include_bytes!("../icons/tray_16.png")),
    (20, include_bytes!("../icons/tray_20.png")),
    (24, include_bytes!("../icons/tray_24.png")),
    (32, include_bytes!("../icons/tray_32.png")),
    (40, include_bytes!("../icons/tray_40.png")),
    (48, include_bytes!("../icons/tray_48.png")),
];

/// What the menu needs to know (the page draws it, `src/lib/traymenu.ts`; the native fallback is built from it too).
/// Sent as JSON (camelCase); api.ts `TrayMenuState` has the same fields.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MenuState {
    /// The window is open: the first entry hides it ("Gizle"), otherwise it shows it ("Göster").
    pub window_visible: bool,
    /// The version of the update on offer.
    pub offer: Option<String>,
    /// The settings the page dresses itself in: "system" / "dark" / "light", "neumorphic" / "glass", "auto" / "tr" /
    /// "en", and the accent colour's name.
    pub theme: String,
    pub style: String,
    pub lang: String,
    pub accent: String,
}

/// The menu's state from the settings and what the app is doing.
pub fn menu_state(settings: &crate::settings::Settings, window_visible: bool, offer: Option<String>) -> MenuState {
    MenuState {
        window_visible,
        offer: offer.filter(|v| !v.is_empty()),
        theme: settings.text("theme"),
        style: settings.text("design"),
        lang: settings.text("lang"),
        accent: settings.text("accent"),
    }
}

/// The entries, in order: [Güncelle · vX, --], Göster/Gizle, Dosya Aç…, --, Ayarlar, Tema, --, Çıkış.
/// (The page builds the same list: src/lib/traymenu.ts.)
fn rows(ms: &MenuState) -> Vec<Row> {
    let mut rows = first_rows(ms.offer.as_deref(), ms.window_visible);
    rows.push(Row::item("open", t("Dosya Aç…", "Open File…")));
    rows.push(Row::Sep);
    rows.push(Row::settings());
    rows.push(Row::Theme);
    rows.push(Row::Sep);
    rows.push(Row::quit());
    rows
}

/// The icon and its menu as they should be now.
pub fn look(ms: MenuState) -> Look {
    Look {
        rows: rows(&ms),
        theme: ms.theme.clone(),
        tooltip: "Lumina".into(),
        icons: ICONS,
        state: serde_json::to_value(ms).unwrap_or_default(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings(name: &str) -> crate::settings::Settings {
        let p = std::env::temp_dir().join(format!("lu_tray_{}_{name}.json", std::process::id()));
        let _ = std::fs::remove_file(&p);
        crate::settings::Settings::in_file(p)
    }

    fn ids(ms: &MenuState) -> Vec<&'static str> {
        rows(ms).iter().map(Row::id).collect()
    }

    fn label(id: &str, ms: &MenuState) -> String {
        rows(ms).into_iter().find_map(|r| match r { Row::Item { id: i, label, .. } if i == id => Some(label), _ => None }).unwrap()
    }

    #[test]
    fn the_entries_follow_the_window_and_the_offer() {
        let c = settings("rows");
        let ms = menu_state(&c, false, None);
        assert_eq!(ids(&ms), ["show", "open", "--", "settings", "theme", "--", "quit"]);
        let ms = menu_state(&c, true, Some("2.0.1".into()));
        assert_eq!(ids(&ms)[..3], ["update", "--", "hide"]);
        assert!(["Güncelle · v2.0.1", "Update · v2.0.1"].contains(&label("update", &ms).as_str()));
        assert_eq!(menu_state(&c, false, Some(String::new())).offer, None, "an empty version is no offer");
    }

    #[test]
    fn the_state_carries_the_look() {
        let c = settings("look");
        for (k, v) in [("theme", "dark"), ("design", "neumorphic"), ("lang", "en"), ("accent", "violet")] {
            assert!(c.set(k, &v.into()));
        }
        let look = |c: &crate::settings::Settings| { let m = menu_state(c, true, None); [m.theme, m.style, m.lang, m.accent] };
        assert_eq!(look(&c), ["dark", "neumorphic", "en", "violet"]);
        // unknown values fall back to the defaults
        for k in ["theme", "design", "lang", "accent"] {
            c.put(k, &"x".into());
        }
        assert_eq!(look(&c), ["system", "glass", "auto", "cyan"]);
    }

    #[test]
    fn the_tray_icons_decode_at_their_sizes() {
        for (size, png) in ICONS {
            let i = tauri::image::Image::from_bytes(png).expect("decodes");
            assert_eq!((i.width(), i.height()), (*size as u32, *size as u32));
        }
    }
}
