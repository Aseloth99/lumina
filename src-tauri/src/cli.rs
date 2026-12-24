//! `Lumina.exe --cli <command>`: for scripts and AI agents, without a window (the output contract is in cli_io.rs). Commands,
//! options, fields and error codes are 1.x's, so scripts written for 1.x keep working; new in 2.0: `frame`, and more
//! formats and turns for `export`.
//!
//! `run()` hands over to `from_env` before anything else: no window (but for `open`), no tray icon, no update check, nothing in
//! the registry is read or written. Originals are never changed.
use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use lu_core::kinds::{self, Kind};
use lu_core::{files, list, names, paths};
use lu_image::adjust::{self, Adjust};
use lu_image::save::{self, Export, Format, Size};
use lu_image::{Error, decode, details, motion};
use serde_json::{Value, json};

use crate::cli_io::{self, App, CliError, Command, Context, Fields, Opt};
use crate::{fileops, info, ocr};

const PROGRAM: &str = "Lumina.exe";

/// Is this a command line run? Only with `--cli` as the very first argument: everything else starts the app.
pub fn requested(args: &[OsString]) -> bool {
    args.get(1).is_some_and(|a| a == "--cli")
}

/// The first thing `run()` does: `Some(exit code)` for a command line run, `None` to start the app as usual.
pub fn from_env() -> Option<i32> {
    let args: Vec<OsString> = std::env::args_os().collect();
    if !requested(&args) {
        return None;
    }
    let rest: Vec<String> = args[2..].iter().map(|a| a.to_string_lossy().into_owned()).collect();
    Some(cli_io::main(&rest, &app()))
}

// ------------------------------------------------------------------------------------------------- small parts

fn absolute(text: &str) -> Result<PathBuf, CliError> {
    if text.trim().is_empty() {
        return Err(CliError::usage("invalid_value", "The path is empty."));
    }
    std::path::absolute(text).map_err(|_| CliError::usage("path_not_found", format!("File not found: {text}")))
}

fn existing(ctx: &Context, command: &str, folder_ok: bool) -> Result<PathBuf, CliError> {
    let p = absolute(&ctx.args[0])?;
    if p.is_dir() && !folder_ok {
        return Err(CliError::usage("invalid_value", format!("'{command}' needs a file, not a folder: {}", p.display())));
    }
    if !p.exists() {
        return Err(CliError::usage("path_not_found", format!("File not found: {}", p.display())));
    }
    Ok(p)
}

fn iso(ms: i64) -> Option<String> {
    use chrono::{DateTime, Local, SecondsFormat};
    Some(DateTime::from_timestamp_millis(ms)?.with_timezone(&Local).to_rfc3339_opts(SecondsFormat::Secs, false))
}

fn round(v: f64, digits: i32) -> f64 {
    let k = 10f64.powi(digits);
    (v * k).round() / k + 0.0
}

fn kind_word(k: Option<Kind>) -> &'static str {
    match k {
        Some(Kind::Bundle) => "live_photo_archive",
        Some(Kind::Film) => "video",
        Some(_) => "image",
        None => "other",
    }
}

fn with_path(e: CliError, p: &Path) -> CliError {
    e.with("path", p.display().to_string())
}

/// The kind of trouble, never the insides of a decoder.
fn unreadable(e: &Error) -> &'static str {
    match e {
        Error::TooBig => "The photo is too large to read.",
        Error::Closed(_) => "The photo could not be read: the file cannot be opened.",
        _ => "The photo could not be read: it is damaged or not a photo.",
    }
}

fn given(ctx: &Context, key: &str) -> bool {
    ctx.opts.get(key).is_some_and(|v| !v.is_null())
}

// -------------------------------------------------------------------------------------------------------- info

fn exif(d: &details::Details) -> Value {
    let mut m = Fields::new();
    let mut put = |k: &str, v: Option<Value>| {
        if let Some(v) = v {
            m.set(k, v);
        }
    };
    put("camera", d.camera.as_ref().map(|v| json!(v)));
    put("lens", d.lens.as_ref().map(|v| json!(v)));
    put("taken", d.taken.as_ref().map(|v| json!(v)));
    put("iso", d.iso.map(|v| json!(v)));
    put("f_number", d.aperture.map(|v| json!(round(v, 2))));
    put("exposure_seconds", d.exposure.map(|v| json!(round(v, 6))));
    put("exposure_bias", d.bias.map(|v| json!(round(v, 2))));
    put("focal_length_mm", d.focal.map(|v| json!(round(v, 2))));
    put("focal_length_35mm", d.focal35.map(|v| json!(v)));
    put("flash_fired", d.flash.map(|v| json!(v)));
    put("software", d.software.as_ref().map(|v| json!(v)));
    put("gps", d.gps.map(|(a, b)| json!({ "latitude": round(a, 6), "longitude": round(b, 6) })));
    let v = m.into_value();
    if v.as_object().is_none_or(|o| o.is_empty()) { Value::Null } else { v }
}

