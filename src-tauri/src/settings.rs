//! The settings: the registry values of Lumina 1.x (written by Qt), read and written so that both versions understand them.
//! A copy with a folder of its own (`LUMINA_HOME`, a test or a developer's build) keeps them in a file there instead.
use std::path::PathBuf;
use std::sync::Mutex;

use serde_json::{Map, Value, json};

use crate::reg::{self, Data};

const KEY: &str = r"Software\Lumina\LuminaViewer";

/// The ten colours, in the family's order.
pub const ACCENTS: [&str; 10] = ["cyan", "blue", "teal", "indigo", "violet", "rose", "orange", "red", "green", "yellow"];

/// What the window may read and change, with the value of a fresh copy.
pub fn defaults() -> Map<String, Value> {
    let Value::Object(m) = json!({
        "lang": "auto", "theme": "system", "accent": "cyan", "design": "glass",
        "view_fill": false, "strip_open": true, "gallery_thumb": 176, "favorites_only": false,
        "sort_by": "explorer", "sort_fallback": "date_asc",
        "autoplay_once": true, "loop_video": false, "resume_video": true, "volume": 100, "audio_device": "auto",
        "auto_update_check": true, "auto_update_install": true, "dismissed_notice": "",
        "export_fmt": "jpeg", "export_size_mode": "original", "export_long_edge": 2048, "export_percent": 50, "export_quality": 85,
        "export_limit_on": false, "export_limit_mb": 2.0, "export_strip_location": false, "export_dir": "", "save_as_dir": "",
        // new in 2.0
        "wheel": "zoom", "open_in": "new", "keep_zoom": false, "wrap": false, "slide_seconds": 3.5, "slide_shuffle": false, "slide_drift": true,
        "transparency": "stage", "crop_ratio": "free", "mark_tool": "pen", "mark_colour": "#ff3b30", "mark_size": 2,
        "gallery_group": true, "gallery_rows": true, "stage_space": "", "win_rect": ""
    }) else { unreachable!() };
    m
}

/// Back to these with "Varsayılanlara Dön"; what the user did (folders, the window's place) stays.
pub const LIKED: &[&str] = &[
    "theme", "accent", "design", "autoplay_once", "loop_video", "resume_video", "volume", "wheel", "open_in", "keep_zoom", "wrap",
    "slide_seconds", "slide_shuffle", "slide_drift", "transparency", "auto_update_check", "auto_update_install", "gallery_thumb", "strip_open", "gallery_group", "gallery_rows",
];

/// Checks a value for a setting. None: Lumina does not know the setting, or the value makes no sense.
pub fn checked(key: &str, v: &Value) -> Option<Value> {
    let one = |l: &[&str]| v.as_str().filter(|t| l.contains(t)).map(Value::from);
    let whole = |a: i64, b: i64| v.as_f64().map(|n| n.round() as i64).filter(|n| (a..=b).contains(n)).map(Value::from);
    let real = |a: f64, b: f64| v.as_f64().filter(|n| (a..=b).contains(n)).map(Value::from);
    match key {
        "lang" => one(&["auto", "tr", "en"]),
        "theme" => one(&["system", "dark", "light"]),
        "accent" => one(&ACCENTS),
        "design" => one(&["neumorphic", "glass"]),
        "sort_by" => one(&["explorer", "date_asc", "date_desc", "name_asc", "name_desc", "size_asc", "size_desc"]),
        "sort_fallback" => one(&["date_asc", "date_desc", "name_asc", "name_desc", "size_asc", "size_desc"]),
        "export_fmt" => one(&["jpeg", "png", "webp", "avif", "jxl", "tiff", "bmp"]),
        "export_size_mode" => one(&["original", "long_edge", "percent"]),
        "wheel" => one(&["zoom", "files"]),
        "open_in" => one(&["new", "same"]),
        "transparency" => one(&["stage", "checks"]),
        "crop_ratio" | "mark_tool" | "mark_colour" => v.as_str().filter(|t| t.len() <= 16).map(Value::from),
        "gallery_thumb" => whole(96, 280),
        "volume" => whole(0, 100),
        "export_long_edge" => whole(16, 65_535),
        "export_percent" | "export_quality" => whole(1, 100),
        "mark_size" => whole(1, 4),
        "export_limit_mb" => real(0.05, 500.0),
        "slide_seconds" => real(1.0, 60.0),
        "dismissed_notice" | "export_dir" | "save_as_dir" | "audio_device" | "stage_space" | "win_rect" => v.as_str().map(Value::from),
        _ => defaults().get(key).filter(|d| d.is_boolean()).and_then(|_| v.as_bool()).map(Value::from),
    }
}

enum Place {
    Registry,
    File(PathBuf),
}

pub struct Settings {
    place: Place,
    lock: Mutex<()>,
}

/// `LUMINA_HOME`: this copy is on its own and touches nothing of the installed one.
pub fn home() -> Option<PathBuf> {
    std::env::var_os("LUMINA_HOME").filter(|h| !h.is_empty()).map(PathBuf::from)
}

