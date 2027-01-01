fn main() {
    // The player's library is not in the public repository (its size and its own licence): without it the build goes through, and films
    // play with the libmpv-2.dll that LUMINA_MPV names or that lies next to the exe.
    let packed = std::path::Path::new("resources/libmpv.zst");
    println!("cargo::rerun-if-changed={}", packed.display());
    if !packed.exists() {
        println!("cargo::warning=resources/libmpv.zst is missing: this build cannot play films by itself (README: libmpv)");
        _ = std::fs::create_dir_all("resources");
        std::fs::write(packed, []).expect("resources/libmpv.zst");
    }
    // (Windows' libraries from its own folder, never from beside the exe: the other half is app_kit::libraries)
    println!("cargo:rustc-link-arg-bins=/DEPENDENTLOADFLAG:0x800");
    // (these two ask for dxgi.dll themselves, and the flag is not theirs: loaded when first used, after main has settled it)
    println!("cargo:rustc-link-arg-bins=/DELAYLOAD:d3d11.dll");
    println!("cargo:rustc-link-arg-bins=/DELAYLOAD:d2d1.dll");
    println!("cargo:rustc-link-arg-bins=delayimp.lib");
    tauri_build::build()
}
