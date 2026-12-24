//! The short film that belongs to a photo: inside the file (Samsung, Google, Windows, .livp) or beside it (Apple).
//!
//! Nothing is copied to a temporary folder: a film inside a photo is played from where it lies.
use std::{
    fs::File,
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    sync::Arc,
};

use lu_core::kinds;

#[derive(Debug, Clone, PartialEq)]
pub enum Where {
    File(PathBuf),
    /// From this byte on, so many bytes long.
    Inside(PathBuf, u64, u64),
    Memory(Arc<Vec<u8>>),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Film {
    pub at: Where,
    pub source: &'static str,
}

const HEAD: u64 = 1 << 20;
const TAIL: u64 = 4 << 20;
const FAR_TAIL: u64 = 24 << 20;
const MOST_IN_MEMORY: u64 = 512 << 20;
const PICTURES: [&[u8; 4]; 14] = [
    b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"mif2", b"msf1", b"avif", b"avis", b"jxl ",
];

struct Source {
    file: File,
    len: u64,
}

impl Source {
    fn open(path: &Path) -> Option<Source> {
        let file = File::open(path).ok()?;
        let len = file.metadata().ok()?.len();
        Some(Source { file, len })
    }

    fn read(&mut self, at: u64, len: u64) -> Vec<u8> {
        let mut v = vec![];
        if at < self.len && self.file.seek(SeekFrom::Start(at)).is_ok() {
            let _ = (&self.file).take(len).read_to_end(&mut v);
        }
        v
    }

    /// A film really begins here (or a few bytes later): the places noted in photos also point at other things, such as the second
    /// picture of an Ultra HDR photo.
    fn film_at(&mut self, at: u64) -> Option<u64> {
        let b = self.read(at, 80);
        (4..b.len().saturating_sub(8)).find(|i| is_film(&b, *i)).map(|i| at + i as u64 - 4)
    }

