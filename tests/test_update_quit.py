"""Kurulum bitince Lumina GERÇEKTEN çıkmalı: görünür "Kuruluyor" penceresi çıkışı iptal ettirmemeli.

Diğer uygulamalarda E2E'de (gerçek exe) bulunan hata: pencere kurulum sırasında kapanmayı reddeder; Qt 6'da `quit()` görünür pencereleri
kapatmayı dener, reddeden varsa çıkış iptal olur. Lumina bunu `allow_close()` ile çözer; ama mevcut test `closeAllWindows`/`quit`'i
sahte nesneyle değiştirdiği için çıkışın gerçekten olduğunu göstermiyordu: burada GERÇEK UpdateDialog ve gerçek olay döngüsü var.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from PyQt6 import sip  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.ui.update_dialog import UpdateDialog  # noqa: E402
from app.ui.updates import UpdateService  # noqa: E402


class _Service:
    """UpdateService'in gerçek `_quit_for_update`'i; yalnızca ihtiyaç duyduğu `dialog` alanı var."""

    def __init__(self, dialog):
        self.dialog = dialog

    def _quit_for_update(self):
        UpdateService._quit_for_update(self)


class QuitForUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def test_the_event_loop_ends_even_though_the_installing_dialog_is_open(self):
        # Gerçek QApplication.quit()/closeAllWindows() aynı süreçte sonraki test modüllerinin pencerelerini ve
        # zamanlayıcılarını bozuyordu (test_update_ux SettingsDialogTest sırayla koşunca düşüyordu): ayrı süreçte koşar.
        if os.environ.get("LUMINA_QUIT_TEST_CHILD") != "1":
            env = dict(os.environ, LUMINA_QUIT_TEST_CHILD="1", QT_QPA_PLATFORM="offscreen")
            child = subprocess.run(
                [sys.executable, "-B", os.path.abspath(__file__)], env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            self.assertEqual(child.returncode, 0, child.stdout[-2000:] + child.stderr[-2000:])
            self.assertIn("OK", child.stderr)
            return
        dialog = UpdateDialog("1.1.0", "notlar", False, None, size=1000, lang="tr")
        dialog.show_installing_state()
        dialog.show()
        self.assertTrue(dialog.isVisible())
        self.addCleanup(sip.delete, dialog)  # kurulum durumundaki pencere close()'u reddeder: gerçekten yok et (modal pencere sızmasın)
        service = _Service(dialog)
        QTimer.singleShot(0, lambda: service._quit_for_update())
        QTimer.singleShot(3000, lambda: QCoreApplication.exit(99))
        self.assertEqual(self.qapp.exec(), 0, "döngü 0 ile bitmeli (99 = açık pencere çıkışı iptal ettirdi)")


if __name__ == "__main__":
    unittest.main()
