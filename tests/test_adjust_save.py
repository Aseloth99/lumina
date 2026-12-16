"""Düzenleme panelinin kaydı (app/core/image_edit: edited_copy_path / can_overwrite_edit / adjust_and_save).

Kurallar:

* görülen neyse kaydedilen odur: kayıpsız hedefte dosyadaki pikseller `adjust.apply(pikseller, adj)` ile bit bit aynıdır,
* kopya kaydederken kaynak dosyanın tek baytı değişmez; üzerine yazma yalnızca hiçbir şeyin kaybolmadığı yerde,
* EXIF (üretici, çekim tarihi, GPS) ve ICC profili korunur; yön etiketi 1 olur, pikseller dik kaydedilir,
* çözünürlük (DPI), JPEG yorumu ve Photoshop / IPTC bloğu, PNG metin yığınları da taşınır; taşınamayan veri içeren
  dosyanın (EOI'den sonra artık, tanınmayan segment / yığın) üzerine yazılmaz,
* saydamlık (alfa kanalı, PNG renk anahtarı, alfa maskeli BMP) hiçbir kayıtta sessizce kaybolmaz,
* üzerine yazma bir şey kaybettirecekse reddedilir: segmente sığmayan EXIF / XMP, Pillow'un okuyamadığı türde EXIF
  etiketi, renklendirilen gri profilli görüntü, kayıplı sıkıştırmalı TIFF; gri JPEG gri, kayıplı WebP kayıplı kalır,
* ICC profilli görüntü KENDİ renk uzayında düzenlenir (sRGB'ye çevrilip profil yeniden yapıştırılmaz).

Qt penceresi gerekmez; bütün dosyalar geçici klasöre yazılır.

Çalıştırma (proje kökünden):  python -m unittest tests.test_adjust_save -v
"""

from __future__ import annotations

import dataclasses
import io
import functools
import os
import pathlib
import struct
import sys
import tempfile
import unittest
import zlib
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image, PngImagePlugin  # noqa: E402

from app.core import adjust, image_edit  # noqa: E402
from app.core.adjust import Adjust  # noqa: E402

MAKE, MODEL, TAKEN = "LuminaCam", "Model X", "2026:12:01 10:11:12"
GPS_LAT = (39.0, 55.0, 30.0)
EDIT = Adjust(exposure=20, contrast=10, highlights=-30, shadows=25, saturation=15, temperature=-10, sharpness=30)


def photo(height: int = 120, width: int = 180, seed: int = 5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    rgb = np.stack([xx / width * 230, yy / height * 230, (xx + yy) / (width + height) * 230], axis=2)
    return np.clip(rgb + rng.normal(0.0, 6.0, rgb.shape) + 10, 0, 255).astype(np.uint8)


def make_exif(orientation: int = 1, maker_note: int = 0) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = MAKE
    exif[0x0110] = MODEL
    exif[0x0112] = orientation
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = TAKEN
    sub[0xA002] = 180
    sub[0xA003] = 120
    if maker_note:
        sub[0x927C] = b"M" * maker_note
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    gps[2] = GPS_LAT
    gps[3] = "E"
    gps[4] = (32.0, 51.0, 0.0)
    return exif


def wide_gamut_icc() -> bytes:
    """Elle kurulmuş küçük RGB ICC profili (v2, matris + gama 2,2; Adobe RGB ana renkleri): sRGB DEĞİL."""
    def fixed(value: float) -> bytes:
        return struct.pack(">i", int(round(value * 65536)))

    def xyz(x: float, y: float, z: float) -> bytes:
        return b"XYZ \x00\x00\x00\x00" + fixed(x) + fixed(y) + fixed(z)

    name = b"Lumina test wide"
    desc = b"desc\x00\x00\x00\x00" + struct.pack(">I", len(name) + 1) + name + b"\x00" + b"\x00" * 78
    curve = b"curv\x00\x00\x00\x00" + struct.pack(">IH", 1, int(round(2.2 * 256))) + b"\x00\x00"
    tags = [
        (b"desc", desc),
        (b"cprt", b"text\x00\x00\x00\x00none\x00"),
        (b"wtpt", xyz(0.9642, 1.0, 0.8249)),
        (b"rXYZ", xyz(0.6097, 0.3111, 0.0195)),
        (b"gXYZ", xyz(0.2053, 0.6257, 0.0609)),
        (b"bXYZ", xyz(0.1492, 0.0632, 0.7446)),
        (b"rTRC", curve),
        (b"gTRC", curve),
        (b"bTRC", curve),
    ]
    table, body = b"", b""
    offset = 128 + 4 + 12 * len(tags)
    for signature, data in tags:
        data += b"\x00" * (-len(data) % 4)
        table += signature + struct.pack(">II", offset + len(body), len(data))
        body += data
    size = offset + len(body)
    header = (
        struct.pack(">I", size) + b"\x00" * 4 + struct.pack(">I", 0x02100000) + b"mntrRGB XYZ "
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + b"\x00" * 28
        + fixed(0.9642) + fixed(1.0) + fixed(0.8249) + b"\x00" * 48
    )
    assert len(header) == 128
    return header + struct.pack(">I", len(tags)) + table + body


@functools.lru_cache(maxsize=1)
def srgb_icc() -> bytes:
    """Tek bir sRGB profili: createProfile başlığa o anın zamanını yazar; her çağrıda yeni profil üretilirse saniye
    sınırına denk gelen testte gömülü profil ile karşılaştırılan profil farklı çıkıyordu."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def gray_icc() -> bytes:
    """Geçerli, küçük bir GRİ ICC profili (gama 2,2): gri JPEG / PNG'ye gömülür, RGB görüntüye eklenemez."""
    def fixed(value: float) -> bytes:
        return struct.pack(">i", int(round(value * 65536)))

    name = b"Lumina gri"
    tags = [
        (b"desc", b"desc\x00\x00\x00\x00" + struct.pack(">I", len(name) + 1) + name + b"\x00" + b"\x00" * 78),
        (b"cprt", b"text\x00\x00\x00\x00yok\x00"),
        (b"wtpt", b"XYZ \x00\x00\x00\x00" + fixed(0.9642) + fixed(1.0) + fixed(0.8249)),
        (b"kTRC", b"curv\x00\x00\x00\x00" + struct.pack(">IH", 1, int(round(2.2 * 256))) + b"\x00\x00"),
    ]
    table, body = b"", b""
    offset = 128 + 4 + 12 * len(tags)
    for signature, data in tags:
        data += b"\x00" * (-len(data) % 4)
        table += signature + struct.pack(">II", offset + len(body), len(data))
        body += data
    header = struct.pack(">I", offset + len(body)) + b"\x00" * 4 + struct.pack(">I", 0x02100000) + b"mntrGRAYXYZ "
    header += struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + b"\x00" * 28
    header += fixed(0.9642) + fixed(1.0) + fixed(0.8249) + b"\x00" * 48
    return header + struct.pack(">I", len(tags)) + table + body


def bmp_with_alpha(rgba: np.ndarray) -> bytes:
    """Alfa maskeli 32 bit BMP (BITMAPV4HEADER): Pillow RGBA açar, ama kendi BMP yazıcısı saydamlığı yazamaz."""
    height, width = rgba.shape[:2]
    data = np.ascontiguousarray(rgba[::-1, :, [2, 1, 0, 3]]).tobytes()  # alttan üste, BGRA
    header = struct.pack("<IiiHHIIiiII", 108, width, height, 1, 32, 3, len(data), 2835, 2835, 0, 0)
    header += struct.pack("<IIII", 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000) + b"BGRs" + b"\x00" * 48
    return b"BM" + struct.pack("<IHHI", 14 + len(header) + len(data), 0, 0, 14 + len(header)) + header + data


def retype_exif(tiff: bytes, tag: int, kind: int) -> bytes:
    """TIFF yapısında (ana dizin + Exif alt dizini) `tag` etiketinin TÜRÜNÜ `kind` yapar (129: Exif 3.0 UTF-8)."""
    data = bytearray(tiff)
    endian = "<" if tiff[:2] == b"II" else ">"
    pending = [struct.unpack(endian + "I", tiff[4:8])[0]]
    while pending:
        offset = pending.pop()
        for index in range(struct.unpack(endian + "H", tiff[offset:offset + 2])[0]):
            at = offset + 2 + 12 * index
            found, _kind, _count, value = struct.unpack(endian + "HHII", tiff[at:at + 12])
            if found == tag:
                struct.pack_into(endian + "H", data, at + 2, kind)
                return bytes(data)
            if found == 0x8769:
                pending.append(value)
    raise AssertionError(f"etiket yok: {tag:#x}")


def pixels(path: pathlib.Path) -> np.ndarray:
    with Image.open(path) as im:
        im.load()
        return np.asarray(im).copy()


class _TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)

    def jpeg(self, name: str = "foto.jpg", orientation: int = 1, **save) -> pathlib.Path:
        path = self.dir / name
        Image.fromarray(photo()).save(path, quality=92, exif=make_exif(orientation), **save)
        return path

    def png(self, name: str = "resim.png", array: np.ndarray | None = None, **save) -> pathlib.Path:
        path = self.dir / name
        Image.fromarray(photo() if array is None else array).save(path, **save)
        return path

    def names(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir())


