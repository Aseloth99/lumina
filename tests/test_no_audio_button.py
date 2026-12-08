"""Ses kanalı olmayan videoda ses düğmesi kaybolmaz: soluk, üstü çizili hoparlör ve "Bu videoda ses yok".

Eski davranış: düğme gizleniyordu ve kullanıcı "ses niye yok, ses düğmesi yok" diye soruyordu (dosyada ses kanalı
hiç yoktu). Artık düğme yerinde kalır, yalnızca bilgi verir: tıklama, tekerlek ve ses penceresi çalışmaz.

Ekran açmaz (offscreen), gerçek ayarlara dokunmaz (geçici INI), mpv gerekmez.
"""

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

from PyQt6.QtCore import QCoreApplication, QPoint, QPointF, QSettings, Qt  # noqa: E402
from PyQt6.QtGui import QEnterEvent, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


def pump(n: int = 6) -> None:
    for _ in range(n):
        QCoreApplication.processEvents()


class NoAudioButtonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.core.matcher import LiveMatch
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.settings.setValue("autoplay_once", False)
        cls.win.resize(1100, 700)
        cls.win.show()
        pump()
        w = cls.win
        video = str(pathlib.Path(cls._tmp.name) / "klip.mp4")
        w.image_files = [pathlib.Path(video)]
        w.current_idx = 0
        w.current_match = LiveMatch(video, False, "video")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.hide()
        cls.win.deleteLater()
        pump()
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.win.lang = "tr"
        self.win._on_audio_available(True)
        pump()

    def test_a_silent_video_keeps_the_button_and_says_why(self) -> None:
        w = self.win
        w._on_audio_available(False)
        pump()
        self.assertTrue(w.btn_audio.isVisibleTo(w), "düğme gizlenmez")
        self.assertEqual(w.btn_audio.toolTip(), "Bu videoda ses yok")
        self.assertEqual(w.btn_audio.property("noaudio"), "true")
        self.assertEqual(w.btn_audio.cursor().shape(), Qt.CursorShape.ArrowCursor, "tıklanabilir görünmez")
        from app.ui.icons import no_audio_icon

        self.assertEqual(
            w.btn_audio.icon().pixmap(32).toImage(), no_audio_icon(w._toolbar_ink()).pixmap(32).toImage()
        )

    def test_clicks_wheel_and_hover_do_nothing_on_a_silent_video(self) -> None:
        w = self.win
        w._on_audio_available(False)
        pump()
        muted, volume = w.player.muted, w.player.volume
        w.btn_audio.click()
        self.assertEqual(w.player.muted, muted, "tıklama sesi kapatıp açmaz")
        wheel = QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        self.assertTrue(w.eventFilter(w.btn_audio, wheel), "tekerlek yutulur")
        self.assertEqual(w.player.volume, volume, "tekerlek sesi değiştirmez")
        w.eventFilter(w.btn_audio, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        self.assertFalse(w.volume_popup.isVisible(), "ses penceresi açılmaz")
        w._mute_key()
        self.assertEqual(w.player.muted, muted, "M tuşu da bir şey yapmaz")

    def test_a_video_with_sound_gets_the_normal_button_back(self) -> None:
        w = self.win
        w._on_audio_available(False)
        pump()
        w._on_audio_available(True)
        pump()
        self.assertTrue(w.btn_audio.isVisibleTo(w))
        self.assertEqual(w.btn_audio.property("noaudio"), "false")
        self.assertTrue(w.btn_audio.toolTip().startswith(("Sesi Kapat", "Sesi Aç")), w.btn_audio.toolTip())
        self.assertEqual(w.btn_audio.cursor().shape(), Qt.CursorShape.PointingHandCursor)


if __name__ == "__main__":
    unittest.main()
