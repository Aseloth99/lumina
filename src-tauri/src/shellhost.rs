//! The app's answers to app-shell (the tray, the update). The windows are the viewers' own business.
use std::path::Path;
use std::sync::atomic::Ordering;

use app_kit::{updater, updatestate::Moment};
use app_shell::{Shell, tray, update::Updates};
use tauri::{AppHandle, Emitter, WebviewWindow};

use crate::{AppState, viewer};

impl Shell for AppState {
    fn dir(&self) -> &Path {
        &self.dir
    }

    fn updates(&self) -> &Updates {
        &self.update
    }

    fn quitting(&self) -> bool {
        self.quitting.load(Ordering::Relaxed)
    }

    fn flag(&self, setting: &str) -> bool {
        self.settings.flag(setting)
    }

    /// "In the tray" is still open: only a process without any window may replace itself unasked.
    fn moment(&self, _window: bool) -> Moment {
        Moment { session: self.busy(), window: !crate::lock(&self.viewers).is_empty() }
    }

    fn quit(&self, app: &AppHandle) {
        crate::quit(app);
    }

    fn look(&self, window_visible: bool) -> tray::Look {
        crate::tray::look(crate::tray::menu_state(&self.settings, window_visible, self.update.offer().map(|o| o.version)))
    }

    fn act(&self, app: &AppHandle, id: &str, native: bool) {
        match id {
            "show" | "hide" if native => viewer::toggle_window(app),
            "show" => viewer::show_window(app),
            "hide" => viewer::hide_windows(app),
            "open" => viewer::ask_for_a_file(app),
            "settings" => viewer::open_settings(app),
            "update" => viewer::open_update(app),
            "quit" => viewer::quit_all(self),
            other => {
                if let Some(theme) = tray::theme_from_menu_id(other) {
                    self.set("theme", &serde_json::json!(theme));
                }
            }
        }
    }

    fn kick(&self) {
        AppState::kick(self);
    }

    fn window_visible(&self, app: &AppHandle) -> bool {
        viewer::window_visible(app)
    }

    fn show(&self, app: &AppHandle) {
        viewer::show_window(app);
    }

    /// Only when the pointer comes near the icon: most people never open the menu of a picture viewer.
    fn make_menu(&self, app: &AppHandle) -> Option<tauri::Result<WebviewWindow>> {
        let mut b = tauri::WebviewWindowBuilder::new(app, tray::MENU_LABEL, tauri::WebviewUrl::App("menu".into()))
            .title("Lumina")
            .inner_size(tray::MENU_DEFAULT_W as f64, tray::MENU_DEFAULT_H as f64)
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .resizable(false)
            // (`tray` sees to it that it gets no button on the taskbar: said here, a click would wait for the taskbar)
            .always_on_top(true)
            .visible(false)
            .focused(false)
            .browser_accelerator_keys(cfg!(debug_assertions))
            .additional_browser_args(viewer::BROWSER_ARGS);
        if let Some(d) = viewer::web_folder() {
            b = b.data_directory(d);
        }
        Some(b.build())
    }

    fn update_answered(&self, app: &AppHandle) {
        _ = app.emit(crate::update::NOTICE_EVENT, ());
        AppState::kick(self); // the notice of the reply goes to the window too
    }

    fn update_moved(&self) {
        crate::update::tell(self);
    }

    fn update_waits(&self, version: &str) {
        self.say("update_ready", version);
    }

    /// The windows come back with what they showed.
    fn install(&self, app: &AppHandle, pkg: &updater::Downloaded) -> Result<(), updater::UpdErr> {
        let shown: Vec<String> = self.all_viewers().iter().filter_map(|v| v.current()).map(|i| i.path.display().to_string()).collect();
        let back = viewer::window_visible(app) || !shown.is_empty() || !crate::lock(&self.viewers).is_empty();
        updater::install_and_show(pkg, app_kit::app().version, back.then_some(shown.as_slice()))
    }
}
