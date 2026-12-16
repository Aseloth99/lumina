"""İşaretle: çekirdek çizim (görüntü koordinatları, tam çözünürlük, pikselleştirme), kayıt / pano ve ana pencerede kip.

Görüntüler geçici klasörlerde üretilir; ileti kutuları ve "Gezgin'de göster" taklit edilir. Fare olayları doğrudan
katmana gönderilir (pencere etkin olmasa da kesin).

Çalıştırma (proje kökünden):  python -m unittest tests.test_markup -v
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRectF, QSettings, Qt  # noqa: E402
from PyQt6.QtGui import (  # noqa: E402
    QCloseEvent, QColor, QContextMenuEvent, QImage, QKeyEvent, QMouseEvent, QWheelEvent,
)
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.core import markup  # noqa: E402
from app.core.fileops import unlink_with_retry  # noqa: E402
from app.ui.message_box import MessageBox  # noqa: E402

_REVEALED: list = []  # "Gezgin'de göster" çağrıları: testte gerçek Gezgin penceresi ASLA açılmaz
_patchers: list = []


def setUpModule() -> None:  # noqa: N802
    import importlib

    QApplication.instance() or QApplication([])
    for name in ("app.core.win_shell", "app.ui.main_window", "app.ui.media_actions", "app.ui.edit_session",
                 "app.ui.markup_session"):
        module = importlib.import_module(name)
        if hasattr(module, "reveal_in_explorer"):
            patcher = mock.patch.object(module, "reveal_in_explorer", side_effect=_REVEALED.append)
            patcher.start()
            _patchers.append(patcher)


def tearDownModule() -> None:  # noqa: N802
    while _patchers:
        _patchers.pop().stop()


def wait(predicate, timeout=8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return bool(predicate())


def _flush_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


def _array(image: QImage) -> np.ndarray:
    """QImage -> (Y, G, 4) RGBA kopya."""
    conv = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h, bpl = conv.width(), conv.height(), conv.bytesPerLine()
    ptr = conv.constBits()
    ptr.setsize(bpl * h)
    return np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4).copy()


def _qimage(array: np.ndarray) -> QImage:
    a = np.ascontiguousarray(array, dtype=np.uint8)
    h, w = a.shape[:2]
    if a.shape[2] == 3:
        a = np.ascontiguousarray(np.dstack([a, np.full((h, w), 255, np.uint8)]))
    return QImage(a.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


def _white(w: int, h: int) -> QImage:
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("white"))
    return image


def _noise(w: int, h: int, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (h, w, 3), dtype=np.uint8)


def _redish(rgb, tol: int = 60) -> bool:
    r, g, b = (int(c) for c in rgb[:3])
    return r > 255 - tol and g < tol + 40 and b < tol + 40


# ====================================================================================================== çekirdek
class CoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_sizes_follow_the_image(self) -> None:
        small, big = (640, 480), (6000, 4000)
        for level in range(markup.WIDTH_LEVELS):
            self.assertGreater(markup.stroke_width(big, level), markup.stroke_width(small, level))
            self.assertAlmostEqual(markup.stroke_width(big, level, "highlighter"),
                                   markup.stroke_width(big, level) * markup.HIGHLIGHT_FACTOR)
            self.assertGreater(markup.text_size(big, level), markup.text_size(small, level))
        widths = [markup.stroke_width(big, lv) for lv in range(markup.WIDTH_LEVELS)]
        self.assertEqual(widths, sorted(widths), "düzeyler büyüdükçe kalınlaşır")
        self.assertEqual(markup.block_size((6000, 4000)), 100.0, "blok: kısa kenarın 1/40'ı")
        self.assertEqual(markup.block_size((200, 120)), 8.0, "en az 8 px")
        self.assertEqual(len(markup.COLORS), 8)
        self.assertEqual(markup.DEFAULT_COLOR, "#ff3b30", "varsayılan kırmızı")

    def test_each_tool_draws_where_expected_at_full_resolution(self) -> None:
        # Şekiller 200×150'lik modelde; hedef 400×300 (iki kat): her şey ölçeklenmiş yerinde olmalı.
        model = (200, 150)
        shapes = [
            markup.Shape("pen", "#ff0000", 4, ((10, 10), (60, 10), (110, 12))),
            markup.Shape("rect", "#0000ff", 4, ((20, 40), (80, 90))),
            markup.Shape("ellipse", "#00ff00", 4, ((120, 40), (180, 100))),
            markup.Shape("arrow", "#ff00ff", 3, ((10, 120), (100, 120))),
        ]
        out = markup.render(_white(400, 300), shapes, model)
        self.assertEqual((out.width(), out.height()), (400, 300))
        a = _array(out)
        self.assertEqual(tuple(a[20, 120, :3]), (255, 0, 0), "kalem çizgisi")
        self.assertEqual(tuple(a[180, 100, :3]), (0, 0, 255), "dikdörtgenin alt kenarı")
        self.assertEqual(tuple(a[130, 100, :3]), (255, 255, 255), "dikdörtgen içi boş")
        self.assertEqual(tuple(a[140, 240, :3]), (0, 255, 0), "elipsin sol kenarı (orta yükseklikte)")
        self.assertEqual(tuple(a[140, 300, :3]), (255, 255, 255), "elips içi boş")
        self.assertEqual(tuple(a[240, 60, :3]), (255, 0, 255), "okun gövdesi")
        self.assertEqual(tuple(a[240, 194, :3]), (255, 0, 255), "okun ucu")
        # Uç (model 3 px kalınlıkta): boyu 12, yarı genişliği 7.2 model px -> hedefte taban x=176, yarı genişlik 14.4
        self.assertEqual(tuple(a[251, 178, :3]), (255, 0, 255), "uç dolu bir üçgen, gövdeden geniş")
        self.assertEqual(tuple(a[240 + 8, 60, :3]), (255, 255, 255), "gövde ucun genişliğinde değil")

    def test_arrow_head_scales_with_width_and_shrinks_on_short_arrows(self) -> None:
        geo_thin = markup.arrow_geometry((0, 0), (200, 0), 2)
        geo_thick = markup.arrow_geometry((0, 0), (200, 0), 8)
        span = lambda poly: poly.boundingRect().height()  # noqa: E731
        self.assertGreater(span(geo_thick[1]), span(geo_thin[1]) * 2, "kalın okun ucu büyük")
        short = markup.arrow_geometry((0, 0), (10, 0), 8)
        self.assertLessEqual(short[1].boundingRect().width(), 10 * 0.6 + 0.01, "kısa okta uç boyun en çok %60'ı")
        self.assertIsNone(markup.arrow_geometry((5, 5), (5, 5), 4))

    def test_highlighter_multiplies(self) -> None:
        base = QImage(100, 40, QImage.Format.Format_ARGB32_Premultiplied)
        base.fill(QColor("white"))
        arr = _array(base)
        arr[:, 50:, :3] = 0  # sağ yarı siyah ("yazı")
        base = _qimage(arr)
        hl = markup.Shape("highlighter", "#ffcc00", 20, ((5, 20), (95, 20)))
        a = _array(markup.render(base, [hl], (100, 40)))
        r, g, b = (int(c) for c in a[20, 25, :3])
        self.assertEqual(r, 255)
        self.assertTrue(200 < g < 245 and 100 < b < 160, f"beyaz üstünde yarı saydam sarı: {(r, g, b)}")
        self.assertLess(int(a[20, 75, :3].max()), 10, "koyu zemin (yazı) koyu kalır: Multiply")
        self.assertEqual(tuple(a[2, 25, :3]), (255, 255, 255), "çizginin dışı değişmez")

    def test_text_is_drawn_with_its_size_and_color(self) -> None:
        shape = markup.text_shape("Ab", (10, 10), 40, "#0000ff")
        self.assertEqual(shape.kind, "text")
        self.assertEqual(shape.text, "Ab")
        bounds = shape.path.boundingRect()
        self.assertGreater(bounds.height(), 20, "yazı boyu kadar")
        self.assertGreaterEqual(bounds.top(), 9.0, "sol üst köşe tıklanan yerde")
        self.assertLess(bounds.top(), 22.0)
        a = _array(markup.render(_white(200, 80), [shape], (200, 80)))
        blue = (a[..., 2] > 200) & (a[..., 0] < 60)
        self.assertGreater(int(blue.sum()), 40, "metin pikselleri mavi")
        ys, xs = np.nonzero(blue)
        self.assertGreaterEqual(xs.min(), 9)

    def test_pixelation_destroys_detail_on_an_aligned_grid(self) -> None:
        noise = _noise(400, 300)
        base = _qimage(noise)
        block = markup.block_size((400, 300))
        self.assertEqual(block, 8.0)
        rect = ((13, 7), (170, 141))
        a = _array(markup.render(base, [markup.Shape("blur", "#000", 0, rect)], (400, 300)))
        region = a[7:141, 13:170, :3]
        original = noise[7:141, 13:170]
        self.assertGreater(np.abs(region.astype(int) - original.astype(int)).mean(), 40, "ayrıntı yok olur")
        # Her blok (görüntünün sol üst köşesine hizalı 8 px ızgara, dikdörtgenle kırpılmış) tek renk.
        for y0, y1 in ((7, 8), (8, 16), (128, 136), (136, 141)):
            for x0, x1 in ((13, 16), (16, 24), (160, 168), (168, 170)):
                cell = a[y0:y1, x0:x1, :3].reshape(-1, 3)
                self.assertTrue((cell == cell[0]).all(), f"blok {(x0, y0)} düz")
                expected = original[y0 - 7:y1 - 7, x0 - 13:x1 - 13].reshape(-1, 3).mean(axis=0)
                self.assertTrue(np.all(np.abs(cell[0].astype(float) - expected) <= 1.0), "blok ortalamaya iner")
        self.assertFalse((a[8:16, 16:24, :3] == a[8:16, 24:32, :3]).all(), "komşu bloklar farklı")
        np.testing.assert_array_equal(a[:7, :, :3], noise[:7], "dikdörtgenin dışı değişmez")
        np.testing.assert_array_equal(a[:, 170:, :3], noise[:, 170:])
        # Geri döndürülemez: bölgede blok sayısından fazla renk kalmaz (ayrıntı bilgisi tamamen gider).
        cells = len({x // 8 for x in range(13, 170)}) * len({y // 8 for y in range(7, 141)})
        self.assertLessEqual(len(np.unique(region.reshape(-1, 3), axis=0)), cells)

    def test_pixelation_follows_stroke_order(self) -> None:
        pen_before = markup.Shape("pen", "#ff0000", 2, ((0, 20), (200, 20)))
        blur = markup.Shape("blur", "#000", 0, ((0, 0), (200, 100)))
        pen_after = markup.Shape("pen", "#0000ff", 2, ((0, 60), (200, 60)))
        a = _array(markup.render(_white(200, 100), [pen_before, blur, pen_after], (200, 100)))
        self.assertFalse(_redish(a[20, 100]), "önce çizilen çizgi pikselleştirilir (rengi bloğa dağılır)")
        self.assertLess(int(a[20, 100, 1]), 255, "ama izi kalır (blok kırmızımsı)")
        self.assertEqual(tuple(a[60, 100, :3]), (0, 0, 255), "sonra çizilen çizgi keskin kalır")

    def test_preview_blocks_line_up_with_full_resolution(self) -> None:
        noise = _noise(800, 400, seed=7)
        blur = markup.Shape("blur", "#000", 0, ((100, 50), (500, 300)))
        full = _array(markup.render(_qimage(noise), [blur], (800, 400)))
        half_src = np.asarray(Image.fromarray(noise).resize((400, 200), Image.Resampling.BOX))
        half = _array(markup.render(_qimage(half_src), [blur], (800, 400)))
        block = markup.block_size((800, 400))  # 10 px tam boyda, 5 px önizlemede
        self.assertEqual(block, 10.0)
        for x in (100, 110, 120, 300, 490):
            fx, hx = x, x // 2
            self.assertTrue((full[60:70, fx:fx + 10] == full[60, fx]).all(), f"tam boyda blok {x}")
            self.assertTrue((half[30:35, hx:hx + 5] == half[30, hx]).all(), f"önizlemede aynı yerde blok {x}")
            diff = np.abs(full[60, fx, :3].astype(int) - half[30, hx, :3].astype(int)).max()
            self.assertLessEqual(diff, 2, f"önizlemedeki blok kayıttakiyle aynı renkte {x}")

    def test_partially_transparent_images_are_averaged_premultiplied(self) -> None:
        arr = np.zeros((16, 16, 4), np.uint8)
        arr[:, ::2] = (255, 0, 0, 255)  # sütunların yarısı opak kırmızı, yarısı tam saydam (siyah)
        image = _qimage(arr)
        out = markup.render(image, [markup.Shape("blur", "#000", 0, ((0, 0), (16, 16)))], (16, 16))
        a = _array(out)
        self.assertTrue(abs(int(a[0, 0, 3]) - 128) <= 1, "alfa ortalanır")
        self.assertGreater(int(a[0, 0, 0]), 240, "renk saydam piksellerle karartılmaz (premultiplied ortalama)")

    def test_simplify_keeps_the_shape_and_drops_redundant_points(self) -> None:
        line = [(float(i), 0.05 * (i % 2)) for i in range(200)]
        self.assertEqual(markup.simplify(line, 0.35), [line[0], line[-1]])
        corner = [(float(i), 0.0) for i in range(50)] + [(49.0, float(i)) for i in range(1, 50)]
        kept = markup.simplify(corner, 0.35)
        self.assertEqual(kept, [(0.0, 0.0), (49.0, 0.0), (49.0, 49.0)], "köşe kalır")
        self.assertEqual(markup.simplify([(1, 1)], 1.0), [(1, 1)])

    def test_snap_makes_squares_and_45_degree_arrows(self) -> None:
        self.assertEqual(markup.snap_point((0, 0), (30, -10), "rect"), (30, -30))
        x, y = markup.snap_point((0, 0), (100, 10), "arrow")
        self.assertAlmostEqual(y, 0.0, places=6)
        x, y = markup.snap_point((0, 0), (100, 90), "arrow")
        self.assertAlmostEqual(x, y, places=6)


class FileTest(unittest.TestCase):
    """Tam çözünürlüklü kayıt: gerçek dosya pikselleri, EXIF yönü, üst bilgi, saydamlık, özgün dokunulmaz."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_rotated_jpeg_is_marked_in_display_orientation_and_saved_upright(self) -> None:
        # Kayıtlı pikseller 300×200 (yatay), EXIF yönü 6: ekranda 200×300 (dikey) görünür.
        stored = Image.new("RGB", (300, 200), (40, 90, 160))
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "LuminaTest"
        src = self.dir / "dik.jpg"
        stored.save(src, quality=95, exif=exif.tobytes())
        before = src.read_bytes()
        shapes = [markup.Shape("rect", "#ff0000", 6, ((20, 20), (100, 60)))]
        dest = markup.save_marked(src, shapes, (200, 300), 0, self.dir / "dik (düzenlenmiş).jpg")
        self.assertEqual(src.read_bytes(), before, "özgün dosya değişmez")
        with Image.open(dest) as im:
            self.assertEqual(im.size, (200, 300), "kopya ekrandaki yönde, dik")
            self.assertIn(im.getexif().get(0x0112, 1), (1,), "yön etiketi 1")
            self.assertEqual(im.getexif().get(0x010F), "LuminaTest", "EXIF taşınır")
            px = im.convert("RGB").getpixel((60, 20))
        self.assertTrue(_redish(px), f"işaret görülen yerde: {px}")

    def test_view_rotation_is_applied_before_marking(self) -> None:
        src = self.dir / "yatay.png"
        Image.new("RGB", (120, 80), (10, 200, 10)).save(src)
        shapes = [markup.Shape("rect", "#ff0000", 4, ((4, 4), (30, 30)))]  # 80×120 görünümde sol üst
        dest = markup.save_marked(src, shapes, (80, 120), 90, self.dir / "yatay (edited).png")
        with Image.open(dest) as im:
            self.assertEqual(im.size, (80, 120), "görünüm döndürmesi (90°) kopyaya geçer")
            self.assertTrue(_redish(im.convert("RGB").getpixel((4, 15))))
            self.assertEqual(im.convert("RGB").getpixel((60, 100)), (10, 200, 10))

    def test_shapes_scale_when_the_file_is_larger_than_the_preview_model(self) -> None:
        src = self.dir / "buyuk.png"
        Image.new("RGB", (400, 200), (255, 255, 255)).save(src)
        shapes = [markup.Shape("pen", "#0000ff", 2, ((10, 50), (190, 50)))]
        dest = markup.save_marked(src, shapes, (200, 100), 0, self.dir / "buyuk (edited).png")
        with Image.open(dest) as im:
            self.assertEqual(im.size, (400, 200))
            self.assertEqual(im.convert("RGB").getpixel((200, 100)), (0, 0, 255), "model -> dosya ölçeği")

    def test_transparency_is_kept_in_png_and_flattened_onto_white_in_jpeg(self) -> None:
        src = self.dir / "saydam.png"
        rgba = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
        rgba.paste((0, 128, 0, 255), (0, 0, 30, 40))
        rgba.save(src)
        shapes = [markup.Shape("pen", "#ff0000", 3, ((40, 5), (55, 5)))]
        dest = markup.save_marked(src, shapes, (60, 40), 0, self.dir / "saydam (edited).png")
        with Image.open(dest) as im:
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.getpixel((50, 30))[3], 0, "saydamlık korunur")
            self.assertEqual(im.getpixel((48, 5))[:3], (255, 0, 0))
        jpg = markup.save_marked(src, shapes, (60, 40), 0, self.dir / "saydam (edited).jpg")
        with Image.open(jpg) as im:
            self.assertEqual(im.mode, "RGB")
            self.assertTrue(all(c > 245 for c in im.getpixel((50, 30))), "JPEG'de beyaz zemin")

    def test_never_overwrites_the_source(self) -> None:
        src = self.dir / "a.png"
        Image.new("RGB", (20, 20)).save(src)
        with self.assertRaises(ValueError):
            markup.save_marked(src, [], (20, 20), 0, src)

    def test_clipboard_image_is_full_resolution(self) -> None:
        src = self.dir / "c.jpg"
        Image.new("RGB", (640, 480), (200, 200, 200)).save(src, quality=95)
        image = markup.clipboard_image(src, [markup.Shape("rect", "#0000ff", 8, ((100, 100), (300, 200)))],
                                       (320, 240), 0)
        self.assertEqual((image.width(), image.height()), (640, 480))
        self.assertFalse(image.hasAlphaChannel())
        c = image.pixelColor(400, 200)
        self.assertGreater(c.blue(), 200)
        self.assertLess(c.red(), 60)


