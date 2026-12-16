"""Dışa aktarma çekirdeği (app/core/export.py): JPEG / PNG / WebP / AVIF, yeniden boyutlandırma, boyut sınırı, konum silme.

Kurallar:

* dört biçim de istenen boyutta, gerçekten o biçimde yazılır; uzun kenar asla büyütülmez,
* boyut sınırı: önce kalite düşer (30'un altına inmez), yetmezse boyut küçülür; `fits` yalnızca olanaksızsa False,
* tahmin hiçbir şey yazmaz ve bayt sayısı sonradan yazılan dosyanınkiyle aynıdır,
* EXIF korunur (yön piksellere işlenir, etiket 1 olur), ICC korunur; "konumu sil" GPS dizinini ve konum taşıyabilen
  diğer blokları (TIFF'in XMP / IPTC / Photoshop etiketleri, üretici notu) kaldırır,
* saydamlık (alfa kanalı, PNG renk anahtarı, alfa maskeli BMP) PNG / WebP / AVIF'te korunur, JPEG'de beyaza oturur,
* `require_fit` ile sınır tutturulamıyorsa hiçbir dosya yazılmaz,
* kaynak dosyaya asla yazılmaz.

Qt penceresi gerekmez; bütün dosyalar geçici klasöre yazılır.

Çalıştırma (proje kökünden):  python -m unittest tests.test_export -v
"""

from __future__ import annotations

import dataclasses
import io
import functools
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from app.core import export, image_edit  # noqa: E402
from app.core.export import FORMATS, ExportOptions, ExportResult  # noqa: E402

MAKE, TAKEN = "LuminaCam", "2026:12:01 10:11:12"
PIL_FORMAT = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF"}
LOSSY = ("jpeg", "webp", "avif")


def photo(height: int = 200, width: int = 300, seed: int = 5, noise: float = 6.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    rgb = np.stack([xx / width * 230, yy / height * 230, (xx + yy) / (width + height) * 230], axis=2)
    return np.clip(rgb + rng.normal(0.0, noise, rgb.shape) + 10, 0, 255).astype(np.uint8)


def make_exif(orientation: int = 1, maker_note: int = 0) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010F] = MAKE
    exif[0x0112] = orientation
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = TAKEN
    sub[0xA002] = 300
    sub[0xA003] = 200
    if maker_note:
        sub[0x927C] = b"M" * maker_note
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    gps[2] = (39.0, 55.0, 30.0)
    gps[3] = "E"
    gps[4] = (32.0, 51.0, 0.0)
    return exif