class EditedCopyPathTest(_TempDirCase):
    def test_follows_the_crop_naming_convention(self) -> None:
        src = self.jpeg("Tatil 01.jpg")
        dest = image_edit.edited_copy_path(src, False, label="düzenlenmiş")
        self.assertEqual(dest, self.dir / "Tatil 01 (düzenlenmiş).jpg")
        self.assertFalse(dest.exists())
        dest.write_bytes(b"x")
        second = image_edit.edited_copy_path(src, False, label="düzenlenmiş")
        self.assertEqual(second.name, "Tatil 01 (düzenlenmiş) 2.jpg")
        second.write_bytes(b"x")
        self.assertEqual(image_edit.edited_copy_path(src, False, label="düzenlenmiş").name, "Tatil 01 (düzenlenmiş) 3.jpg")
        self.assertNotEqual(image_edit.edited_copy_path(src, False), src)

    def test_suffix_comes_from_output_suffix(self) -> None:
        cases = {
            ("a.jpg", False): ".jpg", ("a.JPEG", False): ".jpeg", ("a.png", True): ".png", ("a.webp", False): ".webp",
            ("a.tif", False): ".tif", ("a.bmp", False): ".bmp",
            ("a.heic", False): ".jpg", ("a.heic", True): ".png", ("a.cr2", False): ".jpg", ("a.jxl", True): ".png",
            ("a.avif", False): ".jpg", ("a.gif", False): ".jpg",
        }
        for (name, alpha), suffix in cases.items():
            source = self.dir / name
            dest = image_edit.edited_copy_path(source, alpha, label="edited")
            self.assertEqual(dest.suffix, image_edit.output_suffix(source, alpha))
            self.assertEqual(dest.suffix, suffix, name)
            self.assertEqual(dest.parent, self.dir)
            self.assertEqual(dest.stem, "a (edited)")

    def test_default_label_follows_the_ui_language(self) -> None:
        from app.resources import locales

        src = self.dir / "foto.jpg"
        for lang in ("tr", "en"):
            with mock.patch.object(locales, "get_active_language", return_value=lang):
                expected = locales.LOCALES[lang].get("edit_suffix") or image_edit.EDIT_SUFFIX[lang]
                self.assertEqual(image_edit.edited_copy_path(src, False).name, f"foto ({expected}).jpg")
        self.assertEqual(image_edit.EDIT_SUFFIX, {"tr": "düzenlenmiş", "en": "edited"})
        with mock.patch.object(locales, "get_active_language", side_effect=RuntimeError("ayar okunamadı")):
            self.assertEqual(image_edit.edited_copy_path(src, False).name, "foto (düzenlenmiş).jpg")


class CanOverwriteEditTest(_TempDirCase):
    def test_plain_files_can_be_overwritten(self) -> None:
        self.assertTrue(image_edit.can_overwrite_edit(self.jpeg()))
        self.assertTrue(image_edit.can_overwrite_edit(self.png()))
        rgba = np.dstack([photo(), np.full((120, 180), 128, np.uint8)])
        self.assertTrue(image_edit.can_overwrite_edit(self.png("saydam.png", rgba)))
        gray = self.dir / "gri.jpg"
        Image.fromarray(photo()).convert("L").save(gray)
        self.assertTrue(image_edit.can_overwrite_edit(gray))
        for name in ("a.webp", "a.tif", "a.bmp"):
            path = self.dir / name
            Image.fromarray(photo()).save(path)
            self.assertTrue(image_edit.can_overwrite_edit(path), name)

    def test_unwritable_formats_and_missing_files_cannot(self) -> None:
        for name in ("a.heic", "a.cr2", "a.gif", "a.jxl", "a.avif", "a.svg", "a.mp4"):
            (self.dir / name).write_bytes(b"x")
            self.assertFalse(image_edit.can_overwrite_edit(self.dir / name), name)
        self.assertFalse(image_edit.can_overwrite_edit(self.dir / "yok.jpg"))
        broken = self.dir / "bozuk.jpg"
        broken.write_bytes(b"JPEG degil")
        self.assertFalse(image_edit.can_overwrite_edit(broken))

    def test_deep_or_animated_images_cannot(self) -> None:
        deep = self.dir / "derin.png"
        Image.fromarray((np.arange(64 * 64, dtype=np.uint16) * 16).reshape(64, 64)).save(deep)
        self.assertFalse(image_edit.can_overwrite_edit(deep))
        animated = self.dir / "hareketli.webp"
        frames = [Image.new("RGB", (32, 32), colour) for colour in ((255, 0, 0), (0, 255, 0), (0, 0, 255))]
        frames[0].save(animated, save_all=True, append_images=frames[1:], duration=80)
        self.assertFalse(image_edit.can_overwrite_edit(animated))
        cmyk = self.dir / "baski.jpg"
        Image.new("CMYK", (32, 32), (10, 20, 30, 40)).save(cmyk)
        self.assertFalse(image_edit.can_overwrite_edit(cmyk))
        cmyk_tiff = self.dir / "baski.tif"
        Image.new("CMYK", (32, 32), (10, 20, 30, 40)).save(cmyk_tiff)
        self.assertFalse(image_edit.can_overwrite_edit(cmyk_tiff))

    def test_motion_photos_and_multi_frame_jpegs_cannot(self) -> None:
        motion = self.jpeg("canli.jpg")
        video = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00\x00\x00\x08free" + b"\x00" * 256
        motion.write_bytes(motion.read_bytes() + video)
        with Image.open(motion) as im:
            im.load()  # hâlâ geçerli bir JPEG
        self.assertFalse(image_edit.can_overwrite_edit(motion), "gömülü video kaybolurdu")
        mpo = self.dir / "cift.jpg"
        first, second = Image.fromarray(photo()), Image.fromarray(photo(seed=6))
        first.save(mpo, format="MPO", save_all=True, append_images=[second])
        with Image.open(mpo) as im:
            self.assertGreater(getattr(im, "n_frames", 1), 1)
        self.assertFalse(image_edit.can_overwrite_edit(mpo), "ikinci kare (derinlik / kazanç haritası) kaybolurdu")
        tagged = self.dir / "xmp.jpg"
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description GCamera:MotionPhoto="1"/></x:xmpmeta>'
        Image.fromarray(photo()).save(tagged, xmp=xmp)
        self.assertFalse(image_edit.can_overwrite_edit(tagged))

    def test_overwrite_refused_is_an_error_and_keeps_the_file(self) -> None:
        deep = self.dir / "derin.png"
        Image.fromarray((np.arange(64 * 64, dtype=np.uint16) * 16).reshape(64, 64)).save(deep)
        before = deep.read_bytes()
        with self.assertRaises(ValueError) as caught:
            image_edit.adjust_and_save(deep, EDIT, deep)
        self.assertEqual(str(caught.exception), image_edit.UNSAFE_EDIT_OVERWRITE)
        self.assertEqual(deep.read_bytes(), before)
        self.assertEqual(self.names(), ["derin.png"])
        copy = image_edit.adjust_and_save(deep, EDIT, self.dir / "derin (kopya).png")  # kopya olarak kaydedilebilir
        with Image.open(copy) as im:
            self.assertEqual(im.size, (64, 64))


