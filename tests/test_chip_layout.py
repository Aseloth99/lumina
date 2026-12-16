"""Dosya adı kapsülü: boşken görünmez, dar pencerede marka/pencere düğmeleriyle çakışmaz, uzun ad kısalır.

Ayrıca lumina.spec: imagecodecs._shared_cython gizli içe aktarma (yoksa exe'de JXR/JXL/AVIF çözülemez).
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

LONG_NAME = "Squadron 42 - Star Citizen Screenshot 2024.04.01 - 17.19.22.25.jpg"


class ChipLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        sys.path.insert(0, str(ROOT / "tests"))
        from _synthetic import sample_jpg

        sample = sample_jpg()
        cls.long_file = pathlib.Path(cls._tmp.name) / LONG_NAME
        shutil.copy(sample, cls.long_file)
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.resize(1100, 600)
        cls.win.show()
        cls._pump()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.close()
        cls.win.deleteLater()
        cls._tmp.cleanup()

    @staticmethod
    def _pump(n: int = 20) -> None:
        for _ in range(n):
            QCoreApplication.processEvents()

    def test_a_empty_state_has_no_chip(self) -> None:
        self.assertFalse(self.win.file_chip.isVisible())

    def test_b_long_name_never_overlaps_neighbours(self) -> None:
        w = self.win
        w.load_path(self.long_file)
        end = time.time() + 5
        # Klasör listesi de beklenir: geç gelirse test_d pencereyi boşalttıktan sonra dosyayı geri getirir (seyrek kırılma).
        while time.time() < end and not (w.lbl_filename.text() and w._folder_ready):
            QCoreApplication.processEvents()
            time.sleep(0.01)
        self.assertTrue(w.file_chip.isVisible())
        for width in (1100, 900, 760, 700, 640):
            w.resize(width, 600)
            self._pump()
            brand, chip, nav = w.brand_bar.geometry(), w.file_chip.geometry(), w.nav_bar.geometry()
            self.assertLess(brand.right(), chip.left(), f"marka ile çakışıyor ({width}px)")
            self.assertLess(chip.right(), nav.left(), f"pencere düğmeleriyle çakışıyor ({width}px)")

    def test_c_name_is_elided_in_the_middle_keeping_extension(self) -> None:
        w = self.win
        w.resize(640, 600)
        self._pump()
        text = w.lbl_filename.text()
        self.assertTrue(text.endswith(".jpg"), text)
        self.assertLess(len(text), len(LONG_NAME))
        self.assertIn("…", text)

    def test_d_chip_hides_again_when_nothing_is_loaded(self) -> None:
        w = self.win
        w.image_files = []
        w.current_idx = -1
        w._sync_chrome()
        self._pump()
        self.assertFalse(w.file_chip.isVisible())
        self.assertEqual(w.lbl_filename.text(), "")


def _global_rect(widget):
    from PyQt6.QtCore import QPoint, QRect

    if widget is None or not widget.isVisible():
        return None
    p = widget.mapToGlobal(QPoint(0, 0))
    return QRect(p.x(), p.y(), widget.width(), widget.height())


class TopChromeBesideDetailsTest(unittest.TestCase):
    """Ayrıntı paneli açıkken üst kapsüller (marka, dosya adı, pencere düğmeleri) fotoğraf sütununda kalır: panelin
    başlığını ve kapat düğmesini örtmez. Kapsüller hiçbir boyutta birbirine taşmaz; uzun ad kısalır (kesilmez), yer
    yoksa önce marka gizlenir, pencere düğmeleri her zaman görünür. Pencere ve tam ekran modu."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        sys.path.insert(0, str(ROOT / "tests"))
        from _synthetic import sample_jpg

        sample = sample_jpg()
        long_file = pathlib.Path(cls._tmp.name) / LONG_NAME
        shutil.copy(sample, long_file)
        shutil.copy(sample, pathlib.Path(cls._tmp.name) / "IMG_0002.jpg")
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.resize(1280, 800)
        cls.win.show()
        cls.win.load_path(long_file)
        end = time.time() + 8
        while time.time() < end and not (cls.win.lbl_filename.text() and cls.win._folder_ready):
            QCoreApplication.processEvents()
            time.sleep(0.01)
        cls._pump(30)
        if not cls.win.details.isVisible():
            cls.win.toggle_details()
        cls._pump(30)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.win.isFullScreen():
            cls.win.showNormal()
        cls.win.close()
        cls.win.deleteLater()
        cls._pump(10)
        cls._tmp.cleanup()

    @staticmethod
    def _pump(n: int = 20) -> None:
        for _ in range(n):
            QCoreApplication.processEvents()

    def _assert_clean(self, label: str) -> None:
        w = self.win
        self._pump()
        caps = {name: _global_rect(getattr(w, name)) for name in ("brand_bar", "file_chip", "nav_bar")}
        self.assertIsNotNone(caps["nav_bar"], f"{label}: pencere düğmeleri her zaman görünür")
        shown = [(n, r) for n, r in caps.items() if r is not None]
        for i, (na, ra) in enumerate(shown):
            for nb, rb in shown[i + 1:]:
                self.assertFalse(ra.intersects(rb), f"{label}: {na} {ra} ile {nb} {rb} çakışıyor")
        if w.details.isVisible():
            panel = _global_rect(w.details)
            for part, rect in (("panel", panel), ("kapat", _global_rect(w.details.btn_close)),
                               ("başlık", _global_rect(w.details.title))):
                for name, cap in shown:
                    self.assertFalse(cap.intersects(rect), f"{label}: {name} {cap} paneldeki {part} {rect} üstünde")
        if caps["file_chip"] is not None:
            label_w = w.lbl_filename
            self.assertTrue(label_w.text())
            self.assertLessEqual(label_w.fontMetrics().horizontalAdvance(label_w.text()), label_w.width() + 2,
                                 f"{label}: ad kısalır, kesilmez")

    def test_window_mode_any_size(self) -> None:
        w = self.win
        for details in (True, False):
            if w.details.isVisible() != details:
                w.toggle_details()
            for width, height in ((640, 480), (700, 520), (760, 560), (900, 600), (1100, 720), (1280, 800)):
                w.resize(width, height)
                self._pump()
                w._relayout_shell()
                self._assert_clean(f"pencere {width}x{height} ayrıntı={details}")
        if not w.details.isVisible():
            w.toggle_details()
        w.resize(1280, 800)
        self._pump()
        self.assertTrue(w.file_chip.isVisible(), "geniş pencerede ad yine görünür")
        self.assertTrue(w.brand_bar.isVisible(), "geniş pencerede marka yine görünür")

    def test_fullscreen_keeps_the_panel_header_free(self) -> None:
        w = self.win
        if not w.details.isVisible():
            w.toggle_details()
        w.showFullScreen()
        try:
            self._pump(40)
            w._relayout_shell()
            w._show_fullscreen_chrome()
            self._assert_clean("tam ekran, ayrıntı açık")
            nav = _global_rect(w.nav_bar)
            panel = _global_rect(w.details)
            self.assertLessEqual(nav.right(), panel.left(), "pencere düğmeleri panelin solunda")
            w.toggle_details()
            self._pump(20)
            w._relayout_shell()
            w._show_fullscreen_chrome()
            self._assert_clean("tam ekran, ayrıntı kapalı")
        finally:
            if not w.details.isVisible():
                w.toggle_details()
            w.showNormal()
            self._pump(30)


class SpecTest(unittest.TestCase):
    def test_spec_collects_imagecodecs_shared_cython(self) -> None:
        text = (ROOT / "lumina.spec").read_text(encoding="utf-8")
        self.assertIn('"imagecodecs._shared_cython"', text)


if __name__ == "__main__":
    unittest.main()
