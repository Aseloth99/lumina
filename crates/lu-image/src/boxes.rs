//! The size of a HEIC or AVIF picture from the boxes at its beginning: nothing is decoded.

/// The next box of `b`: its kind, its body, and what comes after it.
fn next(b: &[u8]) -> Option<(&[u8], &[u8], &[u8])> {
    let short = u32::from_be_bytes(b.get(..4)?.try_into().ok()?) as usize;
    let kind = b.get(4..8)?;
    let (from, size) = match short {
        0 => (8, b.len()),
        1 => (16, usize::try_from(u64::from_be_bytes(b.get(8..16)?.try_into().ok()?)).ok()?),
        n => (8, n),
    };
    Some((kind, b.get(from..size)?, &b[size..]))
}

fn find<'a>(mut b: &'a [u8], kind: &[u8; 4]) -> Option<&'a [u8]> {
    loop {
        let (k, body, rest) = next(b)?;
        if k == kind {
            return Some(body);
        }
        b = rest;
    }
}

fn number(b: &[u8], at: usize, wide: bool) -> Option<(u32, usize)> {
    if wide { Some((u32::from_be_bytes(b.get(at..at + 4)?.try_into().ok()?), at + 4)) } else { Some((u16::from_be_bytes(b.get(at..at + 2)?.try_into().ok()?) as u32, at + 2)) }
}

/// Which of the file's properties (from 1) belong to `item`, in their order.
fn properties(ipma: &[u8], item: u32) -> Option<Vec<usize>> {
    let (version, long) = (*ipma.first()?, ipma.get(3)? & 1 == 1);
    let (entries, mut at) = number(ipma, 4, true)?;
    for _ in 0..entries {
        let (id, next) = number(ipma, at, version > 0)?;
        let count = *ipma.get(next)? as usize;
        at = next + 1;
        let one = |i: usize| if long { number(ipma, at + 2 * i, false).map(|n| n.0 as usize & 0x7FFF) } else { ipma.get(at + i).map(|n| *n as usize & 0x7F) };
        if id == item {
            return (0..count).map(one).collect();
        }
        at += count * if long { 2 } else { 1 };
    }
    None
}

/// Width and height as the picture is shown. None: not such a file, or its beginning is longer than `head`.
pub fn size(head: &[u8]) -> Option<(u32, u32)> {
    // ("meta" and "pitm" begin with a version and flags)
    let meta = find(head, b"meta")?.get(4..)?;
    let pitm = find(meta, b"pitm")?;
    let (item, _) = number(pitm, 4, *pitm.first()? > 0)?;
    let iprp = find(meta, b"iprp")?;
    let mut all = vec![];
    let mut rest = find(iprp, b"ipco")?;
    while let Some((kind, body, after)) = next(rest) {
        all.push((kind, body));
        rest = after;
    }
    let mut size = None;
    for p in properties(find(iprp, b"ipma")?, item)? {
        let Some((kind, body)) = p.checked_sub(1).and_then(|p| all.get(p)) else { continue };
        match *kind {
            b"ispe" => size = Some((number(body, 4, true)?.0, number(body, 8, true)?.0)),
            // what is left of it: width and height as fractions
            b"clap" => {
                let part = |at| Some((number(body, at, true)?.0, number(body, at + 4, true)?.0)).filter(|(_, d)| *d > 0).map(|(n, d)| n / d).filter(|n| *n > 0);
                size = size.map(|(w, h)| (part(0).map_or(w, |n| n.min(w)), part(8).map_or(h, |n| n.min(h))));
            }
            b"irot" if body.first()? & 1 == 1 => size = size.map(|(w, h)| (h, w)),
            _ => {}
        }
    }
    size.filter(|(w, h)| *w > 0 && *h > 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn boxed(kind: &[u8; 4], body: &[u8]) -> Vec<u8> {
        [&(body.len() as u32 + 8).to_be_bytes()[..], kind, body].concat()
    }

    fn be(n: &[u32]) -> Vec<u8> {
        n.iter().flat_map(|n| n.to_be_bytes()).collect()
    }

    /// As a phone writes it: many tiles with a size of their own, and the whole picture (item 50), turned.
    fn phone(turns: u8, clap: Option<[u32; 8]>) -> Vec<u8> {
        let mut props = vec![boxed(b"hvcC", &[7; 40]), boxed(b"ispe", &be(&[0, 512, 512])), boxed(b"ispe", &be(&[0, 4032, 3024])), boxed(b"irot", &[turns])];
        let mut own = vec![0x83, 0x04];
        if let Some(c) = clap {
            props.push(boxed(b"clap", &be(&c)));
            own.insert(1, 0x05);
        }
        let mut ipma = be(&[0, 2]);
        ipma.extend([0, 1, 2, 0x81, 0x02]);
        ipma.extend([&[0, 50, own.len() as u8][..], &own].concat());
        let iprp = [boxed(b"ipco", &props.concat()), boxed(b"ipma", &ipma)].concat();
        let meta = [vec![0; 4], boxed(b"hdlr", &[0; 25]), boxed(b"pitm", &[0, 0, 0, 0, 0, 50]), boxed(b"iprp", &iprp)].concat();
        [boxed(b"ftyp", b"heic\0\0\0\0mif1"), boxed(b"meta", &meta), boxed(b"mdat", &[1; 90_000])].concat()
    }

    #[test]
    fn a_phones_picture() {
        assert_eq!(size(&phone(0, None)), Some((4032, 3024)));
        assert_eq!(size(&phone(2, None)), Some((4032, 3024)));
        assert_eq!(size(&phone(3, None)), Some((3024, 4032)));
        assert_eq!(size(&phone(3, Some([4000, 1, 6000, 2, 0, 1, 0, 1]))), Some((3000, 4000)));
        // its first bytes are enough, and any cut is no harm
        let b = phone(1, None);
        assert_eq!(size(&b[..700]), Some((3024, 4032)));
        assert!((0..300).all(|n| size(&b[..n]).is_none_or(|s| s == (3024, 4032))));
        assert_eq!(size(&[0; 64]), None);
        assert_eq!(size(b""), None);
    }

    #[test]
    fn damage_is_no_loop() {
        let good = phone(1, None);
        for i in 0..420 {
            for v in [0, 1, 0x7F, 0xFF] {
                let mut b = good[..600].to_vec();
                b[i] = v;
                _ = size(&b);
            }
        }
    }
}
