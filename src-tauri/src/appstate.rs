//! What all windows share: the settings, the favourites, where films were left, the pictures at hand and the update.
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use lu_core::{favorites::Favorites, resume::Resume};
use serde_json::{Value, json};
use tauri::{AppHandle, Emitter};

use crate::fileops::Undo;
use crate::load::{Loader, Pool};
use crate::settings::{self, Settings};
use crate::thumbs::Thumbs;
use crate::updatestate::UpdateState;
use crate::viewer::Viewer;
use crate::{lock, tray};

pub struct AppState {
    pub app: AppHandle,
    pub settings: Settings,
    pub favorites: Mutex<Favorites>,
    pub resume: Mutex<Resume>,
    pub loader: Loader,
    pub pool: Arc<Pool>,
    pub thumbs: Thumbs,
    /// Every open window, the one used last at the end.
    pub viewers: Mutex<Vec<Arc<Viewer>>>,
    /// What Ctrl+Z takes back, the newest last.
    pub undo: Mutex<Vec<Undo>>,
    pub update: UpdateState,
    pub declined_file: PathBuf,
    /// Started by an update: the version it came from, "" otherwise.
    pub updated_from: String,
    /// `%LOCALAPPDATA%\Lumina`: the log, the update check's time stamp.
    pub dir: PathBuf,
    pub menu: tray::MenuShared,
    /// Bumped by everything the tray and the update line must follow.
    pub kick: AtomicU64,
    pub quitting: AtomicBool,
    /// A page asked for its state: this version works.
    pub worked: AtomicBool,
    /// Windows that are being made.
    pub coming: AtomicU32,
    /// Windows' "show animations" is off, or the user wants it calm.
    pub calm: AtomicBool,
}

/// The settings changed (payload: all of them).
pub const SETTINGS_EVENT: &str = "lu://settings";

impl AppState {
    pub fn new(app: AppHandle, settings: Settings, update: UpdateState, declined_file: PathBuf, updated_from: String) -> AppState {
        AppState {
            favorites: Mutex::new(Favorites::new(settings::config_dir().join("favorites.json"))),
            resume: Mutex::new(Resume::load(settings::data_dir().join("resume.json"))),
            thumbs: Thumbs::new(settings::data_dir().join("thumbs")),
            app, settings, loader: Loader::default(), pool: Pool::new(), viewers: Mutex::default(), undo: Mutex::default(), update, declined_file, updated_from,
            dir: settings::data_dir(),
            menu: tray::MenuShared::new(),
            kick: AtomicU64::new(1),
            quitting: AtomicBool::new(false),
            worked: AtomicBool::new(false),
            coming: AtomicU32::new(0),
            calm: AtomicBool::new(!crate::look::animations()),
        }
    }

    pub fn kick(&self) {
        self.kick.fetch_add(1, Ordering::Relaxed);
    }

    /// One setting from a window or the tray. Every window hears about it.
    pub fn set(&self, key: &str, v: &Value) -> bool {
        if !self.settings.set(key, v) {
            return false;
        }
        self.settings_changed(key);
        true
    }

    pub fn settings_changed(&self, key: &str) {
        if key == "lang" || key.is_empty() {
            crate::lang::set_turkish(crate::lang::ui_turkish(&self.settings.text("lang")));
        }
        _ = self.app.emit(SETTINGS_EVENT, self.settings.all());
        for v in self.all_viewers() {
            v.setting_changed(key);
        }
        self.kick();
    }

    pub fn reset(&self) {
        let d = settings::defaults();
        for k in settings::LIKED {
            self.settings.set(k, &d[*k]);
        }
        self.settings_changed("");
    }

    pub fn all_viewers(&self) -> Vec<Arc<Viewer>> {
        lock(&self.viewers).clone()
    }

    /// The window used last.
    pub fn front(&self) -> Option<Arc<Viewer>> {
        // (one that is just closing is not there any more)
        lock(&self.viewers).iter().rev().find(|v| !v.going.load(Ordering::SeqCst)).cloned()
    }

    /// No window, and none on its way.
    pub fn nobody(&self) -> bool {
        lock(&self.viewers).is_empty() && self.coming.load(Ordering::SeqCst) == 0
    }

    pub fn viewer(&self, label: &str) -> Option<Arc<Viewer>> {
        let n: u32 = label.rsplit(['-', 'v']).next()?.parse().ok()?;
        lock(&self.viewers).iter().find(|v| v.n == n).cloned()
    }

    /// Something is being written or was changed and not saved: an update must not cut that off.
    pub fn busy(&self) -> bool {
        self.all_viewers().iter().any(|v| v.busy())
    }

    /// Text for a window's own toast.
    pub fn say(&self, key: &str, arg: &str) {
        if let Some(v) = self.front() {
            v.say(json!({ "key": key, "arg": arg }));
        }
    }

    pub fn fade(&self, ms: u64) -> Duration {
        if self.calm.load(Ordering::Relaxed) { Duration::ZERO } else { Duration::from_millis(ms) }
    }
}
