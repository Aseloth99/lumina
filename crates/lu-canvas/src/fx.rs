//! Glass: what lies behind, blurred, with its brightness pressed into a range in which text is always readable. Windows does it
//! on the graphics card, also over a running film.
use windows::{
    Foundation::{IPropertyValue, PropertyValue},
    Graphics::Effects::*,
    UI::Composition::*,
    Win32::{
        Foundation::{E_BOUNDS, E_INVALIDARG},
        Graphics::Direct2D::{CLSID_D2D1ColorMatrix, CLSID_D2D1GaussianBlur},
        System::WinRT::Graphics::Direct2D::*,
    },
    core::*,
};

#[implement(IGraphicsEffect, IGraphicsEffectSource, IGraphicsEffectD2D1Interop)]
struct Fx {
    id: GUID,
    props: Vec<IPropertyValue>,
    src: IGraphicsEffectSource,
}

impl IGraphicsEffect_Impl for Fx_Impl {
    fn Name(&self) -> Result<HSTRING> {
        Ok(HSTRING::new())
    }
    fn SetName(&self, _: &HSTRING) -> Result<()> {
        Ok(())
    }
}

impl IGraphicsEffectSource_Impl for Fx_Impl {}

impl IGraphicsEffectD2D1Interop_Impl for Fx_Impl {
    fn GetEffectId(&self) -> Result<GUID> {
        Ok(self.id)
    }
    fn GetNamedPropertyMapping(&self, _: &PCWSTR, _: *mut u32, _: *mut GRAPHICS_EFFECT_PROPERTY_MAPPING) -> Result<()> {
        Err(E_INVALIDARG.into())
    }
    fn GetPropertyCount(&self) -> Result<u32> {
        Ok(self.props.len() as u32)
    }
    fn GetProperty(&self, i: u32) -> Result<IPropertyValue> {
        self.props.get(i as usize).cloned().ok_or(E_BOUNDS.into())
    }
    fn GetSource(&self, _: u32) -> Result<IGraphicsEffectSource> {
        Ok(self.src.clone())
    }
    fn GetSourceCount(&self) -> Result<u32> {
        Ok(1)
    }
}

/// How a pane changes what is behind it. A channel becomes `keep * colour + add`, so it never leaves add..=add + keep: that is
/// where the readable text comes from.
#[derive(Debug, Clone, Copy, PartialEq, serde::Deserialize)]
pub struct Tone {
    /// Device pixels.
    pub blur: f32,
    pub saturation: f32,
    pub keep: f32,
    pub add: [f32; 3],
}

impl Tone {
    /// The colour matrix as Direct2D wants it: one row for each input channel, then what is added.
    pub fn matrix(&self) -> [f32; 20] {
        let luma = [0.2126f32, 0.7152, 0.0722];
        let (k, s, rest) = (self.keep, self.saturation, 1.0 - self.saturation);
        let mut m = [0f32; 20];
        for (i, l) in luma.iter().enumerate() {
            for o in 0..3 {
                m[i * 4 + o] = k * (l * rest + if i == o { s } else { 0.0 });
            }
        }
        m[15] = 1.0;
        m[16..19].copy_from_slice(&self.add);
        m
    }
}

/// A brush for the things behind a visual.
pub fn glass(c: &Compositor, t: &Tone) -> Result<CompositionBrush> {
    let v = |v: Result<IInspectable>| -> Result<IPropertyValue> { v?.cast() };
    let behind: IGraphicsEffectSource = CompositionEffectSourceParameter::Create(h!("behind"))?.cast()?;
    // quick (0) is good enough for wide blurs, and hard edges (1) keep the rim of the window from going dark
    let speed = if t.blur > 24.0 { 0 } else { 1 };
    let blur: IGraphicsEffectSource = Fx {
        id: CLSID_D2D1GaussianBlur,
        props: vec![v(PropertyValue::CreateSingle(t.blur))?, v(PropertyValue::CreateUInt32(speed))?, v(PropertyValue::CreateUInt32(1))?],
        src: behind,
    }
    .into();
    let tint: IGraphicsEffect = Fx {
        id: CLSID_D2D1ColorMatrix,
        props: vec![v(PropertyValue::CreateSingleArray(&t.matrix()))?, v(PropertyValue::CreateUInt32(1))?, v(PropertyValue::CreateBoolean(true))?],
        src: blur,
    }
    .into();
    let brush = c.CreateEffectFactory(&tint)?.CreateBrush()?;
    brush.SetSourceParameter(h!("behind"), &c.CreateBackdropBrush()?)?;
    brush.cast()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn apply(m: &[f32; 20], c: [f32; 3]) -> [f32; 3] {
        std::array::from_fn(|o| (0..3).map(|i| c[i] * m[i * 4 + o]).sum::<f32>() + m[16 + o])
    }

    #[test]
    fn the_brightness_stays_in_its_range() {
        let t = Tone { blur: 18.0, saturation: 1.6, keep: 0.42, add: [0.05; 3] };
        let m = t.matrix();
        let (black, white) = (apply(&m, [0.0; 3]), apply(&m, [1.0; 3]));
        for i in 0..3 {
            assert!((black[i] - 0.05).abs() < 1e-5 && (white[i] - 0.47).abs() < 1e-5, "{black:?} {white:?}");
        }
        // colours become stronger, grays stay gray
        let red = apply(&m, [0.8, 0.2, 0.2]);
        assert!(red[0] - red[1] > 0.6 * 0.42 && (red[1] - red[2]).abs() < 1e-5);
    }
}