fn base(var: &str) -> PathBuf {
    home().unwrap_or_else(|| std::env::var_os(var).map(PathBuf::from).unwrap_or_else(std::env::temp_dir).join("Lumina"))
}

/// `%APPDATA%\Lumina`: favourites.
pub fn config_dir() -> PathBuf {
    base("APPDATA")
}

/// `%LOCALAPPDATA%\Lumina`: thumbnails, positions in films, logs, the update that waits.
pub fn data_dir() -> PathBuf {
    base("LOCALAPPDATA")
}

pub fn no_registry() -> bool {
    std::env::var_os("LUMINA_NO_REGISTRY").is_some_and(|v| !v.is_empty())
}

/// What Qt wrote, as the value it means.
fn understood(d: Data, like: Option<&Value>) -> Value {
    match (d, like) {
        (Data::Number(n), Some(Value::Bool(_))) => Value::Bool(n != 0),
        (Data::Number(n), _) => Value::from(n),
        (Data::Text(t), Some(Value::Bool(_))) => Value::Bool(["1", "true", "yes", "on"].contains(&t.trim().to_lowercase().as_str())),
        (Data::Text(t), Some(Value::Number(_))) => t.trim().parse::<f64>().map(Value::from).unwrap_or(Value::Null),
        // a text that begins with @ is written with a second one in front
        (Data::Text(t), _) => Value::String(t.strip_prefix("@@").map(|r| format!("@{r}")).unwrap_or(t)),
        (Data::List(l), _) => Value::Array(l.into_iter().map(Value::String).collect()),
        (Data::Other, _) => Value::Null,
    }
}

fn written(v: &Value) -> Data {
    match v {
        Value::Bool(b) => Data::Text(b.to_string()),
        Value::Number(n) => match n.as_u64().or_else(|| n.as_f64().filter(|f| f.fract() == 0.0 && *f >= 0.0).map(|f| f as u64)) {
            Some(n) if n <= u32::MAX as u64 => Data::Number(n as u32),
            _ => Data::Text(n.to_string()),
        },
        Value::Array(l) => Data::List(l.iter().filter_map(|v| v.as_str().map(str::to_string)).collect()),
        Value::String(s) if s.starts_with('@') => Data::Text(format!("@{s}")),
        Value::String(s) => Data::Text(s.clone()),
        _ => Data::Text(String::new()),
    }
}

impl Settings {
    pub fn open() -> Settings {
        let place = if no_registry() { Place::File(config_dir().join("settings.json")) } else { Place::Registry };
        let s = Settings { place, lock: Mutex::default() };
        s.move_in();
        s
    }

    #[cfg(test)]
    pub fn in_file(p: PathBuf) -> Settings {
        Settings { place: Place::File(p), lock: Mutex::default() }
    }

    /// The first start of 2.0 over an older version: what it left unsaid means what it meant there.
    fn move_in(&self) {
        let fresh = self.raw("lang").is_none() && self.raw("theme").is_none() && self.raw("win_geo").is_none();
        if self.raw("accent").is_none() {
            self.put("accent", &json!(if fresh { "cyan" } else { "blue" }));
        }
        if self.raw("design").is_none() {
            let glass = self.raw("glass_look").is_none_or(|v| understood(v, Some(&json!(true))) == json!(true));
            self.put("design", &json!(if glass { "glass" } else { "neumorphic" }));
        }
        // a fixed order of a version before "as in Explorer"
        if self.raw("sort_explorer_migrated").is_none() {
            if let Some(Data::Text(old)) = self.raw("sort_by").filter(|v| *v != Data::Text("explorer".into())) {
                self.put("sort_fallback", &json!(old));
                self.put("sort_by", &json!("explorer"));
            }
            self.put("sort_explorer_migrated", &json!(true));
        }
    }

    fn file(&self) -> Map<String, Value> {
        let Place::File(p) = &self.place else { return Map::new() };
        std::fs::read(p).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
    }

    fn raw(&self, key: &str) -> Option<Data> {
        match &self.place {
            Place::Registry => reg::get(KEY, key),
            Place::File(_) => self.file().get(key).map(written),
        }
    }

    /// The value kept, or the default; whatever makes no sense counts as not there.
    pub fn get(&self, key: &str) -> Value {
        let d = defaults();
        let like = d.get(key);
        let kept = self.raw(key).map(|r| understood(r, like));
        match (kept, like) {
            (Some(v), Some(_)) => checked(key, &v).or_else(|| like.cloned()).unwrap_or_default(),
            (Some(v), None) => v,
            (None, _) => like.cloned().unwrap_or_default(),
        }
    }

    pub fn flag(&self, key: &str) -> bool {
        self.get(key).as_bool().unwrap_or(false)
    }

    pub fn text(&self, key: &str) -> String {
        self.get(key).as_str().unwrap_or_default().to_string()
    }

    pub fn number(&self, key: &str) -> f64 {
        self.get(key).as_f64().unwrap_or(0.0)
    }

    /// Everything the window shows.
    pub fn all(&self) -> Map<String, Value> {
        defaults().keys().map(|k| (k.clone(), self.get(k))).collect()
    }

