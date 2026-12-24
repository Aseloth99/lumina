//! Lumina's process: one for all windows. It starts with the first file, hands files of later starts to the windows that are
//! there, and ends with its last window.
#![recursion_limit = "256"]
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering::SeqCst;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::{Duration, Instant};

use tauri::http::{Response, StatusCode, header};
use tauri::{AppHandle, Manager};

mod appstate;
pub mod cli;
mod cli_io;
mod commands;
mod dialogs;
mod edit;
mod fileops;
mod film;
mod folder;
mod info;
mod instance;
mod lang;
mod load;
mod look;
mod mpvlib;
mod ocr;
mod pairs;
mod peep;
mod procs;
mod reg;
mod remote_notice;
mod settings;
mod shell;
mod system;
mod tektik;
mod thumbs;
mod tray;
mod update;
mod updater;
mod updatestate;
mod viewer;

pub use appstate::AppState;
use updatestate::UpdateState;

pub const IDENTIFIER: &str = "com.lumina.viewer";
static STARTED: OnceLock<Instant> = OnceLock::new();

/// What another thread left behind when it panicked is still better than ending the program.
pub fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

/// Ends the process. Every place where a film was left has been kept before.
pub fn quit(app: &AppHandle) {
    if let Some(s) = app.try_state::<Arc<AppState>>() {
        if s.quitting.swap(true, SeqCst) {
            return;
        }
        instance::leave_if(|| true);
        for v in s.all_viewers() {
            v.stop_film();
        }
    }
    // what the graphics card still draws is given back in order: Windows needs much longer to take it from a process that ended
    if !lu_canvas::stage::all_gone(Duration::from_millis(1500)) {
        log::warn!("a stage does not answer; leaving without it");
    }
    // a driver that hangs must not keep the process
    std::thread::spawn(|| {
        std::thread::sleep(Duration::from_secs(8));
        std::process::exit(0);
    });
    app.exit(0);
}

fn install_panic_log(dir: PathBuf) {
    let before = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |p| {
        update::log_tagged(&dir, "panic", &p.to_string().replace('\n', " "));
        before(p);
    }));
}

/// `log::warn!` and `log::error!` go into the same file.
struct Log(PathBuf);

impl log::Log for Log {
    fn enabled(&self, m: &log::Metadata) -> bool {
        m.level() <= log::Level::Warn || (m.target().starts_with("lumina") || m.target().starts_with("lu_")) && m.level() <= log::Level::Info
    }

    fn log(&self, r: &log::Record) {
        if self.enabled(r.metadata()) {
            update::log_tagged(&self.0, r.target().split("::").last().unwrap_or("app"), &r.args().to_string().replace('\n', " "));
        }
    }

    fn flush(&self) {}
}

fn answer(status: StatusCode, mime: &str, body: Vec<u8>, keep: bool) -> Response<Vec<u8>> {
    Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, mime)
        .header(header::CACHE_CONTROL, if keep { "private, max-age=86400" } else { "no-store" })
        .header(header::X_CONTENT_TYPE_OPTIONS, "nosniff")
        .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
        .body(body)
        .unwrap_or_default()
}

