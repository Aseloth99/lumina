"""Dar pencerede alt kontrol çubuğu pencereden taşmaz: sığmayan dosya şeridi geçici gizlenir, genişleyince geri gelir."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


class DockNarrowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.resize(1100, 600)
        cls.win.show()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.win.deleteLater()
        cls._tmp.cleanup()

    def test_strip_hides_when_it_cannot_fit_and_returns_when_there_is_room(self):
        dock = self.win.bottom_dock
        dock._split = True
        dock.update_dock_geometry(640)  # asgari pencere genişliği
        self.assertTrue(dock.strip_host.isHidden(), "dar pencerede şerit gizlenmeli")
        self.assertLessEqual(dock.minimumWidth(), 640 - 32, "dock pencereden geniş olmamalı")
        dock.update_dock_geometry(1400)
        self.assertFalse(dock.strip_host.isHidden(), "genişleyince şerit geri gelmeli")

    def test_wide_window_gives_the_strip_more_room(self):
        """Şerit pencereyle büyür: 1600 / 1920 px'lik pencerede dock artık 1280 px'te kalmaz (kullanıcı: "şeritte daha
        fazla resim olabilir, alan var"); iki yanda pencerenin ~%3'ü boş kalır, dock hiçbir zaman pencereden taşmaz."""
        from pathlib import Path

        dock = self.win.bottom_dock
        dock._split = True
        strip = dock.filmstrip
        old_files = getattr(strip, "_files", [])
        strip._files = [Path(f"C:/x/{i:03d}.jpg") for i in range(200)]
        self.addCleanup(setattr, strip, "_files", old_files)
        widths = {}
        for win_w in (1280, 1600, 1920):
            dock.update_dock_geometry(win_w)
            widths[win_w] = dock.maximumWidth()
            self.assertLessEqual(widths[win_w], win_w - 24, f"{win_w}: dock pencereden taşmaz")
        self.assertGreater(widths[1600], 1280 + 100, widths)
        self.assertGreater(widths[1920], widths[1600] + 200, widths)


if __name__ == "__main__":
    unittest.main()
