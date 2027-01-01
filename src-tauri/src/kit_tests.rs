//! What this app promises to app-kit: its names and versions agree, and `run()` does things in the right order.
use super::*;

/// The updater compares Cargo's version; the UI and the publishing script read tauri.conf.json / the exe's
/// FileVersion and package.json. If they ever disagree the same build would be "updated" to itself again and again.
#[test]
fn all_three_version_numbers_agree() {
    let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
    let pkg: serde_json::Value = serde_json::from_str(include_str!("../../package.json")).unwrap();
    assert_eq!(conf["version"].as_str(), Some(env!("CARGO_PKG_VERSION")));
    assert_eq!(pkg["version"].as_str(), Some(env!("CARGO_PKG_VERSION")));
    assert_eq!(conf["identifier"].as_str(), Some(crate::IDENTIFIER));
}

#[test]
fn the_shortcuts_carry_the_apps_own_id_and_the_identifier_matches() {
    let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
    assert_eq!(conf["identifier"], IDENTIFIER);
    // The app sets the same id for itself (as 1.x did), or a pinned icon stops merging with the window.
    assert_eq!(app_kit::app().shortcut_id, "Lumina.Viewer");
    assert!(include_str!("lib.rs").contains("start::set_app_id();"), "lib.rs sets the id");
}

/// `run()` starts with the unattended install, before the update probation and the single instance (which
/// would hand a short-lived install process over to a running Lumina).
#[test]
fn the_install_is_the_first_thing_run_does() {
    let src = include_str!("lib.rs");
    let body = &src[src.find("pub fn run() {").expect("run()")..];
    // only the command line branch (cli.rs) comes first: it never installs anything and never starts the app
    let mut statements = body.lines().skip(1).map(str::trim).filter(|l| !l.is_empty() && !l.starts_with("//"));
    assert_eq!(statements.next(), Some("if let Some(code) = cli::from_env() {"));
    assert_eq!(statements.next(), Some("std::process::exit(code);"));
    assert_eq!(statements.next(), Some("}"));
    assert_eq!(statements.next(), Some("if let Some(code) = tektik::handle() {"));
    assert_eq!(body.lines().map(str::trim).skip_while(|l| !l.contains("tektik::handle()")).nth(1), Some("std::process::exit(code);"));
    let at = body.find("tektik::handle()").unwrap();
    for later in [
        "start::begin()",
        "start::wait_for_previous_instance(",
        "updater::startup_guard_showing(",
        "instance::hand_over(",
        "tauri::generate_context!()",
    ] {
        assert!(at < body.find(later).unwrap_or_else(|| panic!("{later} in run()")), "{later} runs first");
    }
}

#[test]
fn only_the_process_that_stays_counts_as_a_start() {
    let run = include_str!("lib.rs");
    let at = |t: &str| run.find(t).unwrap_or_else(|| panic!("{t}"));
    assert!(at("if instance::hand_over(") < at("updater::startup_guard_showing("));
}

/// A `version.dll` or `dxgi.dll` lying beside the exe (Downloads) is not taken for Windows' own.
#[test]
fn libraries_come_from_windows_only() {
    let main = include_str!("main.rs");
    let first = main[main.find("fn main() {").expect("main()")..].lines().skip(1).map(str::trim).find(|l| !l.starts_with("//"));
    assert_eq!(first, Some("app_kit::libraries::from_windows_only();"));
    for arg in ["/DEPENDENTLOADFLAG:0x800", "/DELAYLOAD:d3d11.dll", "/DELAYLOAD:d2d1.dll", "delayimp.lib"] {
        assert!(include_str!("../build.rs").contains(&format!("cargo:rustc-link-arg-bins={arg}")), "{arg}");
    }
}
