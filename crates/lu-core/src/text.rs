//! The few texts that are part of a file name; the window formats its own (`src/lib/format.ts`).

/// The moment of a saved film frame, fit for a file name: `02-15-400`, `1-02-15-400`.
pub fn moment(ms: i64) -> String {
    let ms = ms.max(0);
    let (h, m, s) = (ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60);
    let short = format!("{m:02}-{s:02}-{:03}", ms % 1000);
    if h > 0 { format!("{h}-{short}") } else { short }
}

#[cfg(test)]
mod tests {
    #[test]
    fn moments() {
        assert_eq!(super::moment(135_400), "02-15-400");
        assert_eq!(super::moment(3_735_007), "1-02-15-007");
        assert_eq!(super::moment(-5), "00-00-000");
    }
}
