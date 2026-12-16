"""Hızlı açılış ve akıcı gezinme (1.2.1).

Ölçümle bulunan sorunlar (24 MP JPEG, 150 % DPI, gerçek pencere):
- İlk açılış ~230 ms: tam çözüm + yön için boşuna 24 MP kopya + sRGB profilinin boşuna dönüştürülmesi.
- Her gezinmede GUI'de ~23 ms RGB888 -> RGB32 dönüşümü (QPixmap.fromImage); sığdırma aynı kare için 4 kez.
- Ok tuşu basılı tutulunca arkada kalan her fotoğraf tam çözülüyordu: son fotoğraf ~520 ms sonra geliyordu.
- Geçişler takılıyordu: işçideki Qt dönüşümü / 4 MB'lık regex araması Python kilidini 20-40 ms tutuyordu; komşu ön
  yüklemesi geçişin tam ortasında çalışıyordu.

Bu dosya düzeltmelerin davranışını korur: piksel biçimi ve içeriği, ekran boyu hızlı kare + tam çözünürlük, eskiyen
işin atlanması, ön yüklemenin gecikmesi ve tekilliği, hızlı kare sırasında gerçek piksel isteyen işlerin tam
görüntüyü kullanması, renk profili, UUID araması, zamanlayıcı çözünürlüğü.
"""

from __future__ import annotations

import io
import os
import pathlib
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageCms  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QPoint, QPointF, QRectF, QSettings, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.core import image_loader  # noqa: E402


