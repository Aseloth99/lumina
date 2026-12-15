"""Kenar dolgusu (1.1): video pencereye uymadığında mpv'nin çizdiği siyah kenar şeritleri kırpılır.

Yüzey (MpvSurface) videonun gerçek dikdörtgenine maskelenir; şeritlerin yerinde altındaki sahne (videonun bulanık
posteri: cam görünümünün ortam katmanı) görünür. Yakınlaştırma, Doldur kipi, tam ekran ve cam görünümü kapalıyken
kırpma yoktur. Şeritlerin üstündeki fare olayları sahneye düşer; sahne onları video yüzeyine iletir.

Çalıştırma (proje kökünden):  python -m unittest tests.test_letterbox_fill -v
Ekran açmaz (offscreen), mpv gerektirmez (en-boy oranı taklit edilir).
"""

from __future__ import annotations

import os
import pathlib
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent, QResizeEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from app.ui.chrome_widgets import Stage  # noqa: E402
from app.ui.player import MpvSurface, VideoSurfaceFallback  # noqa: E402


class LetterboxMaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def make(self, aspect: float | None, size=(1000, 600)) -> MpvSurface:
        s = MpvSurface()
        self.addCleanup(s.deleteLater)
        s.resize(*size)
        patcher = mock.patch.object(s, "_video_aspect", lambda: aspect)
        patcher.start()
        self.addCleanup(patcher.stop)
        s.set_has_video(aspect is not None)
        return s

    def test_portrait_video_is_cropped_to_its_own_rectangle(self) -> None:
        s = self.make(9 / 16)
        self.assertEqual(s.video_rect(), QRect(331, 0, 337, 600))  # 600 * 9/16 = 337,5 → 337 (içe doğru), ortada
        self.assertIsNone(s.letterbox_rect(), "ayar kapalıyken kırpma yok")
        self.assertTrue(s.mask().isEmpty())
        s.set_letterbox_fill(True)
        self.assertEqual(s.letterbox_rect(), QRect(331, 0, 337, 600))
        self.assertEqual(s.mask().boundingRect(), QRect(331, 0, 337, 600))

    def test_wide_video_gets_bars_above_and_below(self) -> None:
        s = self.make(21 / 9, size=(900, 700))
        s.set_letterbox_fill(True)
        r = s.letterbox_rect()
        self.assertEqual((r.x(), r.width()), (0, 900))
        self.assertEqual(r.height(), 385)  # 900 / (21/9) = 385,7 → 385 (içe doğru: siyah çizgi kalmaz)
        self.assertEqual(r.y(), (700 - 385) // 2)

    def test_video_that_fills_the_surface_is_not_masked(self) -> None:
        s = self.make(1000 / 600)
        s.set_letterbox_fill(True)
        self.assertIsNone(s.letterbox_rect())
        self.assertTrue(s.mask().isEmpty())

    def test_zoom_cover_and_switching_off_remove_the_crop(self) -> None:
        s = self.make(9 / 16)
        s.set_letterbox_fill(True)
        self.assertIsNotNone(s.letterbox_rect())
        s._zoom = 2.0
        s.zoom_changed.emit()
        self.assertIsNone(s.letterbox_rect(), "yakınlaştırılmış video yüzeyin tamamını kullanır")
        s._zoom = 1.0
        s.zoom_changed.emit()
        self.assertIsNotNone(s.letterbox_rect())
        s._cover = True
        s.zoom_changed.emit()
        self.assertIsNone(s.letterbox_rect(), "Doldur kipinde şerit yok")
        s._cover = False
        s.zoom_changed.emit()
        s.set_letterbox_fill(False)
        self.assertIsNone(s.letterbox_rect())
        self.assertTrue(s.mask().isEmpty())

    def test_resize_follows_and_no_video_means_no_crop(self) -> None:
        s = self.make(9 / 16)
        s.set_letterbox_fill(True)
        s.resize(800, 800)
        QApplication.sendEvent(s, QResizeEvent(QSize(800, 800), QSize(1000, 600)))  # resizeEvent yolu (elle eşitleme yok)
        self.assertEqual(s.letterbox_rect(), QRect(175, 0, 450, 800))
        s.set_has_video(False)
        self.assertIsNone(s.letterbox_rect(), "video yokken (oran bilinmiyor) kırpma kalkar")

    def test_subtitle_stays_inside_the_cropped_video(self) -> None:
        s = self.make(9 / 16)
        s.set_letterbox_fill(True)
        s.set_subtitle("Merhaba dünya, bu uzun bir altyazı satırıdır")
        area = s.letterbox_rect()
        geo = s._sub_label.geometry()
        self.assertGreaterEqual(geo.left(), area.left())
        self.assertLessEqual(geo.right(), area.right())
        self.assertLessEqual(geo.bottom(), area.bottom())

    def test_real_margins_from_mpv_win_over_the_computed_rectangle(self) -> None:
        """mpv kenar paylarını bildiriyorsa (osd-dimensions) dikdörtgen oradan gelir; kesirli değer içe yuvarlanır."""
        from app.ui import player as player_mod

        s = self.make(16 / 9, size=(986, 757))
        s._mpv = object()
        dims = {"w": 986, "h": 757, "ml": 0, "mr": 0, "mt": 101.3, "mb": 101.4}
        with mock.patch.object(player_mod, "mpv_get", lambda m, name, default=None: dims if name == "osd-dimensions" else default):
            self.assertEqual(s.video_rect(), QRect(0, 102, 986, 553))  # üst 101,3 → 102; alt 655,6 → 655
        s._mpv = None

    def test_stale_margins_right_after_rotate_or_fit_are_not_trusted(self) -> None:
        """Döndürme / Sığdır'a dönüş / yeni dosyadan hemen sonra mpv ESKİ kenar paylarını bildirir (boyut tutar, paylar
        tutmaz). Videonun kendi boyutundan hesaplanan dikdörtgenle uyuşmayan paylar kullanılmaz: yoksa döndürülen
        video 2 sn boyunca eski dikdörtgene kırpılı görünürdü."""
        from app.ui import player as player_mod

        s = self.make(16 / 9, size=(1000, 900))
        s._mpv = object()
        s._rotation = 90  # 1920x1080 video 90° döndü: ekranda 9:16
        stale = {"w": 1000, "h": 900, "ml": 0, "mr": 0, "mt": 168.75, "mb": 168.75}  # döndürmeden ÖNCEKİ (16:9) paylar
        values = {"osd-dimensions": stale, "dwidth": 1920, "dheight": 1080}
        with mock.patch.object(player_mod, "mpv_get", lambda m, name, default=None: values.get(name, default)):
            self.assertEqual(s.video_rect(), QRect(247, 0, 506, 900), "hesap: 900 * 9/16 = 506, ortada")
            fresh = {"w": 1000, "h": 900, "ml": 246.9, "mr": 246.9, "mt": 0, "mb": 0}  # mpv yetişti
            values["osd-dimensions"] = fresh
            self.assertEqual(s.video_rect(), QRect(247, 0, 506, 900), "gerçek paylar hesapla uyuşuyor: onlar kullanılır")
        s._mpv = None
        s._rotation = 0

    def test_property_changes_resync_again_once_mpv_caught_up(self) -> None:
        s = self.make(9 / 16)
        s.set_letterbox_fill(True)
        with mock.patch.object(s, "_sync_letterbox") as sync:
            s.zoom_changed.emit()
            self.assertEqual(sync.call_count, 1, "hemen bir kez")
            from PyQt6.QtTest import QTest

            QTest.qWait(700)
            self.assertEqual(sync.call_count, 3, "mpv değişikliği uygulayınca iki kez daha (180 ve 600 ms)")

    def test_fallback_surface_has_the_same_interface(self) -> None:
        f = VideoSurfaceFallback()
        self.addCleanup(f.deleteLater)
        f.set_letterbox_fill(True)
        self.assertIsNone(f.video_rect())
        self.assertIsNone(f.letterbox_rect())


class _Recorder(QWidget):
    """Gerçek MpvSurface gibi davranan sahte yüzey: fare olaylarını işler ama KABUL ETMEZ (Qt olayı ebeveyne taşır)."""

    def __init__(self, rect: QRect | None) -> None:
        super().__init__()
        self._rect = rect
        self.seen: list[tuple] = []

    def letterbox_rect(self) -> QRect | None:
        return self._rect

    def _note(self, kind: str, event) -> None:
        self.seen.append((kind, event.position().toPoint()))
        event.ignore()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._note("press", event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._note("release", event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._note("move", event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self._note("dbl", event)


class _CountingSurface(MpvSurface):
    def __init__(self) -> None:
        super().__init__()
        self.moves = 0
        self.presses = 0

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self.moves += 1
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.presses += 1
        super().mousePressEvent(event)


class StageForwardTest(unittest.TestCase):
    """Hata (inceleme, 1.1.0 öncesi): sahne her fare olayını yüzeye iletiyordu; yüzey olayı kabul etmeden bırakınca Qt
    onu yine sahneye taşıyor, sahne yeniden iletiyordu: videonun üstünde fareyi kıpırdatmak sonsuz özyineleme
    demekti. Yalnızca şeritlere düşen olay, bir kez iletilir."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _event(self, kind: QEvent.Type, pos: QPoint) -> QMouseEvent:
        return QMouseEvent(kind, QPointF(pos), QPointF(pos), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)

    def _stage(self, surface: QWidget) -> Stage:
        stage = Stage()
        self.addCleanup(stage.deleteLater)
        stage.resize(1000, 600)
        stage.stack.addWidget(surface)
        stage.stack.setCurrentWidget(surface)
        stage.stack.setGeometry(stage.rect())
        return stage

    def test_events_on_the_bars_reach_the_surface_exactly_once(self) -> None:
        surface = _Recorder(QRect(331, 0, 337, 600))
        stage = self._stage(surface)
        bar = QPoint(40, 300)  # sol şeridin üstü
        for kind, name in ((QEvent.Type.MouseButtonPress, "press"), (QEvent.Type.MouseMove, "move"),
                           (QEvent.Type.MouseButtonRelease, "release"), (QEvent.Type.MouseButtonDblClick, "dbl")):
            surface.seen.clear()
            QApplication.sendEvent(stage, self._event(kind, bar))
            self.assertEqual(surface.seen, [(name, bar)], f"{name}: yüzeye bir kez, aynı koordinatla")

    def test_events_on_the_video_are_not_bounced_back(self) -> None:
        """Videonun üstündeki olay yüzeye yerel pencereden gelir; yüzey kabul etmeyince sahneye tırmanır. Sahne onu
        yeniden yüzeye yollamaz (iki kez işlenmez, döngü olmaz)."""
        surface = _Recorder(QRect(331, 0, 337, 600))
        stage = self._stage(surface)
        inside = QPoint(500, 300)
        QApplication.sendEvent(surface, self._event(QEvent.Type.MouseButtonPress, inside))
        QApplication.sendEvent(surface, self._event(QEvent.Type.MouseMove, inside))
        self.assertEqual(surface.seen, [("press", inside), ("move", inside)])
        surface.seen.clear()
        QApplication.sendEvent(stage, self._event(QEvent.Type.MouseMove, inside))  # sahneye doğrudan gelse de
        self.assertEqual(surface.seen, [])

    def test_real_surface_does_not_recurse(self) -> None:
        surface = _CountingSurface()
        stage = self._stage(surface)
        patcher = mock.patch.object(surface, "_video_aspect", lambda: 9 / 16)
        patcher.start()
        self.addCleanup(patcher.stop)
        surface.resize(1000, 600)
        surface.set_has_video(True)
        surface.set_letterbox_fill(True)
        self.assertIsNotNone(surface.letterbox_rect())
        QApplication.sendEvent(stage, self._event(QEvent.Type.MouseMove, QPoint(40, 300)))  # şerit: sahne → yüzey
        self.assertEqual(surface.moves, 1)
        QApplication.sendEvent(surface, self._event(QEvent.Type.MouseMove, QPoint(500, 300)))  # video: yerel pencere
        self.assertEqual(surface.moves, 2)
        QApplication.sendEvent(stage, self._event(QEvent.Type.MouseButtonPress, QPoint(40, 300)))
        self.assertEqual(surface.presses, 1)
        QApplication.sendEvent(surface, self._event(QEvent.Type.MouseButtonPress, QPoint(500, 300)))
        self.assertEqual(surface.presses, 2)

    def test_nothing_is_forwarded_without_a_crop(self) -> None:
        surface = _Recorder(None)
        stage = self._stage(surface)
        QApplication.sendEvent(stage, self._event(QEvent.Type.MouseButtonPress, QPoint(40, 300)))
        self.assertEqual(surface.seen, [])

    def test_double_click_on_a_bar_takes_the_video_path_not_the_window_path(self) -> None:
        """Şeride çift tık video yüzeyinin çift tıkıdır (ilk tıkın duraklatması geri alınır, tam ekran). Sahnenin kendi
        çift tıkı (doğrudan tam ekran) ya da çerçevesiz pencerenin "başlık çift tıkı" (büyüt) DEĞİL."""
        from app.ui.frameless import FramelessWindow

        surface = _Recorder(QRect(331, 0, 337, 600))
        stage = self._stage(surface)
        toggled = []
        stage.toggle_fullscreen = lambda: toggled.append(1)  # sahne tek başına: pencere kendisidir
        QApplication.sendEvent(stage, self._event(QEvent.Type.MouseButtonDblClick, QPoint(40, 300)))
        self.assertEqual(surface.seen, [("dbl", QPoint(40, 300))])
        self.assertEqual(toggled, [], "sahne tam ekranı kendisi açmaz: yüzey açar")

        class _Win:
            player = None
            canvas = None

        win = _Win()
        win.stage = stage
        self.assertTrue(FramelessWindow._is_media_surface(win, stage.stack), "kırpılmış videoda şerit de video yüzeyidir")
        surface._rect = None
        self.assertFalse(FramelessWindow._is_media_surface(win, stage.stack), "kırpma yokken sahne video yüzeyi değildir")


class VideoAmbientTickTest(unittest.TestCase):
    """Kenar şeritlerinin kaynağı oynayan karedir: aralıkla yenilenir; duraklatılmışken yalnızca konum değişince."""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile

        from PyQt6.QtCore import QSettings

        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()

    @classmethod
    def tearDownClass(cls) -> None:
        timer = getattr(cls.win, "_video_ambient_timer", None)
        if timer is not None:
            timer.stop()
        cls.win.deleteLater()
        QApplication.processEvents()
        cls._tmp.cleanup()

    def _tick(self, *, playing: bool, has_frame: bool, position: int) -> int:
        w = self.win
        with mock.patch.object(w, "_video_ambient_wanted", lambda: True), \
                mock.patch.object(w.player, "request_small_frame") as request, \
                mock.patch.object(w.player, "position", lambda: position), \
                mock.patch.object(w.glass_backdrop, "has_video_frame", lambda: has_frame):
            w._playing = playing
            try:
                w._tick_video_ambient()
            finally:
                w._playing = False
        return request.call_count

    def test_playing_requests_a_frame_every_tick(self) -> None:
        self.win._video_ambient_pos = None
        self.assertEqual(self._tick(playing=True, has_frame=True, position=1000), 1)
        self.assertEqual(self._tick(playing=True, has_frame=True, position=1000), 1)

    def test_paused_requests_only_when_the_position_changed(self) -> None:
        self.win._video_ambient_pos = None
        self.assertEqual(self._tick(playing=False, has_frame=False, position=5000), 1, "henüz kare yok: al")
        self.assertEqual(self._tick(playing=False, has_frame=True, position=5000), 0, "aynı kare: yeniden alma")
        self.assertEqual(self._tick(playing=False, has_frame=True, position=9000), 1, "sarıldı / kare adımı: yenile")
        self.assertEqual(self._tick(playing=False, has_frame=True, position=9000), 0)

    def test_big_videos_are_sampled_less_often(self) -> None:
        w = self.win
        for pixels, want in ((1920 * 1080, 2000), (2560 * 1440, 3500), (3840 * 2160, 6000), (0, 2000)):
            with mock.patch.object(w.player, "video_pixels", lambda p=pixels: p):
                self.assertEqual(w._video_ambient_interval(), want, pixels)

    def test_returning_to_the_player_restarts_the_updates(self) -> None:
        w = self.win
        with mock.patch.object(w, "_start_video_ambient") as start, \
                mock.patch.object(w.glass_backdrop, "set_video_frame") as clear:
            w.stage.stack.setCurrentWidget(w.player.widget)
            self.assertGreaterEqual(start.call_count, 1, "videoya dönülünce kare yenileme başlar")
            clear.assert_not_called()
            w.stage.stack.setCurrentWidget(w.canvas)
            clear.assert_called_with(None)


if __name__ == "__main__":
    unittest.main()