/// The small pictures: `/thumb?p=<path>`, `/peep?at=<seconds>&exact=0|1` for the film that is shown.
fn pictures(s: &Arc<AppState>, label: &str, uri: &tauri::http::Uri, reply: Box<dyn FnOnce(Response<Vec<u8>>) + Send>) {
    let none = || answer(StatusCode::NOT_FOUND, "text/plain", vec![], false);
    let q: std::collections::HashMap<String, String> = url::form_urlencoded::parse(uri.query().unwrap_or("").as_bytes()).into_owned().collect();
    match uri.path() {
        "/thumb" => match q.get("p").filter(|p| Path::new(p).is_absolute() && lu_core::kinds::of(Path::new(p)).is_some()) {
            Some(p) => {
                let p = PathBuf::from(p);
                let (st, path) = (s.clone(), p.clone());
                s.thumbs.ask(s, p, Box::new(move |r| {
                    reply(match r {
                        Some((b, mime)) => {
                            let mut a = answer(StatusCode::OK, mime, b, true);
                            if let Some(ms) = st.thumbs.length(&path) {
                                a.headers_mut().insert("x-length", ms.into());
                                a.headers_mut().insert(header::ACCESS_CONTROL_EXPOSE_HEADERS, header::HeaderValue::from_static("x-length"));
                            }
                            a
                        }
                        None => none(),
                    });
                }));
            }
            None => reply(none()),
        },
        "/peep" => {
            let film = s.viewer(label).and_then(|v| {
                let p = lock(&v.reel).now.as_ref().filter(|f| !f.live).map(|f| f.path.clone())?;
                Some((v, p))
            });
            let at = q.get("at").and_then(|a| a.parse::<f64>().ok()).filter(|a| a.is_finite());
            let (Some((v, p)), Some(at)) = (film, at) else { return reply(none()) };
            let exact = q.get("exact").is_some_and(|e| e == "1");
            std::thread::spawn(move || reply(v.peep.frame(p, at, exact).map_or_else(none, |b| answer(StatusCode::OK, "image/jpeg", b, false))));
        }
        _ => reply(none()),
    }
}

/// Keeps the tray's menu and its words in step with everything else.
fn follow(app: AppHandle, state: Arc<AppState>) {
    let mut seen = 0;
    while !state.quitting.load(SeqCst) {
        let now = state.kick.load(SeqCst);
        if now != seen {
            seen = now;
            tray::update(&app);
        }
        tray::menu_tick(&app, &state);
        std::thread::sleep(Duration::from_millis(100));
    }
}