def segment(marker: int, body: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body


def photoshop_block(resource: int, data: bytes) -> bytes:
    """Photoshop kaynak bloğu: "8BIM" + kimlik + boş ad + uzunluk + veri (çifte tamamlanır)."""
    return b"8BIM" + struct.pack(">H", resource) + b"\x00\x00" + struct.pack(">I", len(data)) + data + b"\x00" * (len(data) & 1)


def png_chunk(cid: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + cid + data + struct.pack(">I", zlib.crc32(cid + data) & 0xFFFFFFFF)


IPTC = b"\x1c\x02\x78\x00\x0eGol kenarinda." + b"\x1c\x02\x74\x00\x0a(c) Lumina"  # 2:120 başlık, 2:116 telif
PHOTOSHOP = b"Photoshop 3.0\x00"


class CarriedDataTest(_TempDirCase):
    """Yeniden kodlamada kendiliğinden kaybolan üst bilgi: kopyada da üzerine yazmada da taşınır."""

    def _both_ways(self, src: pathlib.Path):
        """(etiket, sonuç dosyası): önce kopya (kaynak değişmez), sonra üzerine yazma."""
        before = src.read_bytes()
        copy = image_edit.edited_copy_path(src, False, label="kopya")
        image_edit.adjust_and_save(src, EDIT, copy)
        self.assertEqual(src.read_bytes(), before, "kopya kaydı kaynağa dokunmadı")
        yield "kopya", copy
        self.assertTrue(image_edit.can_overwrite_edit(src))
        image_edit.adjust_and_save(src, EDIT, src)
        self.assertNotEqual(src.read_bytes(), before)
        yield "üzerine", src

    def test_jpeg_keeps_dpi_comments_and_the_iptc_block(self) -> None:
        blocks = (photoshop_block(0x0404, IPTC) + photoshop_block(0x040C, b"ESKI KUCUK RESIM" * 40)
                  + photoshop_block(0x040A, b"\x01"))
        src = self.jpeg("basin.jpg", dpi=(300, 300), comment=b"ikinci yorum", icc_profile=srgb_icc(),
                        extra=segment(0xED, PHOTOSHOP + blocks) + segment(0xFE, b"ilk yorum"))
        with Image.open(src) as im:  # ölçüt dosyası gerçekten dolu
            self.assertEqual(im.info["dpi"], (300, 300))
            self.assertEqual([body for name, body in im.applist if name == "COM"], [b"ilk yorum", b"ikinci yorum"])
            self.assertEqual(im.info["photoshop"][0x0404], IPTC)
        for label, path in self._both_ways(src):
            with Image.open(path) as im:
                im.load()
                self.assertEqual(im.info.get("dpi"), (300, 300), label)
                self.assertEqual([body for name, body in im.applist if name == "COM"], [b"ilk yorum", b"ikinci yorum"], label)
                self.assertEqual(im.info["photoshop"][0x0404], IPTC, f"{label}: başlık ve telif duruyor")
                self.assertEqual(im.info["photoshop"][0x040A], b"\x01", label)
                self.assertNotIn(0x040C, im.info["photoshop"], f"{label}: eski küçük resim taşınmaz")
                self.assertEqual(im.getexif()[0x010F], MAKE, label)
                self.assertEqual(im.info.get("icc_profile"), srgb_icc(), label)
            self.assertNotIn(b"ESKI KUCUK RESIM", path.read_bytes(), label)

    def test_jpeg_iptc_block_longer_than_one_segment_survives(self) -> None:
        keywords = b"".join(b"\x1c\x02\x19\x00\x10anahtar-%07d" % n for n in range(5000))  # ~105 KB
        blocks = photoshop_block(0x0404, keywords)
        room = 65_533 - len(PHOTOSHOP)
        parts = [blocks[start:start + room] for start in range(0, len(blocks), room)]
        self.assertGreater(len(parts), 1)
        src = self.jpeg("uzun.jpg", extra=b"".join(segment(0xED, PHOTOSHOP + part) for part in parts))
        for label, path in self._both_ways(src):
            with Image.open(path) as im:
                carried = b"".join(body[len(PHOTOSHOP):] for name, body in im.applist if name == "APP13")
            self.assertEqual(carried, blocks, label)

    def test_jpeg_without_extras_gains_nothing(self) -> None:
        src = self.dir / "sade.jpg"
        Image.fromarray(photo()).save(src, quality=92)
        dest = self.dir / "sade (kopya).jpg"
        image_edit.adjust_and_save(src, EDIT, dest)
        with Image.open(dest) as im:
            self.assertNotIn("dpi", im.info)
            self.assertEqual([name for name, _body in im.applist], ["APP0"])
            self.assertEqual(len(im.getexif()), 0)

    def test_png_keeps_text_chunks_dpi_and_gamma(self) -> None:
        info = PngImagePlugin.PngInfo()
        info.add_text("Title", "Golde sabah")
        info.add_text("Copyright", "(c) Lumina")
        info.add_text("Comment", "uzun " * 600, zip=True)
        info.add_itxt("Description", "Göl kenarında, sisli bir sabah.", "tr", "Açıklama")
        info.add(b"gAMA", struct.pack(">I", 45455))
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description xmp:Rating="4"/></x:xmpmeta>'
        info.add_itxt("XML:com.adobe.xmp", xmp.decode())
        src = self.png("yazili.png", pnginfo=info, dpi=(300, 300))
        with Image.open(src) as im:
            im.load()
            expected = {key: value for key, value in im.text.items() if key != "XML:com.adobe.xmp"}
            self.assertEqual(set(expected), {"Title", "Copyright", "Comment", "Description"})
            source_pixels = np.asarray(im).copy()
        for label, path in self._both_ways(src):
            raw = path.read_bytes()
            self.assertEqual(raw.count(b"XML:com.adobe.xmp"), 1, f"{label}: XMP bir kez yazılır")
            self.assertEqual((raw.count(b"zTXt"), raw.count(b"tEXt"), raw.count(b"gAMA")), (1, 2, 1), label)
            with Image.open(path) as im:
                im.load()
                text = dict(im.text)
                self.assertEqual(text.pop("XML:com.adobe.xmp").encode(), xmp, label)
                self.assertEqual(text, expected, label)
                self.assertEqual((im.text["Description"].lang, im.text["Description"].tkey), ("tr", "Açıklama"), label)
                self.assertAlmostEqual(im.info["dpi"][0], 300, delta=0.01, msg=label)
                self.assertAlmostEqual(im.info["dpi"][1], 300, delta=0.01, msg=label)
                self.assertAlmostEqual(im.info["gamma"], 0.45455, places=5, msg=label)
                if label == "kopya":
                    self.assertTrue(np.array_equal(np.asarray(im), adjust.apply(source_pixels, EDIT)), "pikseller yine tam")

    def test_png_srgb_chunk_and_raw_exif_profile(self) -> None:
        info = PngImagePlugin.PngInfo()
        info.add(b"sRGB", b"\x01")
        info.add_text("Raw profile type exif", "\nexif\n       8\n4578696600004d4d\n")  # ImageMagick tarzı eski EXIF kopyası
        info.add_text("Software", "Lumina test")
        src = self.png("srgb.png", pnginfo=info, exif=make_exif(orientation=6))
        for label, path in self._both_ways(src):
            with Image.open(path) as im:
                im.load()
                self.assertEqual(im.info.get("srgb"), 1, label)
                self.assertEqual(dict(im.text), {"Software": "Lumina test"}, f"{label}: bayat EXIF metni yinelenmez")
                self.assertEqual((im.getexif()[0x010F], im.getexif().get(0x0112, 1)), (MAKE, 1), label)
                if label == "kopya":
                    self.assertEqual(im.size, (120, 180), "yön 6 piksellere işlendi")

    def test_tiff_and_bmp_keep_their_resolution(self) -> None:
        for name in ("a.tif", "a.bmp"):
            src = self.dir / name
            Image.fromarray(photo()).save(src, dpi=(300, 300))
            for label, path in self._both_ways(src):
                with Image.open(path) as im:
                    self.assertAlmostEqual(float(im.info["dpi"][0]), 300, delta=0.05, msg=(name, label))
                    self.assertAlmostEqual(float(im.info["dpi"][1]), 300, delta=0.05, msg=(name, label))

    def test_load_edit_source_lists_what_it_carries(self) -> None:
        src = self.jpeg("liste.jpg", dpi=(240, 240), comment=b"not")
        image, meta = image_edit.load_edit_source(src)
        self.assertEqual(image.size, (180, 120))
        self.assertEqual(meta["dpi"], (240.0, 240.0))
        self.assertEqual(meta["jpeg_segments"], segment(0xFE, b"not"))
        self.assertNotIn("png_chunks", meta)
        _none, light = image_edit.load_edit_source(src, pixels=False)
        self.assertEqual(light["jpeg_segments"], meta["jpeg_segments"])
        plain = self.png("duz.png")
        self.assertEqual(set(image_edit.load_edit_source(plain)[1]), set(), "olmayan anahtar yoktur")


class UncarriedDataTest(_TempDirCase):
    """Taşıyamadığımız veri içeren dosyanın üzerine yazılmaz (kopya her zaman kaydedilebilir)."""

    def _refused(self, path: pathlib.Path, why: str) -> None:
        with Image.open(path) as im:
            im.load()  # dosya hâlâ açılabilen, geçerli bir görüntü
        before = path.read_bytes()
        self.assertFalse(image_edit.can_overwrite_edit(path), why)
        with self.assertRaises(ValueError) as caught:
            image_edit.adjust_and_save(path, EDIT, path)
        self.assertEqual(str(caught.exception), image_edit.UNSAFE_EDIT_OVERWRITE)
        self.assertEqual(path.read_bytes(), before, f"{why}: dosyaya dokunulmadı")
        copy = image_edit.adjust_and_save(path, EDIT, image_edit.edited_copy_path(path, False, label="kopya"))
        with Image.open(copy) as im:
            im.load()
        self.assertEqual(path.read_bytes(), before)

    def test_jpeg_with_an_unknown_trailer_after_eoi(self) -> None:
        tail = self.jpeg("kuyruk.jpg")
        tail.write_bytes(tail.read_bytes() + b"Image_UTC_Data1765792272000SEFHe\x00\x00\x00\x00SEFT")  # Samsung kuyruğu gibi
        self._refused(tail, "EOI'den sonraki veri kaybolurdu")
        second = self.jpeg("ikinci.jpg")
        second.write_bytes(second.read_bytes() + self.jpeg("gecici.jpg").read_bytes())  # ardına eklenmiş ikinci JPEG
        self._refused(second, "ikinci görüntü kaybolurdu")
        padded = self.jpeg("dolgu.jpg")
        padded.write_bytes(padded.read_bytes() + b"\x00" * 64)
        self.assertTrue(image_edit.can_overwrite_edit(padded), "yalnızca sıfır dolgusu veri değildir")

    def test_jpeg_with_segments_we_cannot_carry(self) -> None:
        cases = {
            "jumbf.jpg": segment(0xEB, b"JP\x00\x00\x00\x00\x00\x01" + b"c2pa" * 20),  # içerik kimliği (C2PA)
            "xmpext.jpg": segment(0xE1, b"http://ns.adobe.com/xmp/extension/\x00" + b"0" * 40),  # genişletilmiş XMP
            "fpxr.jpg": segment(0xE2, b"FPXR\x00\x00" + b"\x00" * 16),
            "ducky.jpg": segment(0xEC, b"Ducky\x00\x01\x00\x04\x00\x00\x00\x50"),
            "app13.jpg": segment(0xED, b"Adobe_CM\x00\x01"),  # Photoshop bloğu olmayan APP13
        }
        for name, extra in cases.items():
            self._refused(self.jpeg(name, extra=extra), name)

    def test_jpeg_with_everything_we_do_carry_is_fine(self) -> None:
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description xmp:Rating="5"/></x:xmpmeta>'
        extra = segment(0xED, PHOTOSHOP + photoshop_block(0x0404, IPTC)) + segment(0xFE, b"yorum")
        for name, options in (
            ("dolu.jpg", {}),
            ("asamali.jpg", {"progressive": True}),  # birden çok tarama
            ("yeniden.jpg", {"restart_marker_rows": 2}),  # tarama içinde RSTn işaretleri
        ):
            path = self.jpeg(name, dpi=(300, 300), icc_profile=srgb_icc(), xmp=xmp, extra=extra, **options)
            segments, trailer = image_edit._jpeg_layout(path.read_bytes())
            self.assertEqual(trailer, b"", name)
            self.assertTrue(image_edit.can_overwrite_edit(path), name)
        self.assertGreater(sum(marker == 0xDA for marker, _body in image_edit._jpeg_layout(
            (self.dir / "asamali.jpg").read_bytes())[0]), 1)
        self.assertIn(b"\xff\xd0", (self.dir / "yeniden.jpg").read_bytes())

    def test_jpeg_layout_finds_the_real_end_of_the_picture(self) -> None:
        data = self.jpeg("duzen.jpg").read_bytes()
        self.assertIn(b"\xff\x00", data, "tarama verisinde doldurulmuş 0xFF var (ölçüt gerçekçi)")
        segments, trailer = image_edit._jpeg_layout(data)
        markers = [marker for marker, _body in segments]
        self.assertEqual((markers[0], markers[-1], trailer), (0xE0, 0xDA, b""))
        self.assertTrue({0xE1, 0xDB, 0xC4} <= set(markers))
        tail = b"\xff\xd9 son degil \xff\xd8\xff\xd9"
        self.assertEqual(image_edit._jpeg_layout(data + tail)[1], tail)
        self.assertIsNone(image_edit._jpeg_layout(data[:-2]), "EOI'siz (yarım) dosya")
        self.assertIsNone(image_edit._jpeg_layout(data[: len(data) // 2]))
        self.assertIsNone(image_edit._jpeg_layout(b"\x89PNG"))
        cut = self.dir / "yarim.jpg"
        cut.write_bytes(data[:-2])
        self.assertFalse(image_edit.can_overwrite_edit(cut))

    def test_png_with_unknown_chunks_or_a_trailer(self) -> None:
        info = PngImagePlugin.PngInfo()
        info.add(b"prVt", b"ozel uygulama verisi")
        self._refused(self.png("ozel.png", pnginfo=info), "tanınmayan yığın kaybolurdu")
        tail = self.png("kuyruk.png")
        tail.write_bytes(tail.read_bytes() + b"IEND'den sonra gizli veri")
        self._refused(tail, "IEND'den sonraki veri kaybolurdu")
        squashed = self.png("oran.png")
        data = squashed.read_bytes()
        squashed.write_bytes(data[:33] + png_chunk(b"pHYs", struct.pack(">IIB", 2, 1, 0)) + data[33:])  # kare olmayan piksel
        with Image.open(squashed) as im:
            self.assertEqual(im.info.get("aspect"), (2, 1))
        self._refused(squashed, "piksel en-boy oranı taşınamaz")
        known = PngImagePlugin.PngInfo()
        known.add_text("Title", "Baslik")
        known.add(b"gAMA", struct.pack(">I", 45455))
        fine = self.png("bilinen.png", pnginfo=known, dpi=(300, 300), exif=make_exif(), icc_profile=srgb_icc())
        fine.write_bytes(fine.read_bytes() + b"\x00" * 16)
        self.assertTrue(image_edit.can_overwrite_edit(fine))
        self.assertFalse(image_edit.can_overwrite_edit(self._write("kesik.png", fine.read_bytes()[:60])))

    def _write(self, name: str, data: bytes) -> pathlib.Path:
        path = self.dir / name
        path.write_bytes(data)
        return path

    def test_webp_with_unknown_chunks_or_a_trailer(self) -> None:
        def riff(body: bytes) -> bytes:
            return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body

        buffer = io.BytesIO()
        Image.fromarray(photo()).save(buffer, format="WEBP", lossless=True, exif=make_exif(), icc_profile=srgb_icc())
        good = buffer.getvalue()
        self.assertEqual(good[12:16], b"VP8X")
        self.assertTrue(image_edit.can_overwrite_edit(self._write("iyi.webp", good)))
        simple = io.BytesIO()
        Image.fromarray(photo()).save(simple, format="WEBP", quality=80)
        self.assertTrue(image_edit.can_overwrite_edit(self._write("sade.webp", simple.getvalue())))
        self._refused(self._write("ozel.webp", riff(good[12:] + b"UNKN" + struct.pack("<I", 6) + b"gizli!")), "tanınmayan yığın")
        self._refused(self._write("kuyruk.webp", good + b"RIFF'ten sonra veri"), "RIFF'in sonundan öte veri")
        self.assertTrue(image_edit.can_overwrite_edit(self._write("dolgu.webp", good + b"\x00\x00")))


class TransparencyTest(_TempDirCase):
    """Saydamlık hiçbir kayıtta sessizce kaybolmaz: alfa kanalı, PNG renk anahtarı (tRNS), alfa maskeli BMP."""

    HOLE = np.s_[:40, :60]

    def test_png_colour_key_transparency_survives_copy_and_overwrite(self) -> None:
        """RGB ya da gri kipte, saydamlığı renk anahtarıyla (tRNS) bildiren PNG: eskiden yalnızca paletli kip saydam
        sayılıyor, kopyada da üzerine yazmada da saydam bölge opak oluyordu (üzerine yazma da sunuluyordu)."""
        rgb = photo()
        rgb[self.HOLE] = (255, 0, 255)
        keyed = self.png("anahtar.png", rgb, transparency=(255, 0, 255))
        gray = np.clip(np.asarray(Image.fromarray(photo()).convert("L")), 8, 255).astype(np.uint8)
        gray[self.HOLE] = 7
        gray_keyed = self.png("gri-anahtar.png", gray, transparency=7)
        for path, mode in ((keyed, "RGB"), (gray_keyed, "L")):
            with Image.open(path) as im:
                self.assertEqual((im.mode, "transparency" in im.info), (mode, True), "ölçüt dosyası renk anahtarlı")
                shown = np.asarray(im.convert("RGBA")).copy()
            self.assertEqual(int((shown[..., 3] == 0).sum()), 40 * 60)
            loaded, _meta = image_edit.load_edit_source(path)
            self.assertEqual(loaded.mode, "RGBA")
            expected = adjust.apply(shown, EDIT)
            self.assertTrue(image_edit.can_overwrite_edit(path), "PNG saydamlığı taşır: üzerine yazılabilir")
            copy = image_edit.adjust_and_save(path, EDIT, image_edit.edited_copy_path(path, False, label="kopya"))
            image_edit.adjust_and_save(path, EDIT, path)
            for saved in (pixels(copy), pixels(path)):
                self.assertEqual(saved.shape, (120, 180, 4), mode)
                self.assertTrue(np.all(saved[self.HOLE][..., 3] == 0), "saydam bölge saydam kaldı")
                self.assertEqual(int((saved[..., 3] == 255).sum()), 120 * 180 - 40 * 60)
                self.assertTrue(np.array_equal(saved, expected), mode)

    def test_bmp_with_an_alpha_mask_is_not_overwritten_and_its_copy_is_a_png(self) -> None:
        alpha = np.full((120, 180), 255, dtype=np.uint8)
        alpha[self.HOLE] = 0
        alpha[60:, 90:] = 128
        rgba = np.dstack([photo(), alpha])
        src = self.dir / "logo.bmp"
        src.write_bytes(bmp_with_alpha(rgba))
        with Image.open(src) as im:
            self.assertEqual(im.mode, "RGBA")
            self.assertTrue(np.array_equal(np.asarray(im), rgba), "ölçüt dosyası alfa maskeli BMP")
        before = src.read_bytes()
        self.assertFalse(image_edit.can_overwrite_edit(src), "BMP yazıcısı saydamlığı taşıyamaz")
        with self.assertRaises(ValueError) as caught:
            image_edit.adjust_and_save(src, EDIT, src)
        self.assertEqual(str(caught.exception), image_edit.UNSAFE_EDIT_OVERWRITE)
        self.assertEqual(src.read_bytes(), before)
        for claimed in (True, False):  # arayüz saydamlığı bildirmese de dosyaya bakılır
            dest = image_edit.edited_copy_path(src, claimed, label="kopya")
            self.assertEqual(dest.name, "logo (kopya).png", claimed)
        image_edit.adjust_and_save(src, EDIT, dest)
        self.assertTrue(np.array_equal(pixels(dest), adjust.apply(rgba, EDIT)), "saydamlık ve pikseller eksiksiz")
        self.assertEqual(src.read_bytes(), before)
        plain = self.dir / "duz.bmp"
        Image.fromarray(photo()).save(plain)
        self.assertTrue(image_edit.can_overwrite_edit(plain))
        self.assertEqual(image_edit.edited_copy_path(plain, False, label="kopya").suffix, ".bmp")

    def test_tiff_and_webp_keep_alpha_when_overwritten(self) -> None:
        alpha = np.full((120, 180), 255, dtype=np.uint8)
        alpha[self.HOLE] = 0
        alpha[60:, 90:] = 128
        rgba = np.dstack([photo(), alpha])
        expected = adjust.apply(rgba, EDIT)
        for name, save in (("a.tif", {}), ("a.webp", {"lossless": True, "exact": True})):
            path = self.dir / name
            Image.fromarray(rgba).save(path, **save)
            self.assertTrue(image_edit.can_overwrite_edit(path), name)
            image_edit.adjust_and_save(path, EDIT, path)
            saved = pixels(path)
            self.assertTrue(np.array_equal(saved[..., 3], alpha), name)
            visible = alpha > 0  # WebP, tümüyle saydam pikselin rengini saklamak zorunda değil
            self.assertTrue(np.array_equal(saved[visible], expected[visible]), name)


class OverwriteLossTest(_TempDirCase):
    """Üzerine yazma bir şey kaybettirecekse sunulmaz; kaybettirmeyecek biçimde yazılabiliyorsa öyle yazılır."""

    _refused = UncarriedDataTest._refused

    def test_jpeg_metadata_just_under_the_segment_limit_is_carried(self) -> None:
        """Eskiden sınır 65 000 bayttı: 65 000 ile segmentin gerçek sınırı arasındaki EXIF / XMP sessizce atılıyordu."""
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description note="' + b"x" * 65_200 + b'"/></x:xmpmeta>'
        exif = make_exif(maker_note=65_100)
        self.assertTrue(65_000 < len(exif.tobytes()) <= 65_533 and 65_000 < len(xmp) <= 65_504)
        with_xmp, with_exif = self.dir / "xmp.jpg", self.dir / "exif.jpg"
        Image.fromarray(photo()).save(with_xmp, quality=92, xmp=xmp)
        Image.fromarray(photo()).save(with_exif, quality=92, exif=exif)
        for path in (with_xmp, with_exif):
            self.assertTrue(image_edit.can_overwrite_edit(path), path.name)
            image_edit.adjust_and_save(path, EDIT, path)
        with Image.open(with_xmp) as im:
            self.assertEqual(im.info.get("xmp"), xmp)
        with Image.open(with_exif) as im:
            saved = im.getexif()
            self.assertEqual(saved[0x010F], MAKE)
            self.assertEqual(len(saved.get_ifd(0x8769)[0x927C]), 65_100)

    def test_jpeg_whose_exif_or_xmp_would_be_dropped_is_refused(self) -> None:
        """Yön etiketi olmayan, segmenti doldurmuş EXIF: kayıtta yön etiketi (12 bayt) eklenince sığmaz ve atılır."""
        def without_orientation(maker_note: int) -> Image.Exif:
            exif = make_exif(maker_note=maker_note)
            exif.pop(0x0112)
            return exif

        room = 65_533 - len(without_orientation(1).tobytes())
        exif = without_orientation(room - 3)
        self.assertTrue(65_533 - 12 < len(exif.tobytes()) <= 65_533, len(exif.tobytes()))
        full = self.dir / "dolu.jpg"
        Image.fromarray(photo()).save(full, quality=92, exif=exif)
        with Image.open(full) as im:
            self.assertEqual(im.getexif()[0x010F], MAKE, "ölçüt dosyasında EXIF var")
        self._refused(full, "EXIF yeniden yazılınca segmente sığmıyor")
        with Image.open(self.dir / "dolu (kopya).jpg") as im:
            self.assertEqual(im.size, (180, 120), "kopya yine kaydedilir")
        tagged = self.dir / "xmp.jpg"
        Image.fromarray(photo()).save(tagged, quality=92, xmp=b'<x:xmpmeta xmlns:x="adobe:ns:meta/">' + b" " * 300 + b"</x:xmpmeta>")
        self.assertTrue(image_edit.can_overwrite_edit(tagged))
        with mock.patch.object(image_edit, "_JPEG_XMP_ROOM", 200):  # sığmayan XMP de aynı yoldan reddedilir
            self.assertFalse(image_edit.can_overwrite_edit(tagged))

    def test_gray_jpeg_stays_gray_and_keeps_its_profile(self) -> None:
        """Eskiden gri JPEG RGB'ye çevriliyor, gri ICC profili (RGB'ye eklenemediği için) atılıyordu."""
        from PIL import ImageCms

        icc = gray_icc()
        self.assertEqual(ImageCms.ImageCmsProfile(io.BytesIO(icc)).profile.xcolor_space.strip(), "GRAY")
        gray = np.asarray(Image.fromarray(photo()).convert("L")).copy()
        src = self.dir / "gri.jpg"
        Image.fromarray(gray).save(src, quality=95, icc_profile=icc)
        with Image.open(src) as im:
            self.assertEqual((im.mode, im.info.get("icc_profile")), ("L", icc))
            decoded = np.asarray(im).copy()
        _image, meta = image_edit.load_edit_source(src)
        self.assertEqual((meta.get("source_gray"), meta.get("gray_icc_profile"), meta.get("icc_profile")), (True, icc, None))
        adj = Adjust(exposure=20, contrast=10, shadows=20, saturation=40, sharpness=30)
        expected = adjust.apply(np.dstack([decoded] * 3), adj)[..., 1].astype(int)
        self.assertTrue(image_edit.can_overwrite_edit(src))
        copy = image_edit.adjust_and_save(src, adj, self.dir / "gri (kopya).jpg")
        image_edit.adjust_and_save(src, adj, src)
        for path in (copy, src):
            with Image.open(path) as im:
                self.assertEqual((im.mode, im.info.get("icc_profile")), ("L", icc), path.name)
                self.assertLess(float(np.abs(np.asarray(im).astype(int) - expected).mean()), 1.5, path.name)
        # Renk katan ayar (sıcaklık): gri profil taşınamaz. Kopya profilsiz RGB olur; üzerine yazma reddedilir.
        warm = Adjust(temperature=40)
        before = src.read_bytes()
        with self.assertRaises(ValueError) as caught:
            image_edit.adjust_and_save(src, warm, src)
        self.assertEqual(str(caught.exception), image_edit.UNSAFE_EDIT_OVERWRITE)
        self.assertEqual(src.read_bytes(), before)
        with Image.open(image_edit.adjust_and_save(src, warm, self.dir / "sicak.jpg")) as im:
            self.assertEqual((im.mode, im.info.get("icc_profile")), ("RGB", None))
        plain = self.dir / "profilsiz.jpg"  # profil yoksa kaybolacak bir şey de yok: renklendirilip üzerine yazılır
        Image.fromarray(gray).save(plain, quality=95)
        image_edit.adjust_and_save(plain, warm, plain)
        with Image.open(plain) as im:
            self.assertEqual(im.mode, "RGB")

    def test_gray_png_result_is_exact_and_matches_the_preview(self) -> None:
        icc = gray_icc()
        gray = np.asarray(Image.fromarray(photo()).convert("L")).copy()
        src = self.png("gri.png", gray, icc_profile=icc)
        adj = Adjust(exposure=-15, contrast=20, highlights=-30, shadows=25, saturation=-60, sharpness=50, rotation=90)
        image_edit.adjust_and_save(src, adj, src)
        with Image.open(src) as im:
            self.assertEqual((im.mode, im.size, im.info.get("icc_profile")), ("L", (120, 180), icc))
            saved = np.asarray(im).copy()
        as_rgb = np.dstack([gray] * 3)
        exact = adjust.apply(as_rgb, dataclasses.replace(adj, saturation=0))
        self.assertTrue(np.array_equal(saved, exact[..., 0]) and np.array_equal(exact[..., 0], exact[..., 2]))
        preview = adjust.apply(as_rgb, adj).astype(int)  # arayüzün gösterdiği (doygunlukla): en çok yuvarlama farkı
        self.assertLessEqual(int(np.abs(preview - saved[..., None].astype(int)).max()), 1)

    def test_exif_with_a_type_pillow_cannot_read_is_refused(self) -> None:
        """Exif 3.0'ın UTF-8 türü (129): Pillow etiketi sessizce atlar, yeniden yazılan EXIF'te olmaz."""
        raw = make_exif().tobytes()
        self.assertEqual(raw[:6], b"Exif\x00\x00")
        for label, tag in (("ana dizin", 0x0110), ("Exif alt dizini", 0x9003)):
            patched = b"Exif\x00\x00" + retype_exif(raw[6:], tag, 129)
            for name, save in (("a.jpg", {"quality": 92}), ("a.png", {}), ("a.webp", {"lossless": True})):
                path = self.dir / f"utf8-{tag:x}-{name}"
                Image.fromarray(photo()).save(path, exif=patched, **save)
                with Image.open(path) as im:
                    self.assertEqual(im.getexif()[0x010F], MAKE, "EXIF'in geri kalanı okunuyor")
                self._refused(path, f"{label}, {name}")
        late = self.dir / "sonda.png"  # eXIf yığını piksel verisinden SONRA: Pillow onu açılışta görmez
        Image.fromarray(photo()).save(late)
        data = late.read_bytes()
        chunk = png_chunk(b"eXIf", retype_exif(raw[6:], 0x0110, 129))
        late.write_bytes(data[:-12] + chunk + data[-12:])
        self._refused(late, "eXIf sonda")
        tiff = self.dir / "utf8.tif"
        Image.fromarray(photo()).save(tiff, exif=make_exif())
        tiff.write_bytes(retype_exif(tiff.read_bytes(), 0x0110, 129))
        self._refused(tiff, "TIFF etiketi")
        for name, save in (("b.jpg", {"quality": 92}), ("b.png", {}), ("b.webp", {"lossless": True}), ("b.tif", {})):
            path = self.dir / name  # karşı örnek: bilinen türlerle aynı EXIF üzerine yazmayı engellemez
            Image.fromarray(photo()).save(path, exif=make_exif(), **save)
            self.assertTrue(image_edit.can_overwrite_edit(path), name)

    def test_lossy_webp_stays_lossy(self) -> None:
        """Eskiden her WebP kayıpsız yazılıyordu: 86 KB'lık kayıplı dosya 415 KB oluyordu."""
        source_pixels = photo(400, 600)
        src = self.dir / "kayipli.webp"
        Image.fromarray(source_pixels).save(src, quality=80)
        self.assertTrue(image_edit._webp_is_lossy(src))
        self.assertTrue(image_edit.load_edit_source(src)[1].get("webp_lossy"))
        self.assertTrue(image_edit.can_overwrite_edit(src))
        expected = adjust.apply(pixels(src), EDIT)
        buffer = io.BytesIO()
        Image.fromarray(expected).save(buffer, format="WEBP", lossless=True)
        size_before = src.stat().st_size
        copy = image_edit.adjust_and_save(src, EDIT, self.dir / "kopya.webp")
        image_edit.adjust_and_save(src, EDIT, src)
        for path in (copy, src):
            self.assertTrue(image_edit._webp_is_lossy(path), path.name)
            self.assertLess(path.stat().st_size, buffer.tell() * 0.6, "kayıpsız yazılsaydı çok daha büyük olurdu")
            self.assertLess(path.stat().st_size, size_before * 3)
            self.assertLess(float(np.abs(pixels(path).astype(int) - expected).mean()), 3.0, "yüksek kalite")
        exact = self.dir / "kayipsiz.webp"  # kayıpsız kaynak kayıpsız kalır
        Image.fromarray(photo()).save(exact, lossless=True)
        self.assertFalse(image_edit._webp_is_lossy(exact))
        self.assertNotIn("webp_lossy", image_edit.load_edit_source(exact)[1])
        image_edit.adjust_and_save(exact, EDIT, exact)
        self.assertFalse(image_edit._webp_is_lossy(exact))
        self.assertTrue(np.array_equal(pixels(exact), adjust.apply(photo(), EDIT)))
        alpha = np.tile(np.linspace(0, 255, 180).astype(np.uint8), (120, 1))
        translucent = self.dir / "saydam.webp"  # kayıplı + saydamlık: renk kayıplı, saydamlık düzlemi kayıpsız
        Image.fromarray(np.dstack([photo(), alpha])).save(translucent, quality=80)
        image_edit.adjust_and_save(translucent, EDIT, translucent)
        self.assertTrue(image_edit._webp_is_lossy(translucent))
        self.assertTrue(np.array_equal(pixels(translucent)[..., 3], alpha))

    def test_lossy_compressed_tiff_is_not_overwritten(self) -> None:
        """JPEG sıkıştırmalı TIFF kayıpsız yazılınca 145 KB'tan 1,1 MB'a çıkıyordu: sıkıştırması korunamadığı için
        üzerine yazılmaz. Kayıpsız sıkıştırmalar (LZW, Deflate, PackBits, ham) engel değildir."""
        from PIL import features

        if features.check("libtiff"):
            src = self.dir / "jpeg.tif"
            Image.fromarray(photo()).save(src, compression="jpeg")
            with Image.open(src) as im:
                self.assertEqual(im.info.get("compression"), "jpeg")
            self._refused(src, "JPEG sıkıştırmalı TIFF")
        for compression in ("raw", "tiff_lzw", "tiff_adobe_deflate", "packbits"):
            path = self.dir / f"{compression}.tif"
            Image.fromarray(photo()).save(path, compression=compression)
            self.assertTrue(image_edit.can_overwrite_edit(path), compression)
            image_edit.adjust_and_save(path, EDIT, path)
            self.assertTrue(np.array_equal(pixels(path), adjust.apply(photo(), EDIT)), compression)


class JpegSaveTest(_TempDirCase):
    def test_copy_keeps_exif_gps_and_icc(self) -> None:
        icc = srgb_icc()
        src = self.jpeg(icc_profile=icc)
        before = src.read_bytes()
        dest = image_edit.edited_copy_path(src, False, label="düzenlenmiş")
        self.assertEqual(image_edit.adjust_and_save(src, EDIT, dest), dest)
        self.assertEqual(src.read_bytes(), before, "kaynak dosyaya dokunulmaz")
        self.assertEqual(self.names(), ["foto (düzenlenmiş).jpg", "foto.jpg"], "geçici dosya kalmaz")
        with Image.open(dest) as im:
            self.assertEqual((im.format, im.size, im.mode), ("JPEG", (180, 120), "RGB"))
            exif = im.getexif()
            self.assertEqual((exif[0x010F], exif[0x0110], exif[0x0112]), (MAKE, MODEL, 1))
            self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN)
            gps = exif.get_ifd(0x8825)
            self.assertEqual(gps[1], "N")
            self.assertEqual(tuple(float(v) for v in gps[2]), GPS_LAT)
            self.assertEqual(im.info.get("icc_profile"), icc)

    def test_orientation_six_is_saved_upright(self) -> None:
        stored = photo()
        stored[:30, :30] = (255, 0, 0)  # saklanan karenin sol üstü: gösterimde (yön 6 = 90° saat yönünde) SAĞ üst
        src = self.dir / "dik.jpg"
        Image.fromarray(stored).save(src, quality=95, subsampling=0, exif=make_exif(orientation=6))
        dest = self.dir / "dik (düzenlenmiş).jpg"
        image_edit.adjust_and_save(src, Adjust(contrast=10), dest)
        with Image.open(dest) as im:
            self.assertEqual(im.size, (120, 180), "gösterim boyutu: en ile boy yer değiştirdi")
            exif = im.getexif()
            self.assertEqual(exif[0x0112], 1)
            self.assertEqual(exif.get_ifd(0x8769)[0xA002], 120, "PixelXDimension güncellendi")
            self.assertEqual(exif.get_ifd(0x8769)[0xA003], 180)
            saved = np.asarray(im.convert("RGB")).astype(int)
        corner = saved[5:25, -25:-5]
        self.assertTrue(corner[..., 0].mean() > 200 and corner[..., 1].mean() < 60, "kırmızı işaret sağ üstte")
        self.assertLess(saved[5:25, 5:25, 0].mean(), 200)
        again = self.dir / "dik (düzenlenmiş) 2.jpg"
        image_edit.adjust_and_save(dest, Adjust(), again)  # yön artık 1: ikinci kayıt yeniden döndürmez
        with Image.open(again) as im:
            self.assertEqual(im.size, (120, 180))

    def test_rotation_and_crop_change_the_saved_size(self) -> None:
        src = self.jpeg()
        dest = self.dir / "kesit.jpg"
        image_edit.adjust_and_save(src, Adjust(rotation=90, crop=(0.0, 0.0, 0.5, 0.5)), dest)
        with Image.open(dest) as im:
            self.assertEqual(im.size, (60, 90))
            self.assertEqual(im.getexif().get_ifd(0x8769)[0xA002], 60)
        tilted = self.dir / "egik.jpg"
        image_edit.adjust_and_save(src, Adjust(straighten=5.0), tilted)
        with Image.open(tilted) as im:
            self.assertEqual(im.size, adjust.straightened_size(180, 120, 5.0))

    def test_overwrite_reencodes_at_high_quality(self) -> None:
        src = self.jpeg()
        with Image.open(src) as im:
            original = np.asarray(im.convert("RGB")).copy()
        expected = adjust.apply(original, EDIT)
        self.assertEqual(image_edit.adjust_and_save(src, EDIT, src), src)
        self.assertEqual(self.names(), ["foto.jpg"], "geçici dosya kalmaz")
        with Image.open(src) as im:
            from PIL import JpegImagePlugin

            self.assertEqual(im.format, "JPEG")
            self.assertEqual(JpegImagePlugin.get_sampling(im), 0, "4:4:4 (_save_pil ile aynı)")
            exif = im.getexif()
            self.assertEqual((exif[0x010F], exif[0x0112]), (MAKE, 1))
            self.assertTrue(exif.get_ifd(0x8825))
            saved = np.asarray(im.convert("RGB")).astype(int)
        self.assertLess(float(np.abs(saved - expected).mean()), 2.0, "kalite 95: düzenlenmiş piksellere çok yakın")
        self.assertGreater(float(np.abs(saved - original).mean()), 5.0, "düzenleme gerçekten uygulandı")

    def test_overwriting_without_changes_does_not_reencode(self) -> None:
        src = self.jpeg()
        before = src.read_bytes()
        for nothing in (Adjust(), Adjust(rotation=360, crop=(0.0, 0.0, 1.0, 1.0)), Adjust(sharpness=-10)):
            self.assertEqual(image_edit.adjust_and_save(src, nothing, src), src)
            self.assertEqual(src.read_bytes(), before, "değişiklik yokken JPEG yeniden kodlanıp kalite kaybetmez")
        copy = image_edit.adjust_and_save(src, Adjust(), self.dir / "kopya.jpg")  # kopya istenmişse yine yazılır
        self.assertTrue(copy.is_file())
        self.assertEqual(src.read_bytes(), before)

    def test_overwrite_through_another_spelling_of_the_path(self) -> None:
        deep = self.dir / "derin.PNG"
        Image.fromarray((np.arange(64 * 64, dtype=np.uint16) * 16).reshape(64, 64)).save(deep, format="PNG")
        before = deep.read_bytes()
        other = self.dir / "alt" / ".." / "derin.PNG"
        (self.dir / "alt").mkdir()
        with self.assertRaises(ValueError):
            image_edit.adjust_and_save(deep, EDIT, other)
        if os.name == "nt":
            with self.assertRaises(ValueError):
                image_edit.adjust_and_save(deep, EDIT, self.dir / "DERIN.png")
        self.assertEqual(deep.read_bytes(), before)

    def test_failed_write_keeps_the_original_and_leaves_no_temp_file(self) -> None:
        src = self.jpeg()
        before = src.read_bytes()
        with mock.patch.object(image_edit.time, "sleep", lambda _s: None):
            with mock.patch.object(image_edit.os, "replace", side_effect=PermissionError(13, "kilitli")):
                with self.assertRaises(PermissionError):
                    image_edit.adjust_and_save(src, EDIT, src)
                with self.assertRaises(PermissionError):
                    image_edit.adjust_and_save(src, EDIT, self.dir / "kopya.jpg")
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(self.names(), ["foto.jpg"])

    def test_unsupported_destination_format_is_rejected(self) -> None:
        src = self.jpeg()
        for name in ("kopya.heic", "kopya.gif", "kopya"):
            with self.assertRaises(ValueError):
                image_edit.adjust_and_save(src, EDIT, self.dir / name)
        self.assertEqual(self.names(), ["foto.jpg"])

    def test_oversized_exif_does_not_block_a_jpeg_copy(self) -> None:
        src = self.dir / "buyuk.png"  # PNG'nin eXIf'i 64 KB'ı aşabilir; JPEG'inki aşamaz
        Image.fromarray(photo()).save(src, exif=make_exif(maker_note=70_000))
        dest = self.dir / "buyuk.jpg"
        image_edit.adjust_and_save(src, EDIT, dest)
        with Image.open(dest) as im:
            self.assertEqual(im.size, (180, 120))


class LosslessSaveTest(_TempDirCase):
    FULL = Adjust(exposure=20, contrast=-15, highlights=-40, shadows=30, saturation=25, temperature=10, sharpness=40,
                  straighten=4.0, rotation=90, crop=(0.1, 0.05, 0.9, 0.95))

    def test_saved_png_equals_apply_exactly(self) -> None:
        source_pixels = photo()
        src = self.png(array=source_pixels)
        before = src.read_bytes()
        for index, adj in enumerate((EDIT, self.FULL, Adjust(rotation=180), Adjust(saturation=-100), Adjust())):
            dest = self.dir / f"kopya{index}.png"
            image_edit.adjust_and_save(src, adj, dest)
            self.assertTrue(np.array_equal(pixels(dest), adjust.apply(source_pixels, adj)), adj)
        self.assertEqual(src.read_bytes(), before)

    def test_overwriting_a_png_is_exact_too(self) -> None:
        source_pixels = photo()
        src = self.png(array=source_pixels, exif=make_exif(), icc_profile=srgb_icc())
        image_edit.adjust_and_save(src, self.FULL, src)
        self.assertTrue(np.array_equal(pixels(src), adjust.apply(source_pixels, self.FULL)))
        self.assertEqual(self.names(), ["resim.png"])
        with Image.open(src) as im:
            exif = im.getexif()
            self.assertEqual((exif[0x010F], exif[0x0112]), (MAKE, 1))
            self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN)
            self.assertTrue(exif.get_ifd(0x8825))
            self.assertEqual(im.info.get("icc_profile"), srgb_icc())

    def test_png_alpha_is_kept(self) -> None:
        alpha = np.tile(np.linspace(0, 255, 180).astype(np.uint8), (120, 1))
        rgba = np.dstack([photo(), alpha])
        src = self.png("saydam.png", rgba)
        dest = image_edit.edited_copy_path(src, True, label="düzenlenmiş")
        self.assertEqual(dest.suffix, ".png")
        image_edit.adjust_and_save(src, EDIT, dest)
        saved = pixels(dest)
        self.assertEqual(saved.shape, (120, 180, 4))
        self.assertTrue(np.array_equal(saved[..., 3], alpha), "ton ayarı saydamlığa dokunmaz")
        self.assertTrue(np.array_equal(saved, adjust.apply(rgba, EDIT)))
        turned = self.dir / "saydam-90.png"
        image_edit.adjust_and_save(src, Adjust(rotation=90), turned)
        self.assertTrue(np.array_equal(pixels(turned), np.rot90(rgba, -1)))

    def test_palette_and_grey_sources_are_edited_as_rgb(self) -> None:
        palette = self.dir / "palet.png"
        Image.fromarray(photo()).quantize(32).save(palette)
        with Image.open(palette) as im:
            self.assertEqual(im.mode, "P")
            shown = np.asarray(im.convert("RGB")).copy()
        dest = self.dir / "palet2.png"
        image_edit.adjust_and_save(palette, EDIT, dest)
        self.assertTrue(np.array_equal(pixels(dest), adjust.apply(shown, EDIT)))
        grey = self.dir / "gri.png"
        Image.fromarray(photo()).convert("L").save(grey)
        with Image.open(grey) as im:
            shown = np.asarray(im.convert("RGB")).copy()
        image_edit.adjust_and_save(grey, Adjust(temperature=40), grey)
        self.assertTrue(np.array_equal(pixels(grey), adjust.apply(shown, Adjust(temperature=40))))

    def test_webp_tiff_and_bmp_destinations_are_lossless(self) -> None:
        source_pixels = photo()
        expected = adjust.apply(source_pixels, EDIT)
        for name in ("a.webp", "a.tif", "a.bmp"):
            src = self.dir / name
            if name == "a.webp":
                Image.fromarray(source_pixels).save(src, lossless=True)
            else:
                Image.fromarray(source_pixels).save(src)
            self.assertTrue(image_edit.can_overwrite_edit(src))
            image_edit.adjust_and_save(src, EDIT, src)
            self.assertTrue(np.array_equal(pixels(src), expected), name)
        tiff = self.dir / "exifli.tif"
        exif = make_exif(orientation=6)
        exif[0x8769] = exif[0x8825] = 0  # Pillow'un TIFF yazıcısı alt dizinleri yalnızca üst düzeyde anahtarı varsa yazar
        Image.fromarray(source_pixels).save(tiff, exif=exif)
        with Image.open(tiff) as im:
            self.assertEqual(im.getexif().get_ifd(0x8769)[0x9003], TAKEN, "ölçüt dosyasında alt dizin var")
        dest = self.dir / "exifli (düzenlenmiş).tif"
        image_edit.adjust_and_save(tiff, EDIT, dest)
        with Image.open(dest) as im:
            self.assertEqual(im.size, (120, 180), "TIFF'in yön etiketi de piksellere işlenir")
            exif = im.getexif()
            self.assertEqual(exif[0x010F], MAKE)
            self.assertEqual(exif.get(0x0112, 1), 1)
            self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN)
            self.assertEqual(exif.get_ifd(0x8769)[0xA002], 120)
            self.assertEqual(tuple(float(v) for v in exif.get_ifd(0x8825)[2]), GPS_LAT)
            self.assertTrue(np.array_equal(np.asarray(im), adjust.apply(np.rot90(source_pixels, -1), EDIT)))

    def test_alpha_to_a_jpeg_destination_is_flattened_on_white(self) -> None:
        rgba = np.zeros((40, 60, 4), dtype=np.uint8)
        rgba[:, 30:] = (200, 30, 30, 255)
        src = self.png("kart.png", rgba)
        dest = self.dir / "kart.jpg"
        image_edit.adjust_and_save(src, Adjust(), dest)
        saved = pixels(dest).astype(int)
        self.assertTrue(np.all(saved[:, :25] > 240), "saydam bölge beyaz (siyah değil)")
        self.assertTrue(saved[:, 35:, 0].mean() > 180)


class ColourProfileTest(_TempDirCase):
    def test_tagged_image_is_edited_in_its_own_colour_space(self) -> None:
        from app.core.image_loader import load_pil

        icc = wide_gamut_icc()
        source_pixels = photo()
        src = self.png("genis.png", source_pixels, icc_profile=icc)
        converted = np.asarray(load_pil(src))
        self.assertGreater(float(np.abs(converted.astype(int) - source_pixels).mean()), 1.0, "profil gerçekten etkili")
        dest = self.dir / "genis (düzenlenmiş).png"
        image_edit.adjust_and_save(src, EDIT, dest)
        with Image.open(dest) as im:
            self.assertEqual(im.info.get("icc_profile"), icc, "profil aynen korunur")
            self.assertTrue(np.array_equal(np.asarray(im), adjust.apply(source_pixels, EDIT)), "pikseller çevrilmedi")
        jpeg = self.dir / "genis.jpg"
        image_edit.adjust_and_save(src, Adjust(), jpeg)
        with Image.open(jpeg) as im:
            self.assertEqual(im.info.get("icc_profile"), icc)
            saved = np.asarray(im).astype(int)
        # JPEG gürültüsü ~3 düzey; sRGB'ye çevrilmiş olsaydı fark ~11 düzey olurdu.
        self.assertLess(float(np.abs(saved - source_pixels).mean()), 5.0)
        self.assertGreater(float(np.abs(saved - converted).mean()), 8.0)

    def test_load_edit_source_reports_metadata(self) -> None:
        icc = srgb_icc()
        src = self.jpeg(orientation=6, icc_profile=icc)
        img, meta = image_edit.load_edit_source(src)
        self.assertEqual((img.mode, img.size), ("RGB", (120, 180)))
        self.assertEqual(meta["icc_profile"], icc)
        self.assertEqual(meta["exif"][0x010F], MAKE)
        self.assertNotIn(0x0112, meta["exif"], "yön piksellere işlendi")
        nothing, only_meta = image_edit.load_edit_source(src, pixels=False)
        self.assertIsNone(nothing)
        self.assertEqual(only_meta["exif"][0x010F], MAKE)
        self.assertNotIn("icc_profile", only_meta)
        plain = self.png()
        img, meta = image_edit.load_edit_source(plain)
        self.assertEqual(meta, {})
        self.assertEqual(img.mode, "RGB")

    def test_stale_xmp_is_cleaned_or_dropped(self) -> None:
        keep = b'<x:xmpmeta><rdf:Description tiff:Orientation="6" xmp:Rating="5"/></x:xmpmeta>'
        self.assertEqual(image_edit._clean_xmp(keep), b'<x:xmpmeta><rdf:Description  xmp:Rating="5"/></x:xmpmeta>')
        self.assertIsNone(image_edit._clean_xmp(b'<x GCamera:MotionPhoto="1"/>'))
        self.assertIsNone(image_edit._clean_xmp(b"<x><hdrgm:Version>1.0</hdrgm:Version></x>"))
        self.assertIsNone(image_edit._clean_xmp(None))
        src = self.dir / "puanli.jpg"
        Image.fromarray(photo()).save(src, xmp=keep, exif=make_exif())
        dest = self.dir / "puanli2.jpg"
        image_edit.adjust_and_save(src, EDIT, dest)
        with Image.open(dest) as im:
            self.assertIn(b'xmp:Rating="5"', im.info.get("xmp", b""))
            self.assertNotIn(b"tiff:Orientation", im.info.get("xmp", b""))


class HeicSourceTest(_TempDirCase):
    def _heic(self, array: np.ndarray, name: str = "telefon.heic") -> pathlib.Path:
        import app.core.image_loader  # noqa: F401 — HEIF açıcıyı kaydeder

        path = self.dir / name
        try:
            Image.fromarray(array).save(path, format="HEIF", quality=95, exif=make_exif().tobytes())
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"HEIF kodlayıcı yok: {exc}")
        return path

    def test_heic_goes_to_a_jpeg_copy_with_its_exif(self) -> None:
        src = self._heic(photo())
        before = src.read_bytes()
        self.assertFalse(image_edit.can_overwrite_edit(src))
        with self.assertRaises(ValueError):
            image_edit.adjust_and_save(src, EDIT, src)
        dest = image_edit.edited_copy_path(src, False, label="düzenlenmiş")
        self.assertEqual(dest.name, "telefon (düzenlenmiş).jpg")
        image_edit.adjust_and_save(src, EDIT, dest)
        self.assertEqual(src.read_bytes(), before)
        from app.core.image_loader import load_pil

        expected = adjust.apply(np.asarray(load_pil(src)), EDIT)
        with Image.open(dest) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (180, 120)))
            exif = im.getexif()
            self.assertEqual(exif[0x010F], MAKE)
            self.assertEqual(exif.get(0x0112, 1), 1)
            self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN)
            self.assertTrue(exif.get_ifd(0x8825))
            self.assertLess(float(np.abs(np.asarray(im).astype(int) - expected).mean()), 2.5)

    def test_heic_exif_is_read_in_a_process_that_never_imported_the_loader(self) -> None:
        """HEIF açıcı `image_loader` içe aktarılınca kaydolur. Kayıt, onu daha önce kimse yüklememişken de EXIF'i bulmalı
        (yoksa HEIC'ten kaydedilen JPEG çekim tarihini ve konumunu sessizce yitirirdi)."""
        import subprocess

        src = self._heic(photo())
        dest = self.dir / "taze.jpg"
        code = (
            "import sys, pathlib\n"
            "from PIL import Image\n"
            "from app.core import image_edit\n"
            "from app.core.adjust import Adjust\n"
            "src, dest = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
            "assert 'app.core.image_loader' not in sys.modules\n"
            "_none, meta = image_edit.load_edit_source(src, pixels=False)\n"
            "print(meta['exif'][0x010F])\n"
            "image_edit.adjust_and_save(src, Adjust(exposure=10), dest)\n"
            "with Image.open(dest) as im:\n"
            "    print(im.getexif()[0x010F], im.getexif().get_ifd(0x8769)[0x9003])\n"
        )
        out = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", code, str(src), str(dest)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(out.stdout.split("\n")[:2], [MAKE, f"{MAKE} {TAKEN}"], out.stderr)

    def test_heic_with_alpha_goes_to_png(self) -> None:
        rgba = np.dstack([photo(), np.full((120, 180), 255, np.uint8)])
        rgba[:40, :60, 3] = 0
        src = self._heic(rgba, "saydam.heic")
        dest = image_edit.edited_copy_path(src, True, label="düzenlenmiş")
        self.assertEqual(dest.suffix, ".png")
        image_edit.adjust_and_save(src, EDIT, dest)
        with Image.open(dest) as im:
            self.assertEqual((im.format, im.mode, im.size), ("PNG", "RGBA", (180, 120)))
            alpha = np.asarray(im)[..., 3]
        self.assertTrue(alpha[:30, :50].max() < 30 and alpha[60:, 80:].min() > 225)


class SourceCheckTest(unittest.TestCase):
    def test_new_code_keeps_numpy_lazy_in_image_edit(self) -> None:
        import subprocess

        code = "import sys; import app.core.image_edit; print(int('numpy' in sys.modules), int('cv2' in sys.modules))"
        out = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=120
        )
        self.assertEqual(out.stdout.split(), ["0", "0"], out.stderr)

    def test_helpers_build_valid_profiles(self) -> None:
        from PIL import ImageCms

        profile = ImageCms.ImageCmsProfile(io.BytesIO(wide_gamut_icc()))
        self.assertEqual(profile.profile.xcolor_space.strip(), "RGB")


if __name__ == "__main__":
    unittest.main()