# ====================================================================================================== ana pencere
def _make_jpg(path: pathlib.Path, size=(640, 400), color=(90, 120, 150)) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    for x in range(0, size[0], 32):  # düz renk olmasın
        img.paste((min(255, x // 3), 40, 200), (x, 0, x + 10, size[1] // 3))
    img.save(path, quality=92)
    return path


class MarkupWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        cls._work = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls.app = QApplication.instance() or QApplication([])
        cls.work = pathlib.Path(cls._work.name)
        from app.core.resume_store import ResumeStore
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.settings.setValue("autoplay_once", False)
        cls.win.set_language("tr")
        cls.win.resize(1100, 700)
        cls.win.show()
        cls.win._resume = ResumeStore(cls.work / "resume.json")  # gerçek kullanıcı verisine yazma

    @classmethod
    def tearDownClass(cls) -> None:
        MessageBox.set_test_hook(None)
        cls.win._markup_end()
        cls.win._edit_end(restore=False)
        cls.win.close()
        cls.win.deleteLater()
        _flush_deletes()
        cls._ini.cleanup()
        cls._work.cleanup()

    def setUp(self) -> None:
        self.addCleanup(MessageBox.set_test_hook, None)
        self.addCleanup(self._leave)

    def _leave(self) -> None:
        w = self.win
        wait(lambda: not w._markup_busy, 15)
        w._markup_end()
        if w._edit_on:
            w._edit_end(restore=True)
        wait(lambda: not w._edit_job_running, 12)
        if w.isFullScreen():
            w.toggle_fullscreen()
            wait(lambda: not w.isFullScreen(), 3)
        if w._gallery_on:
            w.close_gallery()
        w.resize(1100, 700)
        w._toast.hide()
        QCoreApplication.processEvents()

    # ---------------------------------------------------------------- yardımcılar
    def _folder(self, *names: str, size=(640, 400)) -> list[pathlib.Path]:
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        colors = [(90, 120, 150), (150, 90, 60), (60, 140, 80)]
        return [_make_jpg(folder / name, size=size, color=colors[i % 3]) for i, name in enumerate(names)]

    def _open(self, path: pathlib.Path) -> None:
        w = self.win
        w.load_path(path)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == path.name))
        self.assertTrue(wait(lambda: w._can_edit()), "görüntü yüklenmedi")

    def _start(self, path: pathlib.Path):
        self._open(path)
        self.win.start_markup()
        self.assertTrue(self.win._markup_active, "işaretleme açılmadı")
        QCoreApplication.processEvents()
        return self.win._markup_overlay

    @staticmethod
    def _covering_natives(widget) -> list:
        """Widget'ı örten, onun atası olmayan görünür yerel pencereler. Windows fareyi imlecin altındaki en derin yerel
        pencereye verir; Qt olayı yalnızca onun içindeki widget'lara dağıtır. Böyle bir pencere varsa tık widget'a hiç
        ulaşmaz (1.3.0: katman sahnenin çocuğuydu, video yüzeyi yüzünden yerel olan yığın onu örtüyordu)."""
        from PyQt6.QtCore import QRect
        from PyQt6.QtWidgets import QWidget

        def global_rect(x):
            return QRect(x.mapToGlobal(QPoint(0, 0)), x.size())

        area = global_rect(widget)
        own = widget if widget.windowHandle() is not None else widget.nativeParentWidget()
        found = []
        for other in widget.window().findChildren(QWidget):
            if other.windowHandle() is None or not other.isVisible() or other is own:
                continue
            if other.isAncestorOf(widget) or widget.isAncestorOf(other):
                continue
            if global_rect(other).intersects(area):
                found.append(f"{type(other).__name__}:{other.objectName()}")
        return found

    @staticmethod
    def _send(overlay, kind, pos: QPointF, button, buttons, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
        event = QMouseEvent(kind, pos, overlay.mapToGlobal(pos), button, buttons, modifiers)
        QApplication.sendEvent(overlay, event)

    def _draw(self, overlay, tool: str, points, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
        """Görüntü koordinatlarındaki noktalardan fareyle çizer."""
        overlay.set_tool(tool)
        pts = [overlay.to_widget(p) for p in points]
        left = Qt.MouseButton.LeftButton
        self._send(overlay, QEvent.Type.MouseButtonPress, pts[0], left, left, modifiers)
        for p in pts[1:]:
            self._send(overlay, QEvent.Type.MouseMove, p, Qt.MouseButton.NoButton, left, modifiers)
        self._send(overlay, QEvent.Type.MouseButtonRelease, pts[-1], left, Qt.MouseButton.NoButton, modifiers)

    def _click(self, overlay, point) -> None:
        pos = overlay.to_widget(point)
        left = Qt.MouseButton.LeftButton
        self._send(overlay, QEvent.Type.MouseButtonPress, pos, left, left)
        self._send(overlay, QEvent.Type.MouseButtonRelease, pos, left, Qt.MouseButton.NoButton)

    def _screen_pixel(self, overlay, point) -> tuple[int, int, int]:
        """Katmanın ekrandaki hâlinde, görüntü koordinatındaki noktanın rengi."""
        grab = overlay.grab().toImage()
        pos = overlay.to_widget(point)
        dpr = grab.devicePixelRatio()
        c = grab.pixelColor(int(pos.x() * dpr), int(pos.y() * dpr))
        return c.red(), c.green(), c.blue()

    # ---------------------------------------------------------------- aç / kapat

    def test_overlay_reachable_by_real_mouse(self) -> None:
        """Katmanı ve araç çubuğunu örten yerel pencere yok: gerçek tık onlara ulaşır (testler olayı widget'a doğrudan
        yolladığı için bunu ancak bu yapı denetimi yakalar)."""
        w = self.win
        w.player.widget.winId()  # uygulamadaki gibi: video yüzeyi yerel pencere (mpv'siz kopyada da) -> ataları da yerel
        overlay = self._start(self._folder("ulas.jpg")[0])
        self.assertIsNotNone(w.stage.stack.windowHandle(), "yığın yerel değil: denetim anlamsız")
        self.assertEqual(self._covering_natives(overlay), [])
        self.assertEqual(self._covering_natives(overlay.toolbar.btn_save), [])

    def test_p_opens_markup_and_escape_closes_without_asking_when_empty(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_P)
        self.assertTrue(w._markup_active, "P işaretlemeyi açar")
        overlay = w._markup_overlay
        self.assertTrue(overlay.isVisible())
        self.assertFalse(w.canvas.isVisible(), "tuval gizlenir: fare eylemleri işlemez")
        self.assertFalse(w.bottom_dock.isEnabled(), "alt çubuk kapalı")
        self.assertIs(w.focusWidget(), overlay)
        self.assertEqual(overlay.model_size(), (640, 400))
        self.assertEqual(overlay.tool(), "pen")
        self.assertEqual(overlay.color(), markup.DEFAULT_COLOR)
        self.assertFalse(overlay.toolbar.btn_save.isEnabled(), "işaret yokken Kaydet kapalı")
        with mock.patch.object(w, "_markup_ask_unsaved") as ask:
            QTest.keyClick(overlay, Qt.Key.Key_Escape)
            ask.assert_not_called()
        self.assertFalse(w._markup_active)
        self.assertTrue(w.canvas.isVisible())
        self.assertTrue(w.bottom_dock.isEnabled())
        _flush_deletes()
        QTest.keyClick(w, Qt.Key.Key_P)
        self.assertTrue(w._markup_active, "yeniden açılır")
        w._markup_overlay.toolbar.btn_cancel.click()
        self.assertFalse(w._markup_active, "İptal düğmesi de kapatır")

    def test_escape_with_marks_asks_and_obeys_each_answer(self) -> None:
        w = self.win
        for answer in ("cancel", "discard", "save"):
            with self.subTest(answer=answer):
                (a,) = self._folder("a.jpg")
                before = a.read_bytes()
                overlay = self._start(a)
                self._draw(overlay, "pen", [(50, 50), (200, 60), (300, 80)])
                self.assertTrue(overlay.has_marks())
                with mock.patch.object(w, "_markup_ask_unsaved", return_value=answer) as ask:
                    QTest.keyClick(overlay, Qt.Key.Key_Escape)
                    self.assertEqual(ask.call_count, 1)
                if answer == "cancel":
                    self.assertTrue(w._markup_active, "vazgeç: kip sürer, işaret kalır")
                    self.assertEqual(len(overlay.shapes()), 1)
                elif answer == "discard":
                    self.assertFalse(w._markup_active)
                    self.assertEqual(sorted(p.name for p in a.parent.iterdir()), ["a.jpg"], "dosya yazılmaz")
                else:
                    self.assertTrue(wait(lambda: not w._markup_active, 15), "kopya kaydedilip kip kapanır")
                    self.assertTrue((a.parent / "a (düzenlenmiş).jpg").is_file())
                self.assertEqual(a.read_bytes(), before, "özgün dosya hiç değişmez")
                self._leave()

    def test_save_writes_a_marked_copy_and_keeps_the_original(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        before = a.read_bytes()
        overlay = self._start(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 1))
        self._draw(overlay, "rect", [(100, 150), (400, 300)])
        self.assertTrue(overlay.toolbar.btn_save.isEnabled())
        self.assertEqual(overlay.toolbar.btn_save.property("active"), "true", "birincil düğme dolgulu")
        QTest.keyClick(overlay, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(w._markup_busy, "kayıt arka planda")
        self.assertFalse(overlay.toolbar.btn_save.isEnabled(), "kayıt sürerken ikinci kez basılamaz")
        self.assertTrue(wait(lambda: not w._markup_active, 15))
        dest = a.parent / "a (düzenlenmiş).jpg"
        self.assertTrue(dest.is_file())
        self.assertEqual(a.read_bytes(), before, "özgün bayt bayt aynı")
        self.assertEqual(w._toast.text(), w.t("edit_saved").format(dest.name))
        self.assertTrue(w._toast.is_visible())
        self.assertEqual(w.current_file(), a, "özgün fotoğraf gösterilmeye devam eder")
        with Image.open(dest) as im:
            self.assertEqual(im.size, (640, 400), "tam çözünürlük")
            rgb = im.convert("RGB")
            self.assertTrue(_redish(rgb.getpixel((250, 300))), "dikdörtgenin alt kenarı kırmızı")
            inside = rgb.getpixel((250, 250))
        with Image.open(a) as im:
            orig = im.convert("RGB").getpixel((250, 250))
        self.assertTrue(all(abs(x - y) < 12 for x, y in zip(inside, orig)), "dikdörtgenin içi özgün")
        self.assertTrue(wait(lambda: any(p.name == dest.name for p in w.image_files), 10),
                        "yeni kopya klasör listesine eklenir")
        # Aynı ad doluysa sıradaki ad
        overlay = self._start(a)
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        overlay.toolbar.btn_save.click()
        self.assertTrue(wait(lambda: not w._markup_active, 15))
        self.assertTrue((a.parent / "a (düzenlenmiş) 2.jpg").is_file())

    def test_save_failure_keeps_the_mode_and_the_marks(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        with mock.patch.object(markup, "save_marked", side_effect=OSError("disk dolu")):
            overlay.toolbar.btn_save.click()
            self.assertTrue(wait(lambda: bool(shown), 10))
        self.assertTrue(shown[0].startswith(w.t("edit_fail").split("{}")[0]))
        self.assertTrue(w._markup_active, "hata: kip ve işaretler kalır")
        self.assertFalse(w._markup_busy)
        self.assertEqual(len(overlay.shapes()), 1)
        self.assertTrue(overlay.toolbar.btn_save.isEnabled())

    def test_copy_puts_the_full_resolution_marked_image_on_the_clipboard(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg", size=(1600, 1000))
        overlay = self._start(a)
        self.assertLess(overlay.view_scale(), 1.0, "önizleme küçültülmüş")
        self._draw(overlay, "rect", [(200, 200), (1000, 700)])
        QApplication.clipboard().clear()
        QTest.keyClick(overlay, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(wait(lambda: not w._markup_busy, 15))
        image = QApplication.clipboard().image()
        self.assertEqual((image.width(), image.height()), (1600, 1000), "tam çözünürlük")
        c = image.pixelColor(600, 700)
        self.assertTrue(_redish((c.red(), c.green(), c.blue())), "işaret panodaki görüntüde")
        self.assertTrue(w._markup_active, "kopyalamak kipi kapatmaz")
        self.assertEqual(w._toast.text(), w.t("copied_image"))
        self.assertEqual(sorted(p.name for p in a.parent.iterdir()), ["a.jpg"], "dosya yazılmaz")

    # ---------------------------------------------------------------- araçlar
    def test_tools_draw_into_the_preview(self) -> None:
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        self._draw(overlay, "pen", [(40, 350), (200, 350), (300, 352)])
        self._draw(overlay, "arrow", [(400, 350), (600, 350)])
        self._draw(overlay, "ellipse", [(420, 200), (620, 300)])
        self._draw(overlay, "highlighter", [(20, 250), (300, 250)])
        self.assertEqual([s.kind for s in overlay.shapes()], ["pen", "arrow", "ellipse", "highlighter"])
        for point in ((200, 350), (500, 350), (420, 250)):
            self.assertTrue(_redish(self._screen_pixel(overlay, point)), f"önizlemede {point} kırmızı")
        # Bulanıklaştır: önizlemede de pikselleştirir (ayrıntı gider).
        before = _array(overlay.composite_image())
        self._draw(overlay, "blur", [(0, 0), (640, 133)])
        after = _array(overlay.composite_image())
        s = overlay.view_scale()
        top = int(133 * s) - 2
        self.assertGreater(np.abs(after[:top].astype(int) - before[:top].astype(int)).mean(), 5)
        self.assertEqual(overlay.shapes()[-1].kind, "blur")
        r = overlay.shapes()[-1].rect()
        self.assertEqual((r.left(), r.top(), r.right(), r.bottom()), (0.0, 0.0, 640.0, 133.0))
        # Bulanıklaştırma görüntünün dışına taşmaz.
        self._draw(overlay, "blur", [(500, 300), (900, 900)])
        r = overlay.shapes()[-1].rect()
        self.assertEqual((r.right(), r.bottom()), (640.0, 400.0))
        # Yanlışlıkla tık: boyutsuz şekil eklenmez; kalemde nokta olur.
        count = len(overlay.shapes())
        for tool in ("arrow", "rect", "ellipse", "blur"):
            self._draw(overlay, tool, [(100, 100), (100.5, 100.5)])
        self.assertEqual(len(overlay.shapes()), count)
        self._draw(overlay, "pen", [(100, 100)])
        self.assertEqual(len(overlay.shapes()), count + 1)

    def test_shift_makes_squares(self) -> None:
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        self._draw(overlay, "rect", [(100, 100), (200, 150)], Qt.KeyboardModifier.ShiftModifier)
        r = overlay.shapes()[-1].rect()
        self.assertAlmostEqual(r.width(), r.height(), delta=0.01)

    def test_keys_pick_tools_colors_and_sizes(self) -> None:
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        for key, tool in ((Qt.Key.Key_H, "highlighter"), (Qt.Key.Key_A, "arrow"), (Qt.Key.Key_R, "rect"),
                          (Qt.Key.Key_E, "ellipse"), (Qt.Key.Key_T, "text"), (Qt.Key.Key_B, "blur"),
                          (Qt.Key.Key_P, "pen")):
            QTest.keyClick(overlay, key)
            self.assertEqual(overlay.tool(), tool)
            self.assertEqual(overlay.toolbar.tool_buttons[tool].property("active"), "true", "seçili araç vurgulu")
        QTest.keyClick(overlay, Qt.Key.Key_5)
        self.assertEqual(overlay.color(), markup.COLORS[4][1])
        self.assertTrue(overlay.toolbar.swatches[4].selected)
        self.assertFalse(overlay.toolbar.swatches[0].selected)
        self.assertEqual(overlay.level(), markup.DEFAULT_WIDTH)
        QTest.keyClick(overlay, Qt.Key.Key_BracketRight)
        QTest.keyClick(overlay, Qt.Key.Key_BracketRight)
        QTest.keyClick(overlay, Qt.Key.Key_BracketRight)
        self.assertEqual(overlay.level(), markup.WIDTH_LEVELS - 1, "en büyükte durur")
        # Türkçe klavyede [ AltGr ile gelir (Ctrl+Alt)
        QTest.keyClick(overlay, Qt.Key.Key_BracketLeft,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        self.assertEqual(overlay.level(), markup.WIDTH_LEVELS - 2)
        self.assertEqual(overlay.toolbar.size_buttons[markup.WIDTH_LEVELS - 2].property("active"), "true")
        overlay.toolbar.swatches[7].click()
        self.assertEqual(overlay.color(), "#000000")
        overlay.toolbar.tool_buttons["ellipse"].click()
        self.assertEqual(overlay.tool(), "ellipse")
        self._draw(overlay, "pen", [(10, 10), (50, 10)])
        shape = overlay.shapes()[-1]
        self.assertEqual(shape.color, "#000000")
        self.assertAlmostEqual(shape.width, markup.stroke_width((640, 400), markup.WIDTH_LEVELS - 2))

    # ---------------------------------------------------------------- geçmiş
    def test_undo_redo_and_clear(self) -> None:
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        bar = overlay.toolbar
        self.assertFalse(bar.btn_undo.isEnabled())
        self.assertFalse(bar.btn_clear.isEnabled())
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        self._draw(overlay, "rect", [(100, 100), (200, 200)])
        self.assertEqual(len(overlay.shapes()), 2)
        QTest.keyClick(overlay, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual([s.kind for s in overlay.shapes()], ["pen"])
        self.assertTrue(bar.btn_redo.isEnabled())
        QTest.keyClick(overlay, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual([s.kind for s in overlay.shapes()], ["pen", "rect"])
        QTest.keyClick(overlay, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(overlay, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(overlay.shapes()), 2, "Ctrl+Shift+Z de yineler")
        bar.btn_clear.click()
        self.assertEqual(overlay.shapes(), [])
        self.assertFalse(overlay.has_marks())
        self.assertFalse(bar.btn_save.isEnabled())
        self.assertTrue(bar.btn_undo.isEnabled(), "temizlemek geri alınabilir")
        bar.btn_undo.click()
        self.assertEqual([s.kind for s in overlay.shapes()], ["pen", "rect"])
        bar.btn_redo.click()
        self.assertEqual(overlay.shapes(), [])
        bar.btn_undo.click()
        self._draw(overlay, "ellipse", [(300, 100), (400, 200)])
        self.assertFalse(bar.btn_redo.isEnabled(), "yeni çizim yinelenecekleri siler")
        # Preview: geri alınan şekil ekrandan gider.
        self.assertTrue(_redish(self._screen_pixel(overlay, (150, 200))))
        bar.btn_undo.click()
        bar.btn_undo.click()
        self.assertFalse(_redish(self._screen_pixel(overlay, (150, 200))), "geri alınan dikdörtgen görünmez")

    def test_drawing_does_not_rebuild_the_preview(self) -> None:
        """Fare hareketinde tüm şekiller yeniden çizilmez; yeni şekil bileşiğin üstüne eklenir."""
        (a,) = self._folder("a.jpg", size=(4000, 2500))
        overlay = self._start(a)
        for i in range(5):
            self._draw(overlay, "rect", [(100 + i * 50, 100), (600 + i * 50, 600)])
        overlay.repaint()
        builds = overlay.render_count
        calls = []
        real = markup.render

        def spy(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        points = [(200 + i * 7.0, 900 + (i % 9) * 20.0) for i in range(400)]
        with mock.patch.object(markup, "render", side_effect=spy):
            start = time.perf_counter()
            overlay.set_tool("pen")
            pts = [overlay.to_widget(p) for p in points]
            left = Qt.MouseButton.LeftButton
            self._send(overlay, QEvent.Type.MouseButtonPress, pts[0], left, left)
            for p in pts[1:]:
                self._send(overlay, QEvent.Type.MouseMove, p, Qt.MouseButton.NoButton, left)
                overlay.repaint()
            self._send(overlay, QEvent.Type.MouseButtonRelease, pts[-1], left, Qt.MouseButton.NoButton)
            overlay.repaint()
            elapsed = time.perf_counter() - start
        self.assertEqual(calls, [], "fare hareketinde bileşik baştan kurulmaz")
        self.assertEqual(overlay.render_count, builds)
        self.assertLess(elapsed, 8.0, f"400 adımlık çizgi akıcı: {elapsed:.2f} s")
        stroke = overlay.shapes()[-1]
        self.assertLess(len(stroke.points), len(points), "bırakınca sadeleştirilir")
        self.assertGreater(len(stroke.points), 10)

    # ---------------------------------------------------------------- metin
    def test_text_is_typed_inline_and_enter_or_click_away_commits(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        QTest.keyClick(overlay, Qt.Key.Key_T)
        self._click(overlay, (100, 200))
        editor = overlay.editor()
        self.assertIsNotNone(editor, "tıklanan yerde metin kutusu açılır")
        self.assertIs(w.focusWidget(), editor)
        QTest.keyClicks(editor, "Phase")  # P / H / A / E araç tuşu değil, yazı olur
        editor.insert(" ğüşıöç")
        self.assertEqual(overlay.tool(), "text")
        self.assertTrue(overlay.has_marks(), "yazılmakta olan metin de kaydedilecek sayılır")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertIsNone(overlay.editor())
        shape = overlay.shapes()[-1]
        self.assertEqual((shape.kind, shape.text), ("text", "Phase ğüşıöç"))
        self.assertEqual(shape.points[0], (100.0, 200.0))
        self.assertEqual(shape.width, markup.text_size((640, 400), markup.DEFAULT_WIDTH))
        self.assertIs(w.focusWidget(), overlay, "odak katmana döner")
        # Esc yalnızca bu metinden vazgeçer: kip açık kalır.
        self._click(overlay, (100, 300))
        QTest.keyClicks(overlay.editor(), "iptal")
        QTest.keyClick(overlay.editor(), Qt.Key.Key_Escape)
        self.assertIsNone(overlay.editor())
        self.assertEqual(len(overlay.shapes()), 1)
        self.assertTrue(w._markup_active)
        # Başka yere tıklamak yerleştirir ve yeni kutu açmaz.
        self._click(overlay, (300, 100))
        QTest.keyClicks(overlay.editor(), "abc")
        self._click(overlay, (500, 300))
        self.assertIsNone(overlay.editor(), "tık yalnızca yerleştirir")
        self.assertEqual(overlay.shapes()[-1].text, "abc")
        # Boş metin eklenmez.
        self._click(overlay, (300, 300))
        QTest.keyClick(overlay.editor(), Qt.Key.Key_Return)
        self.assertEqual(len(overlay.shapes()), 2)
        # Kayıt, yazılmakta olan metni de içerir.
        self._click(overlay, (50, 50))
        QTest.keyClicks(overlay.editor(), "son")
        self.assertEqual([s.text for s in overlay.shapes() if s.kind == "text"][-1], "son")

    def test_text_lands_where_it_was_typed(self) -> None:
        """Kutudaki yazı ile yerleşen yazı aynı yerde ve aynı boyda (yaklaşık; yazı tipi ipucu farkı kadar)."""
        (a,) = self._folder("a.jpg", size=(1600, 1000))
        overlay = self._start(a)
        overlay.set_color("#ffffff")
        overlay.set_tool("text")
        self._click(overlay, (300, 500))
        QTest.keyClicks(overlay.editor(), "HHHH")
        overlay.editor().setReadOnly(True)  # yanıp sönen imleç ölçümü bozmasın (yazının yeri değişmez)
        QCoreApplication.processEvents()

        def ink_box(image: QImage):
            arr = _array(image)
            white = (arr[..., 0] > 200) & (arr[..., 1] > 200) & (arr[..., 2] > 200)
            ys, xs = np.nonzero(white)
            return xs.min(), ys.min(), xs.max(), ys.max()

        rect = overlay.image_rect().toAlignedRect()
        typed = ink_box(overlay.grab(rect).toImage())
        overlay.commit_text()
        QCoreApplication.processEvents()
        placed = ink_box(overlay.grab(rect).toImage())
        for got, want in zip(placed, typed):
            self.assertLessEqual(abs(int(got) - int(want)), 3, f"yazı yerinde kalır: {typed} -> {placed}")

    # ---------------------------------------------------------------- eşleme
    def test_marks_stay_on_the_image_through_resize_and_fullscreen(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        self._draw(overlay, "rect", [(100, 100), (300, 250)])
        shape = overlay.shapes()[0]
        edge = (200, 250)  # alt kenarın ortası
        for step in ("start", "small", "large", "fullscreen", "back"):
            with self.subTest(step=step):
                if step == "small":
                    w.resize(700, 520)
                elif step == "large":
                    w.resize(1300, 860)
                elif step == "fullscreen":
                    w.toggle_fullscreen()
                    self.assertTrue(wait(lambda: w.isFullScreen(), 3))
                elif step == "back":
                    w.toggle_fullscreen()
                    self.assertTrue(wait(lambda: not w.isFullScreen(), 3))
                wait(lambda: False, 0.15)
                self.assertEqual(overlay.geometry(), w.stage.rect(), "katman sahneyi kaplar")
                for p in ((0, 0), (640, 400), (123.5, 321.25)):
                    back = overlay.to_model(overlay.to_widget(p))
                    self.assertAlmostEqual(back[0], p[0], places=6)
                    self.assertAlmostEqual(back[1], p[1], places=6)
                rect = overlay.image_rect()
                self.assertAlmostEqual(rect.width() / rect.height(), 640 / 400, places=2, msg="oran korunur")
                self.assertTrue(QRectF(overlay.rect()).contains(rect), "fotoğrafın tamamı görünür")
                self.assertFalse(rect.intersects(QRectF(overlay.toolbar.geometry())), "araç çubuğu fotoğrafı örtmez")
                self.assertTrue(_redish(self._screen_pixel(overlay, edge)), "işaret aynı yerde")
                self.assertFalse(_redish(self._screen_pixel(overlay, (200, 175))))
                self.assertEqual(overlay.shapes()[0], shape, "şekil görüntü koordinatlarında: değişmez")
        if w.isFullScreen():
            w.toggle_fullscreen()

    def test_fullscreen_keeps_the_dock_hidden_and_restores_it_after(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.toggle_fullscreen()
        self.assertTrue(wait(lambda: w.isFullScreen(), 3))
        w.start_markup()
        self.assertTrue(w._markup_active)
        self.assertFalse(w._dock_host.isVisible(), "tam ekranda alt çubuk çizimi örtmez")
        w._show_fullscreen_chrome()
        self.assertFalse(w._dock_host.isVisible(), "fare hareketi alt çubuğu geri getirmez")
        overlay = w._markup_overlay
        self.assertGreaterEqual(overlay.toolbar.y(), 52, "üstteki kapsüllerin altında")
        w._markup_end()
        self.assertTrue(w._dock_host.isVisible(), "kip bitince alt çubuk döner")
        w.toggle_fullscreen()
        self.assertTrue(wait(lambda: not w.isFullScreen(), 3))

    def test_view_rotation_is_inherited(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w._rotate_current(90)
        QCoreApplication.processEvents()
        w.start_markup()
        self.assertTrue(w._markup_active)
        overlay = w._markup_overlay
        self.assertEqual(overlay.model_size(), (400, 640), "döndürülmüş görünüm işaretlenir")
        self._draw(overlay, "rect", [(20, 20), (200, 100)])
        overlay.toolbar.btn_save.click()
        self.assertTrue(wait(lambda: not w._markup_active, 15))
        with Image.open(a.parent / "a (düzenlenmiş).jpg") as im:
            self.assertEqual(im.size, (400, 640))
        self.assertEqual(w.canvas._rotation, 90, "tuvalin görünümü değişmez")

    # ---------------------------------------------------------------- kısayollar
    def test_window_shortcuts_do_nothing_while_marking_up(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        overlay = self._start(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2))
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        targets = [overlay, w]
        # Güvenlik ağı: kapı tutmazsa silme onayı / yeniden adlandırma kutusu testi kilitlemesin
        MessageBox.set_test_hook(lambda _box: MessageBox.StandardButton.Cancel)
        with mock.patch.object(w, "delete_current") as delete, \
                mock.patch.object(w, "permanently_delete_current") as delete_perm, \
                mock.patch.object(w, "undo_delete") as undo_delete, \
                mock.patch.object(w, "_markup_ask_unsaved", return_value="cancel"):
            for target in targets:
                for key, mods in ((Qt.Key.Key_D, None), (Qt.Key.Key_Right, None), (Qt.Key.Key_Left, None),
                                  (Qt.Key.Key_PageDown, None), (Qt.Key.Key_End, None), (Qt.Key.Key_Delete, None),
                                  (Qt.Key.Key_Delete, Qt.KeyboardModifier.ShiftModifier), (Qt.Key.Key_L, None),
                                  (Qt.Key.Key_R, Qt.KeyboardModifier.ControlModifier), (Qt.Key.Key_G, None),
                                  (Qt.Key.Key_F, None), (Qt.Key.Key_I, None), (Qt.Key.Key_Space, None),
                                  (Qt.Key.Key_0, None), (Qt.Key.Key_Plus, None), (Qt.Key.Key_F5, None),
                                  (Qt.Key.Key_F2, None)):
                    QTest.keyClick(target, key, mods or Qt.KeyboardModifier.NoModifier)
                    QCoreApplication.processEvents()
                    self.assertTrue(w._markup_active, f"{key} kipten çıkarmaz")
                    self.assertEqual(w.current_file().name, "a.jpg", f"{key} gezinmez")
            delete.assert_not_called()
            delete_perm.assert_not_called()
            undo_delete.assert_not_called()
        self.assertTrue(a.is_file() and b.is_file())
        self.assertFalse(w._gallery_on)
        self.assertFalse(w._details_on)
        self.assertFalse(w._edit_on)
        self.assertEqual(w.canvas._rotation, 0)
        self.assertFalse(w._slideshow_timer.isActive())
        self.assertFalse(w.is_favorite(a), "F sık kullanılanlara eklemez")
        # Ctrl+Z işaretlemenin geri almasıdır (silmeyi geri al değil).
        count = len(overlay.shapes())
        QTest.keyClick(w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(overlay.shapes()), count - 1)
        # Odak araç çubuğundaki bir düğmedeyken de (Tab) Delete dosyayı silmez.
        with mock.patch.object(w, "delete_current") as delete:
            overlay.focus_step(True)
            focused = w.focusWidget()
            self.assertTrue(overlay.toolbar.isAncestorOf(focused))
            QTest.keyClick(focused, Qt.Key.Key_Delete)
            QTest.keyClick(focused, Qt.Key.Key_D)
            delete.assert_not_called()
        self.assertEqual(w.current_file().name, "a.jpg")

    def test_shortcut_overrides_are_taken_except_the_window_keys(self) -> None:
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)

        def kept(widget, key, mods=Qt.KeyboardModifier.NoModifier) -> bool:
            event = QKeyEvent(QEvent.Type.ShortcutOverride, key, mods)
            event.ignore()
            QApplication.sendEvent(widget, event)
            return event.isAccepted()

        for key in (Qt.Key.Key_Delete, Qt.Key.Key_D, Qt.Key.Key_Right, Qt.Key.Key_E, Qt.Key.Key_Space):
            self.assertTrue(kept(overlay, key), f"{key}: pencere kısayolu çalışmaz")
        self.assertTrue(kept(overlay, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier))
        self.assertFalse(kept(overlay, Qt.Key.Key_F11), "F11 pencerenin")
        self.assertFalse(kept(overlay, Qt.Key.Key_F4, Qt.KeyboardModifier.AltModifier))
        self.assertFalse(kept(overlay, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier))
        # Araç çubuğu düğmesi odaktayken: düğme Boşluk/Enter'ı, gerisini katman tutar.
        button = overlay.toolbar.btn_undo
        self.assertTrue(kept(button, Qt.Key.Key_Delete))
        self.assertFalse(kept(button, Qt.Key.Key_F11))
        # Odak katmanın dışındaki bir denetimdeyken de (ör. tıklanan pencere düğmesi) pencere tuşu alır, kısayol çalışmaz.
        self.assertTrue(kept(self.win, Qt.Key.Key_Delete))
        self.assertTrue(kept(self.win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier))
        self.assertFalse(kept(self.win, Qt.Key.Key_F11))
        self.assertTrue(self.win._markup_blocks(Qt.Key.Key_Delete))
        self.assertFalse(self.win._markup_blocks(Qt.Key.Key_F11))

    def test_wheel_and_context_menu_do_nothing(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003
                captured.append(self)

        center = overlay.image_rect().center()
        with mock.patch.object(mw, "QMenu", Spy):
            QTest.mouseClick(overlay, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, center.toPoint())
            menu_event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center.toPoint(),
                                           overlay.mapToGlobal(center.toPoint()))
            QApplication.sendEvent(overlay, menu_event)
            QCoreApplication.processEvents()
        self.assertEqual(captured, [], "sağ tık menüsü açılmaz")
        self.assertTrue(menu_event.isAccepted(), "olay pencereye (fotoğraf menüsüne) geçmez")
        rect = overlay.image_rect()
        wheel = QWheelEvent(center, overlay.mapToGlobal(center), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(overlay, wheel)
        self.assertTrue(wheel.isAccepted())
        self.assertEqual(overlay.image_rect(), rect, "tekerlek yakınlaştırmaz")
        self.assertTrue(w._markup_active)
        self.assertEqual(overlay.shapes(), [], "sağ tık çizmez")

    # ---------------------------------------------------------------- giriş noktaları
    def _menu_rows(self, which: str, actions: bool = False):
        from app.ui import main_window as mw

        w = self.win
        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003
                captured.append(self)

        with mock.patch.object(mw, "QMenu", Spy):
            if which == "photo":
                w.show_photo_menu(w.mapToGlobal(w.rect().center()))
            else:
                w.show_settings_menu()
        if actions:
            return captured[0].actions()
        return {act.text(): act for act in captured[0].actions()}

    def test_photo_menu_and_more_menu_offer_markup(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        for which in ("photo", "more"):
            with self.subTest(menu=which):
                rows = self._menu_rows(which)
                self.assertIn(w.t("markup"), rows)
                act = rows[w.t("markup")]
                self.assertEqual(act.shortcut().toString(), "P")
                self.assertFalse(act.icon().isNull())
                self.assertTrue(act.isEnabled())
                act.trigger()
                self.assertTrue(w._markup_active)
                w._markup_end()
        # Fotoğraf menüsünde Düzenle'nin hemen ardında
        texts = [act.text() for act in self._menu_rows("photo", actions=True)]
        self.assertEqual(texts.index(w.t("markup")), texts.index(w.t("edit")) + 1)
        # Canlı Fotoğraf oynarken de açık (Düzenle gibi): İşaretle önce oynatmayı durdurur
        # (bkz. test_start_stops_a_paused_live_clip_first)
        with mock.patch.object(w, "_playing", True):
            self.assertTrue(self._menu_rows("photo")[w.t("markup")].isEnabled())

    def test_video_gif_and_livp_have_no_markup(self) -> None:
        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        gif = folder / "anim.gif"
        frames = [Image.new("P", (40, 30), i) for i in (1, 2)]
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0)
        w.load_path(gif)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "anim.gif"))
        QCoreApplication.processEvents()
        self.assertNotIn(w.t("markup"), self._menu_rows("photo"), "hareketli GIF'te yok")
        self.assertNotIn(w.t("markup"), self._menu_rows("more"))
        QTest.keyClick(w, Qt.Key.Key_P)
        self.assertFalse(w._markup_active, "P bir şey yapmaz")
        for name in ("clip.mp4", "clip.mov", "live.livp", "drawing.svg"):
            with mock.patch.object(w, "current_file", return_value=folder / name):
                self.assertFalse(w._markup_offered(), name)
                w.start_markup()
                self.assertFalse(w._markup_active, name)

    def test_edit_panel_button_closes_the_edit_first(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        with Image.open(a) as im:
            original = im.convert("RGB").getpixel((300, 300))
        w.toggle_edit()
        self.assertTrue(w._edit_on)
        panel = w.edit_panel
        self.assertTrue(panel.btn_markup.isVisible())
        self.assertEqual(panel.btn_markup.text(), "İşaretle")
        self.assertIn("(P)", panel.btn_markup.toolTip())
        self.assertIn(panel.btn_markup, panel.focus_order())
        order = panel.focus_order()
        self.assertEqual(order.index(panel.btn_markup), order.index(panel.btn_crop) + 1, "Kırp'ın yanında")
        self.assertTrue(wait(lambda: not w._edit_source_pending and not w._edit_job_running, 15))
        # Değişiklik yok: sormadan panel kapanır, işaretleme açılır.
        with mock.patch.object(w, "_edit_ask_unsaved") as ask:
            panel.btn_markup.click()
            ask.assert_not_called()
        self.assertFalse(w._edit_on)
        self.assertTrue(w._markup_active)
        w._markup_end()
        # Kaydedilmemiş ayar: önce sorulur.
        w.toggle_edit()
        self.assertTrue(wait(lambda: not w._edit_source_pending and not w._edit_job_running, 15))
        panel.rows["exposure"].slider.setValue(int(round(60 / panel.rows["exposure"].scale)))
        self.assertTrue(w._edit_dirty())
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="cancel") as ask:
            panel.btn_markup.click()
            self.assertEqual(ask.call_count, 1)
        self.assertTrue(w._edit_on, "vazgeç: düzenleme sürer")
        self.assertFalse(w._markup_active)
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="discard"):
            panel.btn_markup.click()
        self.assertFalse(w._edit_on)
        self.assertTrue(w._markup_active, "kaydetme: işaretleme özgün dosyada açılır")
        overlay = w._markup_overlay
        got = overlay._base.pixelColor(300, 300)
        self.assertLessEqual(max(abs(got.red() - original[0]), abs(got.green() - original[1]),
                                 abs(got.blue() - original[2])), 6, "işaretleme ayarlanmamış özgün görüntüde")
        # Kip açıkken düzenleme ve kırpma açılmaz.
        self.assertFalse(w._can_edit())
        self.assertFalse(w._can_crop())
        w.toggle_edit()
        self.assertFalse(w._edit_on)

    def test_edit_panel_markup_button_follows_the_panel_state(self) -> None:
        from app.ui.edit_panel import EditPanel

        panel = EditPanel()
        self.addCleanup(panel.deleteLater)
        got = []
        panel.markup_requested.connect(lambda: got.append(1))
        panel.set_state(busy=False, crop=False)
        self.assertTrue(panel.btn_markup.isEnabled())
        panel.btn_markup.click()
        self.assertEqual(got, [1])
        panel.set_state(busy=True)
        self.assertFalse(panel.btn_markup.isEnabled(), "kayıt sürerken kapalı")
        panel.set_state(busy=False, crop=True)
        self.assertFalse(panel.btn_markup.isEnabled(), "kırpma çerçevesi açıkken kapalı")

    # ---------------------------------------------------------------- ayrılma
    def test_leaving_is_guarded(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        overlay = self._start(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2))
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        with mock.patch.object(w, "_markup_ask_unsaved", return_value="cancel") as ask:
            w.next_image()
            w.open_gallery()
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted(), "vazgeç: pencere kapanmaz")
            self.assertEqual(ask.call_count, 3)
            self.assertFalse(w._gallery_on)
            self.assertEqual(w.current_file().name, "a.jpg")
            self.assertTrue(w._markup_active)
        with mock.patch.object(w, "_markup_ask_unsaved", return_value="discard"):
            w.next_image()
        self.assertFalse(w._markup_active)
        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"))
        self.assertTrue(wait(lambda: w.canvas.isVisible()))
        # İşaret yoksa sormadan ayrılır.
        self.assertTrue(wait(lambda: w._can_edit()))
        w.start_markup()
        with mock.patch.object(w, "_markup_ask_unsaved") as ask:
            w.prev_image()
            ask.assert_not_called()
        self.assertFalse(w._markup_active)
        self.assertTrue(wait(lambda: w.current_file().name == "a.jpg"))

    def test_save_then_continue_navigating(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        overlay = self._start(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2))
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        with mock.patch.object(w, "_markup_ask_unsaved", return_value="save"):
            w.next_image()
            self.assertEqual(w.current_file().name, "a.jpg", "önce kayıt")
            self.assertTrue(wait(lambda: not w._markup_active, 15))
        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"), "kayıttan sonra gezinme sürer")
        self.assertTrue((a.parent / "a (düzenlenmiş).jpg").is_file())

    # ---------------------------------------------------------------- araç çubuğu
    def test_toolbar_keyboard_focus_order(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        bar = overlay.toolbar
        self.assertIs(w.focusWidget(), overlay)
        QTest.keyClick(overlay, Qt.Key.Key_Tab)
        self.assertIs(w.focusWidget(), bar.tool_buttons["pen"], "Tab araç çubuğuna girer")
        seen = [w.focusWidget()]
        for _ in range(len(bar.focus_order()) + 2):
            QTest.keyClick(w.focusWidget(), Qt.Key.Key_Tab)
            seen.append(w.focusWidget())
        usable = [x for x in bar.focus_order() if x.isEnabled()]
        self.assertEqual(seen[:len(usable)], usable, "soldan sağa, kapalı düğmeler atlanır")
        self.assertIs(seen[len(usable)], overlay, "sonunda katmana döner")
        overlay.setFocus()
        QTest.keyClick(overlay, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertIs(w.focusWidget(), usable[-1], "Shift+Tab geriye")
        # Boşluk odaktaki düğmeyi çalıştırır, odak halkası vurgu renginde.
        from app.resources import theme as theme_mod

        swatch = bar.swatches[3]
        swatch.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(swatch, Qt.Key.Key_Space)
        self.assertEqual(overlay.color(), markup.COLORS[3][1])
        self.assertEqual(swatch._ring.name(), QColor(bar._inks()[2]).name(), "odak halkası vurgu renginde")
        self.assertEqual(bar._inks()[2], theme_mod.active_palette()["accent_text"])
        # Odak düğmedeyken araç tuşları da çalışır (katmana çıkar).
        QTest.keyClick(swatch, Qt.Key.Key_R)
        self.assertEqual(overlay.tool(), "rect")
        # Fare tıklaması odağı düğmeye taşımaz.
        overlay.setFocus()
        QTest.mouseClick(bar.tool_buttons["arrow"], Qt.MouseButton.LeftButton)
        self.assertEqual(overlay.tool(), "arrow")
        self.assertIs(w.focusWidget(), overlay)

    def test_toolbar_tooltips_icons_and_texts(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        bar = overlay.toolbar
        expected = {"pen": "Kalem (P)", "highlighter": "Fosforlu Kalem (H)", "arrow": "Ok (A)",
                    "rect": "Dikdörtgen (R)", "ellipse": "Elips (E)", "text": "Metin (T)", "blur": "Bulanıklaştır (B)"}
        for name, tip in expected.items():
            self.assertEqual(bar.tool_buttons[name].toolTip(), tip)
            self.assertFalse(bar.tool_buttons[name].icon().isNull())
        self.assertEqual(bar.swatches[0].toolTip(), "Kırmızı (1)")
        self.assertEqual(bar.btn_undo.toolTip(), "Geri Al (Ctrl+Z)")
        self.assertEqual(bar.btn_redo.toolTip(), "Yinele (Ctrl+Y)")
        self.assertEqual(bar.btn_copy.toolTip(), "Panoya Kopyala (Ctrl+C)")
        self.assertEqual(bar.btn_save.text(), "Kaydet")
        self.assertIn("özgün dosya değişmez", bar.btn_save.toolTip())
        self.assertEqual(bar.btn_cancel.text(), "İptal")
        self.addCleanup(w.set_language, "tr")
        w.set_language("en")
        self.assertEqual(bar.btn_save.text(), "Save")
        self.assertEqual(bar.tool_buttons["highlighter"].toolTip(), "Highlighter (H)")
        self.assertEqual(w.edit_panel.btn_markup.text(), "Markup")

    def test_toolbar_wraps_in_narrow_windows_and_follows_the_theme(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        bar = overlay.toolbar
        w.resize(1300, 800)
        self.assertTrue(wait(lambda: bar.is_one_row()))
        w.resize(660, 520)
        self.assertTrue(wait(lambda: not bar.is_one_row()), "dar pencerede iki satır")
        self.assertLessEqual(bar.geometry().right(), overlay.width())
        self.assertGreaterEqual(bar.x(), 0)
        for widget in bar.focus_order():
            self.assertTrue(widget.isVisible(), "hiçbir denetim gizlenmez")
        # Tema değişince seçili aracın simgesi yeniden boyanır (vurgu rengi).
        from app.resources import theme as theme_mod

        old = bar.tool_buttons["pen"].icon().pixmap(32, 32).toImage()
        self.addCleanup(setattr, w, "theme", w.theme)
        self.addCleanup(w.apply_theme)
        w.theme = "light" if theme_mod.active_theme() == "dark" else "dark"
        w.apply_theme()
        self.assertTrue(wait(lambda: bar.tool_buttons["pen"].icon().pixmap(32, 32).toImage() != old))

    def test_entering_markup_hides_crop_and_stops_slideshow(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._open(a)
        w._start_crop()
        self.assertTrue(w._crop_active)
        w.start_markup()
        self.assertFalse(w._crop_active, "kırpma çerçevesi kapanır")
        self.assertTrue(w._markup_active)
        self.assertFalse(w._can_crop())
        w._start_crop()
        self.assertFalse(w._crop_active, "kip açıkken kırpma açılmaz")

    # ---------------------------------------------------------------- Fable incelemesi (1.3.0)
    def test_live_autoplay_waits_until_markup_closes(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._start(a)
        calls = []
        with mock.patch.object(w, "current_match", object()), mock.patch.object(
            w, "_autoplay_enabled", return_value=True
        ), mock.patch.object(w, "toggle_live_playback", side_effect=lambda: calls.append(1)):
            w._autoplay_armed = True
            w._maybe_autoplay()
            self.assertEqual(calls, [], "işaretlerken oynatma başlamaz")
            self.assertTrue(w._edit_autoplay_held)
            w._markup_end()
            self.assertTrue(wait(lambda: bool(calls), 3), "kip kapanınca otomatik oynatma denenir")
        self.assertFalse(w._edit_autoplay_held)

    def test_playback_toggle_and_late_start_are_held_while_marking(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._start(a)
        stops = []
        with mock.patch.object(w, "current_match", object()), mock.patch.object(
            w, "_stop_playback", side_effect=lambda **kw: stops.append(kw)
        ), mock.patch.object(w.player, "pause") as pause:
            w.toggle_live_playback()
            pause.assert_not_called()
            w._on_playback_started()  # yola çıkmış geç "başladı" sinyali
            self.assertEqual(stops, [{"release": False}], "geç başlayan video hemen durur")
        self.assertTrue(w._markup_active)

    def test_start_stops_a_paused_live_clip_first(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        stopped = []
        w._playing = True
        try:
            with mock.patch.object(w, "_stop_playback", side_effect=lambda **kw: stopped.append(1) or setattr(w, "_playing", False)):
                w.start_markup()
        finally:
            w._playing = False
        self.assertEqual(stopped, [1])
        self.assertTrue(w._markup_active, "oynatma durdu, kip açıldı")

    def test_external_delete_keeps_the_marks_and_the_file_in_the_list(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        overlay = self._start(a)
        self._draw(overlay, "pen", [(10, 10), (100, 10)])
        unlink_with_retry(a)  # Lumina'nın kendi okuyucusu o an açık tutabilir
        w._dir_watch_timer.start(0)
        self.assertTrue(wait(lambda: w._markup_source_gone, 8), "silinme fark edilir")
        QCoreApplication.processEvents()
        self.assertTrue(w._markup_active, "işaretler sormadan atılmaz")
        self.assertIs(w._markup_overlay, overlay)
        self.assertEqual(w.current_file().name, "a.jpg")
        self.assertEqual(w._toast.text(), w.t("edit_source_missing"))
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        self.assertFalse(w._markup_save())
        self.assertEqual(shown, [w.t("edit_source_missing")])
        w._markup_end()
        self.assertTrue(wait(lambda: [p.name for p in w.image_files] == ["b.jpg"], 8), "kapanınca kayıp dosya düşer")

    def test_external_delete_without_marks_moves_on(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._start(a)
        unlink_with_retry(a)  # Lumina'nın kendi okuyucusu o an açık tutabilir
        w._dir_watch_timer.start(0)
        self.assertTrue(wait(lambda: not w._markup_active, 8), "kaybedilecek işaret yok: kip kapanır")
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "b.jpg", 8))

    def test_file_changed_on_disk_refuses_save_and_copy(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        overlay = self._start(a)
        self._draw(overlay, "rect", [(20, 20), (200, 150)])
        _make_jpg(a, size=(400, 640))  # başka bir program döndürüp kaydetti
        st = a.stat()
        os.utime(a, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        self.assertFalse(w._markup_save())
        w._markup_copy()
        self.assertEqual(shown, [w.t("markup_source_changed")] * 2)
        self.assertFalse(w._markup_busy)
        self.assertTrue(w._markup_active, "işaretler kalır")
        self.assertEqual(sorted(p.name for p in a.parent.iterdir()), ["a.jpg"], "kopya yazılmaz")


if __name__ == "__main__":
    unittest.main()
