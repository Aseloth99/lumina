//! Pictures that move (GIF, APNG, WebP, AVIF, JPEG XL) and pictures with pages (TIFF, icons).
use std::sync::Arc;

use imagia::{Decode, Format};

use crate::{
    Error, Pixels, Result,
    color::{self, Screen},
    decode::LIMITS,
};

/// The frames in their order, again and again. A picture that fits into `KEEP` is unpacked only once.
pub struct Movie {
    bytes: Arc<Vec<u8>>,
    format: Format,
    icc: Option<Vec<u8>>,
    screen: Screen,
    next: Option<imagia::FrameIter>,
    kept: Vec<(Arc<Pixels>, u32)>,
    size: usize,
    /// All frames are in `kept`.
    whole: bool,
    at: usize,
}

const KEEP: usize = 384 << 20;

/// Frames without a time, or with one no screen can keep, last as long as the browsers let them.
fn time(ms: u32) -> u32 {
    if ms <= 10 { 100 } else { ms }
}

impl Movie {
    pub fn new(bytes: Arc<Vec<u8>>, screen: Screen) -> Option<Movie> {
        let format = Format::detect(&bytes)?;
        let icc = imagia::metadata(&bytes).ok().and_then(|m| m.icc);
        Some(Movie { bytes, format, icc, screen, next: None, kept: vec![], size: 0, whole: false, at: 0 })
    }

    fn start(&self) -> Result<imagia::FrameIter> {
        Decode::new(&self.bytes).format(self.format).limits(LIMITS).frame_iter().map_err(|e| Error::Broken(e.to_string()))
    }

    /// The next frame and how long it stays (ms). None: this is no moving picture after all.
    pub fn frame(&mut self) -> Result<Option<(Arc<Pixels>, u32)>> {
        if self.whole {
            if self.kept.len() < 2 {
                return Ok(None);
            }
            self.at = (self.at + 1) % self.kept.len();
            return Ok(Some(self.kept[self.at].clone()));
        }
        for _ in 0..2 {
            if self.next.is_none() {
                self.next = Some(self.start()?);
                self.at = 0;
            }
            match self.next.as_mut().and_then(Iterator::next) {
                Some(Ok(f)) => {
                    let (w, h) = f.image.dimensions();
                    let mut rgba = f.image.into_rgba8();
                    color::to_screen(&mut rgba, self.icc.as_deref(), &self.screen);
                    let frame = (Arc::new(Pixels::from_straight(w, h, rgba)?), time(f.delay_ms));
                    self.size += w as usize * h as usize * 4;
                    if self.size <= KEEP {
                        self.kept.push(frame.clone());
                    }
                    self.at += 1;
                    return Ok(Some(frame));
                }
                // cut off in the middle: what came so far runs in a circle
                Some(Err(e)) if self.at == 0 => return Err(Error::Broken(e.to_string())),
                _ => {
                    let count = self.at;
                    self.next = None;
                    if count < 2 {
                        self.whole = true;
                        return Ok(None);
                    }
                    if self.kept.len() == count {
                        self.whole = true;
                        self.at = 0;
                        return Ok(Some(self.kept[0].clone()));
                    }
                    self.kept.clear();
                    self.size = KEEP + 1;
                }
            }
        }
        Ok(None)
    }
}

/// How many pages a file holds that is not an animation. Only the table of contents is read.
pub fn pages(bytes: &[u8]) -> u32 {
    match Format::detect(bytes) {
        Some(Format::Tiff) => tiff_pages(bytes).unwrap_or(1),
        _ => 1,
    }
}

fn tiff_pages(b: &[u8]) -> Option<u32> {
    let little = b.starts_with(b"II");
    let u16_at = |at: usize| b.get(at..at + 2).map(|v| if little { u16::from_le_bytes(v.try_into().unwrap()) } else { u16::from_be_bytes(v.try_into().unwrap()) });
    let u32_at = |at: usize| b.get(at..at + 4).map(|v| if little { u32::from_le_bytes(v.try_into().unwrap()) } else { u32::from_be_bytes(v.try_into().unwrap()) });
    if u16_at(2)? != 42 {
        return None;
    }
    let (mut at, mut n) = (u32_at(4)? as usize, 0);
    // a directory that points back at itself must not keep us here
    while at != 0 && n < 5000 {
        let count = u16_at(at)? as usize;
        // small previews of the page before (NewSubfileType 1) are no pages
        let preview = (0..count).any(|i| u16_at(at + 2 + i * 12) == Some(254) && u32_at(at + 2 + i * 12 + 8).is_some_and(|v| v & 1 == 1));
        n += !preview as u32;
        at = u32_at(at + 2 + count * 12)? as usize;
    }
    Some(n.max(1))
}

/// One page of a TIFF file, counted from 0.
pub fn page(bytes: &[u8], n: u32, screen: &Screen) -> Result<Pixels> {
    let frames = Decode::new(bytes).limits(LIMITS).frames().map_err(|e| Error::Broken(e.to_string()))?;
    let f = frames.into_iter().nth(n as usize).ok_or(Error::Broken("no such page".into()))?;
    let (w, h) = f.image.dimensions();
    let mut rgba = f.image.into_rgba8();
    color::to_screen(&mut rgba, imagia::metadata(bytes).ok().and_then(|m| m.icc).as_deref(), screen);
    Pixels::from_straight(w, h, rgba)
}

#[cfg(test)]
mod tests {
    use super::*;
    use imagia::{ColorType, Encode, Frame, Image};

    fn frames(n: u8) -> Vec<Frame> {
        (0..n).map(|i| Frame { image: Image::from_u8(8, 6, ColorType::Rgba, [i * 40, 0, 0, 255].repeat(48)).unwrap(), delay_ms: if i == 0 { 0 } else { 70 } }).collect()
    }

    #[test]
    fn a_movie_runs_in_a_circle() {
        for how in [Encode::Webp, Encode::Gif] {
            let bytes = Arc::new(imagia::encode_frames(&frames(3), how, 0).unwrap());
            let mut m = Movie::new(bytes, Screen::default()).unwrap();
            let run: Vec<(u8, u32)> = (0..7).map(|_| m.frame().unwrap().unwrap()).map(|(p, t)| (p.rgba[0], t)).collect();
            assert_eq!(run.iter().map(|r| r.0).collect::<Vec<_>>(), [0, 40, 80, 0, 40, 80, 0]);
            assert_eq!((run[0].1, run[1].1, run[3].1), (100, 70, 100));
        }
    }

    #[test]
    fn a_still_picture_is_no_movie() {
        let bytes = Arc::new(imagia::encode_frames(&frames(1), Encode::Webp, 0).unwrap());
        let mut m = Movie::new(bytes, Screen::default()).unwrap();
        assert!(m.frame().unwrap().is_some());
        assert!(m.frame().unwrap().is_none());
        assert!(m.frame().unwrap().is_none());
    }

    #[test]
    fn a_damaged_tiff_does_not_hold_us() {
        // the second directory points at the first one
        let mut b = b"II\x2A\0\x08\0\0\0".to_vec();
        b.extend([0, 0, 14, 0, 0, 0, 0, 0, 8, 0, 0, 0]);
        assert_eq!(tiff_pages(&b), Some(5000));
        assert_eq!(tiff_pages(b"II\x2A\0\xFF\xFF\0\0"), None);
        assert_eq!(pages(b"nothing"), 1);
    }
}
