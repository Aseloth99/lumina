//! What is drawn below the window's own controls: the photo, the film, the light around them and the glass under the bars.
#![cfg(windows)]
pub mod fx;
pub mod gpu;
pub mod mpv;
pub mod stage;

pub use fx::Tone;
pub use gpu::{Gpu, Sheet};
pub use stage::{Cmd, Event, Pane, Rect, Stage};