    /// Writes without a check: for values the app itself keeps.
    pub fn put(&self, key: &str, v: &Value) {
        let _one = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        let ok = match &self.place {
            Place::Registry if v.is_null() => {
                reg::delete(KEY, key);
                true
            }
            Place::Registry => reg::set(KEY, key, &written(v)),
            Place::File(p) => {
                let mut m = self.file();
                if v.is_null() { m.remove(key) } else { m.insert(key.into(), v.clone()) };
                std::fs::create_dir_all(config_dir()).is_ok() && lu_core::files::replace(p, serde_json::to_string_pretty(&m).unwrap_or_default().as_bytes()).is_ok()
            }
        };
        if !ok {
            log::warn!("the setting {key} could not be written");
        }
    }

    pub fn set(&self, key: &str, v: &Value) -> bool {
        let Some(v) = checked(key, v) else { return false };
        self.put(key, &v);
        // what an older version reads
        if key == "design" {
            self.put("glass_look", &json!(v == "glass"));
        }
        true
    }

    // ------------------------------------------------------------------------------------------ recent files

    pub fn recent(&self) -> Vec<String> {
        match self.get("recent_paths") {
            Value::Array(l) => l.into_iter().filter_map(|v| v.as_str().map(str::to_string)).collect(),
            Value::String(s) if !s.is_empty() => vec![s],
            _ => vec![],
        }
    }

    pub fn add_recent(&self, path: &std::path::Path) {
        let mut l = self.recent();
        l.retain(|p| !lu_core::paths::same(std::path::Path::new(p), path));
        l.insert(0, path.display().to_string());
        l.truncate(10);
        self.put("recent_paths", &json!(l));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(name: &str) -> Settings {
        let p = std::env::temp_dir().join(format!("lu_set_{}_{name}.json", std::process::id()));
        let _ = std::fs::remove_file(&p);
        Settings { place: Place::File(p), lock: Mutex::default() }
    }

    #[test]
    fn what_qt_wrote_is_understood() {
        let yes = json!(true);
        for t in ["true", "1", "Yes", " on "] {
            assert_eq!(understood(Data::Text(t.into()), Some(&yes)), json!(true), "{t}");
        }
        assert_eq!(understood(Data::Text("false".into()), Some(&yes)), json!(false));
        assert_eq!(understood(Data::Number(0), Some(&yes)), json!(false));
        assert_eq!(understood(Data::Text("2.5".into()), Some(&json!(2.0))), json!(2.5));
        assert_eq!(understood(Data::Text("@@home".into()), None), json!("@home"));
        assert_eq!(written(&json!("@home")), Data::Text("@@home".into()));
        assert_eq!((written(&json!(true)), written(&json!(176)), written(&json!(2.5))), (Data::Text("true".into()), Data::Number(176), Data::Text("2.5".into())));
    }

    #[test]
    fn an_older_version_moves_in_with_its_look() {
        let s = at("old");
        s.put("lang", &json!("tr"));
        s.put("glass_look", &json!(false));
        s.put("sort_by", &json!("name_desc"));
        s.move_in();
        assert_eq!((s.text("accent"), s.text("design")), ("blue".into(), "neumorphic".into()));
        assert_eq!((s.text("sort_by"), s.text("sort_fallback")), ("explorer".into(), "name_desc".into()));
        // nobody chose it: the gallery opens with whole pictures; what was chosen stays
        assert_eq!(s.get("gallery_rows"), json!(true));
        s.set("gallery_rows", &json!(false));
        // the next start leaves everything as it is
        s.set("sort_by", &json!("date_desc"));
        s.move_in();
        assert_eq!(s.text("sort_by"), "date_desc");
        assert_eq!(s.get("gallery_rows"), json!(false));
        let s = at("fresh");
        s.move_in();
        assert_eq!((s.text("accent"), s.text("design")), ("cyan".into(), "glass".into()));
    }

    #[test]
    fn nonsense_is_neither_kept_nor_believed() {
        let s = at("bad");
        assert!(!s.set("theme", &json!("pink")) && !s.set("nothing", &json!(true)) && !s.set("volume", &json!(500)));
        s.put("gallery_thumb", &json!(9999));
        assert_eq!(s.get("gallery_thumb"), json!(176));
        assert!(s.set("volume", &json!(40)) && s.set("slide_seconds", &json!(2.5)));
        assert_eq!((s.number("volume"), s.number("slide_seconds")), (40.0, 2.5));
        for (k, v) in defaults() {
            assert_eq!(checked(&k, &v), Some(v), "{k}");
        }
        assert!(LIKED.iter().all(|k| defaults().contains_key(*k)));
    }

    #[test]
    fn ten_recent_files_the_newest_first() {
        let s = at("recent");
        for i in 0..12 {
            s.add_recent(std::path::Path::new(&format!("C:\\a\\{i}.jpg")));
        }
        s.add_recent(std::path::Path::new("c:\\A\\5.JPG"));
        let r = s.recent();
        assert_eq!((r.len(), r[0].as_str(), r[1].as_str()), (10, "c:\\A\\5.JPG", "C:\\a\\11.jpg"));
        assert!(!r.iter().any(|p| p == "C:\\a\\5.jpg"));
    }
}
