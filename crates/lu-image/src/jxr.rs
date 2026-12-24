//! JPEG XR: the HDR screenshots of Windows and the Xbox Game Bar. Windows itself reads them.
use windows::Win32::{
    Graphics::Imaging::*,
    System::Com::{CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx},
};

use crate::{Error, Pixels, Result, hdr};

/// scRGB: 1.0 is 80 nits.
const PAPER: f32 = 80.0 / 203.0;

pub fn open(bytes: &[u8]) -> Result<Pixels> {
    // SAFETY: plain COM calls; every buffer is sized by the picture's own dimensions, and the stream does not outlive `bytes`.
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let f = |e: windows::core::Error| Error::Broken(e.message());
        let wic: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).map_err(|e| Error::Failed(e.message()))?;
        let stream = wic.CreateStream().map_err(f)?;
        stream.InitializeFromMemory(bytes).map_err(f)?;
        let frame = wic.CreateDecoderFromStream(&stream, std::ptr::null(), WICDecodeMetadataCacheOnDemand).map_err(f)?.GetFrame(0).map_err(f)?;
        let (mut w, mut h) = (0, 0);
        frame.GetSize(&mut w, &mut h).map_err(f)?;
        if w as u64 * h as u64 > crate::decode::MOST_PIXELS {
            return Err(Error::TooBig);
        }
        let format = frame.GetPixelFormat().map_err(f)?;
        let info: IWICPixelFormatInfo2 = windows::core::Interface::cast(&wic.CreateComponentInfo(&format).map_err(f)?).map_err(f)?;
        let light = [WICPixelFormatNumericRepresentationFloat, WICPixelFormatNumericRepresentationFixed].contains(&info.GetNumericRepresentation().map_err(f)?);
        let to = |target: &windows::core::GUID, row: u32, out: &mut [u8]| -> windows::core::Result<()> {
            let c = wic.CreateFormatConverter()?;
            c.Initialize(&frame, target, WICBitmapDitherTypeNone, None, 0.0, WICBitmapPaletteTypeCustom)?;
            c.CopyPixels(std::ptr::null(), row, out)
        };
        let count = w as usize * h as usize;
        if light {
            let mut raw = vec![0f32; count * 4];
            let bytes = std::slice::from_raw_parts_mut(raw.as_mut_ptr().cast::<u8>(), count * 16);
            to(&GUID_WICPixelFormat128bppRGBAFloat, w * 16, bytes).map_err(f)?;
            for p in raw.as_chunks_mut::<4>().0 {
                (p[0], p[1], p[2]) = (p[0].max(0.0) * PAPER, p[1].max(0.0) * PAPER, p[2].max(0.0) * PAPER);
                // screenshots carry no transparency, but some writers leave the channel empty
                p[3] = 1.0;
            }
            hdr::tone(w, h, raw).ok_or(Error::Broken("empty picture".into()))
        } else {
            let mut px = vec![0u8; count * 4];
            to(&GUID_WICPixelFormat32bppRGBA, w * 4, &mut px).map_err(f)?;
            Pixels::from_straight(w, h, px)
        }
    }
}

/// The size alone, for the details.
pub fn size(bytes: &[u8]) -> Option<(u32, u32)> {
    // SAFETY: as above.
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let wic: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).ok()?;
        let stream = wic.CreateStream().ok()?;
        stream.InitializeFromMemory(bytes).ok()?;
        let frame = wic.CreateDecoderFromStream(&stream, std::ptr::null(), WICDecodeMetadataCacheOnDemand).ok()?.GetFrame(0).ok()?;
        let (mut w, mut h) = (0, 0);
        frame.GetSize(&mut w, &mut h).ok()?;
        Some((w, h))
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use windows::Win32::System::Com::{STREAM_SEEK_SET, STATFLAG_NONAME, STATSTG, StructuredStorage::CreateStreamOnHGlobal};

    /// A HDR screenshot as Windows writes it: half floats, scRGB.
    pub(crate) fn sample(w: u32, h: u32, light: impl Fn(u32, u32) -> [f32; 3]) -> Vec<u8> {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            let wic: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).unwrap();
            let s = CreateStreamOnHGlobal(Default::default(), true).unwrap();
            let e = wic.CreateEncoder(&GUID_ContainerFormatWmp, std::ptr::null()).unwrap();
            e.Initialize(&s, WICBitmapEncoderNoCache).unwrap();
            let mut f = None;
            e.CreateNewFrame(&mut f, std::ptr::null_mut()).unwrap();
            let f = f.unwrap();
            f.Initialize(None).unwrap();
            f.SetSize(w, h).unwrap();
            let mut fmt = GUID_WICPixelFormat128bppRGBAFloat;
            f.SetPixelFormat(&mut fmt).unwrap();
            let px: Vec<f32> = (0..h).flat_map(|y| (0..w).map(move |x| (x, y))).flat_map(|(x, y)| { let c = light(x, y); [c[0], c[1], c[2], 1.0] }).collect();
            assert_eq!(fmt, GUID_WICPixelFormat128bppRGBAFloat);
            f.WritePixels(h, w * 16, std::slice::from_raw_parts(px.as_ptr().cast(), px.len() * 4)).unwrap();
            f.Commit().unwrap();
            e.Commit().unwrap();
            let mut st = STATSTG::default();
            s.Stat(&mut st, STATFLAG_NONAME).unwrap();
            let mut out = vec![0u8; st.cbSize as usize];
            s.Seek(0, STREAM_SEEK_SET, None).unwrap();
            s.Read(out.as_mut_ptr().cast(), out.len() as u32, None).ok().unwrap();
            out
        }
    }

    #[test]
    fn a_hdr_screenshot_shows_paper_white_and_keeps_the_lamp_apart() {
        let bytes = sample(64, 32, |x, _| if x < 32 { [203.0 / 80.0 * 0.5; 3] } else { [1000.0 / 80.0; 3] });
        assert_eq!(size(&bytes), Some((64, 32)));
        let p = open(&bytes).unwrap();
        assert_eq!((p.w, p.h, p.opaque), (64, 32, true));
        // half the light of paper = sRGB 188, untouched below the knee
        assert!(p.rgba[0].abs_diff(188) <= 3, "{}", p.rgba[0]);
        assert!(p.rgba[(64 * 16 + 60) * 4] > 250);
    }

    #[test]
    fn rubbish_is_an_error() {
        assert!(matches!(open(b"II\xBC\x01 not really"), Err(Error::Broken(_))));
    }
}
