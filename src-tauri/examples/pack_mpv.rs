//! Packs libmpv for the exe: `cargo run --release -p lumina --example pack_mpv -- <libmpv-2.dll> <resources/libmpv.zst>`
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let raw = std::fs::read(&a[1]).expect("the library");
    let mut out = (raw.len() as u64).to_le_bytes().to_vec();
    let mut e = zstd::stream::Encoder::new(&mut out, 19).expect("the packer");
    e.long_distance_matching(true).expect("long distance");
    std::io::Write::write_all(&mut e, &raw).expect("pack");
    e.finish().expect("pack");
    std::fs::write(&a[2], &out).expect("write");
    println!("{} -> {}", raw.len(), out.len());
}
