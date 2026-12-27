//! Pictures for Lumina: every format on the screen as fast as it can be, without the canvas knowing what a file is.
pub mod adjust;
mod boxes;
pub mod color;
pub mod decode;
pub mod details;
pub mod hdr;
#[cfg(windows)]
pub mod jxr;
pub mod markup;
pub mod motion;
pub mod movie;
pub mod pixels;
pub mod save;
pub mod svg;

pub use pixels::{Pixels, Turn};

#[derive(Debug, Clone, PartialEq)]
pub enum Error {
    /// Damaged, cut off, or not what its name says.
    Broken(String),
    TooBig,
    /// The file itself cannot be read (gone, locked, no permission).
    Closed(String),
    Failed(String),
    /// The picture could not be written in this format.
    Encoder(String),
    /// It cannot become as small as it was asked for.
    Unreachable,
    /// Somebody asked for something else meanwhile.
    Stopped,
}

impl Error {
    /// For the window, which has a text for each in the user's language.
    pub fn code(&self) -> &'static str {
        match self {
            Error::Broken(_) => "broken",
            Error::TooBig => "too_big",
            Error::Closed(_) => "closed",
            Error::Failed(_) => "failed",
            Error::Encoder(_) => "encoder",
            Error::Unreachable => "unreachable",
            Error::Stopped => "stopped",
        }
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Broken(e) | Error::Closed(e) | Error::Failed(e) | Error::Encoder(e) => write!(f, "{}: {e}", self.code()),
            _ => write!(f, "{}", self.code()),
        }
    }
}

impl std::error::Error for Error {}
pub type Result<T> = std::result::Result<T, Error>;
