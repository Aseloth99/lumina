//! The order of a folder.
use std::cmp::Ordering;

use crate::paths::lower;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum Sort {
    #[default]
    DateAsc,
    DateDesc,
    NameAsc,
    NameDesc,
    SizeAsc,
    SizeDesc,
}

impl Sort {
    pub const ALL: [Sort; 6] = [Sort::DateDesc, Sort::DateAsc, Sort::NameAsc, Sort::NameDesc, Sort::SizeDesc, Sort::SizeAsc];

    pub fn key(self) -> &'static str {
        match self {
            Sort::DateAsc => "date_asc",
            Sort::DateDesc => "date_desc",
            Sort::NameAsc => "name_asc",
            Sort::NameDesc => "name_desc",
            Sort::SizeAsc => "size_asc",
            Sort::SizeDesc => "size_desc",
        }
    }

    pub fn parse(s: &str) -> Option<Sort> {
        Self::ALL.into_iter().find(|o| o.key() == s)
    }

    pub fn by_date(self) -> bool {
        matches!(self, Sort::DateAsc | Sort::DateDesc)
    }
}

/// What the user chose: a fixed order, or the one the Explorer window of the folder shows.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Choice {
    #[default]
    Explorer,
    Fixed(Sort),
}

impl Choice {
    pub fn parse(s: &str) -> Choice {
        Sort::parse(s).map_or(Choice::Explorer, Choice::Fixed)
    }

    pub fn key(self) -> &'static str {
        match self {
            Choice::Explorer => "explorer",
            Choice::Fixed(s) => s.key(),
        }
    }
}

/// `IMG_2` before `IMG_10`: runs of digits are compared as numbers of any length, the rest without regard to case.
pub fn natural(a: &str, b: &str) -> Ordering {
    let (a, b) = (lower(a), lower(b));
    let (mut a, mut b) = (a.as_str(), b.as_str());
    loop {
        let (Some(x), Some(y)) = (a.chars().next(), b.chars().next()) else { return a.len().cmp(&b.len()) };
        if x.is_ascii_digit() && y.is_ascii_digit() {
            let cut = |s: &str| s.find(|c: char| !c.is_ascii_digit()).unwrap_or(s.len());
            let ((na, ra), (nb, rb)) = (a.split_at(cut(a)), b.split_at(cut(b)));
            let (ta, tb) = (na.trim_start_matches('0'), nb.trim_start_matches('0'));
            let o = ta.len().cmp(&tb.len()).then_with(|| ta.cmp(tb));
            if o != Ordering::Equal {
                return o;
            }
            (a, b) = (ra, rb);
        } else {
            // digits go before letters, as in the Explorer
            let o = y.is_ascii_digit().cmp(&x.is_ascii_digit()).then(x.cmp(&y));
            if o != Ordering::Equal {
                return o;
            }
            (a, b) = (&a[x.len_utf8()..], &b[y.len_utf8()..]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sorted(names: &[&str]) -> Vec<String> {
        let mut v: Vec<String> = names.iter().map(|s| s.to_string()).collect();
        v.sort_by(|a, b| natural(a, b));
        v
    }

    #[test]
    fn numbers_count_as_numbers() {
        assert_eq!(sorted(&["IMG_10.jpg", "img_2.jpg", "IMG_1.jpg"]), ["IMG_1.jpg", "img_2.jpg", "IMG_10.jpg"]);
        assert_eq!(sorted(&["a", "10", "9", "B"]), ["9", "10", "a", "B"]);
        // longer than any integer type
        assert_eq!(natural("20261206123456789012345678901", "20261206123456789012345678902"), Ordering::Less);
        assert_eq!(natural("007", "7"), Ordering::Equal);
        assert_eq!(natural("a", "a1"), Ordering::Less);
    }

    #[test]
    fn keys_survive_a_round_trip() {
        for s in Sort::ALL {
            assert_eq!(Sort::parse(s.key()), Some(s));
            assert_eq!(Choice::parse(s.key()).key(), s.key());
        }
        assert_eq!(Choice::parse("nonsense"), Choice::Explorer);
    }
}
