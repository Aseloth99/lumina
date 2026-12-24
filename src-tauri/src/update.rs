//! What is Lumina's own about the update (the rest is app-shell's update.rs): the pages hear of every change, and the last
//! window that closes leaves time for one that is ready to go in.
//!
//! As in 1.x: what was downloaded by itself is installed when the last window closes, and Lumina does not come back; what the
//! user asked for ("Güncelle") goes in at once and the same picture is shown again.
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::Emitter;

use crate::AppState;
use crate::remote_notice::{Notice, parse_notice};
use crate::updatestate::{self, UpdateStatus};
use crate::updater;

/// Everything about updates (`UpdateStatus`), whenever it changed.
pub const UPDATE_EVENT: &str = "lu://update";

/// A check worked: the announcement may be another one now.
pub const NOTICE_EVENT: &str = "lu://notice";

/// The publisher's announcement, until the user closes it.
#[tauri::command(async)]
pub fn notice(state: tauri::State<'_, Arc<AppState>>) -> Option<Notice> {
    let lang = if crate::lang::turkish() { "tr" } else { "en" };
    updater::last_notice()
        .and_then(|n| parse_notice(&n, lang, updater::now_secs() as i64))
        .filter(|n| n.id != state.settings.text("dismissed_notice"))
}

pub fn status(state: &AppState) -> UpdateStatus {
    app_shell::update::status(state, false)
}

/// Tells every window how the update stands, when that is news.
pub fn tell(state: &AppState) {
    static LAST: Mutex<Option<UpdateStatus>> = Mutex::new(None);
    let now = status(state);
    let mut last = crate::lock(&LAST);
    if last.as_ref() != Some(&now) {
        _ = state.app.emit(UPDATE_EVENT, &now);
        *last = Some(now);
        // not under the lock: the menu can be made by the main thread, which may be waiting for it
        drop(last);
        app_shell::tray::update(&state.app);
    }
}

/// How long a process without a window waits for a download that is on its way.
const PATIENCE: Duration = Duration::from_secs(300);

/// The last window is gone: Lumina ends, after an update that waits for this moment.
pub fn window_closed(state: &Arc<AppState>) {
    if !state.nobody() || state.quitting.load(Ordering::SeqCst) {
        return;
    }
    let state = state.clone();
    std::thread::spawn(move || {
        let since = Instant::now();
        // the job (run_update_job) installs by itself as soon as it sees no window; only a new window keeps the process
        while since.elapsed() < PATIENCE && matches!(state.update.phase(), updatestate::Phase::Downloading | updatestate::Phase::Ready | updatestate::Phase::Installing) {
            if state.update.offer().is_none_or(|o| state.update.is_declined(&o.version, o.mandatory)) {
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
            if !state.nobody() {
                return;
            }
        }
        if crate::instance::leave_if(|| state.nobody()) {
            crate::quit(&state.app);
        }
    });
}