fn live_of(p: &Path) -> Value {
    match motion::of(p) {
        Some(motion::Film { at: motion::Where::File(f), .. }) => json!({ "source": "sidecar", "video": f.display().to_string() }),
        Some(f) => json!({ "source": "embedded", "format": f.source }),
        None => Value::Null,
    }
}

fn image_info(p: &Path, out: &mut Fields) {
    let (mut problem, mut size, mut turn, mut ex, mut colours, mut pages) = (Value::Null, None, None, Value::Null, Value::Null, 1);
    match decode::read(p) {
        Err(_) => problem = json!("cannot_read"),
        Ok(b) => {
            match decode::size(p, &b) {
                Ok((w, h, t)) => (size, turn) = (Some((w, h)), t),
                Err(e) => problem = json!(if matches!(e, Error::TooBig) { "too_large" } else { "cannot_read" }),
            }
            if kinds::of(p) != Some(Kind::Vector) {
                let d = details::of(&b);
                ex = exif(&d);
                colours = json!(d.colours);
                pages = lu_image::movie::pages(&b);
            }
        }
    }
    out.set("readable", size.is_some());
    out.set("width", json!(size.map(|s| s.0)));
    out.set("height", json!(size.map(|s| s.1)));
    out.set("orientation", json!(turn));
    out.set("exif", ex);
    out.set("color_profile", colours);
    out.set("pages", pages);
    out.set("live", live_of(p));
    out.set("problem", problem);
}

fn film_info(p: &Path, out: &mut Fields) {
    let f = info::film(p);
    let turn = f.turn.unwrap_or(0) % 360;
    let size = f.w.zip(f.h).map(|(w, h)| if turn % 180 == 90 { (h, w) } else { (w, h) });
    out.set("readable", size.is_some());
    out.set("width", json!(size.map(|s| s.0)));
    out.set("height", json!(size.map(|s| s.1)));
    out.set("rotation", turn);
    out.set("fps", json!(f.fps.map(|v| round(v, 3))));
    out.set("duration_seconds", json!(f.length.map(|v| round(v, 3))));
    out.set("paired_photo", json!(list::still_of(p).map(|s| s.display().to_string())));
    out.set("problem", if size.is_some() { Value::Null } else { json!("cannot_read") });
}

fn info_command(ctx: &Context) -> Result<Fields, CliError> {
    let p = existing(ctx, "info", false)?;
    let kind = kinds::of(&p);
    let meta = std::fs::metadata(&p).map_err(|e| with_path(CliError::job("unreadable", format!("The file could not be read: {}", e.kind())), &p))?;
    ctx.progress(Fields::new().with("stage", "reading").with("kind", kind_word(kind)));
    let mut out = Fields::new()
        .with("path", p.display().to_string())
        .with("name", paths::name(&p))
        .with("extension", format!(".{}", kinds::ext(&p)).trim_end_matches('.'))
        .with("kind", kind_word(kind))
        .with("supported", kind.is_some())
        .with("size_bytes", meta.len())
        .with("modified", json!(meta.modified().ok().and_then(|t| iso(list::millis(t)))))
        .with("created", json!(info::created(&p).and_then(iso)));
    match kind {
        Some(Kind::Bundle) => out.set("live", json!({ "source": "archive" })),
        Some(Kind::Film) => film_info(&p, &mut out),
        Some(_) => image_info(&p, &mut out),
        None => {}
    }
    Ok(out)
}

// ---------------------------------------------------------------------------------------------- formats and open

fn formats(_: &Context) -> Result<Fields, CliError> {
    let dots = |l: &[&[&str]]| {
        let mut v: Vec<String> = l.iter().copied().flatten().map(|e| format!(".{e}")).collect();
        v.sort();
        v
    };
    let (image, video) = (dots(&[kinds::PHOTO, kinds::RAW, kinds::VECTOR]), dots(&[kinds::FILM]));
    Ok(Fields::new()
        .with("count", image.len() + video.len() + kinds::BUNDLE.len())
        .with("image", image)
        .with("video", video)
        .with("live_photo_archive", dots(&[kinds::BUNDLE]))
        .with("live_photo", "Live Photos and Motion Photos: a photo with the video inside it (HEIC/JPEG), a .livp archive, or a photo and a video with the same name in the same folder (IMG_1234.HEIC + IMG_1234.MOV)."))
}

