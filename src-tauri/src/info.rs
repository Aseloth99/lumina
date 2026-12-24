//! The panel "Details": everything a file tells about itself. Numbers and dates go out as they are; the page writes them in the
//! user's language.
use std::path::Path;
use std::time::SystemTime;

use lu_core::kinds;
use lu_core::list::{Item, millis};
use lu_image::{decode, details};
use serde_json::{Value, json};
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::Shell::PropertiesSystem::{GPS_BESTEFFORT, IPropertyStore, SHGetPropertyStoreFromParsingName};
use windows::Win32::Foundation::PROPERTYKEY;
use windows::core::{GUID, HSTRING};

const VIDEO: GUID = GUID::from_u128(0x64440491_4C8B_11D1_8B70_080036B11A03);
const AUDIO: GUID = GUID::from_u128(0x64440490_4C8B_11D1_8B70_080036B11A03);
const MEDIA: GUID = GUID::from_u128(0x64440492_4C8B_11D1_8B70_080036B11A03);

/// What Windows' own readers know about a film, without opening a player.
#[derive(Debug, Clone, Default, PartialEq, serde::Serialize)]
pub struct Film {
    pub w: Option<u32>,
    pub h: Option<u32>,
    pub turn: Option<u32>,
    pub fps: Option<f64>,
    /// Seconds.
    pub length: Option<f64>,
    pub video_rate: Option<u32>,
    pub total_rate: Option<u32>,
    pub audio_rate: Option<u32>,
    pub sample_rate: Option<u32>,
    pub channels: Option<u32>,
}

pub fn film(path: &Path) -> Film {
    // SAFETY: COM for this thread; values are copied out.
    unsafe {
        _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let Ok(s) = SHGetPropertyStoreFromParsingName::<_, _, IPropertyStore>(&HSTRING::from(path.as_os_str()), None, GPS_BESTEFFORT) else { return Film::default() };
        let get = |set: GUID, pid: u32| -> Option<u64> {
            let v = s.GetValue(&PROPERTYKEY { fmtid: set, pid }).ok()?;
            u64::try_from(&v).ok().or_else(|| u32::try_from(&v).ok().map(u64::from)).filter(|n| *n > 0)
        };
        let n = |set, pid| get(set, pid).map(|v| v as u32);
        Film {
            w: n(VIDEO, 3), h: n(VIDEO, 4), turn: n(VIDEO, 100), fps: get(VIDEO, 6).map(|f| f as f64 / 1000.0), length: get(AUDIO, 3).or_else(|| get(MEDIA, 3)).map(|t| t as f64 / 1e7),
            video_rate: n(VIDEO, 8), total_rate: n(VIDEO, 43), audio_rate: n(AUDIO, 4), sample_rate: n(AUDIO, 5), channels: n(AUDIO, 7),
        }
    }
}

/// When a file came to this place.
pub fn created(path: &Path) -> Option<i64> {
    std::fs::metadata(path).ok()?.created().ok().filter(|t| *t > SystemTime::UNIX_EPOCH).map(millis)
}

pub fn of(i: &Item) -> Value {
    let base = json!({ "path": lu_core::paths::display(&i.path), "name": i.name(), "folder": i.path.parent().map(lu_core::paths::display), "ext": kinds::ext(&i.path), "kind": i.kind, "size": i.size, "created": created(&i.path), "modified": i.modified, "beside": i.live.as_ref().map(|p| lu_core::paths::name(p)) });
    let mut out = base;
    if i.kind.is_film() {
        out["film"] = json!(film(&i.path));
        return out;
    }
    let Ok(bytes) = decode::read(&i.path) else { return out };
    let d = details::of(&bytes);
    out["photo"] = json!(d);
    if let Ok(m) = imagia_info(&bytes) {
        out["file"] = m;
    }
    if let Ok(p) = decode::thumb(&i.path, 512, &Default::default()) {
        out["histogram"] = json!(details::histogram(&p));
    }
    out
}

fn imagia_info(bytes: &[u8]) -> Result<Value, ()> {
    let pages = lu_image::movie::pages(bytes);
    Ok(json!({ "pages": pages }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_photo_and_a_file_that_is_none() {
        let d = std::env::temp_dir().join(format!("lu_info_{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let p = d.join("a.jpg");
        let px = lu_image::Pixels::new(300, 200, [120, 90, 60, 255].repeat(60_000), true).unwrap();
        std::fs::write(&p, lu_image::save::small(&px, lu_image::save::Format::Jpeg).unwrap()).unwrap();
        let v = of(&lu_core::list::single(&p).unwrap());
        assert_eq!((v["name"].as_str(), v["ext"].as_str(), v["kind"].as_str()), (Some("a.jpg"), Some("jpg"), Some("photo")));
        assert_eq!(v["histogram"]["r"].as_array().unwrap().len(), 128);
        assert!(v["created"].as_i64().unwrap() > 1_600_000_000_000);
        std::fs::write(&p, b"nothing").unwrap();
        assert!(of(&lu_core::list::single(&p).unwrap())["histogram"].is_null());
        assert_eq!(film(&p), Film::default());
        std::fs::remove_dir_all(&d).unwrap();
    }
}
