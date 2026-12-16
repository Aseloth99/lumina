"""Bildirim kapsülü içeriğine göre boyutlanır: eylem düğmeli uzun bir mesajdan sonra gelen kısa mesaj ("Güncel · v1.3.2")
eski genişlikte kalmaz. Eski hata: taşıyıcı pencerenin asgari genişliği önceki mesajdan kalıyordu, kapsül küçülmüyordu."""

from __future__ import annotations

import os
import pathlib
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import QRect  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402


class ToastWidthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_short_message_after_an_action_message_shrinks_back(self) -> None:
        from app.ui.chrome_widgets import Toast

        owner = QWidget()
        owner.resize(1200, 800)
        owner.show()
        self.addCleanup(owner.deleteLater)
        toast = Toast(owner)
        area = QRect(0, 0, 1200, 800)
        toast.show_message("Güncel · v1.3.2", area)
        self.app.processEvents()
        short = toast.host.geometry().width()
        toast.show_message("Kare kaydedildi", area, "Göster", lambda: None)
        self.app.processEvents()
        self.assertGreater(toast.host.geometry().width(), short)
        toast.show_message("Güncel · v1.3.2", area)
        self.app.processEvents()
        self.assertEqual(toast.host.geometry().width(), short, "kısa mesaj kısa kapsülde")
        toast.hide()


if __name__ == "__main__":
    unittest.main()
