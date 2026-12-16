"""Alt kontrol çubuğu hiçbir genişlikte düğme kırpmaz ve ayrıntı panelini örtmez (pencere 640-1280 px, tam ekran,
%100 ve %150 ölçek).

- Düğmeler panelin yanındaki fotoğraf sütununa sığmıyorsa çubuk pencere boyunca gövdenin altına iner; panel onun
  üstünde biter.
- Tüm genişlik de yetmezse en az önemli düğmeler gizlenir (şerit düğmesi, hız, döndür, yakınlaştır/uzaklaştır...);
  yer açılınca geri gelir. Uygulamanın gizlediği bir düğme (tek dosyada şerit düğmesi) yer açılınca gelmez.
- %150: aynı denetim QT_SCALE_FACTOR=1.5 ile ayrı bir süreçte (pencere açılmaz: çevrim dışı Qt, konsolsuz).
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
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

from PyQt6.QtCore import QCoreApplication, QPoint, QRect, QSettings  # noqa: E402
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHILD_FLAG = "LUMINA_DOCK_FIT_CHILD"
WIDTHS = ((640, 480), (700, 520), (760, 560), (900, 600), (1000, 650), (1100, 720), (1280, 800))


def _pump(n: int = 20) -> None:
    for _ in range(n):
        QCoreApplication.processEvents()


def _grect(widget: QWidget) -> QRect:
    return QRect(widget.mapToGlobal(QPoint(0, 0)), widget.size())


def clipped_controls(win) -> list[str]:
    """Görünen her düğme/etiket tam görünüyor mu: hiçbir ata onu kırpmıyor, düğme asgari boyunun altına ezilmemiş."""
    bad = []
    for ctrl in win.bottom_dock.findChildren(QWidget):
        if not isinstance(ctrl, (QAbstractButton, QLabel)) or not ctrl.isVisible():
            continue
        name = ctrl.objectName() or ctrl.toolTip().split(" (")[0] or ctrl.text() or type(ctrl).__name__
        if isinstance(ctrl, QAbstractButton) and ctrl.width() < ctrl.minimumSizeHint().width() - 1:
            bad.append(f"{name}: ezilmiş ({ctrl.width()} < {ctrl.minimumSizeHint().width()})")
            continue
        rect, parent = ctrl.geometry(), ctrl.parentWidget()
        while parent is not None:
            if not parent.rect().contains(rect):
                bad.append(f"{name}: {parent.objectName() or type(parent).__name__} içinde kırpılıyor")
                break
            if parent.isWindow():
                break
            rect = rect.translated(parent.pos())
            parent = parent.parentWidget()
    return bad


class DockFitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        sys.path.insert(0, str(ROOT / "tests"))
        from _synthetic import sample_jpg

        sample = sample_jpg()
        folder = pathlib.Path(cls._tmp.name) / "p"
        folder.mkdir()
        for name in ("IMG_0001.jpg", "IMG_0002.jpg", "IMG_0003.jpg"):
            shutil.copy(sample, folder / name)
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.resize(1280, 800)
        cls.win.show()
        cls.win.load_path(folder / "IMG_0001.jpg")
        end = time.time() + 8
        while time.time() < end and not (cls.win._folder_ready and len(cls.win.image_files) > 1):
            QCoreApplication.processEvents()
            time.sleep(0.01)
        _pump(40)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.win.isFullScreen():
            cls.win.showNormal()
        cls.win.close()
        cls.win.deleteLater()
        _pump(10)
        cls._tmp.cleanup()

    def _video(self, on: bool) -> None:
        """Video denetimleri (oynatma düğmesi, ses, arama satırı): ekran görüntüsü düzeneğiyle aynı yoldan."""
        w = self.win
        w.bottom_dock.set_video_mode(on)
        w.bottom_dock.set_seek_visible(on)
        w.bottom_dock.sync_orb(on)
        w.btn_audio.setVisible(on)
        _pump(10)
        w._relayout_shell()
        _pump(10)

    def _details(self, on: bool) -> None:
        if self.win.details.isVisible() != on:
            self.win.toggle_details()
        _pump(20)

    def _settle(self) -> None:
        # Boyut değişimi → yerleşim → sahne boyutu → çubuk sığdırma zinciri birkaç olay turu ister. Sabit kısa bekleme
        # makine yük altındayken (başka testler koşarken) yetmiyor, çubuk bir önceki dar genişliğe göre sığdırılmış
        # kalıyordu (21 koşuda 1 düşüş): yerleşim iki kez istenir, araya olay turları girer.
        for _ in range(2):
            _pump(15)
            self.win._relayout_shell()
        _pump(30)

    def _assert_fits(self, label: str) -> None:
        w = self.win
        self.assertTrue(w.bottom_dock.isVisible(), f"{label}: çubuk görünür")
        self.assertEqual(clipped_controls(w), [], f"{label}: kırpılan düğme yok")
        dock = _grect(w.bottom_dock)
        self.assertTrue(_grect(w).contains(dock), f"{label}: çubuk pencerede {dock}")
        if w.details.isVisible():
            panel = _grect(w.details)
            self.assertFalse(dock.intersects(panel), f"{label}: çubuk {dock} paneli {panel} örtüyor")
            for part in (w.details.btn_close, w.details.title):
                self.assertFalse(dock.intersects(_grect(part)), f"{label}: çubuk panel başlığını örtüyor")

    def test_window_mode_640_to_1280(self) -> None:
        w = self.win
        try:
            for video in (False, True):
                self._video(video)
                for details in (False, True):
                    self._details(details)
                    for width, height in WIDTHS:
                        w.resize(width, height)
                        self._settle()
                        self._assert_fits(f"{'video' if video else 'foto'} {width}x{height} ayrıntı={details}")
                    # geniş pencerede hiçbir düğme gizli kalmaz
                    self.assertEqual(w.bottom_dock.collapsed(), [], f"1280: hepsi görünür (video={video})")
        finally:
            self._video(False)
            self._details(False)
            w.resize(1280, 800)
            self._settle()

    def test_bar_drops_below_the_panel_only_when_needed(self) -> None:
        w = self.win
        try:
            self._details(True)
            w.resize(760, 560)
            self._settle()
            self.assertTrue(w._dock_wide, "760 px + panel: çubuk pencere boyunca")
            self.assertIs(w.dock_wrap.parentWidget(), w.container)
            panel, dock = _grect(w.details), _grect(w.bottom_dock)
            self.assertLessEqual(panel.bottom(), dock.top(), "panel çubuğun üstünde biter")
            w.resize(1280, 800)
            self._settle()
            self.assertFalse(w._dock_wide, "geniş pencerede çubuk fotoğraf sütununda")
            self.assertIs(w.dock_wrap.parentWidget(), w.viewer)
            self._details(False)
            w.resize(640, 480)
            self._settle()
            self.assertFalse(w._dock_wide, "panel kapalıyken çubuk her zaman sütunda")
        finally:
            self._details(False)
            w.resize(1280, 800)
            self._settle()

    def test_fullscreen_keeps_every_button(self) -> None:
        w = self.win
        w.showFullScreen()
        try:
            for video in (False, True):
                self._video(video)
                for details in (False, True):
                    self._details(details)
                    self._settle()
                    self._assert_fits(f"tam ekran video={video} ayrıntı={details}")
        finally:
            self._video(False)
            self._details(False)
            w.showNormal()
            _pump(30)
            self._settle()

    def test_app_hidden_button_stays_hidden_when_room_returns(self) -> None:
        """Yer yokken gizlenen şerit düğmesi, bu arada uygulama da gizlerse (tek dosya) yer açılınca gelmez."""
        w = self.win
        dock = w.bottom_dock
        try:
            self._video(True)
            w.resize(640, 480)
            self._settle()
            self.assertIn(w.btn_strip, dock.collapsed(), "640 px video: şerit düğmesi yer açar")
            dock.set_wanted(w.btn_strip, False)
            w.resize(1280, 800)
            self._settle()
            self.assertTrue(w.btn_strip.isHidden(), "uygulamanın gizlediği düğme geri gelmez")
            dock.set_wanted(w.btn_strip, True)
            self._settle()
            self.assertFalse(w.btn_strip.isHidden())
        finally:
            dock.set_wanted(w.btn_strip, len(w.image_files) > 1)
            self._video(False)
            w.resize(1280, 800)
            self._settle()

    def test_the_rotate_button_turns_the_way_its_tooltip_and_the_r_key_do(self) -> None:
        """Hata (ilk sürümden beri): alt çubuktaki düğme "Sağa Döndür (R / Ctrl+R)" diyor, saat yönünde ok
        gösteriyor ama sola döndürüyordu; R tuşu ise sağa döndürür."""
        w = self.win
        start = w.canvas._rotation
        try:
            self.assertIn(w.t("rot_right"), w.btn_rot_right.toolTip())
            w.btn_rot_right.click()
            _pump(5)
            self.assertEqual((w.canvas._rotation - start) % 360, 90, "saat yönünde (Qt'de artı açı)")
        finally:
            w.canvas.rotate_step(-((w.canvas._rotation - start) % 360))


class DockFitScaledTest(unittest.TestCase):
    """Aynı denetimler %150 ölçekte (QT_SCALE_FACTOR süreç başında okunur: ayrı, konsolsuz bir süreç)."""

    def test_150_percent(self) -> None:
        if os.environ.get(CHILD_FLAG):
            self.skipTest("alt süreç")
        env = dict(os.environ, QT_SCALE_FACTOR="1.5", QT_QPA_PLATFORM="offscreen", **{CHILD_FLAG: "1"})
        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "unittest", "-q", "test_dock_fit.DockFitTest"]
        proc = subprocess.run(
            cmd, cwd=str(ROOT / "tests"), env=env, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=300, creationflags=NO_WINDOW,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        self.assertRegex(proc.stderr, r"Ran 5 tests")


if __name__ == "__main__":
    unittest.main()