fn open(ctx: &Context) -> Result<Fields, CliError> {
    use std::os::windows::process::CommandExt;
    use std::process::Stdio;
    use windows::Win32::UI::WindowsAndMessaging::{ASFW_ANY, AllowSetForegroundWindow};
    let p = existing(ctx, "open", true)?;
    if p.is_file() && kinds::of(&p).is_none() {
        return Err(with_path(CliError::job("unsupported_type", format!("Lumina cannot open this type of file: {}", paths::name(&p))), &p));
    }
    let failed = |e: std::io::Error| CliError::job("launch_failed", format!("Lumina could not be started: {}", e.kind()));
    let exe = std::env::current_exe().map_err(failed)?;
    ctx.finishing();
    // SAFETY: lets the new window come to the front when the caller is there.
    unsafe { _ = AllowSetForegroundWindow(ASFW_ANY) };
    const DETACHED: u32 = 0x8 | 0x200;
    const BREAKAWAY: u32 = 0x0100_0000;
    let start = |flags: u32| {
        std::process::Command::new(&exe).arg("--new-window").arg(&p).current_dir(exe.parent().unwrap_or(Path::new("."))).creation_flags(flags).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()
    };
    // out of the caller's job, so that the window outlives it
    let there = crate::instance::running();
    let mut child = start(DETACHED | BREAKAWAY).or_else(|_| start(DETACHED)).map_err(failed)?;
    let mut pid = child.id();
    if let Some(old) = there {
        // a Lumina that runs already shows it; the new process only carries the message there
        let until = Instant::now() + Duration::from_secs(6);
        while Instant::now() < until {
            if child.try_wait().ok().flatten().is_some() {
                pid = old;
                break;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }
    Ok(Fields::new().with("path", p.display().to_string()).with("pid", pid).with("new_window", true))
}

// ------------------------------------------------------------------------------------------------------ export

const OUT_NAMES: &str = ".avif, .bmp, .jpe, .jpeg, .jpg, .jxl, .png, .tif, .tiff, .webp";

/// Where the file goes and what it becomes. No file: a free name in that folder.
fn destination(ctx: &Context, source: &Path, format: Option<Format>, usual: Format) -> Result<(Option<PathBuf>, PathBuf, Format), CliError> {
    let beside = source.parent().unwrap_or(Path::new(".")).to_path_buf();
    if !given(ctx, "out") {
        return Ok((None, beside, format.unwrap_or(usual)));
    }
    let text = ctx.text("out");
    if text.trim().is_empty() {
        return Err(CliError::usage("invalid_value", "--out is empty."));
    }
    let to = absolute(text)?;
    if to.is_dir() {
        return Ok((None, to, format.unwrap_or(usual)));
    }
    if text.ends_with(['/', '\\']) {
        return Err(CliError::usage("path_not_found", format!("Folder not found: {}", to.display())));
    }
    let Some(named) = Format::of_ext(&kinds::ext(&to)) else {
        return Err(CliError::usage("invalid_value", format!("--out must be an existing folder or a file name ending in {OUT_NAMES}: {}", to.display())));
    };
    if format.is_some_and(|f| f != named) {
        return Err(CliError::usage("invalid_value", format!("--format {} does not match the file name {}.", ctx.text("format"), paths::name(&to))));
    }
    match to.parent().filter(|p| p.is_dir()) {
        Some(p) => Ok((Some(to.clone()), p.to_path_buf(), named)),
        None => Err(CliError::usage("path_not_found", format!("Folder not found: {}", to.parent().unwrap_or(&to).display()))),
    }
}

const SAME: &str = "The destination is the original file; export never overwrites the original.";

/// The place checked before any work is done; `overwrite` never covers the original.
fn place(ctx: &Context, source: &Path, to: Option<PathBuf>) -> Result<Option<PathBuf>, CliError> {
    if let Some(t) = &to {
        if paths::same(t, source) || t.canonicalize().ok().is_some_and(|c| source.canonicalize().is_ok_and(|s| s == c)) {
            return Err(CliError::usage("invalid_value", SAME));
        }
        if t.exists() && !ctx.flag("overwrite") {
            return Err(with_path(CliError::job("destination_exists", format!("The destination already exists (use --overwrite): {}", t.display())), t));
        }
    }
    Ok(to)
}

fn write(to: Option<PathBuf>, folder: &Path, stem: &str, ext: &str, bytes: &[u8], source: &Path) -> Result<PathBuf, CliError> {
    let failed = |e: std::io::Error| with_path(CliError::job("export_failed", format!("The file could not be written: {}", fileops::word(&e))), source);
    match to {
        Some(t) => files::replace(&t, bytes).map(|_| t).map_err(failed),
        None => {
            let t = names::free(&folder.join(format!("{stem}.{ext}")));
            files::create(&t, bytes).map(|_| t).map_err(failed)
        }
    }
}

fn format_of(word: &str) -> Option<Format> {
    Format::of_ext(match word { "jpeg" => "jpg", "tiff" => "tif", w => w })
}

fn word_of(f: Format) -> &'static str {
    match f.ext() { "jpg" => "jpeg", "tif" => "tiff", e => e }
}

fn tone(a: &Adjust) -> Value {
    let Ok(Value::Object(m)) = serde_json::to_value(a) else { return json!({}) };
    Value::Object(m.into_iter().filter(|(k, v)| !["crop", "rotation", "straighten", "mirror"].contains(&k.as_str()) && v.as_f64().is_some_and(|v| v != 0.0)).collect())
}

fn export(ctx: &Context) -> Result<Fields, CliError> {
    let source = existing(ctx, "export", false)?;
    if !matches!(kinds::of(&source), Some(Kind::Photo | Kind::Raw | Kind::Vector)) {
        return Err(with_path(CliError::job("unsupported_type", format!("Only photos can be exported: {}", paths::name(&source))), &source));
    }
    if given(ctx, "long_edge") && given(ctx, "percent") {
        return Err(CliError::usage("invalid_value", "Give --long-edge or --percent, not both."));
    }
    let wanted = given(ctx, "format").then(|| format_of(ctx.text("format"))).flatten();
    let (to, folder, format) = destination(ctx, &source, wanted, Format::Jpeg)?;
    let to = place(ctx, &source, to)?;
    let megabytes = given(ctx, "max_mb").then(|| ctx.number("max_mb"));
    let options = Export {
        format,
        size: if given(ctx, "long_edge") { Size::Edge(ctx.integer("long_edge") as u32) } else if given(ctx, "percent") { Size::Percent(ctx.integer("percent") as f64) } else { Size::Original },
        quality: ctx.integer("quality") as u8,
        limit: megabytes.map(|m| (m * 1024.0 * 1024.0) as u64),
        strip_location: ctx.flag("strip_location"),
    };
    let turn = (ctx.text("rotate").parse::<u32>().unwrap_or(0) / 90) as u8;
    let failed = |e: &Error| with_path(CliError::job("export_failed", format!("The photo could not be exported. {}", unreadable(e))), &source);
    ctx.progress(Fields::new().with("stage", "reading"));
    let bytes = decode::read(&source).map_err(|e| failed(&e))?;
    let src = save::open(&source, &bytes).map_err(|e| failed(&e))?;
    let mut a = Adjust { rotation: turn, ..Default::default() };
    let mut enhanced = Value::Null;
    if ctx.flag("auto_enhance") {
        a = Adjust { rotation: turn, ..adjust::auto(&src.pixels) };
        enhanced = tone(&a);
    }
    ctx.check()?;
    ctx.progress(Fields::new().with("stage", "encoding").with("format", word_of(format)));
    let e = save::export(&src, &a, &options, &|| ctx.check().is_err()).map_err(|e| match e {
        Error::Unreachable => {
            let mb = megabytes.unwrap_or(0.0);
            CliError::job("size_limit", format!("The photo cannot be made to fit in {mb} MB as {}; nothing was written.", word_of(format))).with("max_mb", mb)
        }
        Error::Stopped => CliError::cancelled(),
        e => failed(&e),
    })?;
    ctx.check()?;
    ctx.finishing();
    let to = write(to, &folder, &paths::stem(&source), format.ext(), &e.file, &source)?;
    let lossless = matches!(format, Format::Png | Format::Tiff | Format::Bmp);
    Ok(Fields::new()
        .with("path", to.display().to_string())
        .with("source", source.display().to_string())
        .with("format", word_of(format))
        .with("width", e.w)
        .with("height", e.h)
        .with("size_bytes", e.file.len())
        .with("quality", if lossless { Value::Null } else { json!(e.quality) })
        .with("location_removed", options.strip_location)
        .with("rotated", turn as u32 * 90)
        .with("auto_enhanced", enhanced))
}

// ------------------------------------------------------------------------------------------------ frame and thumb

/// "75.5", "1:05", "1:02:03.5" -> seconds.
fn moment(text: &str) -> Option<f64> {
    let parts: Vec<&str> = text.trim().split(':').collect();
    if parts.len() > 3 {
        return None;
    }
    parts.iter().try_fold(0.0, |s, p| p.parse::<f64>().ok().filter(|v| v.is_finite() && *v >= 0.0).map(|v| s * 60.0 + v))
}

fn frame(ctx: &Context) -> Result<Fields, CliError> {
    let source = existing(ctx, "frame", false)?;
    let film = match kinds::of(&source) {
        Some(Kind::Film) => motion::Where::File(source.clone()),
        // the film of a Live Photo
        Some(_) => motion::of(&source).ok_or_else(|| with_path(CliError::job("unsupported_type", format!("This photo has no film: {}", paths::name(&source))), &source))?.at,
        None => return Err(with_path(CliError::job("unsupported_type", format!("Only videos have frames: {}", paths::name(&source))), &source)),
    };
    let at = if given(ctx, "at") { moment(ctx.text("at")).ok_or_else(|| CliError::usage("invalid_value", format!("Invalid value for --at: use seconds or h:mm:ss (got '{}')", ctx.text("at"))))? } else { 0.0 };
    let (to, folder, format) = destination(ctx, &source, given(ctx, "format").then(|| format_of(ctx.text("format"))).flatten(), Format::Png)?;
    let to = place(ctx, &source, to)?;
    ctx.progress(Fields::new().with("stage", "reading"));
    let bad = |_| with_path(CliError::job("cannot_read", "The video could not be read at this time."), &source);
    let lib = crate::mpvlib::path().map_err(|_| CliError::job("player_missing", "The video player's library could not be unpacked."))?;
    lu_canvas::mpv::load(&lib).map_err(|_| CliError::job("player_missing", "The video player's library could not be loaded."))?;
    let p = lu_canvas::mpv::Peek::open(&film, (7680, 7680)).and_then(|mut k| k.frame(at, true)).map_err(bad)?;
    ctx.check()?;
    ctx.finishing();
    let ms = (at * 1000.0).round() as u64;
    let stem = format!("{}_{:02}-{:02}-{:03}", paths::stem(&source), ms / 60_000, ms / 1000 % 60, ms % 1000);
    let bytes = save::small(&p, format).map_err(|_| with_path(CliError::job("export_failed", "The frame could not be written in this format."), &source))?;
    let to = write(to, &folder, &stem, format.ext(), &bytes, &source)?;
    Ok(Fields::new().with("path", to.display().to_string()).with("source", source.display().to_string()).with("at_seconds", round(at, 3)).with("format", word_of(format)).with("width", p.w).with("height", p.h).with("size_bytes", bytes.len()))
}

// -------------------------------------------------------------------------------------------------------- words

fn ocr_command(ctx: &Context) -> Result<Fields, CliError> {
    let source = existing(ctx, "ocr", false)?;
    if !kinds::of(&source).is_some_and(|k| !k.is_film() && k != Kind::Bundle) {
        return Err(with_path(CliError::job("unsupported_type", format!("Only photos can be read: {}", paths::name(&source))), &source));
    }
    ctx.progress(Fields::new().with("stage", "reading"));
    let shot = decode::read(&source).and_then(|b| decode::full(&source, &b, &Default::default())).map_err(|e| with_path(CliError::job("cannot_read", unreadable(&e)), &source))?;
    let p = shot.pixels.turned(shot.turn);
    ctx.progress(Fields::new().with("stage", "recognizing"));
    let lang = given(ctx, "lang").then(|| ctx.text("lang"));
    let t = ocr::read(&p, lang, &|| ctx.check().is_err()).map_err(|e| {
        let (code, text) = match e {
            "ocr_unavailable" => ("ocr_unavailable", "Text recognition (Windows OCR) is not available on this system."),
            "ocr_no_language" => ("ocr_no_language", "No Windows OCR language is installed (add a language in the Language section of Windows Settings)."),
            "ocr_too_small" => ("too_small", "The image is too small for text recognition (an edge under 40 pixels)."),
            "ocr_timeout" => ("ocr_failed", "Text recognition took too long."),
            "cancelled" => return CliError::cancelled(),
            _ => ("ocr_failed", "The text could not be recognised."),
        };
        with_path(CliError::job(code, text), &source)
    })?;
    ctx.finishing();
    let lines: Vec<Value> = t.lines.iter().map(|l| json!({ "text": l.text, "x": round(l.at.x, 1), "y": round(l.at.y, 1), "width": round(l.at.w, 1), "height": round(l.at.h, 1) })).collect();
    Ok(Fields::new()
        .with("path", source.display().to_string())
        .with("language", t.language.clone())
        .with("languages", ocr::languages())
        .with("width", p.w)
        .with("height", p.h)
        .with("text", t.text.clone())
        .with("lines", lines)
        .with("angle", json!(t.angle.map(|a| round(a, 2)))))
}

// ------------------------------------------------------------------------------------------------- the commands

pub fn app() -> App {
    let one = |arguments_help: &'static str, c: Command| Command { arguments: "FILE", arguments_help, min_args: 1, max_args: Some(1), ..c };
    let e = |s: &str| format!("{PROGRAM} --cli {s}");
    App {
        name: "Lumina",
        version: env!("CARGO_PKG_VERSION"),
        program: PROGRAM,
        description: "Lumina is a photo and video viewer (Live Photos and Motion Photos, HEIC, RAW, SVG, video). This command line reads file details, lists the supported formats, reads the text in a photo (OCR), exports a photo to another format or size and saves a frame of a video, all without opening a window; 'open' shows a file in a new Lumina window.",
        commands: vec![
            one("The photo or video to read.", Command {
                result: "path, name, extension, kind (image|video|live_photo_archive|other), supported, size_bytes, modified, created; images: readable, width, height, orientation, exif {camera, lens, taken, iso, f_number, exposure_seconds, exposure_bias, focal_length_mm, focal_length_35mm, flash_fired, software, gps {latitude, longitude}} or null, color_profile, pages, live {source embedded|sidecar, format|video} or null, problem (too_large|cannot_read or null); videos: readable, width, height, rotation, fps, duration_seconds, paired_photo, problem.",
                examples: vec![e("info \"C:\\Photos\\IMG_1234.HEIC\""), e("info clip.mp4 --out details.json")],
                ..Command::new("info", "Details of a photo or video: type, size, dimensions, duration, EXIF summary, Live Photo pair.", info_command)
            }),
            Command { result: "image, video, live_photo_archive (lists of extensions), count, live_photo.", examples: vec![e("formats")], ..Command::new("formats", "The file types Lumina opens (extensions).", formats) },
            one("The photo, video or folder to show.", Command {
                result: "path, pid (the process that shows the window; all windows of Lumina share one), new_window.",
                examples: vec![e("open \"C:\\Photos\\IMG_1234.HEIC\"")],
                ..Command::new("open", "Show a file (or folder) in a new Lumina window. This command opens a window.", open)
            }),
            one("The photo to export (any photo type from the formats command).", Command {
                options: vec![
                    Opt::text("--out", "PATH", "Destination: an existing folder (the name is chosen and never replaces a file) or a file name ending in .jpg, .png, .webp, .avif, .jxl, .tif or .bmp. Default: the photo's own folder."),
                    Opt { default: None, ..Opt::choice("--format", "FORMAT", "Output format. Default: from the --out file name, otherwise jpeg.", &["jpeg", "png", "webp", "avif", "jxl", "tiff", "bmp"], "jpeg") },
                    Opt { default: None, ..Opt::integer("--long-edge", "PIXELS", "Longest side in pixels (never enlarges).", 1, 65_535, 1) },
                    Opt { default: None, ..Opt::integer("--percent", "N", "Size as a percentage of the original, 1-100.", 1, 100, 100) },
                    Opt::integer("--quality", "N", "Quality 1-100 (ignored for png, tiff and bmp).", 1, 100, 85),
                    Opt { default: None, ..Opt::number("--max-mb", "MB", "Fit the file under this size in megabytes: quality is lowered first (not below 30), then the dimensions. Fails with size_limit, writing nothing, when it cannot fit.", 0.0001, 100_000.0, 2.0) },
                    Opt { default: None, ..Opt::choice("--rotate", "DEGREES", "Turn the copy clockwise.", &["90", "180", "270"], "90") },
                    Opt::flag("--strip-location", "Remove the GPS position from the copy."),
                    Opt::flag("--auto-enhance", "Apply the Edit panel's Auto correction to the copy."),
                    Opt::flag("--overwrite", "Replace the --out file if it exists (never the original)."),
                ],
                result: "path, source, format, width, height, size_bytes, quality (null for png, tiff and bmp), location_removed, rotated, auto_enhanced (the settings Auto chose, {} when none were needed, null without --auto-enhance).",
                examples: vec![e("export photo.heic --out \"C:\\Temp\" --long-edge 2000"), e("export photo.jpg --out small.webp --max-mb 0.5 --strip-location")],
                ..Command::new("export", "Save a copy of a photo in another format or size (JPEG, PNG, WebP, AVIF, JPEG XL, TIFF, BMP). Can fit a size limit, remove the location, turn and auto-enhance. The original is never changed.", export)
            }),
            one("The video, or a Live Photo.", Command {
                options: vec![
                    Opt::text("--at", "TIME", "The moment, in seconds or as h:mm:ss (12.5, 1:05). Default: the beginning."),
                    Opt::text("--out", "PATH", "Destination: an existing folder or a file name (.png, .jpg, .webp ...). Default: the video's own folder."),
                    Opt { default: None, ..Opt::choice("--format", "FORMAT", "Output format. Default: from the --out file name, otherwise png.", &["jpeg", "png", "webp", "avif", "jxl", "tiff", "bmp"], "png") },
                    Opt::flag("--overwrite", "Replace the --out file if it exists (never the original)."),
                ],
                result: "path, source, at_seconds, format, width, height, size_bytes.",
                examples: vec![e("frame clip.mp4 --at 1:05"), e("frame IMG_1234.HEIC --at 1.2 --out frame.jpg")],
                ..Command::new("frame", "Save one frame of a video (or of a Live Photo's film) as a picture.", frame)
            }),
            one("The photo to read (any photo type from the formats command).", Command {
                options: vec![Opt::text("--lang", "TAG", "Recognition language as a tag such as tr or en-US. Default: the Windows user's languages. A language that is not installed falls back to the default.")],
                result: "path, language (the one used), languages (installed recognition languages), width, height (as shown), text (lines joined with newlines, empty when no text was found), lines [{text, x, y, width, height}] in image pixels, angle (detected text angle in degrees or null).",
                examples: vec![e("ocr \"C:\\Pictures\\screenshot.png\""), e("ocr receipt.jpg --lang tr --out text.json")],
                ..Command::new("ocr", "Read the text in a photo or screenshot with the Windows text recognition (OCR). Only reads the file.", ocr_command)
            }),
        ],
        notes: vec![
            "'info' only reads the file. Sizes are in bytes, times are ISO 8601 (local time; EXIF dates have no time zone), durations are in seconds. Fields that cannot be read are null.",
            "'info' kinds: image, video, live_photo_archive (.livp) or other (\"supported\": false). For images, \"live\" tells whether the photo is a Live Photo or Motion Photo: \"embedded\" (the video is inside the file) or \"sidecar\" (a video with the same name next to it, given in \"video\"). For videos, \"paired_photo\" is the still photo of a Live Photo pair, if there is one.",
            "'info' may report \"gps\" (the location stored in the photo's EXIF), like the details panel of the window.",
            "Width and height are as Lumina shows the file: the EXIF orientation (images, \"orientation\" 1-8) and the rotation (videos) are applied. When a file cannot be read, \"readable\" is false and \"problem\" says why.",
            "'export' and 'frame' write a new file and never change the original: without --out the copy goes next to it under a free name; an existing --out file is replaced only with --overwrite. The EXIF data and the colour profile are kept (--strip-location removes the GPS position), and nothing is enlarged. With --max-mb the quality is lowered first (not below 30) and then the dimensions; when even that cannot fit, the command fails with \"size_limit\" and writes nothing.",
            "'ocr' uses the text recognition built into Windows 10 and later (no network). It needs an installed OCR language. Coordinates are pixels of the image as Lumina shows it.",
            "'open' shows the file in a new Lumina window, exactly as a double-click in File Explorer does, and returns at once. It is the only command that opens a window.",
            "Relative paths are resolved against the current folder. In Git Bash a path such as /c/Photos/a.jpg is converted for you; Windows paths (C:\\Photos\\a.jpg) work everywhere.",
            "Output is JSON Lines in UTF-8 (non-ASCII characters are escaped).",
            "Lumina.exe is a windowed program: cmd.exe and PowerShell do not wait for it unless its output is piped or redirected. Use 'start /wait' in cmd.exe, or pipe the output (for example to ConvertFrom-Json), when you need the exit code.",
        ],
    }
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use super::*;
    use crate::cli_io::{Collected, Interrupts, RunState};

    fn run(args: &[&str]) -> (i32, Value) {
        let out = Collected::new();
        let v: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        let code = cli_io::run(&v, &app(), &out, &Interrupts::new(), &Mutex::new(RunState::default()));
        (code, out.objects().pop().unwrap())
    }

    fn folder(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("lu_cli_{name}_{}", std::process::id()));
        _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn photo(at: &Path, w: u32, h: u32) {
        let mut b = Vec::with_capacity((w * h * 4) as usize);
        for i in 0..w * h {
            b.extend([(i % 251) as u8, (i / w % 253) as u8, (i * 7 % 241) as u8, 255]);
        }
        let p = lu_image::Pixels::new(w, h, b, true).unwrap();
        std::fs::write(at, save::small(&p, Format::of_ext(&kinds::ext(at)).unwrap()).unwrap()).unwrap();
    }

    #[test]
    fn info_formats_and_mistakes() {
        let d = folder("info");
        let p = d.join("foto ğ.jpg");
        photo(&p, 300, 200);
        let path = p.display().to_string();
        let (code, r) = run(&["info", &path]);
        assert_eq!((code, r["ok"].as_bool(), r["kind"].as_str(), r["width"].as_u64(), r["height"].as_u64()), (0, Some(true), Some("image"), Some(300), Some(200)), "{r}");
        assert_eq!((r["extension"].as_str(), r["live"].is_null(), r["exif"].is_null()), (Some(".jpg"), true, true));
        std::fs::write(d.join("a.jpg"), b"no").unwrap();
        let (code, r) = run(&["info", &d.join("a.jpg").display().to_string()]);
        assert_eq!((code, r["readable"].as_bool(), r["problem"].as_str()), (0, Some(false), Some("cannot_read")));
        assert_eq!(run(&["info", "Z:/yok/a.jpg"]).1["error"]["code"], "path_not_found");
        assert_eq!(run(&["info", &d.display().to_string()]).0, 2);
        let (_, f) = run(&["formats"]);
        assert!(f["image"].as_array().unwrap().contains(&json!(".heic")) && f["count"].as_u64().unwrap() > 50);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn export_never_touches_what_is_there() {
        let d = folder("export");
        let p = d.join("a.jpg");
        photo(&p, 640, 480);
        let before = std::fs::read(&p).unwrap();
        let s = |p: &Path| p.display().to_string();
        let (code, r) = run(&["export", &s(&p), "--long-edge", "320", "--rotate", "90"]);
        assert_eq!((code, r["width"].as_u64(), r["height"].as_u64(), r["rotated"].as_i64()), (0, Some(240), Some(320), Some(90)), "{r}");
        assert!(r["path"].as_str().unwrap().ends_with("a 2.jpg"), "{r}");
        for f in ["png", "webp", "avif", "jxl", "tif", "bmp"] {
            let to = d.join(format!("b.{f}"));
            let (code, r) = run(&["export", &s(&p), "--out", &s(&to), "--percent", "50"]);
            assert_eq!((code, r["width"].as_u64()), (0, Some(320)), "{f} {r}");
            assert!(to.is_file());
            let (code, r) = run(&["export", &s(&p), "--out", &s(&to)]);
            assert_eq!((code, r["error"]["code"].as_str()), (1, Some("destination_exists")));
        }
        assert_eq!(run(&["export", &s(&p), "--out", &s(&p), "--overwrite"]).0, 2);
        assert_eq!(run(&["export", &s(&p), "--out", &s(&d.join("c.png")), "--format", "webp"]).0, 2);
        assert_eq!(run(&["export", &s(&p), "--percent", "50", "--long-edge", "5"]).0, 2);
        let (code, r) = run(&["export", &s(&p), "--out", &s(&d.join("k.jpg")), "--max-mb", "0.0001"]);
        assert_eq!((code, r["error"]["code"].as_str(), d.join("k.jpg").exists()), (1, Some("size_limit"), false), "{r}");
        let (code, r) = run(&["export", &s(&p), "--out", &s(&d.join("k.jpg")), "--max-mb", "0.02", "--auto-enhance"]);
        assert!(code == 0 && r["size_bytes"].as_u64().unwrap() <= 20_971 && r["auto_enhanced"].is_object(), "{r}");
        assert_eq!(std::fs::read(&p).unwrap(), before);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn moments() {
        assert_eq!((moment("12.5"), moment("1:05"), moment("1:02:03.5"), moment("a"), moment("1:2:3:4"), moment("-1")), (Some(12.5), Some(65.0), Some(3723.5), None, None, None));
        assert!(!requested(&["Lumina.exe".into(), "a.jpg".into(), "--cli".into()]));
        assert!(requested(&["Lumina.exe".into(), "--cli".into()]));
    }
}
