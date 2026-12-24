//! What ← and → do while a film is on the screen: another file, or five seconds in the film (spec 5.4).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Arrow {
    File,
    Seek,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct Film {
    /// The film of a Live Photo.
    pub live: bool,
    pub length: f64,
    pub position: f64,
    pub ended: bool,
    pub looping: bool,
    /// Seconds since the film began by itself after the user came to it by browsing; None: opened directly, or the user has
    /// touched it since (pause, seek, sound, click).
    pub browsing: Option<f64>,
}

const SHORT: f64 = 10.0;
const GRACE: f64 = 3.0;
const EDGE: f64 = 0.7;

/// `held`: the key repeats because it is kept down.
pub fn arrow(f: &Film, forward: bool, held: bool) -> Arrow {
    let at_edge = if forward { f.length - f.position <= EDGE } else { f.position <= EDGE };
    if f.live || f.length < SHORT || (f.ended && !f.looping) || f.browsing.is_some_and(|s| s < GRACE) || (at_edge && !held) {
        Arrow::File
    } else {
        Arrow::Seek
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const LONG: Film = Film { live: false, length: 100.0, position: 50.0, ended: false, looping: false, browsing: None };

    #[test]
    fn the_middle_of_a_film_is_for_seeking() {
        assert_eq!(arrow(&LONG, true, false), Arrow::Seek);
        assert_eq!(arrow(&LONG, false, true), Arrow::Seek);
    }

    #[test]
    fn everything_else_changes_the_file() {
        assert_eq!(arrow(&Film { live: true, ..LONG }, true, false), Arrow::File);
        assert_eq!(arrow(&Film { length: 9.0, position: 4.0, ..LONG }, true, false), Arrow::File);
        assert_eq!(arrow(&Film { ended: true, ..LONG }, true, false), Arrow::File);
        assert_eq!(arrow(&Film { ended: true, looping: true, ..LONG }, true, false), Arrow::Seek);
        assert_eq!(arrow(&Film { browsing: Some(2.0), ..LONG }, true, false), Arrow::File);
        assert_eq!(arrow(&Film { browsing: Some(3.5), ..LONG }, true, false), Arrow::Seek);
    }

    #[test]
    fn the_edge_of_a_film_leads_out_but_a_held_key_does_not_run_away() {
        let start = Film { position: 0.3, ..LONG };
        let end = Film { position: 99.6, ..LONG };
        assert_eq!(arrow(&start, false, false), Arrow::File);
        assert_eq!(arrow(&start, true, false), Arrow::Seek);
        assert_eq!(arrow(&end, true, false), Arrow::File);
        assert_eq!(arrow(&end, true, true), Arrow::Seek);
        assert_eq!(arrow(&end, false, false), Arrow::Seek);
    }
}