    /// How long the film is: box after box, until something else follows.
    fn film_len(&mut self, at: u64) -> u64 {
        let mut end = at;
        while end + 8 <= self.len {
            let b = self.read(end, 16);
            let Some(kind) = b.get(4..8) else { break };
            if !kind.iter().all(|c| c.is_ascii_alphanumeric() || *c == b' ') {
                break;
            }
            let size = match u32::from_be_bytes(b[..4].try_into().unwrap()) as u64 {
                0 => self.len - end,
                1 if b.len() == 16 => u64::from_be_bytes(b[8..16].try_into().unwrap()),
                n => n,
            };
            if size < 8 || size > self.len - end {
                break;
            }
            end += size;
        }
        if end == at { self.len - at } else { end - at }
    }
}

/// `i` is the place of "ftyp".
fn is_film(b: &[u8], i: usize) -> bool {
    let (Some(kind), Some(size), Some(brand)) = (b.get(i..i + 4), b.get(i.wrapping_sub(4)..i), b.get(i + 4..i + 8)) else { return false };
    kind == b"ftyp" && (8..=4096).contains(&u32::from_be_bytes(size.try_into().unwrap())) && !PICTURES.iter().any(|p| p[..] == *brand)
}

fn find(b: &[u8], what: &[u8]) -> Option<usize> {
    memchr::memmem::find(b, what)
}

fn rfind(b: &[u8], what: &[u8]) -> Option<usize> {
    memchr::memmem::rfind(b, what)
}

fn samsung(s: &mut Source) -> Option<u64> {
    let base = s.len.saturating_sub(TAIL);
    let t = s.read(base, TAIL);
    if let Some(i) = rfind(&t, b"MotionPhoto_Data") {
        return Some(base + i as u64 + 16);
    }
    let seft = rfind(&t, b"SEFT").filter(|i| *i >= 8)?;
    let n = |at: usize| t.get(at..at + 4).map(|b| u32::from_le_bytes(b.try_into().unwrap()) as usize);
    let sefh = seft.checked_sub(8)?.checked_sub(n(seft - 4)?)?;
    if t.get(sefh..sefh + 4)? != b"SEFH" {
        return None;
    }
    (0..n(sefh + 8)?.min(64)).map(|i| sefh + 12 + i * 12).find_map(|e| {
        let kind = u16::from_le_bytes(t.get(e + 2..e + 4)?.try_into().unwrap());
        // the field begins with its own name, which `film_at` passes over
        matches!(kind, 0x0A30 | 0x300A).then(|| (base + sefh as u64).checked_sub(n(e + 4)? as u64)).flatten()
    })
}

/// The number in `name="123"` or `<name>123<`, for every place of the name.
fn numbers<'a>(b: &'a [u8], name: &'a [u8]) -> impl Iterator<Item = u64> + 'a {
    memchr::memmem::find_iter(b, name).filter_map(move |i| {
        let rest = &b[i + name.len()..];
        let from = rest.iter().take(4).position(u8::is_ascii_digit)?;
        let digits = rest[from..].iter().take(12).take_while(|c| c.is_ascii_digit()).count();
        std::str::from_utf8(&rest[from..from + digits]).ok()?.parse().ok()
    })
}

/// Google's list of what follows the picture; lengths count from the end of the file.
fn container(head: &[u8], len: u64) -> Vec<u64> {
    let mut found: Vec<u64> = vec![];
    let mut put = |n: u64| {
        if n > 64 && n < len && !found.contains(&(len - n)) {
            found.push(len - n);
        }
    };
    // the entry that says it is the film first, then the others
    for name in [&b"Item:Semantic=\"MotionPhoto\""[..], b"Item:Semantic=\"Motion\"", b"Item:Semantic=\"Video\""] {
        if let Some(i) = find(head, name) {
            let from = rfind(&head[..i], b"<").unwrap_or(i);
            let to = i + find(&head[i..], b">").unwrap_or(0);
            numbers(&head[from..to], b"Item:Length=").for_each(&mut put);
        }
    }
    for name in [&b"Item:Length="[..], b"MotionPhotoVideoOffset", b"MicroVideoOffset", b"VideoLength"] {
        numbers(head, name).for_each(&mut put);
    }
    found
}

fn mpvd(s: &mut Source) -> Option<u64> {
    let b = s.read(0, 8 << 20);
    memchr::memmem::find_iter(&b, b"mpvd").find_map(|i| {
        let size = u32::from_be_bytes(b.get(i.checked_sub(4)?..i)?.try_into().unwrap()) as u64;
        (i >= 64 && (size == 0 || (16..=s.len - i as u64 + 4).contains(&size))).then_some(i as u64 + 4)
    })
}

/// A film at the end of a photo that says nothing about it.
fn somewhere(s: &mut Source) -> Option<u64> {
    let base = s.len.saturating_sub(FAR_TAIL);
    let b = s.read(base, FAR_TAIL);
    let mut end = b.len();
    while let Some(i) = rfind(&b[..end], b"ftyp") {
        if base + i as u64 >= 128 && is_film(&b, i) {
            return Some(base + i as u64 - 4);
        }
        end = i;
    }
    None
}

fn inside(path: &Path) -> Option<Film> {
    let mut s = Source::open(path)?;
    let film = |s: &mut Source, at: u64, source| {
        let at = s.film_at(at)?;
        let len = s.film_len(at);
        Some(Film { at: Where::Inside(path.into(), at, len), source })
    };
    if let Some(at) = samsung(&mut s)
        && let Some(f) = film(&mut s, at, "samsung")
    {
        return Some(f);
    }
    let head = s.read(0, HEAD);
    for at in container(&head, s.len) {
        if let Some(f) = film(&mut s, at, "google") {
            return Some(f);
        }
    }
    if let Some(at) = mpvd(&mut s)
        && let Some(f) = film(&mut s, at, "google")
    {
        return Some(f);
    }
    let at = somewhere(&mut s)?;
    film(&mut s, at, "embedded")
}

fn beside(path: &Path) -> Option<Film> {
    let stem = path.file_stem()?.to_str()?;
    ["MOV", "MP4", "M4V"].iter().map(|e| format!("{stem}.{e}")).chain(["MOV", "MP4"].iter().map(|e| format!("{stem}_HEVC.{e}"))).find_map(|n| {
        let p = path.with_file_name(n);
        p.is_file().then_some(Film { at: Where::File(p), source: "beside" })
    })
}

/// The film of a photo by everything but its Apple number (`apple_id`, which needs the whole folder).
pub fn of(path: &Path) -> Option<Film> {
    match kinds::of(path)? {
        kinds::Kind::Bundle => bundle(path).ok()?.1,
        kinds::Kind::Photo => {
            let ext = kinds::ext(path);
            let may = ["jpg", "jpeg", "jfif", "heic", "heif", "hif", "avif", "png"].contains(&ext.as_str());
            may.then(|| inside(path)).flatten().or_else(|| beside(path))
        }
        _ => None,
    }
}

/// The film among `films` that carries the same number as the photo. `seen` keeps what was read already.
pub fn by_id(path: &Path, films: &[PathBuf], seen: &mut std::collections::HashMap<PathBuf, Option<String>>) -> Option<Film> {
    let id = apple_id(path)?;
    films
        .iter()
        .find(|f| seen.entry((*f).clone()).or_insert_with(|| apple_id(f)).as_deref() == Some(id.as_str()))
        .map(|f| Film { at: Where::File(f.clone()), source: "apple" })
}

/// The number Apple writes into both halves of a Live Photo.
pub fn apple_id(path: &Path) -> Option<String> {
    let mut s = Source::open(path)?;
    let part = 2 << 20;
    let mut b = s.read(0, part);
    if s.len > part {
        b.extend(s.read((s.len - part).max(part), part));
    }
    let near = [&b"content.identifier"[..], b"ContentIdentifier"].iter().find_map(|a| {
        memchr::memmem::find_iter(&b, a).find_map(|i| uuid(&b[i.saturating_sub(32)..(i + 160).min(b.len())]))
    });
    near.or_else(|| uuid(&b))
}

fn uuid(b: &[u8]) -> Option<String> {
    memchr::memchr_iter(b'-', b).filter_map(|i| b.get(i.checked_sub(8)?..i + 28)).find_map(|u| {
        let ok = u.iter().enumerate().all(|(i, c)| if [8, 13, 18, 23].contains(&i) { *c == b'-' } else { c.is_ascii_hexdigit() });
        ok.then(|| String::from_utf8_lossy(u).to_ascii_lowercase())
    })
}

/// The still picture and the film of a .livp file (a ZIP).
pub fn bundle(path: &Path) -> std::io::Result<(Vec<u8>, Option<Film>)> {
    let bad = |e: zip::result::ZipError| std::io::Error::other(e.to_string());
    let mut z = zip::ZipArchive::new(std::io::BufReader::new(File::open(path)?)).map_err(bad)?;
    let names: Vec<String> = z.file_names().filter(|n| !n.starts_with("__MACOSX") && !n.contains("/._")).map(String::from).collect();
    let pick = |exts: &[&str]| names.iter().find(|n| exts.contains(&kinds::ext(Path::new(n)).as_str())).cloned();
    let still = pick(&["heic", "heif", "jpg", "jpeg", "png"]).ok_or_else(|| std::io::Error::other("no picture inside"))?;
    let mut bytes = vec![];
    z.by_name(&still).map_err(bad)?.take(MOST_IN_MEMORY).read_to_end(&mut bytes)?;
    let film = match pick(&["mov", "mp4", "m4v"]) {
        None => None,
        Some(n) => {
            let mut f = z.by_name(&n).map_err(bad)?;
            let at = match (f.compression(), f.data_start()) {
                (zip::CompressionMethod::Stored, Some(at)) => Where::Inside(path.into(), at, f.size()),
                _ => {
                    let mut v = vec![];
                    (&mut f).take(MOST_IN_MEMORY).read_to_end(&mut v)?;
                    Where::Memory(Arc::new(v))
                }
            };
            Some(Film { at, source: "livp" })
        }
    };
    Ok((bytes, film))
}

impl Film {
    /// The film alone, to a file of its own.
    pub fn save(&self, to: &Path) -> std::io::Result<u64> {
        match &self.at {
            Where::File(p) => std::fs::copy(p, to),
            Where::Memory(b) => std::fs::write(to, &b[..]).map(|()| b.len() as u64),
            Where::Inside(p, at, len) => {
                let mut f = File::open(p)?;
                f.seek(SeekFrom::Start(*at))?;
                std::io::copy(&mut f.take(*len), &mut File::create(to)?)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    struct Dir(PathBuf);
    impl Dir {
        fn new(n: &str) -> Dir {
            let d = std::env::temp_dir().join(format!("lu-motion-{n}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&d);
            std::fs::create_dir_all(&d).unwrap();
            Dir(d)
        }
        fn put(&self, n: &str, b: &[u8]) -> PathBuf {
            let p = self.0.join(n);
            std::fs::write(&p, b).unwrap();
            p
        }
    }
    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn boxed(kind: &[u8; 4], body: &[u8]) -> Vec<u8> {
        [&(body.len() as u32 + 8).to_be_bytes()[..], kind, body].concat()
    }

    fn film() -> Vec<u8> {
        [boxed(b"ftyp", b"mp42\0\0\0\0isom"), boxed(b"mdat", &[9; 3000]), boxed(b"moov", &[1; 200])].concat()
    }

    fn photo(xmp: &str) -> Vec<u8> {
        [&[0xFF, 0xD8, 0xFF, 0xE1][..], xmp.as_bytes(), &[0x55; 4000], &[0xFF, 0xD9]].concat()
    }

    fn inside_of(p: &Path) -> Option<(u64, u64, &'static str)> {
        of(p).map(|f| match f.at {
            Where::Inside(q, at, len) => {
                assert_eq!(q, p);
                (at, len, f.source)
            }
            w => panic!("{w:?}"),
        })
    }

    #[test]
    fn the_three_kinds_of_films_inside_photos() {
        let d = Dir::new("in");
        let f = film();
        // Samsung: a name before the film, a table after it
        let mut b = photo("");
        let at = b.len() as u64 + 16;
        b.extend(b"MotionPhoto_Data");
        b.extend(&f);
        b.extend(b"SEFHxxxxxxxxSEFT");
        assert_eq!(inside_of(&d.put("s.jpg", &b)), Some((at, f.len() as u64, "samsung")));
        // Google: the length in the XMP
        let len = f.len();
        let b = [photo(&format!(r#"<Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0"/><Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="{len}"/>"#)), f.clone()].concat();
        assert_eq!(inside_of(&d.put("g.jpg", &b)), Some(((b.len() - len) as u64, len as u64, "google")));
        // the first Google way
        let b = [photo(&format!(r#"GCamera:MicroVideo="1" GCamera:MicroVideoOffset="{len}""#)), f.clone()].concat();
        assert_eq!(inside_of(&d.put("m.jpg", &b)), Some(((b.len() - len) as u64, len as u64, "google")));
        // nothing said at all
        let b = [photo(""), f.clone()].concat();
        assert_eq!(inside_of(&d.put("e.jpg", &b)), Some(((b.len() - len) as u64, len as u64, "embedded")));
        // in a box of a HEIC photo
        let b = [boxed(b"ftyp", b"heic\0\0\0\0mif1"), boxed(b"meta", &[3; 500]), boxed(b"mpvd", &f)].concat();
        assert_eq!(inside_of(&d.put("h.heic", &b)), Some(((b.len() - len) as u64, len as u64, "google")));
        // and it can be saved alone
        assert_eq!(of(&d.0.join("s.jpg")).unwrap().save(&d.0.join("out.mp4")).unwrap(), len as u64);
        assert_eq!(std::fs::read(d.0.join("out.mp4")).unwrap(), f);
    }

    #[test]
    fn an_ultra_hdr_photo_has_no_film() {
        let d = Dir::new("ultra");
        let second = photo("second picture");
        let b = [photo(&format!(r#"<Container:Item Item:Semantic="Primary"/><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" Item:Length="{}"/>"#, second.len())), second].concat();
        assert_eq!(of(&d.put("u.jpg", &b)), None);
        // a HEIC photo begins with "ftyp" itself
        assert_eq!(of(&d.put("h.heic", &[boxed(b"ftyp", b"heic\0\0\0\0mif1"), vec![0; 900]].concat())), None);
        assert_eq!(of(&d.put("empty.jpg", b"")), None);
    }

    #[test]
    fn films_beside_the_photo() {
        let d = Dir::new("beside");
        let a = d.put("IMG_1.HEIC", b"x");
        let v = d.put("IMG_1.mov", &film());
        assert_eq!(std::fs::canonicalize(match of(&a).unwrap().at { Where::File(p) => p, w => panic!("{w:?}") }).unwrap(), std::fs::canonicalize(v).unwrap());
        // other names, the same number
        let id = "9F3A2B1C-0000-4AAA-8BBB-1234567890AB";
        let p = d.put("IMG_2.HEIC", format!("Apple iOS\0\0\x11 {id} \0").as_bytes());
        let other = d.put("X.MOV", b"com.apple.quicktime.content.identifier 00000000-0000-4AAA-8BBB-1234567890AB");
        let own = d.put("Y.MOV", format!("junk 11111111-0000-4AAA-8BBB-1234567890AB com.apple.quicktime.content.identifier data {}", id.to_lowercase()).as_bytes());
        let mut seen = Default::default();
        assert_eq!(by_id(&p, &[other.clone(), own.clone()], &mut seen).unwrap().at, Where::File(own));
        assert_eq!(by_id(&a, &[other], &mut seen), None);
    }

    #[test]
    fn a_livp_file_gives_both_halves() {
        let d = Dir::new("livp");
        for how in [zip::CompressionMethod::Stored, zip::CompressionMethod::Deflated] {
            let p = d.0.join("a.livp");
            let mut z = zip::ZipWriter::new(File::create(&p).unwrap());
            let o = zip::write::SimpleFileOptions::default().compression_method(how);
            for (n, b) in [("__MACOSX/._IMG.HEIC", &b"no"[..]), ("IMG.HEIC", b"still"), ("IMG.MOV", &film())] {
                z.start_file(n, o).unwrap();
                z.write_all(b).unwrap();
            }
            z.finish().unwrap();
            let (still, f) = bundle(&p).unwrap();
            assert_eq!(still, b"still");
            let f = f.unwrap();
            assert_eq!(matches!(f.at, Where::Inside(..)), how == zip::CompressionMethod::Stored);
            f.save(&d.0.join("o.mov")).unwrap();
            assert_eq!(std::fs::read(d.0.join("o.mov")).unwrap(), film());
        }
        assert!(bundle(&d.put("bad.livp", b"no zip")).is_err());
    }
}