pub fn run() {
    if let Some(code) = cli::from_env() {
        std::process::exit(code);
    }
    // An exe named "...Katılımsız..." installs itself for this user and starts the installed copy; `--kaldir` removes it.
    if let Some(code) = tektik::handle() {
        std::process::exit(code);
    }
    STARTED.get_or_init(Instant::now);
    let args: Vec<String> = std::env::args().collect();
    instance::wait_for_the_old_one(&args);
    let cwd = std::env::current_dir().unwrap_or_default();
    let letter = instance::Letter { paths: instance::paths_of(&args, &cwd), new_window: args.iter().any(|a| a == "--new-window") };
    if instance::hand_over(&letter) {
        return;
    }
    // only the one that stays counts as a start of a new version: three pictures opened at once are three processes
    if !cfg!(debug_assertions) && updater::startup_guard(&args) {
        return;
    }
    instance::set_app_id();
    let mut context = tauri::generate_context!();
    context.config_mut().identifier = instance::identifier();
    let dir = settings::data_dir();
    _ = std::fs::create_dir_all(&dir);
    install_panic_log(dir.clone());
    if log::set_boxed_logger(Box::new(Log(dir.clone()))).is_ok() {
        log::set_max_level(log::LevelFilter::Info);
    }
    // the picture's own thread and the player start while the page's engine is still being loaded
    let settings = settings::Settings::open();
    lang::set_turkish(lang::ui_turkish(&settings.text("lang")));
    let (first, settings) = (Mutex::new(Some(letter)), Mutex::new(Some(settings)));

    let app = tauri::Builder::default()
        .register_asynchronous_uri_scheme_protocol("lumina", |ctx, request, reply| match ctx.app_handle().try_state::<Arc<AppState>>() {
            Some(s) => pictures(s.inner(), ctx.webview_label(), request.uri(), Box::new(move |r| reply.respond(r))),
            None => reply.respond(Response::<Vec<u8>>::default()),
        })
        .invoke_handler(tauri::generate_handler![
            commands::boot,
            commands::list,
            commands::set_setting,
            commands::reset_settings,
            commands::recent,
            commands::clear_recent,
            commands::layout,
            commands::view,
            commands::go,
            commands::go_index,
            commands::arrow,
            commands::film,
            commands::film_devices, commands::add_subtitle,
            commands::page,
            commands::window,
            commands::open,
            commands::open_dialog,
            commands::open_stars,
            commands::close_file,
            commands::trash,
            commands::erase,
            commands::undo,
            commands::rename,
            commands::move_to,
            commands::copy_to,
            commands::save_as,
            commands::star,
            commands::copy,
            commands::drag_out,
            commands::outside,
            commands::link,
            commands::open_with_list,
            commands::details,
            commands::work_on,
            commands::adjust,
            commands::auto,
            commands::marks,
            commands::save_work,
            commands::work_over,
            commands::copy_marked,
            commands::save_turns,
            commands::save_frame,
            commands::export_try,
            commands::export_end,
            commands::export,
            commands::read_text, commands::pair_photos, commands::pair_stop,
            commands::tray_menu_state,
            commands::tray_menu_action,
            commands::tray_menu_size,
            commands::tray_menu_hide,
            commands::page_error,
            update::get_update,
            update::check_update_now,
            update::start_update,
            update::install_update_now,
            update::cancel_update,
            update::decline_update,
            update::notice,
        ])
        .setup(move |app| {
            let declined = settings::config_dir().join(updater::DECLINED_FILE);
            let up = UpdateState::new();
            up.set_declined(updater::read_declined(&declined, env!("CARGO_PKG_VERSION")));
            let from = updater::updated_from(&std::env::args().collect::<Vec<_>>()).filter(|v| v != env!("CARGO_PKG_VERSION")).unwrap_or_default();
            if !from.is_empty() {
                update::log_tagged(&dir, "updater", &format!("updated from {from} to {}", env!("CARGO_PKG_VERSION")));
                std::thread::spawn(shell::tell_explorer);
            }
            let settings = lock(&settings).take().ok_or("no settings")?;
            let state = Arc::new(AppState::new(app.handle().clone(), settings, up, declined, from));
            app.manage(state.clone());
            let letter = lock(&first).take().unwrap_or_default();
            viewer::create(&state, letter.paths.iter().map(|p| instance::long(p)).collect())?;
            let st = state.clone();
            instance::listen(move |l| viewer::arrived(&st, l));
            tray::create(app.handle())?;
            let (h, st) = (app.handle().clone(), state.clone());
            std::thread::Builder::new().name("follow".into()).spawn(move || follow(h, st))?;
            let st = state.clone();
            // what can wait until the first picture is there
            std::thread::Builder::new().name("later".into()).spawn(move || {
                std::thread::sleep(Duration::from_secs(2));
                shell::keep_registered(&st.settings);
                updater::remove_stale_download();
                st.thumbs.prune();
                mpvlib::prepare();
                mpvlib::tidy();
                if !cfg!(debug_assertions) {
                    // what the last update left behind is kept until this one has run for a minute
                    std::thread::sleep(Duration::from_secs(58));
                    while !st.quitting.load(SeqCst) && !updater::confirm_healthy() {
                        std::thread::sleep(Duration::from_secs(60));
                    }
                }
            })?;
            update::spawn_update_loop(app.handle().clone(), state);
            Ok(())
        })
        .build(context)
        .expect("Lumina could not start");
    app.run(|h, e| match e {
        tauri::RunEvent::ExitRequested { api, code, .. } => {
            // the last window is gone, but an update may still want to go in (update::window_closed ends the process)
            if code.is_none() {
                api.prevent_exit();
            } else if let Some(s) = h.try_state::<Arc<AppState>>() {
                s.quitting.store(true, SeqCst);
            }
        }
        tauri::RunEvent::Exit => {
            let up = STARTED.get().map(|t| t.elapsed()).unwrap_or_default();
            let done = h.try_state::<Arc<AppState>>().is_some_and(|s| s.worked.load(SeqCst));
            if !cfg!(debug_assertions) && !update::EXITING_FOR_UPDATE.load(SeqCst) {
                if done || up >= Duration::from_secs(10) {
                    updater::confirm_healthy();
                } else {
                    updater::not_a_start();
                }
            }
            // the tray icon goes; the rest is Windows' work (a graphics driver can hold an orderly end up for many seconds)
            h.cleanup_before_exit();
            system::end_now();
        }
        _ => {}
    });
}
