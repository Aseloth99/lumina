"""Masaüstü arka planı yap (1.1; app/core/wallpaper.py, sağ tık menüsü).

Denetlenenler:
* Görüntü uygulamanın veri klasörüne JPEG olarak yazılır (saydam görüntü siyah zemine oturur), sisteme o yol bildirilir.
* Sistem reddederse / dosya yazılamazsa hata kullanıcıya gösterilir, bildirim çıkmaz.
* Menü satırı yalnızca Windows'ta ve bir fotoğraf gösterilirken vardır; ekrandaki döndürme uygulanır.
* TR/EN metinleri vardır.

Gerçek masaüstü arka planı DEĞİŞMEZ: sisteme bildiren işlev her testte taklit edilir.
Çalıştırma (proje kökünden):  python -m unittest tests.test_wallpaper -v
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
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, QSettings  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPixmap  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.core import wallpaper  # noqa: E402
from app.resources.locales import t  # noqa: E402


def _pump(ms: int = 0) -> None:
    end = time.monotonic() + ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if time.monotonic() >= end:
            break
        time.sleep(0.004)


class WallpaperCoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_supported_only_on_windows(self) -> None:
        self.assertTrue(wallpaper.supported("win32"))
        self.assertFalse(wallpaper.supported("linux"))
        self.assertFalse(wallpaper.supported("darwin"))

    def test_image_is_written_as_jpeg_and_the_path_is_reported(self) -> None:
        img = QImage(64, 40, QImage.Format.Format_RGB32)
        img.fill(QColor("#3070c0"))
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp) / "alt" / "arka-plan.jpg"
            out = wallpaper.set_wallpaper(img, dest, setter=lambda p: calls.append(p) or True)
            self.assertEqual(out, dest)
            self.assertEqual(calls, [str(dest)])
            back = QImage(str(dest))
            self.assertEqual((back.width(), back.height()), (64, 40))
            c = back.pixelColor(32, 20)
            self.assertTrue(abs(c.red() - 0x30) < 8 and abs(c.blue() - 0xC0) < 8, c.getRgb())
            self.assertEqual([p.name for p in dest.parent.iterdir()], ["arka-plan.jpg"], "geçici dosya kalmaz")

    def test_transparent_image_lands_on_black(self) -> None:
        img = QImage(20, 20, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        with tempfile.TemporaryDirectory() as tmp:
            dest = wallpaper.save_wallpaper_image(img, pathlib.Path(tmp) / "a.jpg")
            c = QImage(str(dest)).pixelColor(10, 10)
            self.assertLess(max(c.red(), c.green(), c.blue()), 12, "saydam bölge beyaz/çöp değil, siyah")

    def test_failures_raise(self) -> None:
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(QColor("#ffffff"))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                wallpaper.set_wallpaper(img, pathlib.Path(tmp) / "a.jpg", setter=lambda p: False)
            with self.assertRaises(ValueError):
                wallpaper.save_wallpaper_image(QImage(), pathlib.Path(tmp) / "b.jpg")

    def test_failed_write_leaves_no_temporary_file(self) -> None:
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(QColor("#ffffff"))
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp) / "a.jpg"
            with mock.patch.object(wallpaper.os, "replace", side_effect=OSError("dolu")):
                with self.assertRaises(OSError):
                    wallpaper.save_wallpaper_image(img, dest)
            self.assertEqual(list(pathlib.Path(tmp).iterdir()), [], "yarım geçici dosya kalmaz")

    def test_locales(self) -> None:
        for lang in ("tr", "en"):
            for key in ("set_wallpaper", "wallpaper_set", "wallpaper_fail"):
                self.assertNotEqual(t(key, lang), key, (lang, key))
        self.assertEqual(t("set_wallpaper", "tr"), "Masaüstü Arka Planı Yap")
        self.assertIn("{}", t("wallpaper_fail", "en"))


class WallpaperWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui import main_window as mw

        cls.mw = mw
        cls.win = mw.MainWindow()
        cls.win.resize(900, 640)
        cls.win.show()
        _pump(40)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.hide()
        cls.win.deleteLater()
        _pump(40)
        cls._tmp.cleanup()

    def _show(self, w: int = 60, h: int = 30) -> pathlib.Path:
        win = self.win
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(QColor("#c04020"))
        path = pathlib.Path(self._tmp.name) / "foto.png"
        img.save(str(path))
        win.image_files = [path]
        win.current_idx = 0
        win.stage.stack.setCurrentWidget(win.canvas)
        win.canvas.set_pixmap(QPixmap.fromImage(img))
        _pump(20)
        return path

    def test_sets_the_shown_photo_with_its_rotation(self) -> None:
        win = self.win
        self._show(60, 30)
        win.canvas._rotation = 90
        seen = {}

        def fake(image, dest=None, setter=None):
            seen["size"] = (image.width(), image.height())
            return pathlib.Path("x")

        with mock.patch.object(wallpaper, "supported", lambda platform=None: True), \
                mock.patch.object(wallpaper, "set_wallpaper", fake), \
                mock.patch.object(win, "_flash") as flash:
            self.assertTrue(win._can_set_wallpaper())
            win._set_as_wallpaper()
        win.canvas._rotation = 0
        self.assertEqual(seen["size"], (30, 60), "ekrandaki döndürme uygulanır")
        flash.assert_called_once()
        self.assertEqual(flash.call_args.args[0], win.t("wallpaper_set"))

    def test_failure_is_shown_and_no_toast(self) -> None:
        win = self.win
        self._show()

        def boom(image, dest=None, setter=None):
            raise OSError("reddedildi")

        with mock.patch.object(wallpaper, "supported", lambda platform=None: True), \
                mock.patch.object(wallpaper, "set_wallpaper", boom), \
                mock.patch.object(self.mw.MessageBox, "warning") as warn, \
                mock.patch.object(win, "_flash") as flash:
            win._set_as_wallpaper()
        warn.assert_called_once()
        self.assertIn("reddedildi", warn.call_args.args[2])
        flash.assert_not_called()

    def test_not_offered_off_windows_or_without_a_photo(self) -> None:
        win = self.win
        self._show()
        with mock.patch.object(wallpaper, "supported", lambda platform=None: False):
            self.assertFalse(win._can_set_wallpaper())
        with mock.patch.object(wallpaper, "supported", lambda platform=None: True):
            self.assertTrue(win._can_set_wallpaper())
            win.canvas.set_pixmap(QPixmap())
            self.assertFalse(win._can_set_wallpaper(), "görüntü yokken yok")

    def test_not_offered_while_the_canvas_still_shows_another_file(self) -> None:
        """Yavaş bir dosya yüklenirken tuvalde önceki fotoğraf durur: o, yeni dosyanın adıyla arka plan yapılmaz."""
        win = self.win
        path = self._show()
        with mock.patch.object(wallpaper, "supported", lambda platform=None: True):
            win._shown_image = (str(path), QImage())
            self.assertTrue(win._can_set_wallpaper())
            win._shown_image = (str(path.with_name("onceki.png")), QImage())
            self.assertFalse(win._can_set_wallpaper())
            win._shown_image = None
            self.assertTrue(win._can_set_wallpaper(), "kayıt yoksa engellenmez")

    def test_menu_row_has_an_icon(self) -> None:
        from app.ui.icons import menu_icon

        self.assertFalse(menu_icon("wallpaper").isNull())


if __name__ == "__main__":
    unittest.main()
