"""Ekranı kaplayan ama "büyütülmüş" olmayan pencere ve varsayılan açık ayarlar.

Eski hata: pencere ekranı kaplıyordu ama Qt onu normal sayıyordu (tam ekrandan / büyütülmüşten dönüşte Windows'un
sakladığı normal boyut büyütülmüş boyut olunca). Büyüt düğmesi "Ekranı Kapla" diyordu, köşeler yuvarlak kalıyordu.
Kapanışta bu boyut kaydedildiği için her açılışta yeniden geliyordu.

Varsayılanlar: otomatik oynatma ve kaldığın yerden devam açık; Lumina "Birlikte aç" listesine kendiliğinden eklenir,
listeden kaldıran kullanıcıda bir daha eklenmez.

Ekran açmaz (offscreen), kullanıcının gerçek ayarlarına (geçici INI) ve kayıt defterine (her şey taklit) dokunmaz.
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, QRect, QSettings, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


def pump(n: int = 8) -> None:
    for _ in range(n):
        QCoreApplication.processEvents()


class _FakeScreen:
    def __init__(self, avail: QRect) -> None:
        self._avail = QRect(avail)

    def geometry(self) -> QRect:
        return QRect(self._avail.x(), self._avail.y(), self._avail.width(), self._avail.height() + 40)

    def availableGeometry(self) -> QRect:  # noqa: N802
        return QRect(self._avail)


AVAIL = QRect(0, 0, 1600, 860)  # 40 px görev çubuğu


class ScreenSizedWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.frameless import FramelessWindow
        from app.ui.main_window import MainWindow

        cls._screen_patch = mock.patch.object(FramelessWindow, "_fit_screen", lambda self: _FakeScreen(AVAIL))
        cls._screen_patch.start()
        cls.win = MainWindow()
        cls.win.resize(1000, 700)
        cls.win.show()
        pump()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.hide()
        cls.win.deleteLater()
        pump()
        cls._screen_patch.stop()
        cls._tmp.cleanup()

    def setUp(self) -> None:
        w = self.win
        w.lang = "tr"
        w.retranslate_ui()
        if w.isFullScreen() or w.isMaximized():
            w.showNormal()
        w._normal_geom = None
        w.setGeometry(100, 80, 1000, 700)
        pump()
        # Önceki testin geri yüklemesi RESTORE_CHECK_MS sonra "ekranı kaplıyorsa küçült" denetimini kurar. Denetim
        # beklenmezse bu testin ortasında çalışır (ör. test pencereyi bilerek ekran boyuna getirince onu küçültür):
        # 6 koşuda 2 düşüş. Bekleyip bitmesini sağla, sonra başlangıç boyutunu yeniden kur.
        from PyQt6.QtTest import QTest

        from app.ui.frameless import RESTORE_CHECK_MS

        QTest.qWait(RESTORE_CHECK_MS + 40)
        w.setGeometry(100, 80, 1000, 700)
        pump()

    def _glyph_says_restore(self) -> bool:
        from app.ui.icons import restore_icon

        w = self.win
        same = w.btn_max.icon().pixmap(32).toImage() == restore_icon(w._toolbar_ink()).pixmap(32).toImage()
        self.assertEqual(same, w.btn_max.toolTip() == w.t("window_restore"), "glif ile ipucu aynı şeyi söylemeli")
        return same

    def test_a_normal_window_covering_the_work_area_counts_as_maximized(self) -> None:
        w = self.win
        self.assertFalse(w.fills_work_area())
        self.assertFalse(self._glyph_says_restore())
        w.setGeometry(AVAIL)
        pump()
        self.assertFalse(w.isMaximized(), "Qt'ye göre hâlâ normal")
        self.assertTrue(w.fills_work_area())
        self.assertTrue(w.looks_maximized())
        self.assertTrue(self._glyph_says_restore(), "ekranı kaplarken 'Ekranı Kapla' değil 'Geri Yükle'")
        self.assertEqual(w.btn_max.toolTip(), "Geri Yükle")
        w.setGeometry(200, 100, 900, 600)
        pump()
        self.assertFalse(self._glyph_says_restore(), "küçülünce yine 'Ekranı Kapla'")
        self.assertEqual(w.btn_max.toolTip(), "Ekranı Kapla")

    def test_restoring_to_a_screen_sized_normal_size_shrinks_to_a_real_normal_size(self) -> None:
        w = self.win
        w.setGeometry(AVAIL)
        pump()
        w._shrink_screen_sized_normal()
        pump()
        nw, nh = int(AVAIL.width() * 0.72), int(AVAIL.height() * 0.72)
        self.assertEqual(w.geometry(), QRect((AVAIL.width() - nw) // 2, (AVAIL.height() - nh) // 2, nw, nh))
        self.assertFalse(self._glyph_says_restore())

    def _wait(self, ms: int = 200) -> None:
        from PyQt6.QtTest import QTest

        QTest.qWait(ms)
        pump()

    def test_restore_from_maximized_that_lands_screen_sized_is_shrunk(self) -> None:
        w = self.win
        w.setGeometry(AVAIL)  # Windows'un sakladığı "normal" boyut ekranı kaplıyor
        pump()
        w.showMaximized()
        pump()
        w.showNormal()  # Win+Aşağı / görev çubuğu / geri yükle: bu boyuta döner
        self._wait()
        self.assertFalse(w.fills_work_area(), "gerçek bir geri yükleme gibi küçülmeli")
        self.assertFalse(self._glyph_says_restore())

    def test_restore_from_minimized_keeps_a_hand_sized_window(self) -> None:
        w = self.win
        w.setGeometry(AVAIL)  # kullanıcı kenarları ekrana kendisi çekti
        pump()
        w.showMinimized()
        pump()
        w.showNormal()
        self._wait()
        self.assertEqual(w.geometry(), AVAIL, "simge durumundan dönüşte boyutuna dokunulmaz")

    def test_the_remembered_normal_size_is_used_when_there_is_one(self) -> None:
        w = self.win
        w._normal_geom = QRect(300, 200, 800, 500)
        w.setGeometry(AVAIL)
        pump()
        w._shrink_screen_sized_normal()
        pump()
        self.assertEqual(w.geometry(), QRect(300, 200, 800, 500))

    def test_the_restore_button_never_returns_to_a_screen_sized_remembered_size(self) -> None:
        """Geri Yükle düğmesi (toggle_maximize) hatırlanan boyuta döner; o boyut ekranı kaplıyorsa (ör. ekranı
        kaplayan normal pencere sürüklenip büyütüldü) pencere olduğu gibi kalıyor, düğme hiçbir şey yapmıyor gibi
        görünüyordu. Beklemeden, tıklamanın hemen ardından gerçek bir normal boyut gelir."""
        w = self.win
        w._normal_geom = QRect(AVAIL)
        w.showMaximized()
        pump()
        w.toggle_maximize()
        pump()
        self.assertFalse(w.isMaximized())
        self.assertFalse(w.fills_work_area(), "ekranı kaplayan boyuta dönülmez")
        self.assertFalse(self._glyph_says_restore())
        nw, nh = int(AVAIL.width() * 0.72), int(AVAIL.height() * 0.72)
        self.assertEqual(w.geometry().size(), QRect(0, 0, nw, nh).size())

    def test_the_restore_button_returns_to_a_real_remembered_size(self) -> None:
        w = self.win
        w._normal_geom = QRect(300, 200, 800, 500)
        w.showMaximized()
        pump()
        w.toggle_maximize()
        pump()
        self.assertEqual(w.geometry(), QRect(300, 200, 800, 500))

    def test_an_edge_drag_in_progress_is_left_alone(self) -> None:
        w = self.win
        w.setGeometry(AVAIL)
        pump()
        w._resize_edge = Qt.Edge.RightEdge
        try:
            w._shrink_screen_sized_normal()
        finally:
            w._resize_edge = None
        self.assertEqual(w.geometry(), AVAIL)

    def test_a_maximized_window_is_not_touched(self) -> None:
        w = self.win
        w.showMaximized()
        pump()
        self.assertFalse(w.fills_work_area(), "büyütülmüş pencere 'normal ama kaplıyor' sayılmaz")
        self.assertTrue(w.looks_maximized())
        self.assertTrue(self._glyph_says_restore())

    def test_a_saved_screen_sized_normal_window_opens_maximized(self) -> None:
        w = self.win
        w.hide()
        try:
            w.setGeometry(AVAIL)
            self.assertTrue(w.settle_screen_sized_start())
            self.assertTrue(w.windowState() & Qt.WindowState.WindowMaximized, "gösterilince ekranı kaplamış açılır")
            nw, nh = int(AVAIL.width() * 0.72), int(AVAIL.height() * 0.72)
            restored = QRect((AVAIL.width() - nw) // 2, (AVAIL.height() - nh) // 2, nw, nh)
            self.assertEqual(w._normal_geom, restored, "geri yükleyince ortada normal boyut")
            self.assertEqual(w.geometry(), restored, "Windows'un normal boyutu da küçük olsun (Win+Aşağı)")
            # Ekranı kaplamayan kayıtlı boyuta dokunulmaz
            w.setWindowState(Qt.WindowState.WindowNoState)
            w.setGeometry(150, 120, 900, 600)
            self.assertFalse(w.settle_screen_sized_start())
            self.assertEqual(w.geometry(), QRect(150, 120, 900, 600))
        finally:
            w.setWindowState(Qt.WindowState.WindowNoState)
            w.show()
            pump()


class DefaultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        pump()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.deleteLater()
        pump()
        cls._tmp.cleanup()

    def test_autoplay_and_resume_are_on_until_switched_off(self) -> None:
        w = self.win
        w.settings.remove("autoplay_once")
        w.settings.remove("resume_video")
        self.assertTrue(w._autoplay_enabled(), "otomatik oynatma varsayılan açık")
        self.assertTrue(w._resume_enabled(), "kaldığın yerden devam varsayılan açık")
        w._set_autoplay(False)
        w._set_resume_enabled(False)
        self.assertFalse(w._autoplay_enabled())
        self.assertFalse(w._resume_enabled())
        w._set_autoplay(True)
        w._set_resume_enabled(True)

    def test_the_open_with_choice_is_remembered(self) -> None:
        from app.core.registry import OPEN_WITH_CHOICE
        from app.ui import main_window as mw

        w = self.win
        with mock.patch.object(mw, "uninstall_context_menu") as un, mock.patch.object(w, "_notice"):
            w._remove_shell()
        un.assert_called_once()
        self.assertEqual(w.settings.value(OPEN_WITH_CHOICE), "off", "kaldıran kullanıcıda bir daha eklenmesin")
        with mock.patch.object(mw, "install_context_menu") as inst, mock.patch.object(w, "_notice"):
            w._add_shell()
        inst.assert_called_once()
        self.assertEqual(w.settings.value(OPEN_WITH_CHOICE), "on")


class OpenWithDefaultTest(unittest.TestCase):
    """`ensure_open_with_default`: kayıt defterine dokunmaz, kurma/denetleme taklit edilir."""

    def _run(self, choice, *, installed: bool, platform: str = "win32"):
        from app.core import registry as reg

        with mock.patch.object(reg.sys, "platform", platform), \
                mock.patch.object(reg, "is_installed", return_value=installed), \
                mock.patch.object(reg, "install_context_menu") as inst:
            done = reg.ensure_open_with_default(choice)
        return done, inst.call_count

    def test_added_by_default(self) -> None:
        self.assertEqual(self._run(None, installed=False), (True, 1), "hiç seçilmediyse listeye eklenir")
        self.assertEqual(self._run("on", installed=False), (True, 1), "eklemiş ama sonra silinmişse yeniden eklenir")

    def test_not_added_when_the_user_removed_it(self) -> None:
        self.assertEqual(self._run("off", installed=False), (False, 0))
        self.assertEqual(self._run("OFF", installed=False), (False, 0))

    def test_nothing_written_when_already_there_or_not_windows(self) -> None:
        self.assertEqual(self._run(None, installed=True), (False, 0), "zaten listede: hiçbir şey yazılmaz")
        self.assertEqual(self._run(None, installed=False, platform="linux"), (False, 0))


if __name__ == "__main__":
    unittest.main()
