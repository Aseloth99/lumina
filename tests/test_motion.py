"""Küçük hareketler (1.1; app/ui/motion.py): düğme üzerine gelme dolgusunun yumuşak belirmesi ve menü belirmesi.

Denetlenenler:
* Dolgu üzerine gelince 1'e, ayrılınca 0'a gider; "Animasyonları göster" kapalıyken anında.
* Dolguyu düğmenin kendisi boyar (stil sayfası bu düğmelerde `:hover` zeminini saydam bırakır), basılıyken yarıya iner.
* Kendi zeminli durumlar (açık/kısık/sessiz) ve kapat düğmesi karışmaz: onların zemini stil sayfasındandır.
* Menü belirmesi bir kez kurulur; menü kapanınca saydamlık 1'e döner.

Çalıştırma (proje kökünden):  python -m unittest tests.test_motion -v
Ekran açmaz (offscreen) ve kullanıcının gerçek ayarlarına dokunmaz (geçici INI).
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

from PyQt6.QtCore import QCoreApplication, QEvent, QSettings  # noqa: E402
from PyQt6.QtGui import QColor  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu, QPushButton, QWidget  # noqa: E402

from app.resources import theme  # noqa: E402
from app.ui import motion  # noqa: E402


def _pump_until(cond, ms: int) -> None:
    end = time.monotonic() + ms / 1000.0
    while not cond() and time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.004)


def _pump(ms: int = 0) -> None:
    end = time.monotonic() + ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if time.monotonic() >= end:
            break
        time.sleep(0.004)


class HoverFadeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def make(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.setStyleSheet("QWidget { background: #202020; } QPushButton { background: transparent; border: none; }")
        host.resize(120, 80)
        btn = QPushButton(host)
        btn.setGeometry(20, 20, 40, 32)
        fade = motion.HoverFade(btn, lambda: QColor(255, 255, 255, 51))
        host.show()
        _pump(20)
        return host, btn, fade

    def _pixel(self, host, x=40, y=36):
        return host.grab().toImage().pixelColor(x, y).red()

    def test_instant_when_animations_are_off(self) -> None:
        host, btn, fade = self.make()
        with mock.patch.object(motion, "animations_enabled", lambda: False):
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Enter))
            self.assertEqual(fade.level(), 1.0)
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Leave))
            self.assertEqual(fade.level(), 0.0)

    def test_fades_in_and_out_over_time(self) -> None:
        host, btn, fade = self.make()
        with mock.patch.object(motion, "animations_enabled", lambda: True):
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Enter))
            self.assertLess(fade.level(), 1.0, "anında değil")
            # Sabit süre değil koşul: süreçteki ilk çizim (yazı tipi veritabanı) yüklüyken animasyon geç başlayabilir.
            _pump_until(lambda: fade.level() >= 0.995, motion.HOVER_IN_MS + 2000)
            self.assertAlmostEqual(fade.level(), 1.0, places=2)
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Leave))
            self.assertGreater(fade.level(), 0.0, "anında değil")
            _pump_until(lambda: fade.level() <= 0.005, motion.HOVER_OUT_MS + 2000)
            self.assertAlmostEqual(fade.level(), 0.0, places=2)

    def test_the_button_paints_the_veil_itself(self) -> None:
        host, btn, fade = self.make()
        rest = self._pixel(host)
        self.assertEqual(rest, 0x20)
        with mock.patch.object(motion, "animations_enabled", lambda: False):
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Enter))
        hovered = self._pixel(host)
        self.assertGreater(hovered, rest + 30, "beyaz %20 örtü: zemin belirgin açılır")
        btn.setDown(True)
        pressed = self._pixel(host)
        self.assertTrue(rest < pressed < hovered, "basılıyken dolgu yarıya iner")
        btn.setDown(False)
        self.assertEqual(btn.property("fade"), "true", "stil sayfası bu düğmede :hover zeminini saydam bırakır")

    def test_states_with_their_own_background_are_left_alone(self) -> None:
        host, btn, fade = self.make()
        rest = self._pixel(host)
        with mock.patch.object(motion, "animations_enabled", lambda: False):
            QApplication.sendEvent(btn, QEvent(QEvent.Type.Enter))
        for prop in ("active", "muted", "noaudio"):
            btn.setProperty(prop, "true")
            self.assertEqual(self._pixel(host), rest, f"{prop}: zemin stil sayfasından, örtü boyanmaz")
            btn.setProperty(prop, "false")
        with mock.patch.object(motion, "animations_enabled", lambda: False):
            btn.setEnabled(False)
        self.assertEqual(fade.level(), 0.0, "devre dışı düğmede dolgu söner")

    def test_reenabled_under_the_cursor_gets_its_veil_back(self) -> None:
        """Düğme imleç üstündeyken yeniden etkinleşirse Enter olayı gelmez; dolgu açılmazsa (stil sayfası da zemini
        saydam bıraktığından) düğme tepkisiz görünürdü."""
        host, btn, fade = self.make()
        with mock.patch.object(motion, "animations_enabled", lambda: False), \
                mock.patch.object(btn, "underMouse", lambda: True):
            btn.setEnabled(False)
            self.assertEqual(fade.level(), 0.0)
            btn.setEnabled(True)
            self.assertEqual(fade.level(), 1.0)
        with mock.patch.object(motion, "animations_enabled", lambda: False), \
                mock.patch.object(btn, "underMouse", lambda: False):
            btn.setEnabled(False)
            btn.setEnabled(True)
            self.assertEqual(fade.level(), 0.0, "imleç üstünde değilse dolgu yok")

    def test_stylesheet_leaves_hover_transparent_and_veil_matches_the_theme(self) -> None:
        for name in ("dark", "light"):
            for glass in (False, True):
                qss = theme.build_stylesheet(name, "cyan", glass=glass)
                self.assertIn('QPushButton[role="icon"][fade="true"]:hover', qss)
                self.assertIn('QPushButton#btnPrev[fade="true"]:hover', qss)
                r, g, b, a = theme.hover_veil(name, "cyan", glass)
                self.assertTrue(0 < a <= 255 and all(0 <= c <= 255 for c in (r, g, b)), (name, glass))
        self.assertEqual(theme.hover_veil("dark", "cyan", False), (255, 255, 255, 26))
        self.assertEqual(theme.hover_veil("light", "cyan", False), (0, 0, 0, 20))


class MenuFadeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_installed_once_including_submenus_and_resets_on_hide(self) -> None:
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        sub = menu.addMenu("Alt")
        sub.addAction("x")
        menu.addAction("y")
        motion.fade_menu(menu)
        motion.fade_menu(menu)
        self.assertEqual(len(menu.findChildren(motion._MenuFade)), 2, "menü + alt menü, birer kez")
        with mock.patch.object(motion, "animations_enabled", lambda: True):
            menu.aboutToShow.emit()
            self.assertEqual(menu.windowOpacity(), 0.0)
            _pump(motion.MENU_FADE_MS + 120)
            self.assertAlmostEqual(menu.windowOpacity(), 1.0, places=2)
            menu.aboutToShow.emit()
            menu.aboutToHide.emit()
            self.assertEqual(menu.windowOpacity(), 1.0, "kapanınca tam görünür kalır (yeniden açılış saydam başlamaz)")


class MainWindowMotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.deleteLater()
        _pump(30)
        cls._tmp.cleanup()

    def test_which_buttons_fade(self) -> None:
        w = self.win
        for name in ("btn_trash", "btn_info", "btn_crop", "btn_rot_right", "btn_zoom_in", "btn_full", "btn_prev",
                     "btn_next", "btn_min", "btn_max", "btn_settings", "btn_gallery"):
            self.assertEqual(getattr(w, name).property("fade"), "true", name)
        self.assertNotEqual(w.btn_audio.property("fade"), "true", "ses düğmesinin kendi zeminli durumları var")
        self.assertNotEqual(w.btn_close.property("fade"), "true", "kapat: kırmızı zemin stil sayfasından")
        self.assertNotEqual(w.btn_fit.property("fade"), "true", "yazılı düğmenin dinlenme dolgusu var")

    def test_veil_follows_theme_and_glass(self) -> None:
        w = self.win
        w.set_glass_look(False)
        w.set_theme("dark")
        self.assertEqual(w._hover_color().getRgb(), (255, 255, 255, 26))
        w.set_theme("light")
        self.assertEqual(w._hover_color().getRgb(), (0, 0, 0, 20))
        w.set_glass_look(True)
        self.assertEqual(w._hover_color().getRgb(), theme.hover_veil("light", w.accent, True))
        w.set_theme("dark")

    def test_dialogs_fade_open_and_stay_opaque(self) -> None:
        from app.ui import fade
        from app.ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.win)
        self.addCleanup(dlg.deleteLater)
        with mock.patch.object(fade, "animations_enabled", lambda: True):
            dlg.show()
            self.assertLess(dlg.windowOpacity(), 1.0, "açılış saydam başlar")
            _pump(dlg.OPEN_FADE_MS + 150)
            self.assertAlmostEqual(dlg.windowOpacity(), 1.0, places=2)
            dlg.hide()
            self.assertEqual(dlg.windowOpacity(), 1.0)
        with mock.patch.object(fade, "animations_enabled", lambda: False):
            dlg.show()
            self.assertEqual(dlg.windowOpacity(), 1.0, "animasyonlar kapalıyken anında")
            dlg.hide()


if __name__ == "__main__":
    unittest.main()