def _pump(cond, timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    QCoreApplication.processEvents()
    return cond()


def _qimage_rgb(q: QImage, x: int, y: int) -> tuple[int, int, int]:
    c = q.pixelColor(x, y)
    return c.red(), c.green(), c.blue()


def _quadrant_jpeg(path: Path, size=(4000, 3000), orientation: int = 1) -> None:
    """Dört renkli dörtlü (sol üst kırmızı, sağ üst yeşil, sol alt mavi, sağ alt beyaz): yön ve ölçek denetimi için."""
    w, h = size
    img = Image.new("RGB", size, (255, 255, 255))
    img.paste((220, 30, 30), (0, 0, w // 2, h // 2))
    img.paste((30, 200, 30), (w // 2, 0, w, h // 2))
    img.paste((30, 30, 220), (0, h // 2, w // 2, h))
    exif = Image.Exif()
    if orientation != 1:
        exif[0x0112] = orientation
    img.save(path, "JPEG", quality=85, exif=exif.tobytes())


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._ini.cleanup()

    def setUp(self) -> None:
        image_loader.clear_image_cache()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)


# ----------------------------------------------------------------------------------------------- piksel biçimi
class PixelFormatTest(_QtCase):
    """İşçi, ekranın kullandığı biçimde verir: GUI'de QPixmap.fromImage dönüştürmeden paylaşır."""

    def _random(self, mode: str, size=(37, 23)) -> Image.Image:
        rnd = random.Random(7)
        bands = {"RGB": 3, "RGBA": 4, "L": 1, "LA": 2}[mode]
        data = bytes(rnd.randrange(256) for _ in range(size[0] * size[1] * bands))
        return Image.frombytes(mode, size, data)

    def test_opaque_image_is_rgb32_with_identical_pixels(self) -> None:
        img = self._random("RGB")
        q = image_loader.pil_to_qimage(img)
        self.assertEqual(q.format(), QImage.Format.Format_RGB32)
        self.assertEqual((q.width(), q.height()), img.size)
        for y in range(img.height):
            for x in range(img.width):
                self.assertEqual(_qimage_rgb(q, x, y), img.getpixel((x, y)), (x, y))

    def test_transparent_image_is_premultiplied_and_matches_qt(self) -> None:
        img = self._random("RGBA")
        q = image_loader.pil_to_qimage(img)
        self.assertEqual(q.format(), QImage.Format.Format_ARGB32_Premultiplied)
        ref = QImage(img.tobytes("raw", "RGBA"), img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
        ref = ref.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        for y in range(img.height):
            for x in range(img.width):
                a, b = q.pixel(x, y), ref.pixel(x, y)
                for shift in (0, 8, 16, 24):  # önceden çarpma yuvarlaması en çok 1 farklı olabilir
                    self.assertLessEqual(abs(((a >> shift) & 255) - ((b >> shift) & 255)), 1, (x, y))

    def test_other_modes_keep_their_content(self) -> None:
        gray = self._random("L")
        q = image_loader.pil_to_qimage(gray)
        self.assertEqual(q.format(), QImage.Format.Format_ARGB32_Premultiplied)  # eskisi gibi RGBA yolundan
        v = gray.getpixel((5, 7))
        self.assertEqual(_qimage_rgb(q, 5, 7), (v, v, v))
        la = self._random("LA")
        self.assertEqual(image_loader.pil_to_qimage(la).format(), QImage.Format.Format_ARGB32_Premultiplied)
        pal = Image.new("P", (4, 4), 0)
        pal.putpalette([10, 20, 30] + [0] * 765)
        self.assertEqual(_qimage_rgb(image_loader.pil_to_qimage(pal), 1, 1), (10, 20, 30))

    def test_fallback_path_gives_the_same_image(self) -> None:
        for mode in ("RGB", "RGBA"):
            img = self._random(mode)
            fast = image_loader.pil_to_qimage(img)
            with mock.patch.object(image_loader, "_encode_into_qimage", side_effect=ValueError("kodlayıcı yok")):
                slow = image_loader.pil_to_qimage(img)
            self.assertEqual(slow.format(), fast.format())
            if mode == "RGB":
                self.assertEqual(slow, fast)

    def test_fast_path_is_really_used(self) -> None:
        # Pillow'un iç kodlayıcısı değişirse sessizce yavaş yola düşülmesin: burada fark edilsin.
        image_loader._encode_into_qimage(self._random("RGB"))
        image_loader._encode_into_qimage(self._random("RGBA"))

    def test_opaque_pixels_have_a_solid_alpha_byte(self) -> None:
        # Qt'nin RGB32'si dördüncü baytta 0xFF ister; Pillow'un BGRX'i 0 yazar ve küçültülmüş görüntünün iç dolgusu da 0'dır.
        # pixel()/pixelColor() o baytı okumaz: ham bellek denetlenir.
        for img in (self._random("RGB"), self._random("RGB").resize((50, 31)), Image.new("RGB", (700, 900), (9, 8, 7))):
            q = image_loader.pil_to_qimage(img)
            raw = q.constBits()
            raw.setsize(q.sizeInBytes())
            self.assertEqual(set(bytes(raw)[3::4]), {255}, img.size)

    def test_drawn_with_opacity_and_smoothing_it_blends(self) -> None:
        # Geçiş efekti ve yumuşak ölçekleme böyle çizer; alfa baytı 0 olsaydı fotoğraf hiç görünmezdi.
        img = Image.new("RGB", (64, 64), (200, 100, 50))
        for src in (image_loader.pil_to_qimage(img), QPixmap.fromImage(image_loader.pil_to_qimage(img))):
            target = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied)
            target.fill(QColor(0, 0, 250))
            painter = QPainter(target)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setOpacity(0.5)
            if isinstance(src, QImage):
                painter.drawImage(QRectF(0, 0, 64, 64), src, QRectF(0, 0, 32, 32))
            else:
                painter.drawPixmap(QRectF(0, 0, 64, 64), src, QRectF(0, 0, 32, 32))
            painter.end()
            r, g, b = _qimage_rgb(target, 20, 20)
            self.assertTrue(abs(r - 100) <= 3 and abs(g - 50) <= 3 and abs(b - 150) <= 3, (type(src), r, g, b))

    def test_image_owns_its_memory(self) -> None:
        img = self._random("RGB", (64, 48))
        expected = img.getpixel((10, 20))
        q = image_loader.pil_to_qimage(img)
        del img
        import gc

        gc.collect()
        filler = [bytes(64 * 48 * 3) for _ in range(20)]  # serbest kalan bellek yeniden kullanılsın
        self.assertEqual(_qimage_rgb(q, 10, 20), expected)
        del filler


# ----------------------------------------------------------------------------------------------- hızlı kare
class QuickFrameTest(_QtCase):
    def test_frame_is_screen_sharp_and_smaller(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path)
        frame, full = image_loader.load_pil_quick(path, (900.0, 600.0, False))
        self.assertEqual(full, (4000, 3000))
        scale = min(900 / 4000, 600 / 3000)
        self.assertGreaterEqual(frame.width, 4000 * scale - 1)  # en az ekran pikseli kadar (bulanık değil)
        self.assertGreaterEqual(frame.height, 3000 * scale - 1)
        self.assertLess(frame.width, 4000)
        self.assertEqual(frame.mode, "RGB")
        # içerik doğru yerde
        self.assertGreater(frame.getpixel((5, 5))[0], 180)
        self.assertGreater(frame.getpixel((frame.width - 5, 5))[1], 160)

    def test_exif_rotation_swaps_size_and_turns_the_frame(self) -> None:
        path = self.dir / "r.jpg"
        _quadrant_jpeg(path, orientation=6)  # 90° saat yönünde gösterilecek
        frame, full = image_loader.load_pil_quick(path, (600.0, 900.0, False))
        self.assertEqual(full, (3000, 4000))
        self.assertGreater(frame.height, frame.width)
        full_img = image_loader.load_pil(path)
        self.assertEqual(full_img.size, (3000, 4000))
        # hızlı kare tam görüntünün küçültülmüşü: köşe renkleri aynı
        for fx, fy in ((0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)):
            a = frame.getpixel((int(frame.width * fx), int(frame.height * fy)))
            b = full_img.getpixel((int(full_img.width * fx), int(full_img.height * fy)))
            self.assertTrue(all(abs(i - j) < 40 for i, j in zip(a, b)), (fx, fy, a, b))

    def test_no_frame_when_it_would_not_help(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path, size=(1600, 1200))
        self.assertIsNone(image_loader.load_pil_quick(path, (1000.0, 800.0, False)))  # yarıdan büyük gerekiyor
        self.assertIsNone(image_loader.load_pil_quick(path, (300.0, 200.0, False)))  # pencere yerleşmemiş
        png = self.dir / "a.png"
        Image.new("RGB", (4000, 3000)).save(png)
        self.assertIsNone(image_loader.load_pil_quick(png, (900.0, 600.0, False)))

    def test_fill_mode_needs_the_larger_scale(self) -> None:
        fit = image_loader.quick_scale((4000, 3000), (900.0, 900.0, False))
        fill = image_loader.quick_scale((4000, 3000), (900.0, 900.0, True))
        self.assertAlmostEqual(fit, 900 / 4000)
        self.assertAlmostEqual(fill, 900 / 3000)
        self.assertAlmostEqual(image_loader.quick_scale((4000, 3000), (900.0, 600.0, False), orientation=6), 600 / 4000)


# ----------------------------------------------------------------------------------------------- işçi akışı
class WorkerFlowTest(_QtCase):
    def _events(self, worker) -> list:
        events: list = []
        sig = worker.signals
        sig.preview.connect(lambda p, q, w, h, t: events.append(("preview", q.width(), w, h)))
        sig.loaded.connect(lambda p, q, w, h, t: events.append(("loaded", q.width(), w, h)))
        sig.upgraded.connect(lambda p, q, w, h, t: events.append(("upgraded", q.width(), w, h)))
        sig.failed.connect(lambda p, e, t: events.append(("failed", e)))
        return events

    def test_big_jpeg_shows_a_screen_frame_then_full_resolution(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path)
        worker = image_loader.ImageLoadWorker(str(path), 1, None, (900.0, 600.0, False))
        events = self._events(worker)
        worker.run()
        QCoreApplication.processEvents()
        self.assertEqual([e[0] for e in events], ["preview", "upgraded"])
        self.assertLess(events[0][1], 4000)
        self.assertEqual(events[0][2:], (4000, 3000))  # gerçek boy bildirilir
        self.assertEqual(events[1][1:], (4000, 4000, 3000))
        cached = image_loader.get_cached_image(path)
        self.assertIsNotNone(cached)
        self.assertEqual(cached[0].width(), 4000)

    def test_without_a_window_size_it_loads_in_one_go(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path, size=(1200, 900))
        worker = image_loader.ImageLoadWorker(str(path), 1)
        events = self._events(worker)
        worker.run()
        QCoreApplication.processEvents()
        self.assertEqual([e[0] for e in events], ["loaded"])

    def test_a_stale_worker_decodes_nothing(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path, size=(1200, 900))
        want = image_loader.LoadWant()
        want.token = 5  # kullanıcı bu arada başka fotoğrafa geçti
        worker = image_loader.ImageLoadWorker(str(path), 4, want, (900.0, 600.0, False))
        events = self._events(worker)
        with mock.patch.object(image_loader, "load_pil") as full, \
             mock.patch.object(image_loader, "load_pil_quick") as quick:
            worker.run()
        QCoreApplication.processEvents()
        full.assert_not_called()
        quick.assert_not_called()
        self.assertEqual(events, [])

    def test_no_full_decode_after_the_frame_when_the_user_moved_on(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path)
        want = image_loader.LoadWant()
        want.token = 4
        real_quick = image_loader.load_pil_quick

        def quick_then_move(p, fit):
            out = real_quick(p, fit)
            want.token = 5
            return out

        worker = image_loader.ImageLoadWorker(str(path), 4, want, (900.0, 600.0, False))
        events = self._events(worker)
        with mock.patch.object(image_loader, "load_pil_quick", quick_then_move), \
             mock.patch.object(image_loader, "load_pil") as full:
            worker.run()
        QCoreApplication.processEvents()
        full.assert_not_called()
        self.assertEqual([e[0] for e in events], ["preview"])

    def test_preloads_are_never_doubled_and_the_viewer_waits_for_them(self) -> None:
        path = self.dir / "a.jpg"
        _quadrant_jpeg(path, size=(1200, 900))
        gate = threading.Event()
        calls: list[str] = []
        real = image_loader.load_pil

        def slow(p):
            calls.append(threading.current_thread().name)
            gate.wait(10)
            return real(p)

        with mock.patch.object(image_loader, "load_pil", slow):
            first = threading.Thread(target=image_loader.ImageLoadWorker(str(path), -1).run, name="ön1")
            first.start()
            self.assertTrue(_pump(lambda: image_loader.is_decoding(path), 5))
            image_loader.ImageLoadWorker(str(path), -1).run()  # ikinci ön yükleme: hiçbir şey yapmaz
            viewer = image_loader.ImageLoadWorker(str(path), 1)
            events = self._events(viewer)
            shown = threading.Thread(target=viewer.run, name="gösterim")
            shown.start()
            time.sleep(0.1)
            self.assertEqual(calls, ["ön1"])  # gösterim işçisi ikinci kez çözmüyor, bekliyor
            gate.set()
            first.join(10)
            shown.join(10)
        self.assertTrue(_pump(lambda: bool(events), 5))
        self.assertEqual(calls, ["ön1"])
        self.assertEqual(events[0][0], "loaded")
        self.assertFalse(image_loader.is_decoding(path))


# ----------------------------------------------------------------------------------------------- renk profili
class ColourProfileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        # Renk olarak sRGB, adı başka: dönüşüm kurulur (Display P3 / Adobe RGB yerine)
        self.other = self.srgb.replace("sRGB".encode("utf-16-be"), "xRGB".encode("utf-16-be")).replace(b"sRGB", b"xRGB")

    def test_srgb_profile_is_left_alone(self) -> None:
        img = Image.new("RGB", (8, 8), (200, 100, 50))
        img.info["icc_profile"] = self.srgb
        self.assertIs(image_loader._apply_icc(img), img)

    def test_other_rgb_profile_is_converted_once_and_reused(self) -> None:
        image_loader._icc_transform.cache_clear()
        for mode in ("RGB", "RGBA"):
            img = Image.new(mode, (8, 8), (200, 100, 50, 128)[: len(mode)])
            img.info["icc_profile"] = self.other
            out = image_loader._apply_icc(img)
            self.assertIsNot(out, img)
            self.assertEqual(out.mode, mode)
            r, g, b = out.getpixel((0, 0))[:3]
            self.assertTrue(abs(r - 200) <= 2 and abs(g - 100) <= 2 and abs(b - 50) <= 2)
            if mode == "RGBA":
                self.assertEqual(out.getpixel((0, 0))[3], 128)
        info = image_loader._icc_transform.cache_info()
        self.assertEqual(info.misses, 1)
        self.assertGreaterEqual(info.hits, 1)

    def test_only_real_srgb_names_are_skipped(self) -> None:
        yes = ["sRGB IEC61966-2.1", "sRGB IEC61966-2-1 black scaled", "sRGB built-in", "sRGB", "  sRGB   IEC61966-2.1 "]
        no = ["Linear sRGB", "sRGB-elle-V2-g10.icc", "scRGB", "Display P3", "Adobe RGB (1998)", "", None]
        for name in yes:
            self.assertTrue(image_loader._is_srgb_description(name), name)
        for name in no:
            self.assertFalse(image_loader._is_srgb_description(name), name)

    def test_non_rgb_profile_is_not_applied(self) -> None:
        lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
        img = Image.new("RGB", (4, 4), (10, 20, 30))
        img.info["icc_profile"] = lab
        self.assertIs(image_loader._apply_icc(img), img)


# ----------------------------------------------------------------------------------------------- UUID araması
class UuidSearchTest(unittest.TestCase):
    def test_fast_search_finds_exactly_what_the_regex_finds(self) -> None:
        from app.core import uuid_parser

        rnd = random.Random(11)
        hexd = b"0123456789abcdefABCDEF"
        for _ in range(1500):
            parts = []
            for _ in range(rnd.randint(1, 25)):
                k = rnd.random()
                if k < 0.3:
                    parts.append(bytes(rnd.choice(hexd) for _ in range(rnd.randint(1, 14))))
                elif k < 0.55:
                    parts.append(b"-")
                elif k < 0.7:
                    parts.append(b"12345678-90ab-CDEF-1234-567890abcdef"[rnd.randint(0, 30):])
                else:
                    parts.append(bytes(rnd.randrange(256) for _ in range(rnd.randint(1, 5))))
            blob = b"".join(parts)
            m = uuid_parser.UUID_RE.search(blob)
            self.assertEqual(uuid_parser.first_uuid(blob), m.group() if m else None, blob)

    def test_identifier_at_the_end_of_a_big_file(self) -> None:
        from app.core import uuid_parser

        rnd = random.Random(5)
        noise = bytes(rnd.randrange(256) for _ in range(3 * 1024 * 1024))
        guid = b"A1B2C3D4-0000-4abc-9def-0123456789AB"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.jpg"
            p.write_bytes(noise + guid + b"\x00" * 16)
            self.assertEqual(uuid_parser.extract_content_identifier(p), guid.decode().lower())


# ----------------------------------------------------------------------------------------------- tuval
class CanvasPreviewTest(_QtCase):
    def setUp(self) -> None:
        super().setUp()
        from app.ui.canvas import PhotoCanvas

        self.canvas = PhotoCanvas()
        self.canvas.resize(800, 600)
        self.canvas.show()
        self.addCleanup(self.canvas.deleteLater)
        QCoreApplication.processEvents()
        self.small = QImage(400, 300, QImage.Format.Format_RGB32)
        self.small.fill(QColor(200, 30, 30))
        self.big = QImage(1600, 1200, QImage.Format.Format_RGB32)
        self.big.fill(QColor(200, 30, 30))
        self.requests = 0

        def upgrade() -> None:
            self.requests += 1
            self.canvas.replace_image(self.big)

        self.canvas.full_image_request = upgrade

    def test_zoom_on_a_screen_frame_brings_the_full_image_first(self) -> None:
        self.canvas.set_qimage(self.small, preview=True)
        self.assertTrue(self.canvas.is_preview())
        self.canvas.zoom_by(1.5)
        self.assertEqual(self.requests, 1)
        self.assertFalse(self.canvas.is_preview())
        self.assertEqual(self.canvas.image_size(), (1600, 1200))
        self.canvas.zoom_by(1.5)
        self.assertEqual(self.requests, 1)

    def test_actual_size_on_a_screen_frame_brings_the_full_image_first(self) -> None:
        self.canvas.set_qimage(self.small, preview=True)
        self.canvas.reset_view_to_actual()
        self.assertEqual(self.requests, 1)
        self.assertEqual(self.canvas.image_size(), (1600, 1200))
        self.assertAlmostEqual(self.canvas.displayed_scale() * self.canvas.devicePixelRatioF(), 1.0, places=3)

    def test_zooming_out_of_a_screen_frame_needs_no_full_image(self) -> None:
        frame = QImage(1200, 900, QImage.Format.Format_RGB32)  # hızlı kare en az ekran boyundadır (sığdırma < %100)
        frame.fill(QColor(200, 30, 30))
        self.big = QImage(4800, 3600, QImage.Format.Format_RGB32)
        self.big.fill(QColor(200, 30, 30))
        self.canvas.set_qimage(frame, preview=True)
        self.canvas.zoom_by(0.8)
        zoomed: list[int] = []
        self.canvas.user_zoomed.connect(lambda: zoomed.append(1))
        out = QWheelEvent(QPointF(400, 300), QPointF(400, 300), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                          Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self.canvas.wheelEvent(out)
        self.assertEqual(self.requests, 0)
        self.assertEqual(zoomed, [], "sığdırılmışken uzaklaştırma yakınlaştırma sayılmaz")
        wheel_in = QWheelEvent(QPointF(400, 300), QPointF(400, 300), QPoint(0, 0), QPoint(0, 120),
                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self.canvas.wheelEvent(wheel_in)
        self.assertEqual(self.requests, 1)
        self.assertEqual(zoomed, [1])

    def test_a_full_image_that_cannot_be_had_is_asked_for_once(self) -> None:
        self.canvas.full_image_request = lambda: (setattr(self, "requests", self.requests + 1), self.canvas.end_preview())
        self.canvas.set_qimage(self.small, preview=True)
        self.canvas.zoom_by(1.5)
        self.canvas.zoom_by(1.5)
        self.assertEqual(self.requests, 1)
        self.assertFalse(self.canvas.is_preview())

    def test_any_other_image_ends_the_preview_state(self) -> None:
        self.canvas.set_qimage(self.small, preview=True)
        self.canvas.set_qimage(self.big)
        self.assertFalse(self.canvas.is_preview())
        self.canvas.set_qimage(self.small, preview=True)
        self.canvas.clear_image()
        self.assertFalse(self.canvas.is_preview())

    def test_fitting_twice_does_nothing_but_a_resize_refits(self) -> None:
        self.canvas.set_qimage(self.big)
        signals: list[int] = []
        self.canvas.zoom_changed.connect(lambda: signals.append(1))
        before = self.canvas.transform()
        self.canvas.fit_in_window()
        self.canvas.fit_in_window()
        self.assertEqual(signals, [])
        self.assertEqual(self.canvas.transform(), before)
        self.canvas.resize(500, 400)
        QCoreApplication.processEvents()
        self.canvas.fit_in_window()
        self.assertTrue(signals)
        self.assertLess(self.canvas.displayed_scale(), before.m11())
        # başka ölçekli ekran: mantıksal boyut aynı olsa da yeniden oturtulur (ekran kopyası yeni ölçekte)
        signals.clear()
        self.canvas.fit_in_window()
        self.assertEqual(signals, [])
        with mock.patch.object(self.canvas, "devicePixelRatioF", return_value=2.0):
            self.canvas.fit_in_window()
        self.assertTrue(signals)
        # elle yakınlaştırılmışsa sığdır yine çalışır
        self.canvas.zoom_by(2.0)
        zoomed = self.canvas.displayed_scale()
        self.canvas.fit_in_window()
        self.assertLess(self.canvas.displayed_scale(), zoomed)


# ----------------------------------------------------------------------------------------------- pencere
class WindowFlowTest(_QtCase):
    def setUp(self) -> None:
        super().setUp()
        from app.ui.main_window import MainWindow

        self.files = []
        for i in range(5):
            p = self.dir / f"img_{i:02d}.jpg"
            _quadrant_jpeg(p, size=(3200, 2400))
            self.files.append(p)
        self.win = MainWindow()
        self.win.sort_by = "name_asc"
        self.win.resize(900, 600)
        self.win.show()
        self.addCleanup(self._close)

    def _close(self) -> None:
        self.win.close()
        self.win.deleteLater()
        QCoreApplication.processEvents()

    def _shown_size(self) -> tuple[int, int]:
        return self.win.canvas.image_size()

    def test_screen_frame_first_then_full_resolution(self) -> None:
        previews: list[tuple[int, int]] = []
        orig = self.win._on_image_preview

        def spy(path, q, w, h, token):
            previews.append((q.width(), w))
            orig(path, q, w, h, token)

        self.win._on_image_preview = spy
        self.win.load_path(self.files[0])
        self.assertTrue(_pump(lambda: self._shown_size() == (3200, 2400) and not self.win.canvas.is_preview()))
        self.assertEqual(len(previews), 1)
        self.assertLess(previews[0][0], 3200)
        self.assertEqual(previews[0][1], 3200)

    def test_copy_during_the_screen_frame_copies_the_full_image(self) -> None:
        gate = threading.Event()
        real = image_loader.load_pil
        upgrades: list[int] = []

        def slow_in_workers(p):
            if threading.current_thread() is not threading.main_thread():
                gate.wait(10)
            return real(p)

        orig_replace = self.win.canvas.replace_image

        def count_replace(q, *a, **k):
            upgrades.append(q.width())
            orig_replace(q, *a, **k)

        self.win.canvas.replace_image = count_replace
        with mock.patch.object(image_loader, "load_pil", slow_in_workers):
            self.win.load_path(self.files[0])
            self.assertTrue(_pump(lambda: self.win.canvas.is_preview()), "hızlı kare gelmedi")
            self.win._copy_image()  # tam hâli burada (GUI'de) çözülür
            self.assertFalse(self.win.canvas.is_preview())
            self.assertEqual(QApplication.clipboard().image().width(), 3200)
            gate.set()
            time.sleep(0.3)
            _pump(lambda: False, 0.5)
        self.assertEqual(upgrades, [3200])  # işçinin sonradan gelen tam hâli ikinci kez uygulanmadı

    def test_zoom_while_the_next_photo_loads_leaves_no_stuck_frame(self) -> None:
        # A'nın hızlı karesi ekrandayken B'ye geçilir; B yüklenirken yakınlaştırılır. Eskiden B burada (GUI'de) çözülüp
        # A'nın yerine konuyor, B'nin işçisi sonra hızlı kareyi geri koyuyor ve tam hâli bir daha gelmiyordu.
        a, b = self.files[0], self.files[1]
        _quadrant_jpeg(a, size=(4000, 3000))
        gate = threading.Event()
        real_full, real_quick = image_loader.load_pil, image_loader.load_pil_quick

        def in_worker() -> bool:
            return threading.current_thread() is not threading.main_thread()

        def full(p):
            if in_worker():
                gate.wait(10)
            return real_full(p)

        def quick(p, fit):
            if in_worker() and Path(p).name == b.name:
                gate.wait(10)
            return real_quick(p, fit)

        with mock.patch.object(image_loader, "load_pil", full), \
             mock.patch.object(image_loader, "load_pil_quick", quick):
            self.win.load_path(a)
            self.assertTrue(_pump(lambda: self.win.canvas.is_preview() and self.win._folder_ready))
            self.win.next_image()
            _pump(lambda: False, 0.1)
            self.assertTrue(self.win.canvas.is_preview(), "B henüz gelmedi: A'nın karesi duruyor")
            self.win.canvas.zoom_by(1.5)  # yakınlaştırma için A GUI'de çözülmez: B birazdan yerini alacak
            self.assertTrue(self.win.canvas.is_preview())
            self.assertLess(self._shown_size()[0], 4000)
            self.win._copy_image()  # dışa veren iş ise ekrandakinin tam hâlini ister
            self.assertFalse(self.win.canvas.is_preview())
            self.assertEqual(self._shown_size(), (4000, 3000), "ekrandaki A keskinleşti")
            self.assertEqual(QApplication.clipboard().image().width(), 4000)
            gate.set()
            self.assertTrue(_pump(lambda: self._shown_size() == (3200, 2400) and not self.win.canvas.is_preview()
                                  and Path(self.win._shown_image[0]).name == b.name))
            _pump(lambda: False, 0.3)
        self.assertEqual(self._shown_size(), (3200, 2400))
        self.assertFalse(self.win.canvas.is_preview())

    def test_zoom_on_the_current_frame_and_late_signals(self) -> None:
        gate = threading.Event()
        real_full = image_loader.load_pil

        def full(p):
            if threading.current_thread() is not threading.main_thread():
                gate.wait(10)
            return real_full(p)

        with mock.patch.object(image_loader, "load_pil", full):
            self.win.load_path(self.files[0])
            self.assertTrue(_pump(lambda: self.win.canvas.is_preview()))
            self.win.canvas.zoom_by(1.5)
            scale = self.win.canvas.displayed_scale()
            self.assertFalse(self.win.canvas.is_preview())
            gate.set()
            _pump(lambda: False, 0.5)
        self.assertFalse(self.win.canvas.is_preview(), "işçinin geç gelen sinyalleri kareyi geri düşürmez")
        self.assertEqual(self._shown_size(), (3200, 2400))
        self.assertAlmostEqual(self.win.canvas.displayed_scale(), scale, places=6, msg="yakınlaştırma korunur")

    def test_a_photo_that_cannot_be_decoded_in_full_keeps_its_frame(self) -> None:
        from app.ui import main_window as mw

        gate = threading.Event()
        self.addCleanup(gate.set)
        real_full = image_loader.load_pil

        def full(p):
            if threading.current_thread() is not threading.main_thread():
                gate.wait(10)
            return real_full(p)

        calls: list[int] = []

        def broken(_p):
            calls.append(1)
            raise OSError("bozuk dosya")

        warnings: list[str] = []
        sentinel = QImage(7, 7, QImage.Format.Format_RGB32)
        sentinel.fill(QColor(1, 2, 3))
        QApplication.clipboard().setImage(sentinel)
        with mock.patch.object(image_loader, "load_pil", full), mock.patch.object(mw, "load_pil", broken), \
             mock.patch.object(mw.MessageBox, "warning", lambda *a, **k: warnings.append(a[2])):
            self.win.load_path(self.files[0])
            self.assertTrue(_pump(lambda: self.win.canvas.is_preview()))
            self.win.canvas.zoom_by(1.5)
            self.win.canvas.zoom_by(1.5)
            self.assertEqual(calls, [1], "yakınlaştırmada her adımda yeniden denenmez")
            self.assertLess(self._shown_size()[0], 3200)
            self.win._copy_image()  # dışa veren iş yeniden dener; yine olmazsa söyler, küçük kareyi KOPYALAMAZ
            self.assertEqual(calls, [1, 1])
            self.assertEqual(len(warnings), 1)
            self.assertIn("bozuk dosya", warnings[0])
            self.assertEqual(QApplication.clipboard().image().width(), 7)
            gate.set()
            _pump(lambda: False, 0.3)

    def test_neighbours_load_only_after_navigation_settles(self) -> None:
        from app.ui import main_window as mw

        for i in range(5, 9):  # ortada durulsun: ilerideki komşular hiç gösterilmemiş olsun
            p = self.dir / f"img_{i:02d}.jpg"
            _quadrant_jpeg(p, size=(3200, 2400))
            self.files.append(p)
        started: list[str] = []
        started_at: list[float] = []

        class CountLoad(mw.ImageLoadWorker):
            def __init__(self, path, token, *a, **k):
                if token < 0:
                    started.append(Path(path).name)
                    started_at.append(time.monotonic())
                super().__init__(path, token, *a, **k)

        with mock.patch.object(mw, "ImageLoadWorker", CountLoad):
            self.win.load_path(self.files[0])
            self.assertTrue(_pump(lambda: self._shown_size() == (3200, 2400) and self.win._folder_ready
                                  and not self.win._frame_pending))
            ready = time.monotonic()
            self.assertTrue(_pump(lambda: bool(started), 3))
            if started_at[0] > ready:  # kare çizildiğinde henüz başlamamıştı: gecikme kadar sonra başlar
                self.assertGreater(started_at[0] - ready, mw.PRELOAD_DELAY_MS / 1000.0 * 0.5)
            self.assertTrue(_pump(lambda: image_loader.has_cached_entry(self.files[1]), 8))
            started.clear()
            # Basılı tutulan ok (60 ms arayla 4 basış): her basışta zamanlayıcı yeniden kurulur, araya ön yükleme girmez.
            for _ in range(4):
                self.win.next_image()
                _pump(lambda: False, 0.06)
            during = list(started)
            self.assertEqual(self.win.current_idx, 4)
            self.assertTrue(_pump(lambda: len(started) > len(during), 3), "durulunca komşular yüklenmeli")
            self.assertEqual(during, [], "gezinme sürerken ön yükleme başlamamalı")
            self.assertIn("img_05.jpg", started)

    def test_a_closed_window_starts_no_preloads(self) -> None:
        self.win.load_path(self.files[0])
        self.assertTrue(_pump(lambda: self._shown_size() == (3200, 2400) and self.win._folder_ready
                              and not self.win._frame_pending))
        self.win._preload_adjacent()
        self.assertTrue(self.win._preload_timer.isActive())
        self.win.close()
        self.assertFalse(self.win._preload_timer.isActive())

    def test_upgrade_keeps_the_glass_backdrop_source(self) -> None:
        backdrop = self.win.glass_backdrop
        if not backdrop.enabled:
            self.skipTest("cam görünümü kapalı")
        gate = threading.Event()
        real = image_loader.load_pil

        def slow(p):
            gate.wait(10)
            return real(p)

        with mock.patch.object(image_loader, "load_pil", slow):
            self.win.load_path(self.files[0])
            self.assertTrue(_pump(lambda: self.win.canvas.is_preview()))
            self.assertTrue(backdrop.wait_idle(3000))
            jobs = backdrop.source_jobs
            gate.set()
            self.assertTrue(_pump(lambda: not self.win.canvas.is_preview() and self._shown_size()[0] == 3200))
        self.assertTrue(backdrop.wait_idle(3000))
        self.assertEqual(backdrop.source_jobs, jobs, "aynı fotoğrafın tam hâli için zemin yeniden çıkarılmamalı")


class GlassFollowsEditsTest(WindowFlowTest.__base__):
    """Düzenleme kareleri (pozlama, siyah-beyaz, kırpma) içeriği değiştirir: cam zemini ve yan dolgu onlara uymalı;
    yalnızca aynı fotoğrafın çözünürlüğü değişince zemin korunur."""

    def setUp(self) -> None:
        super().setUp()
        from app.ui.main_window import MainWindow

        self.path = self.dir / "a.jpg"
        _quadrant_jpeg(self.path, size=(1600, 1200))
        self.win = MainWindow()
        self.win.resize(900, 600)
        self.win.show()
        self.addCleanup(lambda: (self.win.close(), self.win.deleteLater(), QCoreApplication.processEvents()))

    def test_content_change_re_extracts_the_backdrop(self) -> None:
        backdrop = self.win.glass_backdrop
        if not backdrop.enabled:
            self.skipTest("cam görünümü kapalı")
        self.win.load_path(self.path)
        self.assertTrue(_pump(lambda: self.win.canvas.image_size() == (1600, 1200)))
        self.assertTrue(backdrop.wait_idle(3000))
        jobs = backdrop.source_jobs
        gray = QImage(1600, 1200, QImage.Format.Format_RGB32)
        gray.fill(QColor(90, 90, 90))
        self.win.canvas.replace_image(gray)  # düzenleme karesi gibi
        self.assertTrue(_pump(lambda: backdrop.source_jobs > jobs, 3), "zemin yeni içeriğe uymadı")
        self.assertTrue(backdrop.wait_idle(3000))
        jobs = backdrop.source_jobs
        self.win.canvas.replace_image(QImage(gray), same_content=True)
        _pump(lambda: False, 0.3)
        self.assertTrue(backdrop.wait_idle(3000))
        self.assertEqual(backdrop.source_jobs, jobs)


# ----------------------------------------------------------------------------------------------- zamanlayıcı
@unittest.skipUnless(sys.platform == "win32", "yalnızca Windows")
class TimerResolutionTest(unittest.TestCase):
    def test_requests_are_balanced_and_follow_the_app_state(self) -> None:
        from app.core import timer_res

        calls: list[str] = []

        class FakeWinmm:
            def timeBeginPeriod(self, ms):  # noqa: N802
                calls.append(f"begin{ms}")
                return 0

            def timeEndPeriod(self, ms):  # noqa: N802
                calls.append(f"end{ms}")
                return 0

        self.assertFalse(timer_res.is_fine())
        with mock.patch("ctypes.WinDLL", return_value=FakeWinmm()):
            self.addCleanup(lambda: timer_res.set_fine(False))
            timer_res.set_fine(True)
            timer_res.set_fine(True)
            self.assertTrue(timer_res.is_fine())
            timer_res.on_application_state(Qt.ApplicationState.ApplicationInactive)
            timer_res.on_application_state(Qt.ApplicationState.ApplicationActive)
            timer_res.on_application_state(Qt.ApplicationState.ApplicationHidden)
        self.assertEqual(calls, ["begin1", "end1", "begin1", "end1"])
        self.assertFalse(timer_res.is_fine())

    def test_the_app_connects_it(self) -> None:
        src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("applicationStateChanged.connect(timer_res.on_application_state)", src)


if __name__ == "__main__":
    unittest.main()
