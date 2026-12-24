//! The update around updater.rs (network, files) and updatestate.rs (who wants what): when it is looked for, when it goes in.
//!
//! As in 1.x: what was downloaded by itself is installed when the last window closes, and Lumina does not come back; what the
//! user asked for ("Güncelle") goes in at once and the same picture is shown again.
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager, State};

use crate::updatestate::{self, Moment, UpdateStatus};
use crate::viewer::window_visible;
use crate::remote_notice::{Notice, parse_notice};
use crate::{AppState, updater};

/// Everything about updates (`UpdateStatus`), whenever it changed.
pub const UPDATE_EVENT: &str = "lu://update";

type S<'a> = State<'a, Arc<AppState>>;

/// The app is exiting to install an update: the exe on disk is already the NEW one, so this exit must not "confirm" it.
pub static EXITING_FOR_UPDATE: AtomicBool = AtomicBool::new(false);

/// Largest log before it starts again (the old one is kept as `lumina.log.old`).
const LOG_MAX: u64 = 512 * 1024;
static LOG_LOCK: Mutex<()> = Mutex::new(());

/// One line in `lumina.log` (rare events: updates, downloads and saves that failed). 
pub fn log_tagged(dir: &Path, tag: &str, text: &str) {
    use std::io::Write;
    let _one = LOG_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let file = dir.join("lumina.log");
    if std::fs::metadata(&file).is_ok_and(|m| m.len() > LOG_MAX) {
        let _ = std::fs::rename(&file, dir.join("lumina.log.old"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&file) {
        let _ = writeln!(f, "{} [{tag}] {text}", updater::now_secs());
    }
}

fn log_line(dir: &Path, text: &str) {
    log_tagged(dir, "updater", text);
}

// Like the family's other apps (updater.rs, updatestate.rs): the periodic check only OFFERS an update (the indicator
// in the title bar, the tray entry, Settings > Updates); the download starts when the user presses "Güncelle" or,
// with "Install Updates Automatically" on, by itself in the background; the install replaces the exe and restarts
// the app with the same arguments. The app's own rule: never while it is working.

/// "In the tray" is still open: only a process without any window may replace itself unasked.
fn moment(state: &AppState) -> Moment {
    Moment { session: state.busy(), window: !crate::lock(&state.viewers).is_empty() }
}

/// A check worked: the announcement may be another one now.
const NOTICE_EVENT: &str = "lu://notice";

/// The publisher's announcement, until the user closes it.
#[tauri::command(async)]
pub fn notice(state: tauri::State<'_, Arc<AppState>>) -> Option<Notice> {
    let lang = if crate::lang::turkish() { "tr" } else { "en" };
    updater::last_notice()
        .and_then(|n| parse_notice(&n, lang, updater::now_secs() as i64))
        .filter(|n| n.id != state.settings.text("dismissed_notice"))
}

pub fn update_status(state: &AppState) -> UpdateStatus {
    state.update.status(moment(state), env!("CARGO_PKG_VERSION"), &state.updated_from, cfg!(debug_assertions))
}

/// Does an offer download and install by itself? Only with both "Check for Updates Automatically" and "Install
/// Updates Automatically" on, or when the server calls the update mandatory. Never without a checksum to verify
/// against, and not the version the user said "Later" to (unless it is mandatory).
fn automatic_install(auto_check: bool, auto_install: bool, mandatory: bool, has_checksum: bool, declined: bool) -> bool {
    ((auto_check && auto_install && !declined) || mandatory) && has_checksum
}

/// The first automatic check after start-up (the network may still be coming up at login).
const UPDATE_FIRST_CHECK: Duration = Duration::from_secs(45);
/// How often the background check asks the server.
const UPDATE_CHECK_EVERY: u64 = 4 * 3600;
/// After a check that failed, the next try comes this much later.
const UPDATE_CHECK_RETRY: u64 = 3600;

fn periodic_check_due(auto_check: bool, last: u64, now: u64) -> bool {
    auto_check && now.saturating_sub(last) >= UPDATE_CHECK_EVERY
}

fn check_stamp(ok: bool, now: u64) -> u64 {
    if ok { now } else { now.saturating_sub(UPDATE_CHECK_EVERY - UPDATE_CHECK_RETRY) }
}

fn apply_offer(app: &AppHandle, state: &AppState, offer: Option<updater::Offer>) -> Option<String> {
    let version = offer.as_ref().map(|o| o.version.clone());
    let (auto_check, auto_install) = (state.settings.flag("auto_update_check"), state.settings.flag("auto_update_install"));
    // A development build never replaces itself.
    let automatic = !cfg!(debug_assertions)
        && offer.as_ref().is_some_and(|o| {
            automatic_install(auto_check, auto_install, o.mandatory, o.sha256.is_some(), state.update.is_declined(&o.version, o.mandatory))
        });
    state.update.set_offer(offer);
    state.kick(); // the notice of the reply goes to the window too
    tell(state);
    if automatic && state.update.start(false) == updatestate::Start::Spawn {
        spawn_update_job(app.clone());
    }
    version
}

/// One check at a time: a manual check during the periodic one would otherwise ask twice at once.
static UPDATE_CHECK: Mutex<()> = Mutex::new(());

pub fn run_update_check(app: &AppHandle) -> Result<Option<String>, String> {
    let _one_at_a_time = UPDATE_CHECK.lock().unwrap_or_else(|e| e.into_inner());
    let state = app.state::<Arc<AppState>>().inner().clone();
    let offer = updater::check(env!("CARGO_PKG_VERSION"))?;
    _ = app.emit(NOTICE_EVENT, ());
    Ok(apply_offer(app, &state, offer))
}

fn fetch_update(state: &AppState, offer: &updater::Offer) -> Result<updater::Downloaded, updater::UpdErr> {
    if let Ok(exe) = std::env::current_exe() {
        updater::check_writable(&exe)?;
    }
    let cancel = state.update.cancel_flag();
    let mut throttle = updater::Throttle::new(Duration::from_millis(200));
    updater::download(offer, &cancel, |done, total| {
        if (total > 0 && done >= total) || throttle.due(Instant::now()) {
            state.update.set_progress(done, total);
            tell(state);
        }
    })
}

fn spawn_update_job(app: AppHandle) {
    let _ = std::thread::Builder::new().name("Lumina-update-job".into()).spawn(move || run_update_job(&app));
}

/// The worker behind "Güncelle" and the automatic mode: download if there is no file for the offered version yet,
/// then install at the right moment. Only one runs at a time; the state machine says what to do next.
fn run_update_job(app: &AppHandle) {
    use updatestate::{Outcome, Step};
    let state = app.state::<Arc<AppState>>().inner().clone();
    loop {
        if state.quitting.load(Ordering::Relaxed) {
            return;
        }
        tell(&state);
        match state.update.next_step(moment(&state)) {
            Step::Stop => {
                state.update.end_job();
                tell(&state);
                return;
            }
            Step::Wait => std::thread::sleep(Duration::from_millis(500)),
            Step::Download => {
                let Some(offer) = state.update.begin_download() else { continue };
                let result = fetch_update(&state, &offer);
                if let Err(e) = &result
                    && *e != updater::UpdErr::Cancelled {
                        log_line(&state.dir, &format!("download of {} failed: {e}", offer.version));
                    }
                match state.update.finish_download(result) {
                    Outcome::Cancelled | Outcome::Failed => {
                        tell(&state);
                        return;
                    }
                    // it goes in when the last window closes: the user hears about it once
                    Outcome::Ready if state.update.waiting(moment(&state)) == updatestate::Waiting::Window => {
                        state.say("update_ready", &offer.version);
                    }
                    _ => {}
                }
            }
            Step::Install => {
                let Some(pkg) = state.update.begin_install() else { continue };
                match install_and_exit(app, &state, &pkg) {
                    Ok(()) => return,
                    Err(e) => {
                        log_line(&state.dir, &format!("install of {} failed: {e}", pkg.version));
                        state.update.install_failed(e.ui());
                        tell(&state);
                        return;
                    }
                }
            }
        }
    }
}

fn install_and_exit(app: &AppHandle, state: &AppState, pkg: &updater::Downloaded) -> Result<(), updater::UpdErr> {
    log_line(&state.dir, &format!("installing {} over {}", pkg.version, env!("CARGO_PKG_VERSION")));
    EXITING_FOR_UPDATE.store(true, Ordering::SeqCst);
    // with a window open somebody waits for it: the same pictures come back
    let shown: Vec<String> = state.all_viewers().iter().filter_map(|v| v.current()).map(|i| i.path.display().to_string()).collect();
    let back = window_visible(app) || !shown.is_empty() || !crate::lock(&state.viewers).is_empty();
    if let Err(e) = updater::install_and_relaunch(pkg, env!("CARGO_PKG_VERSION"), back.then_some(shown.as_slice())) {
        EXITING_FOR_UPDATE.store(false, Ordering::SeqCst);
        return Err(e);
    }
    crate::quit(app);
    Ok(())
}

/// Tells every window how the update stands, when that is news.
pub fn tell(state: &AppState) {
    static LAST: Mutex<Option<UpdateStatus>> = Mutex::new(None);
    let now = update_status(state);
    let mut last = crate::lock(&LAST);
    if last.as_ref() != Some(&now) {
        _ = state.app.emit(UPDATE_EVENT, &now);
        *last = Some(now);
        // not under the lock: the menu can be made by the main thread, which may be waiting for it
        drop(last);
        crate::tray::update(&state.app);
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

#[tauri::command]
pub fn get_update(state: S) -> UpdateStatus {
    update_status(&state)
}

/// "Güncellemeleri Denetle". Returns "up_to_date", "offer:<version>" or "dev" (a development build never updates).
#[tauri::command(async)]
pub fn check_update_now(app: AppHandle) -> Result<String, String> {
    if cfg!(debug_assertions) {
        return Ok("dev".into());
    }
    Ok(match run_update_check(&app)? {
        Some(v) => format!("offer:{v}"),
        None => "up_to_date".into(),
    })
}

/// "Güncelle": download (or join the download that is already running), then install and restart, as soon as nothing is
/// on its way.
#[tauri::command]
pub fn start_update(app: AppHandle, state: S) -> Result<(), String> {
    match state.update.start(true) {
        updatestate::Start::NoOffer => return Err("no_offer".into()),
        updatestate::Start::Spawn => spawn_update_job(app.clone()),
        updatestate::Start::Joined | updatestate::Start::Installing | updatestate::Start::Declined => {}
    }
    updater::write_declined(&state.declined_file, None);
    tell(&state);
    Ok(())
}

#[tauri::command]
pub fn install_update_now(state: S) -> bool {
    let forced = state.update.force_install();
    if forced {
        updater::write_declined(&state.declined_file, None);
    }
    forced
}

#[tauri::command]
pub fn cancel_update(state: S) -> bool {
    let done = state.update.cancel();
    tell(&state);
    done
}

#[tauri::command]
pub fn decline_update(state: S) -> bool {
    let declined = state.update.decline();
    if let Some(version) = &declined {
        updater::write_declined(&state.declined_file, Some(version));
    }
    tell(&state);
    declined.is_some()
}

pub fn spawn_update_loop(app: AppHandle, state: Arc<AppState>) {
    if cfg!(debug_assertions) {
        return;
    }
    let stamp = state.dir.join("update_check.txt");
    let _ = std::thread::Builder::new().name("Lumina-update-check".into()).spawn(move || {
        std::thread::sleep(UPDATE_FIRST_CHECK);
        let mut first = true;
        while !state.quitting.load(Ordering::Relaxed) {
            let last = std::fs::read_to_string(&stamp).ok().and_then(|t| t.trim().parse::<u64>().ok()).unwrap_or(0);
            let now = updater::now_secs();
            let auto = state.settings.flag("auto_update_check");
            if (first && auto) || periodic_check_due(auto, last, now) {
                let record = match run_update_check(&app) {
                    Ok(_) => check_stamp(true, now),
                    Err(e) => {
                        log_line(&state.dir, &format!("check failed: {e}"));
                        check_stamp(false, now)
                    }
                };
                let _ = std::fs::write(&stamp, record.to_string());
            }
            first = false;
            std::thread::sleep(Duration::from_secs(3600));
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_automatic_install_needs_both_settings_and_a_checksum() {
        assert!(automatic_install(true, true, false, true, false));
        assert!(!automatic_install(true, false, false, true, false));
        assert!(!automatic_install(false, true, false, true, false));
        assert!(!automatic_install(true, true, false, false, false), "nothing to verify against");
        assert!(!automatic_install(true, true, false, true, true), "the user said Later");
        assert!(automatic_install(false, false, true, true, true), "mandatory");
        assert!(!automatic_install(false, false, true, false, false));
    }

    #[test]
    fn the_periodic_check_and_its_retry() {
        assert!(periodic_check_due(true, 0, UPDATE_CHECK_EVERY));
        assert!(!periodic_check_due(false, 0, UPDATE_CHECK_EVERY * 9));
        assert!(!periodic_check_due(true, 100, 100 + UPDATE_CHECK_EVERY - 1));
        let now = 1_000_000;
        assert_eq!(check_stamp(true, now), now);
        assert!(periodic_check_due(true, check_stamp(false, now), now + UPDATE_CHECK_RETRY));
        assert!(!periodic_check_due(true, check_stamp(false, now), now + UPDATE_CHECK_RETRY - 1));
    }
}