@functools.lru_cache(maxsize=1)
def srgb_icc() -> bytes:
    """Tek bir sRGB profili: createProfile başlığa o anın zamanını yazar; her çağrıda yeni profil üretilirse saniye
    sınırına denk gelen testte gömülü profil ile karşılaştırılan profil farklı çıkıyordu."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


class _TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)
        self.out = self.dir / "cikti"
        self.out.mkdir()

    def source(self, name: str = "foto.jpg", array: np.ndarray | None = None, **save) -> pathlib.Path:
        path = self.dir / name
        if path.suffix == ".jpg":
            save.setdefault("quality", 95)
        Image.fromarray(photo() if array is None else array).save(path, **save)
        return path

    def names(self, folder: pathlib.Path | None = None) -> list[str]:
        return sorted(p.name for p in (folder or self.out).iterdir())


class OptionsTest(unittest.TestCase):
    def test_contract_shapes(self) -> None:
        self.assertEqual(FORMATS, {"jpeg": ".jpg", "png": ".png", "webp": ".webp", "avif": ".avif"})
        opts = ExportOptions()
        self.assertEqual(
            (opts.fmt, opts.long_edge, opts.percent, opts.quality, opts.strip_location, opts.max_bytes),
            ("jpeg", None, None, 85, False, None),
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            opts.quality = 10  # type: ignore[misc]
        self.assertEqual(
            [f.name for f in dataclasses.fields(ExportResult)], ["path", "width", "height", "size_bytes", "quality", "fits"]
        )
        self.assertEqual(export.MIN_QUALITY, 30)
        self.assertNotIn("PyQt", (ROOT / "app" / "core" / "export.py").read_text(encoding="utf-8"))

    def test_target_size_never_upscales(self) -> None:
        self.assertEqual(export.target_size(4000, 3000, ExportOptions()), (4000, 3000))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(long_edge=2000)), (2000, 1500))
        self.assertEqual(export.target_size(3000, 4000, ExportOptions(long_edge=2000)), (1500, 2000))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(long_edge=4000)), (4000, 3000))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(long_edge=9000)), (4000, 3000), "büyütmez")
        self.assertEqual(export.target_size(1000, 1000, ExportOptions(long_edge=333)), (333, 333))
        self.assertEqual(export.target_size(4000, 10, ExportOptions(long_edge=100)), (100, 1), "en az 1 px")
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(long_edge=0)), (1, 1))

    def test_target_size_percent(self) -> None:
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(percent=50)), (2000, 1500))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(percent=100)), (4000, 3000))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(percent=250)), (4000, 3000), "100'e sıkışır")
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(percent=0)), (40, 30), "1'e sıkışır")
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(percent=33)), (1320, 990))
        self.assertEqual(export.target_size(4000, 3000, ExportOptions(long_edge=1000, percent=50)), (1000, 750), "uzun kenar önceliklidir")

    def test_target_size_respects_format_limits(self) -> None:
        self.assertEqual(export.target_size(20000, 10000, ExportOptions(fmt="webp")), (16383, 8192))
        self.assertEqual(export.target_size(20000, 10000, ExportOptions(fmt="jpeg")), (20000, 10000))
        self.assertEqual(export.target_size(20000, 10000, ExportOptions(fmt="png")), (20000, 10000))

    def test_unknown_format_is_rejected(self) -> None:
        for bad in ("gif", "", "tiff"):
            with self.assertRaises(ValueError):
                export.target_size(10, 10, ExportOptions(fmt=bad))
            with self.assertRaises(ValueError):
                export.encode(Image.new("RGB", (4, 4)), ExportOptions(fmt=bad))
        self.assertEqual(export.target_size(10, 10, ExportOptions(fmt="JPG")), (10, 10), "yaygın yazımlar kabul edilir")


class DefaultPathTest(_TempDirCase):
    def test_never_the_source_and_never_an_existing_file(self) -> None:
        src = self.source("Tatil 01.jpg")
        same_folder = export.default_export_path(src, self.dir, ExportOptions(fmt="jpeg"))
        self.assertEqual(same_folder, self.dir / "Tatil 01 2.jpg")
        self.assertEqual(export.default_export_path(src, self.dir, ExportOptions(fmt="webp")), self.dir / "Tatil 01.webp")
        first = export.default_export_path(src, self.out, ExportOptions(fmt="jpeg"))
        self.assertEqual(first, self.out / "Tatil 01.jpg")
        first.write_bytes(b"x")
        second = export.default_export_path(src, self.out, ExportOptions(fmt="jpeg"))
        self.assertEqual(second, self.out / "Tatil 01 2.jpg")
        second.write_bytes(b"x")
        self.assertEqual(export.default_export_path(src, self.out, ExportOptions(fmt="jpeg")).name, "Tatil 01 3.jpg")
        for fmt, suffix in FORMATS.items():
            path = export.default_export_path(src, self.out, ExportOptions(fmt=fmt))
            self.assertEqual((path.suffix, path.parent), (suffix, self.out))
            self.assertFalse(path.exists())

    def test_a_source_that_is_not_on_disk_is_still_avoided(self) -> None:
        ghost = self.dir / "yok.jpg"
        self.assertEqual(export.default_export_path(ghost, self.dir, ExportOptions(fmt="jpeg")), self.dir / "yok 2.jpg")
        upper = self.dir / "YOK.JPG"
        expected = "YOK 2.jpg" if os.name == "nt" else "YOK.jpg"
        self.assertEqual(export.default_export_path(upper, self.dir, ExportOptions(fmt="jpeg")).name, expected)


class RoundTripTest(_TempDirCase):
    def test_all_formats_round_trip_at_the_requested_size(self) -> None:
        src = self.source()
        before = src.read_bytes()
        for fmt in FORMATS:
            opts = ExportOptions(fmt=fmt, long_edge=120)
            dest = export.default_export_path(src, self.out, opts)
            result = export.export_image(src, dest, opts)
            self.assertEqual(result, ExportResult(dest, 120, 80, dest.stat().st_size, 85, True), fmt)
            with Image.open(dest) as im:
                im.load()
                self.assertEqual((im.format, im.size), (PIL_FORMAT[fmt], (120, 80)), fmt)
                small = np.asarray(Image.fromarray(photo()).resize((120, 80), Image.Resampling.LANCZOS)).astype(int)
                self.assertLess(float(np.abs(np.asarray(im.convert("RGB")).astype(int) - small).mean()), 6.0, fmt)
        self.assertEqual(self.names(), ["foto.avif", "foto.jpg", "foto.png", "foto.webp"], "geçici dosya kalmaz")
        self.assertEqual(src.read_bytes(), before)

    def test_long_edge_never_upscales_and_percent_scales(self) -> None:
        src = self.source()
        for fmt in FORMATS:
            big = export.export_image(src, self.out / f"buyuk{FORMATS[fmt]}", ExportOptions(fmt=fmt, long_edge=5000))
            self.assertEqual((big.width, big.height), (300, 200), fmt)
            with Image.open(big.path) as im:
                self.assertEqual(im.size, (300, 200))
            half = export.export_image(src, self.out / f"yarim{FORMATS[fmt]}", ExportOptions(fmt=fmt, percent=50))
            self.assertEqual((half.width, half.height), (150, 100), fmt)
            with Image.open(half.path) as im:
                self.assertEqual(im.size, (150, 100))
        tall = self.source("dik.png", photo(300, 200))
        result = export.export_image(tall, self.out / "dik.jpg", ExportOptions(long_edge=150))
        self.assertEqual((result.width, result.height), (100, 150))

    def test_estimate_writes_nothing_and_predicts_the_file_size(self) -> None:
        src = self.source(exif=make_exif(), icc_profile=srgb_icc())
        listing = self.names(self.dir)
        cases = [ExportOptions(fmt=fmt, long_edge=160, quality=70) for fmt in FORMATS]
        cases += [ExportOptions(fmt=fmt, max_bytes=6000, strip_location=True) for fmt in FORMATS]
        cases += [ExportOptions(fmt="jpeg", percent=40, quality=55), ExportOptions(fmt="png")]
        estimates = [export.estimate(src, opts) for opts in cases]
        self.assertEqual(self.names(self.dir), listing, "tahmin hiçbir dosya yazmaz")
        self.assertEqual(self.names(), [])
        for index, (opts, guess) in enumerate(zip(cases, estimates)):
            self.assertIsNone(guess.path)
            dest = self.out / f"{index}{FORMATS[opts.fmt]}"
            written = export.export_image(src, dest, opts)
            self.assertEqual(dest.stat().st_size, guess.size_bytes, opts)
            self.assertEqual(dataclasses.replace(written, path=None), guess, opts)

    def test_png_ignores_quality_and_jpeg_obeys_it(self) -> None:
        image = Image.fromarray(photo())
        low = export.encode(image, ExportOptions(fmt="png", quality=5))
        high = export.encode(image, ExportOptions(fmt="png", quality=100))
        self.assertEqual(low[0], high[0])
        self.assertEqual((low[3], high[3]), (5, 100))
        with Image.open(io.BytesIO(low[0])) as im:
            self.assertTrue(np.array_equal(np.asarray(im), photo()), "PNG kayıpsız")
        sizes = [len(export.encode(image, ExportOptions(fmt="jpeg", quality=q))[0]) for q in (30, 60, 85, 95)]
        self.assertEqual(sizes, sorted(sizes))
        self.assertLess(sizes[0] * 2, sizes[-1])

    def test_jpeg_settings_match_save_pil(self) -> None:
        """Verilen kalite, optimize=True, 4:4:4 (image_edit._save_pil ile aynı alt örnekleme kararı)."""
        from PIL import JpegImagePlugin

        image = Image.fromarray(photo())
        for quality in (40, 85, 95):
            data, width, height, used = export.encode(image, ExportOptions(fmt="jpeg", quality=quality))
            reference = io.BytesIO()
            image.save(reference, format="JPEG", quality=quality, optimize=True, subsampling=0)
            self.assertEqual(data, reference.getvalue(), quality)
            self.assertEqual((width, height, used), (300, 200, quality))
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual(JpegImagePlugin.get_sampling(im), 0)
        via_save_pil = self.dir / "olcut.jpg"
        image_edit._save_pil(image, via_save_pil)
        with Image.open(via_save_pil) as im:
            self.assertEqual(JpegImagePlugin.get_sampling(im), 0)

    def test_quality_is_clamped(self) -> None:
        image = Image.fromarray(photo(40, 60))
        self.assertEqual(export.encode(image, ExportOptions(quality=0))[3], 1)
        self.assertEqual(export.encode(image, ExportOptions(quality=500))[3], 100)

    def test_avif_encoder_really_produces_avif(self) -> None:
        data, width, height, _q = export.encode(Image.fromarray(photo()), ExportOptions(fmt="avif", quality=60))
        self.assertEqual(data[4:12], b"ftypavif")
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            self.assertEqual((im.format, im.size), ("AVIF", (300, 200)))
        self.assertEqual((width, height), (300, 200))

    def test_missing_avif_encoder_is_reported_not_faked(self) -> None:
        def broken(_im, _fp, _filename):
            raise OSError("encoder yok")

        saved = Image.SAVE.get("AVIF")
        for candidates in ([], [broken]):
            with mock.patch.object(export, "_avif_handler", None), \
                    mock.patch.object(export, "_avif_candidates", lambda found=candidates: iter(found)):
                with self.assertRaises(ValueError) as caught:
                    export.encode(Image.new("RGB", (8, 8)), ExportOptions(fmt="avif"))
                self.assertEqual(str(caught.exception), export.NO_AVIF_ERROR)
        if saved is not None:
            Image.register_save("AVIF", saved)
        data = export.encode(Image.new("RGB", (8, 8)), ExportOptions(fmt="avif"))[0]
        self.assertEqual(data[4:12], b"ftypavif", "gerçek kodlayıcı yeniden bulunur")

    def test_avif_encoder_is_pinned_against_plugin_registration_order(self) -> None:
        """Pillow'un kendi AVIF yazıcısı ile pillow_avif eklentisi aynı ada kaydolur (son kaydolan kazanır) ve farklı
        boyutta dosya üretir. Tahmin ile kayıt arasında eklenti yüklense de (image_loader yükler) sonuç değişmez."""
        image = Image.fromarray(photo(noise=14.0))
        opts = ExportOptions(fmt="avif", quality=70)
        first = export.encode(image, opts)[0]
        pinned = export._avif_handler
        self.assertIsNotNone(pinned)

        def other(_im, fp, _filename):
            fp.write(b"baska kodlayici")

        Image.register_save("AVIF", other)  # araya başka bir kaydedici girdi
        try:
            self.assertEqual(export.encode(image, opts)[0], first)
            self.assertIs(Image.SAVE["AVIF"], pinned)
            import app.core.image_loader  # noqa: F401 — pillow_avif'i yükler

            self.assertEqual(export.encode(image, opts)[0], first)
        finally:
            Image.register_save("AVIF", pinned)


class MaxBytesTest(_TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.image = Image.fromarray(photo(noise=14.0))

    def test_a_generous_limit_changes_nothing(self) -> None:
        for fmt in FORMATS:
            free = export.encode(self.image, ExportOptions(fmt=fmt, quality=80))
            limited = export.encode(self.image, ExportOptions(fmt=fmt, quality=80, max_bytes=len(free[0])))
            self.assertEqual(limited, free, fmt)

    def test_quality_drops_first_and_only_as_far_as_needed(self) -> None:
        for fmt in LOSSY:
            start = len(export.encode(self.image, ExportOptions(fmt=fmt, quality=90))[0])
            floor = len(export.encode(self.image, ExportOptions(fmt=fmt, quality=30))[0])
            limit = (start + floor) // 2
            data, width, height, quality = export.encode(self.image, ExportOptions(fmt=fmt, quality=90, max_bytes=limit))
            self.assertLessEqual(len(data), limit, fmt)
            self.assertEqual((width, height), (300, 200), f"{fmt}: boyut küçülmez")
            self.assertTrue(30 <= quality < 90, (fmt, quality))
            above = len(export.encode(self.image, ExportOptions(fmt=fmt, quality=quality + 1))[0])
            self.assertGreater(above, limit, f"{fmt}: sığan en yüksek kalite seçildi")
            exact, w30, h30, q30 = export.encode(self.image, ExportOptions(fmt=fmt, quality=90, max_bytes=floor))
            self.assertEqual((len(exact), (w30, h30)), (floor, (300, 200)), f"{fmt}: kalite 30 tam sığıyorsa boyut aynı kalır")
            self.assertGreaterEqual(q30, 30, f"{fmt}: 30'un altına inilmez (aynı boyutu veren daha yüksek kalite olabilir)")

    def test_dimensions_shrink_only_when_quality_30_is_too_big(self) -> None:
        big = Image.fromarray(photo(400, 600, noise=14.0))
        for fmt in LOSSY:
            floor = len(export.encode(big, ExportOptions(fmt=fmt, quality=30))[0])
            limit = floor // 2
            data, width, height, quality = export.encode(big, ExportOptions(fmt=fmt, quality=90, max_bytes=limit))
            self.assertLessEqual(len(data), limit, fmt)
            self.assertEqual(quality, 30, fmt)
            self.assertTrue(width < 600 and height < 400, fmt)
            self.assertLessEqual(abs(width * 400 - height * 600), 600, f"{fmt}: en-boy oranı korunur")
            self.assertGreater(len(data), limit * 0.6, f"{fmt}: sınırın altında gereksiz küçülmez")
            with Image.open(io.BytesIO(data)) as im:
                self.assertEqual(im.size, (width, height))

    def test_png_shrinks_dimensions_directly(self) -> None:
        full = len(export.encode(self.image, ExportOptions(fmt="png"))[0])
        limit = full // 4
        data, width, height, quality = export.encode(self.image, ExportOptions(fmt="png", quality=77, max_bytes=limit))
        self.assertLessEqual(len(data), limit)
        self.assertEqual(quality, 77, "PNG'de kalite yok: verilen değer aynen döner")
        self.assertTrue(width < 300 and height < 200)
        self.assertGreater(len(data), limit * 0.6)

    def test_a_low_user_quality_is_never_raised_or_lowered(self) -> None:
        start = len(export.encode(self.image, ExportOptions(quality=20))[0])
        data, width, height, quality = export.encode(self.image, ExportOptions(quality=20, max_bytes=start // 2))
        self.assertEqual(quality, 20)
        self.assertLessEqual(len(data), start // 2)
        self.assertLess(width, 300)

    def test_impossible_limit_reports_fits_false(self) -> None:
        src = self.source("gurultu.png", photo(noise=14.0))
        for fmt in FORMATS:
            result = export.estimate(src, ExportOptions(fmt=fmt, max_bytes=40))
            self.assertFalse(result.fits, fmt)
            self.assertGreater(result.size_bytes, 40)
            self.assertEqual((result.width, result.height), (64, 43), f"{fmt}: izin verilen en küçük sonuç")
            roomy = 20_000 if fmt == "png" else 4000
            possible = export.estimate(src, ExportOptions(fmt=fmt, max_bytes=roomy))
            self.assertTrue(possible.fits, fmt)
            self.assertLessEqual(possible.size_bytes, roomy)
            self.assertTrue(export.estimate(src, ExportOptions(fmt=fmt)).fits, "sınır yoksa her zaman True")
        dest = self.out / "sigmaz.jpg"
        written = export.export_image(src, dest, ExportOptions(max_bytes=40))
        self.assertEqual((written.fits, written.size_bytes), (False, dest.stat().st_size))

    def test_the_long_edge_is_never_shrunk_below_the_floor(self) -> None:
        """Hata (1.2.0 öncesi deneme): 100 baytlık sınır 1x1'lik PNG ile "tutturuluyordu". Pul kadar çıktı sığmış sayılmaz;
        uzun kenar `MIN_FIT_EDGE` altına inmez. İstenen boyut zaten daha küçükse o boyut korunur (büyütülmez)."""
        self.assertEqual(export.MIN_FIT_EDGE, 64)
        flat = self.source("duz.png", np.full((600, 900, 3), 128, np.uint8))
        tiny = len(export.encode(Image.new("RGB", (1, 1), (128, 128, 128)), ExportOptions(fmt="png"))[0])
        guess = export.estimate(flat, ExportOptions(fmt="png", max_bytes=tiny + 4))
        self.assertEqual((guess.fits, guess.width, guess.height), (False, 64, 43), "1x1 sığardı ama kabul edilmez")
        with self.assertRaises(ValueError):
            export.export_image(flat, self.out / "pul.png", ExportOptions(fmt="png", max_bytes=tiny + 4), require_fit=True)
        self.assertEqual(self.names(), [])
        small = export.estimate(flat, ExportOptions(fmt="png", long_edge=40, max_bytes=tiny + 4))
        self.assertEqual((small.fits, small.width, small.height), (False, 40, 27), "istenen 40 px: ne büyür ne küçülür")
        fine = export.estimate(flat, ExportOptions(fmt="png", long_edge=40, max_bytes=5000))
        self.assertEqual((fine.fits, fine.width, fine.height), (True, 40, 27))

    def test_require_fit_writes_nothing_when_the_limit_is_impossible(self) -> None:
        """`require_fit=True`: sınır tutmuyorsa ValueError(LIMIT_ERROR); geride küçücük bir dosya da geçici dosya da kalmaz."""
        src = self.source("gurultu.png", photo(noise=14.0))
        before = src.read_bytes()
        for fmt in FORMATS:
            opts = ExportOptions(fmt=fmt, max_bytes=40)
            dest = self.out / f"sigmaz{FORMATS[fmt]}"
            for image in (None, Image.fromarray(photo(60, 90, seed=3, noise=14.0))):
                with self.assertRaises(ValueError) as caught:
                    export.export_image(src, dest, opts, image, require_fit=True)
                self.assertEqual(str(caught.exception), export.LIMIT_ERROR, fmt)
                self.assertEqual(self.names(), [], f"{fmt}: hedef klasör boş kaldı")
            guess = export.estimate(src, opts)
            self.assertEqual((guess.fits, guess.path, (guess.width, guess.height)), (False, None, (64, 43)), f"{fmt}: tahmin yine bildirir")
            self.assertGreater(guess.size_bytes, 40)
        self.assertEqual(self.names(self.dir), ["cikti", "gurultu.png"])
        self.assertEqual(src.read_bytes(), before)

    def test_require_fit_leaves_an_existing_destination_alone(self) -> None:
        src = self.source("gurultu.png", photo(noise=14.0))
        dest = self.out / "eski.jpg"
        dest.write_bytes(b"onceki dosya")
        with self.assertRaises(ValueError) as caught:
            export.export_image(src, dest, ExportOptions(max_bytes=40), require_fit=True)
        self.assertEqual(str(caught.exception), export.LIMIT_ERROR)
        self.assertEqual(dest.read_bytes(), b"onceki dosya")
        self.assertEqual(self.names(), ["eski.jpg"])

    def test_require_fit_does_not_get_in_the_way_when_it_fits(self) -> None:
        src = self.source("gurultu.png", photo(noise=14.0))
        for fmt in FORMATS:
            for limit in (None, 0, 20_000 if fmt == "png" else 4000):
                opts = ExportOptions(fmt=fmt, max_bytes=limit)
                dest = self.out / f"{fmt}-{limit}{FORMATS[fmt]}"
                strict = export.export_image(src, dest, opts, require_fit=True)
                self.assertTrue(strict.fits, (fmt, limit))
                if limit:
                    self.assertLessEqual(dest.stat().st_size, limit)
                loose = export.export_image(src, self.out / f"serbest{FORMATS[fmt]}", opts)
                self.assertEqual(dataclasses.replace(strict, path=None), dataclasses.replace(loose, path=None), (fmt, limit))
        with self.assertRaises(ValueError) as caught:  # kaynak denetimi sınır denetiminden önce gelir
            export.export_image(src, src, ExportOptions(max_bytes=40), require_fit=True)
        self.assertEqual(str(caught.exception), export.SAME_FILE_ERROR)

    def test_limit_is_honoured_on_a_file_with_metadata(self) -> None:
        src = self.source("dolu.jpg", photo(noise=14.0), exif=make_exif(), icc_profile=srgb_icc())
        for fmt in FORMATS:
            for limit in (30_000, 20_000) if fmt == "png" else (30_000, 9_000, 3_000):
                opts = ExportOptions(fmt=fmt, quality=90, max_bytes=limit)
                dest = self.out / f"{fmt}-{limit}{FORMATS[fmt]}"
                result = export.export_image(src, dest, opts)
                self.assertTrue(result.fits, (fmt, limit))
                self.assertLessEqual(dest.stat().st_size, limit, (fmt, limit))
                self.assertEqual(result.size_bytes, dest.stat().st_size)
                with Image.open(dest) as im:
                    self.assertEqual(im.size, (result.width, result.height))

    def test_bulky_maker_note_gives_way_to_the_picture(self) -> None:
        src = self.source("uretici.jpg", photo(noise=14.0), exif=make_exif(maker_note=30_000))
        roomy = export.export_image(src, self.out / "bol.jpg", ExportOptions())
        with Image.open(roomy.path) as im:
            self.assertEqual(len(im.getexif().get_ifd(0x8769)[0x927C]), 30_000, "sınır yokken üretici notu korunur")
        tight = export.export_image(src, self.out / "dar.jpg", ExportOptions(max_bytes=50_000))
        self.assertTrue(tight.fits)
        self.assertEqual((tight.width, tight.height), (300, 200), "30 KB'lık not atılınca görüntü küçülmeden sığar")
        with Image.open(tight.path) as im:
            exif = im.getexif()
            self.assertEqual(exif[0x010F], MAKE)
            self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN)
            self.assertNotIn(0x927C, exif.get_ifd(0x8769))

    def test_exif_too_big_for_jpeg_is_trimmed(self) -> None:
        src = self.source("dev.png", exif=make_exif(maker_note=70_000))
        result = export.export_image(src, self.out / "dev.jpg", ExportOptions())
        with Image.open(result.path) as im:
            exif = im.getexif()
            self.assertEqual(exif[0x010F], MAKE)
            self.assertNotIn(0x927C, exif.get_ifd(0x8769))
        kept = export.export_image(src, self.out / "dev.webp", ExportOptions(fmt="webp"))
        with Image.open(kept.path) as im:
            self.assertEqual(len(im.getexif().get_ifd(0x8769)[0x927C]), 70_000, "sınırı olmayan biçimde korunur")


class MetadataTest(_TempDirCase):
    def _exif(self, path: pathlib.Path) -> Image.Exif:
        with Image.open(path) as im:
            exif = im.getexif()
            exif.get_ifd(0x8769)
            exif.get_ifd(0x8825)
            return exif

    def test_exif_is_kept_and_location_can_be_stripped(self) -> None:
        src = self.source(exif=make_exif())
        before = src.read_bytes()
        for fmt in FORMATS:
            kept = self._exif(export.export_image(src, self.out / f"tam{FORMATS[fmt]}", ExportOptions(fmt=fmt)).path)
            self.assertEqual(kept[0x010F], MAKE, fmt)
            self.assertEqual(kept.get_ifd(0x8769)[0x9003], TAKEN, fmt)
            self.assertEqual(tuple(float(v) for v in kept.get_ifd(0x8825)[2]), (39.0, 55.0, 30.0), fmt)
            stripped = self._exif(
                export.export_image(src, self.out / f"konumsuz{FORMATS[fmt]}", ExportOptions(fmt=fmt, strip_location=True)).path
            )
            self.assertEqual(stripped.get_ifd(0x8825), {}, f"{fmt}: GPS dizini yok")
            self.assertNotIn(0x8825, stripped, fmt)
            self.assertEqual(stripped[0x010F], MAKE, f"{fmt}: diğer EXIF alanları duruyor")
            self.assertEqual(stripped.get_ifd(0x8769)[0x9003], TAKEN, fmt)
            raw = (self.out / f"konumsuz{FORMATS[fmt]}").read_bytes()
            self.assertNotIn(b"GPS", raw, fmt)
        self.assertEqual(src.read_bytes(), before)
        self.assertTrue(self._exif(src).get_ifd(0x8825), "kaynağın konumu yerinde")

    def test_strip_location_survives_a_cached_gps_directory(self) -> None:
        """Pillow okunmuş GPS dizinini önbellekte tutar ve yazarken geri ekler: çağıranın EXIF nesnesi öyle olsa da silinir."""
        exif = make_exif()
        blob = io.BytesIO()
        Image.fromarray(photo()).save(blob, format="JPEG", exif=exif)
        with Image.open(io.BytesIO(blob.getvalue())) as im:
            loaded = im.getexif()
            self.assertTrue(loaded.get_ifd(0x8825))  # önbelleğe alındı
            for fmt in FORMATS:
                data = export.encode(im, ExportOptions(fmt=fmt, strip_location=True), exif=loaded)[0]
                with Image.open(io.BytesIO(data)) as out:
                    self.assertEqual(out.getexif().get_ifd(0x8825), {}, fmt)
                    self.assertEqual(out.getexif()[0x010F], MAKE, fmt)
            self.assertTrue(loaded.get_ifd(0x8825), "çağıranın nesnesi değişmedi")
            as_bytes = export.encode(im, ExportOptions(strip_location=True), exif=loaded.tobytes())[0]
            with Image.open(io.BytesIO(as_bytes)) as out:
                self.assertEqual(out.getexif().get_ifd(0x8825), {})

    # Konum, TIFF ailesinde (TIFF, DNG, NEF…) GPS dizininden başka yerlerde de durur: hepsi IFD0'ın içinde.
    PLACES = (b"39,55.5N", b"Ankara", b"Cankaya", b"Kizilay", b"Ulus", b"Mamak")

    def _tiff_with_location_everywhere(self) -> pathlib.Path:
        exif = make_exif(maker_note=0)
        exif[0x8769] = exif[0x8825] = 0  # Pillow'un TIFF yazıcısı alt dizinleri yalnızca üst düzeyde anahtarı varsa yazar
        exif.get_ifd(0x8769)[0x927C] = b"PanaTravel\x00City=Kizilay\x00"  # üretici notu
        exif[700] = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description exif:GPSLatitude="39,55.5N" '
                     b'exif:GPSLongitude="32,51.0E" photoshop:City="Ankara"/></x:xmpmeta>')
        exif[33723] = b"\x1c\x02\x5a\x00\x07Cankaya"  # IPTC 2:90 City
        exif[34377] = b"8BIM\x04\x04\x00\x00\x00\x00\x00\x0a\x1c\x02\x5c\x00\x04Ulus\x00"  # Photoshop IRB içinde IPTC
        exif[50740] = b"Adobe\x00MakN\x00City=Mamak\x00"  # DNGPrivateData
        path = self.dir / "konumlu.tif"
        Image.fromarray(photo(40, 60, noise=0.0)).save(path, exif=exif)
        raw = path.read_bytes()
        for place in self.PLACES:
            self.assertIn(place, raw, "ölçüt dosyasında konum gerçekten var")
        with Image.open(path) as im:
            tags = im.getexif()
            self.assertTrue({700, 33723, 34377, 50740} <= set(tags))
            self.assertTrue(tags.get_ifd(0x8825))
        return path

    def test_strip_location_cleans_a_tiff_source_for_every_format(self) -> None:
        """TIFF'te XMP paketi (700), IPTC (33723) ve Photoshop bloğu (34377) EXIF'in içinde gelir: "konumu sil" yalnızca
        GPS dizinini silseydi exif:GPSLatitude ve şehir adı çıktıda kalırdı."""
        src = self._tiff_with_location_everywhere()
        before = src.read_bytes()
        image = Image.fromarray(photo(40, 60, noise=0.0))
        for fmt in FORMATS:
            opts = ExportOptions(fmt=fmt, strip_location=True)
            dest = self.out / f"temiz{FORMATS[fmt]}"
            export.export_image(src, dest, opts)
            given = self.out / f"temiz-verilen{FORMATS[fmt]}"
            export.export_image(src, given, opts, image=image)  # düzenlenmiş görüntü verilse de EXIF kaynaktan gelir
            limited = self.out / f"temiz-sinirli{FORMATS[fmt]}"
            export.export_image(src, limited, dataclasses.replace(opts, max_bytes=200_000))
            for path in (dest, given, limited):
                raw = path.read_bytes()
                for needle in (b"GPS", b"xmpmeta", b"8BIM", *self.PLACES):
                    self.assertNotIn(needle, raw, (fmt, path.name, needle))
                exif = self._exif(path)
                self.assertEqual(exif.get_ifd(0x8825), {}, fmt)
                self.assertFalse({0x8825, 700, 33723, 34377, 50740} & set(exif), fmt)
                self.assertNotIn(0x927C, exif.get_ifd(0x8769), f"{fmt}: üretici notu konum adı taşıyabilir")
                self.assertEqual(exif[0x010F], MAKE, f"{fmt}: konumla ilgisi olmayan alanlar duruyor")
                self.assertEqual(exif.get_ifd(0x8769)[0x9003], TAKEN, fmt)
            self.assertEqual(export.estimate(src, opts).size_bytes, dest.stat().st_size, fmt)
        self.assertEqual(src.read_bytes(), before, "kaynak dosyaya dokunulmadı")

    def test_without_strip_only_the_xmp_packet_is_left_out(self) -> None:
        src = self._tiff_with_location_everywhere()
        for fmt in FORMATS:
            dest = export.export_image(src, self.out / f"tam{FORMATS[fmt]}", ExportOptions(fmt=fmt)).path
            raw = dest.read_bytes()
            self.assertNotIn(b"xmpmeta", raw, f"{fmt}: dışa aktarma XMP yazmaz (TIFF'in 700 etiketi de XMP'dir)")
            self.assertNotIn(b"39,55.5N", raw, fmt)
            exif = self._exif(dest)
            self.assertNotIn(700, exif, fmt)
            self.assertEqual(tuple(float(v) for v in exif.get_ifd(0x8825)[2]), (39.0, 55.0, 30.0), f"{fmt}: istenmedikçe GPS silinmez")
            self.assertIn(0x927C, exif.get_ifd(0x8769), fmt)
            self.assertIn(33723, exif, fmt)

    def test_strip_location_drops_the_maker_note_from_any_source(self) -> None:
        image = Image.fromarray(photo(40, 60))
        note = b"Nikon\x00LocationInfo:Ankara"
        exif = make_exif()
        exif.get_ifd(0x8769)[0x927C] = note
        for fmt in FORMATS:
            for given in (exif, exif.tobytes()):
                kept = export.encode(image, ExportOptions(fmt=fmt), exif=given)[0]
                self.assertIn(b"LocationInfo:Ankara", kept, fmt)
                clean = export.encode(image, ExportOptions(fmt=fmt, strip_location=True), exif=given)[0]
                self.assertNotIn(b"Ankara", clean, fmt)
                with Image.open(io.BytesIO(clean)) as out:
                    self.assertEqual(out.getexif().get_ifd(0x8769)[0x9003], TAKEN, fmt)
        self.assertEqual(exif.get_ifd(0x8769)[0x927C], note, "çağıranın EXIF nesnesi değişmedi")

    def test_xmp_is_not_carried(self) -> None:
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description exif:GPSLatitude="39,55.5N"/></x:xmpmeta>'
        src = self.source("xmp.jpg", exif=make_exif(), xmp=xmp)
        for fmt in FORMATS:
            dest = export.export_image(src, self.out / f"x{FORMATS[fmt]}", ExportOptions(fmt=fmt, strip_location=True)).path
            self.assertNotIn(b"GPSLatitude", dest.read_bytes(), fmt)

    def test_orientation_is_baked_into_the_pixels(self) -> None:
        stored = photo()
        stored[:40, :40] = (255, 0, 0)  # saklanan sol üst = gösterimde (yön 6) sağ üst
        src = self.source("dik.jpg", stored, exif=make_exif(orientation=6), subsampling=0)
        for fmt in FORMATS:
            result = export.export_image(src, self.out / f"dik{FORMATS[fmt]}", ExportOptions(fmt=fmt))
            self.assertEqual((result.width, result.height), (200, 300), fmt)
            with Image.open(result.path) as im:
                self.assertEqual(im.size, (200, 300), fmt)
                self.assertEqual(im.getexif().get(0x0112, 1), 1, f"{fmt}: yön etiketi 1")
                sub = im.getexif().get_ifd(0x8769)
                self.assertEqual((sub[0xA002], sub[0xA003]), (200, 300), f"{fmt}: piksel boyutu güncel")
                shown = np.asarray(im.convert("RGB")).astype(int)
            corner = shown[8:32, -32:-8]
            self.assertTrue(corner[..., 0].mean() > 200 and corner[..., 1].mean() < 70, f"{fmt}: işaret sağ üstte")
        small = export.export_image(src, self.out / "kucuk.jpg", ExportOptions(long_edge=150))
        with Image.open(small.path) as im:
            sub = im.getexif().get_ifd(0x8769)
            self.assertEqual((im.size, sub[0xA002], sub[0xA003]), ((100, 150), 100, 150))

    def test_icc_profile_survives(self) -> None:
        icc = srgb_icc()
        for name in ("renk.jpg", "renk.png"):
            src = self.source(name, icc_profile=icc)
            for fmt in FORMATS:
                dest = export.export_image(src, self.out / f"{name}{FORMATS[fmt]}", ExportOptions(fmt=fmt, long_edge=100)).path
                with Image.open(dest) as im:
                    self.assertEqual(im.info.get("icc_profile"), icc, (name, fmt))
        plain = self.source("duz.png")
        with Image.open(export.export_image(plain, self.out / "duz.jpg", ExportOptions()).path) as im:
            self.assertFalse(im.info.get("icc_profile"), "profili olmayana profil uydurulmaz")
            self.assertEqual(len(im.getexif()), 0, "EXIF'i olmayana EXIF uydurulmaz")

    def test_exporting_onto_the_source_is_refused(self) -> None:
        src = self.source(exif=make_exif())
        before = src.read_bytes()
        spellings = [src, self.dir / "cikti" / ".." / "foto.jpg", pathlib.Path(os.path.relpath(src))]
        if os.name == "nt":
            spellings.append(self.dir / "FOTO.JPG")
        for dest in spellings:
            with self.assertRaises(ValueError) as caught:
                export.export_image(src, dest, ExportOptions())
            self.assertEqual(str(caught.exception), export.SAME_FILE_ERROR)
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(self.names(self.dir), ["cikti", "foto.jpg"])

    def test_failed_write_leaves_no_partial_file(self) -> None:
        src = self.source()
        dest = self.out / "foto.jpg"
        dest.write_bytes(b"eski")
        with mock.patch.object(image_edit.time, "sleep", lambda _s: None):
            with mock.patch.object(image_edit.os, "replace", side_effect=PermissionError(13, "kilitli")):
                with self.assertRaises(PermissionError):
                    export.export_image(src, dest, ExportOptions())
        self.assertEqual(dest.read_bytes(), b"eski")
        self.assertEqual(self.names(), ["foto.jpg"])
        export.export_image(src, dest, ExportOptions())  # var olan hedefin yerine yazılır (atomik)
        with Image.open(dest) as im:
            self.assertEqual(im.format, "JPEG")


class GivenImageTest(_TempDirCase):
    def test_given_image_is_exported_with_the_source_exif(self) -> None:
        src = self.source(exif=make_exif(orientation=6), icc_profile=srgb_icc())
        edited = Image.fromarray(photo(90, 60, seed=9))  # gösterim yönünde, düzenlenmiş (kırpılmış) görüntü
        opts = ExportOptions(fmt="png")
        guess = export.estimate(src, opts, image=edited)
        result = export.export_image(src, self.out / "duzenli.png", opts, image=edited)
        self.assertEqual((result.width, result.height, result.size_bytes), (60, 90, guess.size_bytes))
        with Image.open(result.path) as im:
            self.assertTrue(np.array_equal(np.asarray(im), np.asarray(edited)), "verilen pikseller aynen yazıldı")
            exif = im.getexif()
            self.assertEqual((exif[0x010F], exif.get(0x0112, 1)), (MAKE, 1))
            self.assertEqual(exif.get_ifd(0x8769)[0xA002], 60)
            self.assertFalse(im.info.get("icc_profile"), "profil verilen görüntüden gelir (onda yok): kaynağınki yapıştırılmaz")
        tagged = edited.copy()
        tagged.info["icc_profile"] = srgb_icc()
        with Image.open(export.export_image(src, self.out / "profilli.jpg", ExportOptions(), image=tagged).path) as im:
            self.assertEqual(im.info.get("icc_profile"), srgb_icc())

    def test_alpha_is_kept_where_possible_and_flattened_on_white_for_jpeg(self) -> None:
        rgba = np.zeros((60, 90, 4), dtype=np.uint8)
        rgba[:, 45:] = (200, 30, 30, 255)
        src = self.source("kart.png", rgba)
        for fmt in ("png", "webp", "avif"):
            dest = export.export_image(src, self.out / f"kart{FORMATS[fmt]}", ExportOptions(fmt=fmt, quality=90)).path
            with Image.open(dest) as im:
                self.assertEqual(im.mode, "RGBA", fmt)
                alpha = np.asarray(im)[..., 3].astype(int)
            self.assertTrue(alpha[:, :40].max() < 20 and alpha[:, 50:].min() > 235, fmt)
        with Image.open(export.export_image(src, self.out / "kart.jpg", ExportOptions(quality=95)).path) as im:
            flat = np.asarray(im.convert("RGB")).astype(int)
        self.assertTrue(np.all(flat[:, :40] > 235), "saydam bölge beyaz")
        self.assertGreater(flat[:, 50:, 0].mean(), 180)
        half = export.export_image(src, self.out / "kart-yarim.png", ExportOptions(fmt="png", percent=50))
        self.assertEqual((half.width, half.height), (45, 30))

    def test_colour_key_and_bmp_transparency_survive_in_every_format_with_alpha(self) -> None:
        """Saydamlığı renk anahtarıyla (tRNS) bildiren RGB / gri PNG ve alfa maskeli BMP: eskiden yalnızca alfa kanalı
        ve paletli kip saydam sayılıyor, dışa aktarılan PNG / WebP / AVIF'te saydam bölge opak çıkıyordu."""
        import struct

        rgb = photo(80, 120)
        keyed = rgb.copy()
        keyed[:30, :40] = (255, 0, 255)
        gray = np.clip(np.asarray(Image.fromarray(rgb).convert("L")), 8, 255).astype(np.uint8)
        gray[:30, :40] = 7
        alpha = np.full(rgb.shape[:2], 255, dtype=np.uint8)
        alpha[:30, :40] = 0
        rows = np.ascontiguousarray(np.dstack([rgb, alpha])[::-1, :, [2, 1, 0, 3]]).tobytes()  # alttan üste, BGRA
        header = struct.pack("<IiiHHIIiiII", 108, 120, 80, 1, 32, 3, len(rows), 2835, 2835, 0, 0)
        header += struct.pack("<IIII", 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000) + b"BGRs" + b"\x00" * 48
        bmp = self.dir / "logo.bmp"  # alfa maskeli 32 bit BMP (BITMAPV4HEADER)
        bmp.write_bytes(b"BM" + struct.pack("<IHHI", 14 + len(header) + len(rows), 0, 0, 14 + len(header)) + header + rows)
        sources = (
            (self.source("anahtar.png", keyed, transparency=(255, 0, 255)), "RGB"),
            (self.source("gri-anahtar.png", gray, transparency=7), "L"),
            (bmp, "RGBA"),
        )
        for src, mode in sources:
            with Image.open(src) as im:
                self.assertEqual(im.mode, mode, "ölçüt dosyası")
                self.assertTrue(mode == "RGBA" or "transparency" in im.info)
            for fmt in ("png", "webp", "avif"):
                dest = export.export_image(src, self.out / f"{src.stem}{FORMATS[fmt]}", ExportOptions(fmt=fmt, quality=90)).path
                with Image.open(dest) as im:
                    self.assertEqual(im.mode, "RGBA", (src.name, fmt))
                    got = np.asarray(im)[..., 3].astype(int)
                self.assertTrue(got[:28, :38].max() < 20 and got[34:, 44:].min() > 235, (src.name, fmt))
            with Image.open(export.export_image(src, self.out / f"{src.stem}.jpg", ExportOptions(quality=95)).path) as im:
                flat = np.asarray(im.convert("RGB")).astype(int)
            self.assertTrue(np.all(flat[:26, :36] > 235), (src.name, "JPEG: saydam bölge beyaz"))
        with Image.open(sources[0][0]) as im:  # hazır görüntü olarak verilen renk anahtarlı görüntü de saydam kalır
            im.load()
            given = im.copy()
        self.assertEqual((given.mode, "transparency" in given.info), ("RGB", True))
        data = export.encode(given, ExportOptions(fmt="png"))[0]
        with Image.open(io.BytesIO(data)) as im:
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(int((np.asarray(im)[..., 3] == 0).sum()), 30 * 40)

    def test_odd_modes_are_normalised(self) -> None:
        for mode in ("L", "P", "1", "CMYK", "LA"):
            image = Image.fromarray(photo(40, 60)).convert(mode)
            for fmt in FORMATS:
                data, width, height, _q = export.encode(image, ExportOptions(fmt=fmt))
                with Image.open(io.BytesIO(data)) as im:
                    im.load()
                    self.assertEqual(im.size, (60, 40), (mode, fmt))
        grey_profile = b"\x00" * 16 + b"GRAY" + b"\x00" * 108
        data = export.encode(Image.new("L", (8, 8), 90), ExportOptions(fmt="png"), icc=grey_profile)[0]
        with Image.open(io.BytesIO(data)) as im:
            self.assertFalse(im.info.get("icc_profile"), "gri profil RGB piksellere eklenmez")

    def test_heic_source_exports_with_exif(self) -> None:
        import app.core.image_loader  # noqa: F401 — HEIF açıcıyı kaydeder

        src = self.dir / "telefon.heic"
        try:
            Image.fromarray(photo()).save(src, format="HEIF", quality=95, exif=make_exif().tobytes())
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"HEIF kodlayıcı yok: {exc}")
        before = src.read_bytes()
        opts = ExportOptions(fmt="jpeg", long_edge=150, strip_location=True)
        dest = export.default_export_path(src, self.dir, opts)
        self.assertEqual(dest.name, "telefon.jpg")
        result = export.export_image(src, dest, opts)
        self.assertEqual((result.width, result.height), (150, 100))
        with Image.open(dest) as im:
            exif = im.getexif()
            self.assertEqual(exif[0x010F], MAKE)
            self.assertEqual(exif.get_ifd(0x8825), {})
        self.assertEqual(src.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
