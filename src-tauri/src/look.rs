//! The few colours the window needs before its page is there. The page has the same ones (`src/app.css`, `src/glass.css`).
use lu_canvas::Tone;
use windows::Win32::UI::WindowsAndMessaging::{SPI_GETCLIENTAREAANIMATION, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, SystemParametersInfoW};

use crate::settings::Settings;

/// Windows' own "show animations".
pub fn animations() -> bool {
    let mut on = windows::core::BOOL(1);
    // SAFETY: fills in one BOOL.
    unsafe { _ = SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, Some((&raw mut on).cast()), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0)) };
    on.as_bool()
}

/// Windows shows apps in dark colours.
pub fn system_dark() -> bool {
    crate::reg::get(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme") == Some(crate::reg::Data::Number(0))
}

pub struct Look {
    /// The window's own body.
    pub shell: [u8; 3],
    /// Behind the picture.
    pub ground: [u8; 3],
    /// The picture's own light around it.
    pub light: Option<Tone>,
}

pub fn look(s: &Settings) -> Look {
    let dark = match s.text("theme").as_str() {
        "dark" => true,
        "light" => false,
        _ => system_dark(),
    };
    let glass = s.text("design") == "glass";
    match (dark, glass) {
        (true, true) => Look { shell: [15; 3], ground: [15; 3], light: Some(Tone { blur: 40.0, saturation: 1.5, keep: 0.34, add: [0.02; 3] }) },
        (false, true) => Look { shell: [236; 3], ground: [236; 3], light: Some(Tone { blur: 40.0, saturation: 1.35, keep: 0.42, add: [0.5; 3] }) },
        (true, false) => Look { shell: [42; 3], ground: [27; 3], light: None },
        (false, false) => Look { shell: [224; 3], ground: [210; 3], light: None },
    }
}
