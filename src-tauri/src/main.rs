// No console window in release builds (`--cli` joins the caller's console itself, see cli_io.rs).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    app_kit::libraries::from_windows_only();
    // A development build never uses the real settings or registry entries of an installed Lumina (`LUMINA_HOME` can point
    // anywhere else).
    if cfg!(debug_assertions) && std::env::var_os("LUMINA_HOME").is_none() {
        let base = std::env::var_os("LOCALAPPDATA").map(std::path::PathBuf::from).unwrap_or_default();
        // SAFETY: no other thread exists yet.
        unsafe {
            std::env::set_var("LUMINA_HOME", base.join("Lumina-dev"));
            std::env::set_var("LUMINA_NO_REGISTRY", "1");
        }
    }
    lumina_lib::run()
}
