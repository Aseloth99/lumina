"""Düzenleme paneli (1.2): kaydırıcı satırı, panel durumu, okunurluk; ana pencerede oturum mantığı.

Oturum TEK bir `Adjust`tır: kırpma ve 90° döndürme dosya yazmaz, görünüm döndürmesi oturuma devralınır, önizleme
"en yenisi kazanır" çalışır, oturum kapandıktan / sıfırlandıktan sonra geç kare gösterilmez, kaydedilmemiş değişiklik
ayrılırken BİR kez sorulur (kopya kaydet / kaydetme / vazgeç). Dosya ve ileti pencereleri taklit edilir.

Çalıştırma (proje kökünden):  python -m unittest tests.test_edit_panel -v
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, QSettings, Qt, QUrl  # noqa: E402
from PyQt6.QtGui import QCloseEvent, QDropEvent, QFocusEvent, QImage, QKeyEvent, QMouseEvent, QWheelEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QMenu  # noqa: E402

from app.core import adjust, image_edit  # noqa: E402
from app.core.adjust import Adjust  # noqa: E402
from app.resources import theme as theme_mod  # noqa: E402
from app.ui.message_box import MessageBox  # noqa: E402


_REVEALED: list = []  # "Gezgin'de göster" çağrıları: testte gerçek Gezgin penceresi ASLA açılmaz
_reveal_patchers: list = []


def setUpModule() -> None:  # noqa: N802
    """Kısayollar ve bildirim düğmeleri gerçek `explorer.exe`yi başlatmasın (kullanıcının ekranında pencere açardı)."""
    import importlib

    QApplication.instance() or QApplication([])
    for name in ("app.core.win_shell", "app.ui.main_window", "app.ui.media_actions", "app.ui.edit_session"):
        module = importlib.import_module(name)
        if hasattr(module, "reveal_in_explorer"):
            patcher = mock.patch.object(module, "reveal_in_explorer", side_effect=_REVEALED.append)
            patcher.start()
            _reveal_patchers.append(patcher)


def tearDownModule() -> None:  # noqa: N802
    while _reveal_patchers:
        _reveal_patchers.pop().stop()


from _synthetic import apple_pair  # noqa: E402

SAMPLE_HEIC, SAMPLE_MOV = apple_pair()


def wait(predicate, timeout=8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return bool(predicate())


def _flush_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


def _gray_of_luminance(lum: float) -> str:
    """Verilen bağıl parlaklıkta gri (#rrggbb): camın en zor pikselini temsil eder."""
    lum = min(max(lum, 0.0), 1.0)
    s = lum * 12.92 if lum <= 0.0031308 else 1.055 * lum ** (1 / 2.4) - 0.055
    v = round(s * 255)
    return f"#{v:02x}{v:02x}{v:02x}"


def _over(rgba: str, base: str) -> str:
    """"rgba(r, g, b, a)" rengini opak `base` üstüne bindirir."""
    r, g, b, a = (float(x) for x in rgba[rgba.index("(") + 1:rgba.index(")")].split(","))
    br, bg, bb = (int(base[i:i + 2], 16) for i in (1, 3, 5))
    mix = [round(c * a + d * (1 - a)) for c, d in ((r, br), (g, bg), (b, bb))]
    return "#{:02x}{:02x}{:02x}".format(*mix)


def _make_jpg(path: pathlib.Path, size=(320, 200), color=(90, 120, 150)) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    for x in range(0, size[0], 16):  # düz renk olmasın: döndürme / kırpma ayırt edilsin
        img.paste((min(255, x), 40, 200), (x, 0, x + 6, size[1] // 3))
    img.save(path, quality=92)
    return path


# ====================================================================================================== widget
class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        _flush_deletes()
        cls._ini.cleanup()


class SliderRowTest(_QtCase):
    def _row(self, key="exposure", lo=-100, hi=100, scale=1.0):
        from app.ui.edit_panel import SliderRow

        row = SliderRow(key, lo, hi, scale)
        row.resize(280, 48)
        row.show()
        self.addCleanup(row.deleteLater)
        QCoreApplication.processEvents()
        return row

    def test_value_text_is_signed_and_uses_a_real_minus(self) -> None:
        from app.ui.edit_panel import MINUS, format_value

        self.assertEqual(format_value(12, 1.0, "tr"), "+12")
        self.assertEqual(format_value(-3, 1.0, "tr"), f"{MINUS}3")
        self.assertEqual(format_value(0, 1.0, "en"), "0")
        self.assertEqual(format_value(0.0, 0.1, "tr"), "0°")
        self.assertEqual(format_value(-3.5, 0.1, "tr"), f"{MINUS}3,5°", "Türkçede ondalık virgül")
        self.assertEqual(format_value(2.5, 0.1, "en"), "+2.5°")

    def test_row_reports_changes_and_marks_non_zero_values_with_the_accent(self) -> None:
        row = self._row()
        row.set_colors("#eeeeee", "#999999", "#22d3ee", "#999999", "#eeeeee")
        seen = []
        row.changed.connect(lambda key, value: seen.append((key, value)))
        self.assertTrue(row.is_zero())
        self.assertEqual(row.value_color(), "#999999")
        row.slider.setValue(25)
        self.assertEqual(seen[-1], ("exposure", 25.0))
        self.assertEqual(row.value_label.text(), "+25")
        self.assertEqual(row.value_color(), "#22d3ee", "sıfırdan farklı değer vurgu renginde")
        row.set_value(-40)  # programla: bildirim yok
        self.assertEqual(len(seen), 1)
        self.assertEqual(row.value(), -40.0)

    def test_double_click_resets_the_row(self) -> None:
        row = self._row()
        row.set_value(60)
        seen = []
        row.changed.connect(lambda key, value: seen.append((key, value)))
        pos = QPointF(row.slider.width() / 2, row.slider.height() / 2)
        ev = QMouseEvent(QEvent.Type.MouseButtonDblClick, pos, row.slider.mapToGlobal(pos), Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        row.slider.mouseDoubleClickEvent(ev)
        self.assertEqual(row.value(), 0.0)
        self.assertEqual(seen, [("exposure", 0.0)])

    def test_arrow_keys_step_the_slider_and_are_kept_from_window_shortcuts(self) -> None:
        from PyQt6.QtGui import QKeyEvent

        row = self._row()
        row.slider.setFocus()
        QTest.keyClick(row.slider, Qt.Key.Key_Right)
        QTest.keyClick(row.slider, Qt.Key.Key_Right)
        self.assertEqual(row.value(), 2.0)
        QTest.keyClick(row.slider, Qt.Key.Key_Left)
        self.assertEqual(row.value(), 1.0)
        override = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier)
        override.ignore()
        row.slider.event(override)
        self.assertTrue(override.isAccepted(), "← / → odaktaki kaydırıcıda kalmalı (pencere gezinmesine gitmemeli)")
        other = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_G, Qt.KeyboardModifier.NoModifier)
        other.ignore()
        row.slider.event(other)
        self.assertFalse(other.isAccepted(), "diğer kısayollar çalışmaya devam eder")

    def test_wheel_does_not_change_the_value(self) -> None:
        from PyQt6.QtCore import QPoint

        row = self._row()
        row.set_value(10)
        pos = QPointF(20, 10)
        ev = QWheelEvent(pos, row.slider.mapToGlobal(pos), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        row.slider.wheelEvent(ev)
        self.assertEqual(row.value(), 10.0, "panel kaydırılırken ayar bozulmamalı")

    def test_straighten_row_steps_by_a_tenth_of_a_degree(self) -> None:
        row = self._row("straighten", -15.0, 15.0, 0.1)
        self.assertEqual((row.slider.minimum(), row.slider.maximum()), (-150, 150))
        seen = []
        row.changed.connect(lambda key, value: seen.append(value))
        row.slider.setValue(-35)
        self.assertAlmostEqual(seen[-1], -3.5)
        row.lang = "tr"
        row._refresh()
        self.assertIn("3,5°", row.value_label.text())


class EditPanelWidgetTest(_QtCase):
    def _panel(self):
        from app.ui.edit_panel import EditPanel

        panel = EditPanel()
        panel.apply_chrome(True)
        panel.resize(320, 640)
        panel.show()
        self.addCleanup(panel.deleteLater)
        QCoreApplication.processEvents()
        return panel

    def test_panel_has_the_four_sections_and_every_adjustment(self) -> None:
        panel = self._panel()
        self.assertEqual(panel.width(), 320, "Ayrıntılar paneliyle aynı genişlik")
        self.assertEqual(set(panel.cards), {"light", "colour", "detail", "geometry"})
        self.assertEqual(
            list(panel.rows),
            ["exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness", "straighten"],
        )
        self.assertEqual(panel.rows["sharpness"].slider.minimum(), 0, "keskinlik 0..100")
        for key, (lo, hi) in adjust.RANGES.items():
            row = panel.rows[key]
            self.assertAlmostEqual(row.slider.minimum() * row.scale, lo, msg=key)
            self.assertAlmostEqual(row.slider.maximum() * row.scale, hi, msg=key)
        self.assertEqual((panel.btn_close.width(), panel.btn_close.height()), (30, 30))
        self.assertEqual(panel.btn_close.iconSize().width(), 14)

    def test_save_buttons_follow_the_session_state(self) -> None:
        panel = self._panel()
        panel.set_state(can_save=False, dirty=False, overwrite_ok=True, busy=False, crop=False)
        self.assertFalse(panel.btn_save_copy.isEnabled(), "değişiklik yokken kaydet kapalı")
        self.assertFalse(panel.btn_overwrite.isEnabled())
        self.assertFalse(panel.btn_reset.isEnabled())
        panel.set_state(can_save=True, dirty=True)
        self.assertTrue(panel.btn_save_copy.isEnabled())
        self.assertTrue(panel.btn_overwrite.isEnabled())
        self.assertTrue(panel.btn_reset.isEnabled())
        self.assertEqual(panel.btn_save_copy.property("active"), "true", "birincil düğme dolgulu")
        panel.set_state(overwrite_ok=False, overwrite_reason="yazılamaz")
        self.assertFalse(panel.btn_overwrite.isEnabled())
        self.assertEqual(panel.btn_overwrite.toolTip(), "yazılamaz", "neden kapalı olduğu ipucunda")
        self.assertTrue(panel.btn_save_copy.isEnabled())
        panel.set_state(busy=True)
        for button in (panel.btn_save_copy, panel.btn_overwrite, panel.btn_reset, panel.btn_auto, panel.btn_crop):
            self.assertFalse(button.isEnabled(), "kayıt sürerken her şey kapalı")
        self.assertEqual(panel.btn_save_copy.property("active"), "false", "kapalı düğme dolgulu görünmez")
        panel.set_state(busy=False, crop=True)
        self.assertFalse(panel.btn_rot_left.isEnabled(), "kırpma çerçevesi açıkken döndürme kapalı")
        self.assertFalse(panel.btn_rot_right.isEnabled())

    def test_action_row_stays_visible_when_the_panel_is_short(self) -> None:
        panel = self._panel()
        panel.setFixedHeight(360)
        QCoreApplication.processEvents()
        for button in (panel.btn_save_copy, panel.btn_overwrite, panel.btn_reset):
            bottom = button.mapTo(panel, button.rect().bottomLeft()).y()
            self.assertLessEqual(bottom, panel.height(), "kaydet satırı her zaman panelin içinde")
            self.assertTrue(button.isVisible())
        self.assertGreater(panel.scroll.verticalScrollBar().maximum(), 0, "kartlar kaydırılır, düğmeler sabit kalır")

    def test_signals_carry_field_and_rotation_direction(self) -> None:
        panel = self._panel()
        got = []
        panel.value_changed.connect(lambda key, value: got.append((key, value)))
        panel.rotate_requested.connect(lambda deg: got.append(("rot", deg)))
        panel.rows["contrast"].slider.setValue(-12)
        panel.btn_rot_left.click()
        panel.btn_rot_right.click()
        self.assertEqual(got, [("contrast", -12.0), ("rot", -90), ("rot", 90)])
        panel.set_values({"contrast": 5, "straighten": 2.5})
        self.assertEqual(len(got), 3, "programla değer vermek sinyal yaymaz")
        self.assertEqual(panel.values()["straighten"], 2.5)

    def test_before_button_reports_press_and_release(self) -> None:
        panel = self._panel()
        held = []
        panel.before_held.connect(held.append)
        QTest.mousePress(panel.btn_before, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(panel.btn_before, Qt.MouseButton.LeftButton)
        self.assertEqual(held, [True, False])

    def test_texts_follow_the_language(self) -> None:
        from app.resources.locales import t

        panel = self._panel()
        for lang in ("tr", "en"):
            texts = {key: t(f"edit_{key}", lang) for key in (
                "exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness",
                "straighten", "sec_light", "sec_colour", "sec_detail", "sec_geometry", "auto", "before", "crop",
                "save_copy", "overwrite", "reset",
            )}
            panel.set_texts(texts, lang)
            panel.set_heading(t("edit_title", lang))
            self.assertEqual(panel.title.text(), t("edit_title", lang))
            self.assertEqual(panel.rows["highlights"].label.text(), t("edit_highlights", lang))
            self.assertEqual(panel.section_titles["geometry"].text(), t("edit_sec_geometry", lang))
            self.assertEqual(panel.btn_save_copy.text(), t("edit_save_copy", lang))
            self.assertEqual(panel.btn_auto.text(), t("edit_auto", lang))
        self.assertEqual(panel.btn_overwrite.text(), "Overwrite")

    def test_text_and_slider_colours_are_readable_in_both_themes_with_and_without_glass(self) -> None:
        """Yazılar 4,5:1, kaydırıcının parçaları (ray, dolgu, tutamaç) en az 3:1: düz panelde ve camın en zor
        pikselinde (koyu temada en parlak, açık temada en koyu cam), kartın içinde de."""
        panel = self._panel()
        text_roles = ("label", "section", "value", "value_active")
        graphic_roles = ("track", "fill", "handle")
        for theme in ("dark", "light"):
            for accent in theme_mod.ACCENTS:
                theme_mod.set_active(theme, accent)
                self.addCleanup(theme_mod.reset_active)
                panel.apply_chrome(theme == "dark")
                p = theme_mod.palette(theme, accent)
                tokens = theme_mod.glass_tokens(theme, accent)
                worst_glass = _gray_of_luminance(tokens["lum_max"] if theme == "dark" else tokens["lum_min"])
                for glass in (False, True):
                    panel.set_glass_look(glass)
                    roles = panel.color_roles()
                    base = worst_glass if glass else p["panel"]
                    card, _edge = panel._card_colors()
                    for bg_name, bg in (("panel", base), ("kart", _over(card, base))):
                        for role in text_roles:
                            self.assertGreaterEqual(
                                theme_mod.contrast(roles[role], bg), 4.5, (theme, accent, glass, bg_name, role)
                            )
                        for role in graphic_roles:
                            self.assertGreaterEqual(
                                theme_mod.contrast(roles[role], bg), 3.0, (theme, accent, glass, bg_name, role)
                            )
                    row = panel.rows["exposure"]
                    self.assertEqual(
                        row.slider.colors(), tuple(roles[k].lower() for k in ("track", "fill", "handle"))
                    )
                    self.assertEqual(row.value_color(), roles["value"])
                    row.set_value(10)
                    self.assertEqual(row.value_color(), roles["value_active"])
                    row.set_value(0)
        theme_mod.reset_active()

    def test_solid_rule_fills_the_panel_and_glass_rule_leaves_it_to_the_painter(self) -> None:
        import re

        for theme in ("dark", "light"):
            p = theme_mod.palette(theme)
            solid = theme_mod.build_stylesheet(theme, glass=False)
            block = re.search(r"QFrame#editPanel \{([^}]*)\}", solid)
            self.assertIsNotNone(block, theme)
            self.assertIn(f"background-color: {p['panel']}", block.group(1))
            self.assertIn("border-radius: 14px", block.group(1), "Ayrıntılar paneliyle aynı köşe")
            glass = theme_mod.glass_stylesheet(theme)
            block = re.search(r"QFrame#editPanel \{([^}]*)\}", glass)
            self.assertIsNotNone(block, theme)
            self.assertIn("background: transparent", block.group(1))
            self.assertNotIn("border-radius", block.group(1), "cam ek stili ölçü değiştirmez")


# ====================================================================================================== oturum
class _FakeApply:
    """`adjust.apply` yerine: düz renkli küçük kare döndürür (kırmızı = pozlama + 100) ve istenirse bekler."""

    def __init__(self) -> None:
        self.calls: list[Adjust] = []
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()

    def __call__(self, rgb, adj, *, fast=False):
        self.calls.append(adj)
        self.started.set()
        self.gate.wait(10)
        return np.full((40, 60, 3), (adj.exposure + 100, 7, 9), dtype=np.uint8)


class EditSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        cls._work = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls.app = QApplication.instance() or QApplication([])
        cls.work = pathlib.Path(cls._work.name)
        from app.core.resume_store import ResumeStore
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.settings.setValue("autoplay_once", False)
        cls.win.set_language("tr")
        cls.win.resize(1100, 700)
        cls.win.show()
        cls.win._resume = ResumeStore(cls.work / "resume.json")  # gerçek kullanıcı verisine yazma
        from app.core.mpv_backend import get_mpv

        cls.mpv_mod = get_mpv()
        if cls.mpv_mod is not None:  # Canlı Fotoğraf testi: görüntü/ses çıkışı olmadan oynat
            mod = cls.mpv_mod
            cls.win.player._new_mpv = lambda _m: mod.MPV(  # type: ignore[method-assign]
                vo="null", ao="null", keep_open="yes", osc=False, ytdl=False, log_handler=lambda *a: None
            )

    @classmethod
    def tearDownClass(cls) -> None:
        MessageBox.set_test_hook(None)
        cls.win._edit_end(restore=False)
        cls.win.close()
        cls.win.deleteLater()
        _flush_deletes()
        cls._ini.cleanup()
        cls._work.cleanup()

    def setUp(self) -> None:
        self.addCleanup(MessageBox.set_test_hook, None)
        self.addCleanup(self._leave_session)

    def _leave_session(self) -> None:
        w = self.win
        if w._edit_on:
            w._edit_end(restore=True)
        wait(lambda: not w._edit_job_running, 12)
        if w._gallery_on:
            w.close_gallery()
        if w._details_on:
            w.hide_details()
        w._toast.hide()

    # ---------------------------------------------------------------- yardımcılar
    def _folder(self, *names: str) -> list[pathlib.Path]:
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        colors = [(90, 120, 150), (150, 90, 60), (60, 140, 80)]
        return [_make_jpg(folder / name, color=colors[i % 3]) for i, name in enumerate(names)]

    def _open(self, path: pathlib.Path) -> None:
        w = self.win
        w.load_path(path)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == path.name))
        self.assertTrue(wait(lambda: w._can_edit()), "görüntü yüklenmedi")

    def _begin(self, path: pathlib.Path) -> None:
        self._open(path)
        self.win.toggle_edit()
        self.assertTrue(self.win._edit_on, "oturum açılmadı")
        self._source_ready()

    def _source_ready(self) -> None:
        """Dosyadan yüklenen önizleme kaynağı gelsin (yoksa testin ortasında önizleme yeniden hesaplanırdı)."""
        w = self.win
        self.assertTrue(wait(lambda: not w._edit_source_pending, 15), "önizleme kaynağı dosyadan yüklenmedi")
        self.assertTrue(wait(lambda: not w._edit_overwrite_pending, 15), "üzerine yazılabilirlik yanıtı gelmedi")
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending, 15))

    def _pixel(self) -> tuple[int, int, int]:
        c = self.win.canvas.pixmap_item.pixmap().toImage().pixelColor(2, 2)
        return c.red(), c.green(), c.blue()

    def _set(self, key: str, value: float) -> None:
        row = self.win.edit_panel.rows[key]
        row.slider.setValue(int(round(value / row.scale)))

    def _fake_save(self):
        calls = []

        def fake(source, adj, dest):
            calls.append((pathlib.Path(source), adj, pathlib.Path(dest)))
            if pathlib.Path(source) != pathlib.Path(dest):
                shutil.copy(source, dest)
            return pathlib.Path(dest)

        patcher = mock.patch.object(image_edit, "adjust_and_save", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    # ---------------------------------------------------------------- giriş noktaları
    def test_edit_button_sits_next_to_crop_and_opens_the_panel(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        self.assertTrue(w.bottom_dock._wanted.get(w.btn_edit), "fotoğrafta Düzenle düğmesi istenir")
        self.assertEqual(w.btn_edit.toolTip(), "Düzenle (E)")
        self.assertFalse(w.btn_edit.icon().isNull())
        crop_x = w.btn_crop.mapTo(w.bottom_dock, w.btn_crop.rect().topLeft()).x()
        edit_x = w.btn_edit.mapTo(w.bottom_dock, w.btn_edit.rect().topLeft()).x()
        if w.btn_crop.isVisible() and w.btn_edit.isVisible():
            self.assertGreater(edit_x, crop_x, "Düzenle, Kırp'ın hemen sağında")
            self.assertLess(edit_x - crop_x, 2 * w.btn_crop.width() + 16)
            self.assertEqual(w.btn_edit.size(), w.btn_crop.size())
            self.assertEqual(w.btn_edit.iconSize(), w.btn_crop.iconSize())
        self.assertFalse(w.edit_panel.isVisible())
        w.btn_edit.click()
        self.assertTrue(w._edit_on)
        self.assertTrue(w.edit_panel.isVisible())
        self.assertEqual(w.btn_edit.property("active"), "true")
        self.assertEqual(w.edit_panel.title.text(), "Düzenle")
        w.btn_edit.click()  # değişiklik yok: sormadan kapanır
        self.assertFalse(w._edit_on)
        self.assertFalse(w.edit_panel.isVisible())
        self.assertEqual(w.btn_edit.property("active"), "false")

    def test_e_key_toggles_and_escape_closes_the_overlay_first(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertTrue(w._edit_on, "E paneli açar")
        w._start_crop()
        self.assertTrue(w._crop_active)
        QTest.keyClick(w._crop_overlay, Qt.Key.Key_Escape)
        self.assertFalse(w._crop_active, "Esc önce kırpma çerçevesini kapatır")
        self.assertTrue(w._edit_on, "panel açık kalır")
        QTest.keyClick(w, Qt.Key.Key_Escape)
        self.assertFalse(w._edit_on, "ikinci Esc paneli kapatır")
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertTrue(w._edit_on)
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertFalse(w._edit_on, "E yeniden basılınca kapatır")

    def test_entry_points_are_hidden_for_video_gif_and_livp(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        gif = folder / "anim.gif"
        frames = [Image.new("P", (40, 30), i) for i in (1, 2)]
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0)
        for name in ("clip.mp4", "clip.mov", "anim.gif", "live.livp", "drawing.svg"):
            self.assertFalse(w._edit_supported(pathlib.Path(name)), name)
        for name in ("a.jpg", "a.png", "a.heic", "a.webp", "a.dng", "a.tif"):
            self.assertTrue(w._edit_supported(pathlib.Path(name)), name)
        w.load_path(gif)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "anim.gif"))
        QCoreApplication.processEvents()
        self.assertFalse(w.bottom_dock._wanted.get(w.btn_edit), "GIF'te Düzenle düğmesi yok")
        w.toggle_edit()
        self.assertFalse(w._edit_on, "E tuşu GIF'te bir şey yapmaz")
        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003 — QMenu.exec
                captured.append(self)

        with mock.patch.object(mw, "QMenu", Spy):
            w.show_photo_menu(w.mapToGlobal(w.rect().center()))
        texts = [a.text() for a in captured[0].actions()]
        self.assertNotIn(w.t("edit"), texts, "GIF bağlam menüsünde Düzenle yok")
        self.assertNotIn(w.t("export"), texts, "GIF bağlam menüsünde Dışa Aktar yok")

        (a,) = self._folder("a.jpg")
        self._open(a)
        captured.clear()
        with mock.patch.object(mw, "QMenu", Spy):
            w.show_photo_menu(w.mapToGlobal(w.rect().center()))
        rows = {act.text(): act for act in captured[0].actions()}
        self.assertIn(w.t("edit"), rows)
        self.assertEqual(rows[w.t("edit")].shortcut().toString(), "E")
        self.assertFalse(rows[w.t("edit")].icon().isNull())
        self.assertIn(w.t("export"), rows)
        self.assertEqual(rows[w.t("export")].shortcut().toString(), "Ctrl+Shift+X")
        self.assertTrue(rows[w.t("export")].isEnabled())

    @unittest.skipIf(not (SAMPLE_HEIC.is_file() and SAMPLE_MOV.is_file()), "örnek Canlı Fotoğraf yok")
    def test_live_photo_playback_stops_first_and_heic_is_saved_as_a_jpeg_copy(self) -> None:
        w = self.win
        if self.mpv_mod is None:
            self.skipTest("libmpv yok")
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        heic = folder / SAMPLE_HEIC.name
        shutil.copy(SAMPLE_HEIC, heic)
        shutil.copy(SAMPLE_MOV, folder / SAMPLE_MOV.name)
        self._open(heic)
        self.assertTrue(wait(lambda: w.current_match is not None, 10), "Canlı Fotoğraf eşleşmedi")
        self.assertTrue(w.bottom_dock._wanted.get(w.btn_edit))
        w.toggle_live_playback()
        self.assertTrue(wait(lambda: w._playing, 10), "oynatma başlamadı")
        w.btn_edit.click()
        self.assertFalse(w._playing, "Düzenle, oynayan Canlı Fotoğrafı önce durdurur (Kırp gibi)")
        self.assertTrue(w._edit_on)
        self._source_ready()
        self.assertTrue(w._edit_file_source, "HEIC kaynağı kaydın kullandığı yükleyiciyle okunur")
        w.toggle_live_playback()  # Boşluk: oturumda oynatma başlamaz
        self.assertFalse(w._playing or w._opening_play)
        panel = w.edit_panel
        self._set("exposure", 15)
        self.assertFalse(panel.btn_overwrite.isEnabled(), "HEIC'in üzerine yazılamaz")
        self.assertEqual(panel.btn_overwrite.toolTip(), w.t("edit_overwrite_blocked"))
        self.assertTrue(wait(lambda: w._edit_last is not None), "HEIC önizlemesi gelmedi")
        calls = self._fake_save()
        panel.btn_save_copy.click()
        self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls[0][0], heic)
        self.assertEqual(calls[0][2].name, f"{heic.stem} (düzenlenmiş).jpg", "HEIC'in kopyası JPEG olur")

    def test_edit_and_details_share_the_slot(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.toggle_details()
        self.assertTrue(w.details.isVisible())
        w.toggle_edit()
        self.assertTrue(w.edit_panel.isVisible())
        self.assertFalse(w.details.isVisible(), "Düzenle açılınca Ayrıntılar kapanır")
        self.assertFalse(w._details_on)
        w.toggle_details()
        self.assertTrue(w.details.isVisible())
        self.assertFalse(w.edit_panel.isVisible(), "Ayrıntılar açılınca Düzenle kapanır")
        self.assertFalse(w._edit_on)
        w.toggle_details()

    def test_panel_is_hidden_in_the_gallery_and_capped_above_the_dock(self) -> None:
        w = self.win
        a, _b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        self.assertTrue(w._side_panel_open())
        QCoreApplication.processEvents()
        dock_top = w.bottom_dock.mapTo(w, w.bottom_dock.rect().topLeft()).y()
        panel_bottom = w.edit_panel.mapTo(w, w.edit_panel.rect().bottomLeft()).y()
        column = w.canvas.mapTo(w, w.canvas.rect().topRight()).x()
        if w.bottom_dock.mapTo(w, w.bottom_dock.rect().topRight()).x() > column:
            self.assertLessEqual(panel_bottom, dock_top, "geniş alt çubuk panelin altından geçiyorsa panel üstünde biter")
        w.open_gallery()  # değişiklik yok: sormadan kapanır
        self.assertTrue(w._gallery_on)
        self.assertFalse(w._edit_on)
        self.assertFalse(w.edit_panel.isVisible())
        w.close_gallery()

    # ---------------------------------------------------------------- oturum mantığı
    def test_slider_changes_build_one_adjust_and_enable_saving(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        panel = w.edit_panel
        self.assertEqual(w._edit_adj, Adjust())
        self.assertFalse(panel.btn_save_copy.isEnabled(), "değişiklik yokken kaydet kapalı")
        self.assertFalse(panel.btn_reset.isEnabled())
        self._set("exposure", 30)
        self._set("sharpness", 40)
        self._set("straighten", -2.5)
        self.assertEqual(w._edit_adj, Adjust(exposure=30, sharpness=40, straighten=-2.5))
        self.assertIsInstance(w._edit_adj.exposure, int)
        self.assertTrue(w._edit_dirty())
        self.assertTrue(panel.btn_save_copy.isEnabled())
        self.assertTrue(panel.btn_reset.isEnabled())
        panel.btn_reset.click()
        self.assertEqual(w._edit_adj, Adjust())
        self.assertEqual(panel.rows["exposure"].value(), 0.0)
        self.assertEqual(panel.rows["straighten"].value(), 0.0)
        self.assertFalse(panel.btn_save_copy.isEnabled())
        self.assertFalse(w._edit_dirty())

    def test_real_preview_is_scaled_and_reflects_the_adjustment(self) -> None:
        from app.ui import edit_session

        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        big = _make_jpg(folder / "big.jpg", size=(2600, 1500), color=(80, 80, 80))
        self._begin(big)
        self.assertEqual(max(w._edit_src.shape[:2]), edit_session.PREVIEW_EDGE, "önizleme kaynağı küçültülür")
        full = w.canvas.pixmap_item.pixmap().width()
        self.assertEqual(full, 2600, "ilk değişikliğe kadar tam çözünürlüklü görüntü kalır")
        self._set("exposure", 60)
        self.assertTrue(wait(lambda: w._edit_last is not None), "önizleme gelmedi")
        pix = w.canvas.pixmap_item.pixmap()
        self.assertEqual(pix.width(), edit_session.PREVIEW_EDGE)
        mid = pix.toImage().pixelColor(pix.width() // 2, pix.height() - 10)
        self.assertGreater(mid.red(), 110, "pozlama artınca görüntü aydınlanır")
        self._set("straighten", 5.0)
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        w_px, h_px = adjust.straightened_size(1920, w._edit_src.shape[0], 5.0)
        self.assertTrue(wait(lambda: w.canvas.pixmap_item.pixmap().width() == w_px))
        self.assertEqual(w.canvas.pixmap_item.pixmap().height(), h_px, "düzleştirme boş köşesiz kırpar")
        w.edit_panel.btn_reset.click()
        self.assertEqual(w.canvas.pixmap_item.pixmap().width(), 2600, "Sıfırla tam çözünürlüklü görüntüyü hemen geri koyar")

    def test_rotation_and_crop_are_stored_in_the_session_and_write_nothing(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        before = sorted(p.name for p in a.parent.iterdir())
        with mock.patch.object(image_edit, "crop_and_save", side_effect=AssertionError("dosya yazılmamalı")) as crop, \
                mock.patch.object(image_edit, "rotate_and_save", side_effect=AssertionError("dosya yazılmamalı")) as rot:
            w._rotate_current(90)  # R tuşu / menü
            self.assertEqual(w._edit_adj.rotation, 90)
            self.assertEqual(w.canvas._rotation, 0, "döndürme görünümde değil, oturumda")
            w.edit_panel.btn_rot_left.click()
            self.assertEqual(w._edit_adj.rotation, 0)
            w.edit_panel.btn_rot_right.click()
            self.assertEqual(w._edit_adj.rotation, 90)
            self.assertFalse(w._can_save_rotation(), "oturumda 'döndürmeyi kaydet' önerilmez")
            w.edit_panel.btn_crop.click()
            self.assertTrue(w._crop_active)
            self.assertFalse(w.edit_panel.btn_rot_right.isEnabled())
            overlay = w._crop_overlay
            self.assertEqual(overlay.btn_save.text(), w.t("edit_crop_apply"), "oturumda çerçeve 'Uygula' der")
            overlay.finished.emit((0.1, 0.2, 0.7, 0.9))
            self.assertFalse(w._crop_active)
            self.assertEqual(w._edit_adj.crop, (0.1, 0.2, 0.7, 0.9))
            self.assertTrue(w._edit_on, "kırpma onayı oturumu kapatmaz")
            crop.assert_not_called()
            rot.assert_not_called()
        wait(lambda: not w._edit_job_running)
        self.assertEqual(sorted(p.name for p in a.parent.iterdir()), before, "hiçbir dosya yazılmadı")
        # döndürme, var olan kırpma çerçevesini görüntüyle birlikte çevirir
        w._edit_rotate(90)
        self.assertEqual(w._edit_adj.rotation, 180)
        l, t, r, b = w._edit_adj.crop
        for got, want in zip((l, t, r, b), (1 - 0.9, 0.1, 1 - 0.2, 0.7)):
            self.assertAlmostEqual(got, want)
        w._edit_rotate(-90)
        for got, want in zip(w._edit_adj.crop, (0.1, 0.2, 0.7, 0.9)):
            self.assertAlmostEqual(got, want)

    def test_rotate_crop_matches_the_real_geometry(self) -> None:
        """Çevrilen kırpma çerçevesi, çekirdeğin gerçek döndürmesiyle aynı pikselleri seçer."""
        from app.ui.edit_session import rotate_crop

        rng = np.random.default_rng(5)
        img = rng.integers(0, 255, (40, 80, 3), dtype=np.uint8)
        crop = (0.25, 0.1, 0.75, 0.6)
        base = adjust.apply(img, Adjust(crop=crop))
        for deg in (90, 180, 270):
            turned = adjust.apply(img, Adjust(rotation=deg, crop=rotate_crop(crop, deg)))
            expect = np.rot90(base, -(deg // 90))
            self.assertEqual(turned.shape, expect.shape, deg)
            self.assertTrue(np.array_equal(turned, expect), deg)
        self.assertIsNone(rotate_crop(None, 90))

    def test_crop_overlay_starts_from_the_session_crop_on_the_uncropped_preview(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self._set("contrast", 20)
        w._start_crop()
        w._crop_overlay.finished.emit((0.2, 0.2, 0.8, 0.8))
        self.assertEqual(w._edit_adj.crop, (0.2, 0.2, 0.8, 0.8))
        self.assertEqual(w._edit_preview_adj().crop, (0.2, 0.2, 0.8, 0.8), "çerçeve kapalıyken önizleme kırpılmış")
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        cropped_w = w.canvas.pixmap_item.pixmap().width()
        # Tuvalde kırpılmış kare var: çerçeve onun üstünde bir an bile görünmez, kırpılmamış kare gelince açılır.
        widths_at_open = []
        real_opened = w._edit_crop_opened

        def opened(overlay):
            widths_at_open.append(w.canvas.pixmap_item.pixmap().width())
            real_opened(overlay)

        with mock.patch.object(w, "_edit_crop_opened", side_effect=opened):
            w.edit_panel.btn_crop.click()
            self.assertFalse(w._crop_active, "kırpılmamış kare gelmeden çerçeve açılmaz")
            self.assertIsNone(w._crop_overlay)
            self.assertTrue(w._edit_crop_wait)
            self.assertFalse(w.edit_panel.btn_crop.isEnabled(), "beklerken ikinci kez istenemez")
            self.assertTrue(wait(lambda: w._crop_active), "kare gelince çerçeve açılır")
        self.assertEqual(len(widths_at_open), 1)
        self.assertGreater(widths_at_open[0], cropped_w, "çerçeve açıldığında tuvalde kırpılmamış kare vardı")
        self.assertFalse(w._edit_crop_wait)
        for got, want in zip(w._crop_overlay.frac(), (0.2, 0.2, 0.8, 0.8)):
            self.assertAlmostEqual(got, want, places=3, msg="çerçeve oturumun kırpmasından başlar")
        self.assertIsNone(w._edit_preview_adj().crop, "çerçeve açıkken önizleme kırpılmamış görüntüdür")
        self.assertEqual(w._edit_preview_adj().contrast, 20, "ton ayarı çerçeve açıkken de görünür")
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        w._cancel_crop()  # iptal: eski kırpma korunur
        self.assertEqual(w._edit_adj.crop, (0.2, 0.2, 0.8, 0.8))
        self.assertTrue(wait(lambda: w.canvas.pixmap_item.pixmap().width() == cropped_w), "kırpılmış önizleme geri gelir")
        # Beklerken Sıfırla: çerçeve açılmaz.
        w._start_crop()
        self.assertTrue(w._edit_crop_wait)
        w._edit_reset()
        self.assertFalse(w._edit_crop_wait)
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        self.assertFalse(w._crop_active)
        self.assertTrue(w.edit_panel.btn_crop.isEnabled())
        # Kırpma yokken çerçeve hemen açılır; tam çerçeve = kırpma yok.
        w._start_crop()
        self.assertTrue(w._crop_active)
        w._crop_overlay.finished.emit((0.0, 0.0, 1.0, 1.0))
        self.assertIsNone(w._edit_adj.crop, "tam çerçeve = kırpma yok")

    def test_crop_wait_ends_with_the_session(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self._set("contrast", 20)
        w._start_crop()
        w._crop_overlay.finished.emit((0.1, 0.1, 0.7, 0.7))
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        fake = _FakeApply()
        fake.gate.clear()
        self.addCleanup(fake.gate.set)
        with mock.patch.object(adjust, "apply", fake):
            w._start_crop()
            self.assertTrue(w._edit_crop_wait)
            w._edit_end(restore=True)
            self.assertFalse(w._edit_crop_wait)
            fake.gate.set()
            self.assertTrue(wait(lambda: not w._edit_job_running))
        self.assertFalse(w._crop_active, "kapanan oturumun bekleyen çerçevesi açılmaz")

    def test_view_rotation_is_taken_over_and_restored_on_cancel(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w._rotate_current(90)
        w._toast.hide()
        self.assertEqual(w.canvas._rotation % 360, 90)
        base_size = w.canvas.pixmap_item.pixmap().size()
        w.toggle_edit()
        self.assertTrue(w._edit_on)
        self._source_ready()
        self.assertEqual(w._edit_adj.rotation, 90, "görünüm döndürmesi oturuma devralınır")
        self.assertEqual(w.canvas._rotation % 360, 0, "tuvalin döndürmesi sıfırlanır (iki kez uygulanmasın)")
        pix = w.canvas.pixmap_item.pixmap()
        self.assertEqual((pix.width(), pix.height()), (base_size.height(), base_size.width()), "görüntü döndürülmüş")
        self.assertFalse(w._edit_dirty(), "devralınan döndürme kaydedilmemiş değişiklik sayılmaz")
        self.assertTrue(w.edit_panel.btn_save_copy.isEnabled(), "ama kaydedilebilir")
        with mock.patch.object(w, "_edit_ask_unsaved") as ask:
            w._edit_request_close()
            ask.assert_not_called()
        self.assertFalse(w._edit_on)
        self.assertEqual(w.canvas._rotation % 360, 90, "iptalde görünüm döndürmesi geri gelir")
        self.assertEqual(w.canvas.pixmap_item.pixmap().size(), base_size)

    def test_auto_fills_the_light_fields_and_keeps_the_rest(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self._set("sharpness", 35)
        self._set("straighten", 3.0)
        self._set("exposure", -50)
        seen = []

        def fake_auto(rgb):
            seen.append(rgb)
            return Adjust(exposure=14, shadows=22)

        with mock.patch.object(adjust, "auto_adjust", side_effect=fake_auto):
            w.edit_panel.btn_auto.click()
        self.assertIs(seen[0], w._edit_src, "öneri önizleme kaynağından hesaplanır")
        adj = w._edit_adj
        self.assertEqual((adj.exposure, adj.shadows, adj.contrast, adj.highlights), (14, 22, 0, 0))
        self.assertEqual(adj.sharpness, 35, "önerilmeyen alan kullanıcının bıraktığı gibi")
        self.assertEqual(adj.straighten, 3.0, "geometriye dokunulmaz")
        self.assertEqual(w.edit_panel.rows["exposure"].value(), 14.0, "kaydırıcılar öneriyi gösterir")
        self.assertEqual(w.edit_panel.rows["shadows"].value(), 22.0)

    # ---------------------------------------------------------------- önizleme iş sırası
    def test_preview_is_newest_wins_and_coalesced(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        fake = _FakeApply()
        fake.gate.clear()
        with mock.patch.object(adjust, "apply", fake):
            self._set("exposure", 10)
            self.assertTrue(fake.started.wait(5), "ilk önizleme işi başlamadı")
            for value in (20, 30, 40):
                self._set("exposure", value)  # iş sürerken: yalnızca sonuncusu bekletilir
            self.assertTrue(w._edit_pending)
            fake.gate.set()
            self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        self.assertEqual([c.exposure for c in fake.calls], [10, 40], "aradaki istekler hesaplanmaz")
        self.assertEqual(self._pixel()[0], 140, "tuvalde en son ayarın karesi var")
        self.assertEqual(w._edit_adj.exposure, 40)

    def test_no_stale_frame_after_reset(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        base_pixel = self._pixel()
        fake = _FakeApply()
        with mock.patch.object(adjust, "apply", fake):
            self._set("exposure", 10)
            self.assertTrue(wait(lambda: self._pixel()[0] == 110), "önizleme gösterilmeli")
            fake.gate.clear()
            fake.started.clear()
            self._set("exposure", 50)
            self.assertTrue(fake.started.wait(5))
            w.edit_panel.btn_reset.click()
            self.assertEqual(self._pixel(), base_pixel, "Sıfırla özgün görüntüyü hemen gösterir")
            fake.gate.set()
            self.assertTrue(wait(lambda: not w._edit_job_running))
            QCoreApplication.processEvents()
        self.assertEqual(self._pixel(), base_pixel, "Sıfırla'dan önce başlamış işin karesi gösterilmez")
        self.assertIsNone(w._edit_last)

    def test_no_late_frame_after_the_session_ends(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        base_pixel = self._pixel()
        fake = _FakeApply()
        fake.gate.clear()
        with mock.patch.object(adjust, "apply", fake), mock.patch.object(w, "_edit_ask_unsaved", return_value="discard"):
            self._set("exposure", 70)
            self.assertTrue(fake.started.wait(5))
            w._edit_request_close()
            self.assertFalse(w._edit_on)
            self.assertFalse(w.edit_panel.isVisible())
            fake.gate.set()
            self.assertTrue(wait(lambda: not w._edit_job_running))
            QCoreApplication.processEvents()
        self.assertEqual(self._pixel(), base_pixel, "kapanan oturumun karesi tuvale gelmez")
        self.assertNotEqual(self._pixel()[0], 170)
        # yeni oturum, eski oturumun işinden etkilenmez
        w.toggle_edit()
        self.assertTrue(w._edit_on)
        self.assertEqual(w._edit_adj, Adjust())

    def test_before_shows_the_original_while_held(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        base_pixel = self._pixel()
        fake = _FakeApply()
        with mock.patch.object(adjust, "apply", fake):
            self._set("exposure", 25)
            self.assertTrue(wait(lambda: self._pixel()[0] == 125))
            w.edit_panel.before_held.emit(True)
            self.assertEqual(self._pixel(), base_pixel, "basılıyken özgün görüntü")
            w.edit_panel.before_held.emit(False)
            self.assertEqual(self._pixel()[0], 125, "bırakınca düzenlenmiş görüntü")
            w.canvas.setFocus()
            QTest.keyPress(w, Qt.Key.Key_O)
            self.assertEqual(self._pixel(), base_pixel, "O tuşu basılıyken özgün görüntü")
            QTest.keyRelease(w, Qt.Key.Key_O)
            self.assertEqual(self._pixel()[0], 125)
            wait(lambda: not w._edit_job_running)
        self.assertEqual(w._edit_adj.exposure, 25, "karşılaştırma ayarı değiştirmez")

    def test_before_does_not_stick_when_the_window_is_deactivated_or_the_panel_closes(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        base_pixel = self._pixel()
        fake = _FakeApply()
        with mock.patch.object(adjust, "apply", fake):
            self._set("exposure", 25)
            self.assertTrue(wait(lambda: self._pixel()[0] == 125))
            w.canvas.setFocus()
            QTest.keyPress(w, Qt.Key.Key_O)
            self.assertTrue(w._edit_before)
            self.assertEqual(self._pixel(), base_pixel)
            # Alt+Tab: tuş bırakma olayı bu pencereye gelmez.
            with mock.patch.object(w, "isActiveWindow", return_value=False):
                QApplication.sendEvent(w, QEvent(QEvent.Type.ActivationChange))
            self.assertFalse(w._edit_before, "pencere etkinliğini yitirince 'Önce' bırakılır")
            self.assertEqual(self._pixel()[0], 125, "düzenlenmiş görüntü geri gelir")
            with mock.patch.object(adjust, "auto_adjust", return_value=Adjust(exposure=40)):
                w.edit_panel.btn_auto.click()  # sonuç gösterilir (takılı kalsaydı gösterilmezdi)
            self.assertTrue(wait(lambda: self._pixel()[0] == 140), "Otomatik'in sonucu gösterilmeli")
            QTest.keyRelease(w, Qt.Key.Key_O)  # geç gelen bırakma zararsız
            self.assertFalse(w._edit_before)
            # Etkin pencerede etkinlik olayı "Önce"yi bırakmaz.
            QTest.keyPress(w, Qt.Key.Key_O)
            with mock.patch.object(w, "isActiveWindow", return_value=True):
                QApplication.sendEvent(w, QEvent(QEvent.Type.ActivationChange))
            self.assertTrue(w._edit_before)
            w._edit_end(restore=True)  # panel kapanır
            self.assertFalse(w._edit_before)
            wait(lambda: not w._edit_job_running)
        QTest.keyRelease(w, Qt.Key.Key_O)
        # Oturum dışında O hiçbir şey yapmaz (1.1.0'daki gibi).
        QTest.keyPress(w, Qt.Key.Key_O)
        self.assertFalse(w._edit_before)
        QTest.keyRelease(w, Qt.Key.Key_O)

    # ---------------------------------------------------------------- önizleme kaynağı
    def test_preview_source_is_reloaded_from_the_file_like_the_save(self) -> None:
        """Oturum ekrandaki görüntüyle anında açılır; kaynak arka planda `load_edit_source` ile (kaydın pikselleri)
        yenilenir."""
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        seen = []
        real = image_edit.load_edit_source

        def spy(source, **kwargs):
            if kwargs.get("pixels", True):  # "üzerine yazılabilir mi" denetimi de aynı işlevle yalnızca üst bilgiyi okur
                seen.append(pathlib.Path(source))
            return real(source, **kwargs)

        with mock.patch.object(image_edit, "load_edit_source", side_effect=spy):
            w.toggle_edit()
            self.assertTrue(w._edit_on)
            self.assertIsNotNone(w._edit_src, "kaynak beklenmeden oturum kullanılabilir")
            self.assertTrue(w.edit_panel.isVisible())
            self._source_ready()
        self.assertEqual(seen, [a])
        self.assertTrue(w._edit_file_source)
        self.assertEqual(w._edit_src.shape, (200, 320, 3))
        self.assertIsNone(w._edit_display, "profilsiz dosyada renk çevrimi yok")

    def test_unreadable_file_source_keeps_the_screen_based_source(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        with mock.patch.object(image_edit, "load_edit_source", side_effect=OSError("okunamadı")):
            w.toggle_edit()
            first = w._edit_src
            self._source_ready()
        self.assertTrue(w._edit_on, "oturum sürer")
        self.assertFalse(w._edit_file_source)
        self.assertIs(w._edit_src, first)
        self._set("exposure", 30)
        self.assertTrue(wait(lambda: w._edit_last is not None), "önizleme yine çalışır")

    def test_late_file_source_of_a_closed_session_is_ignored(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        gate = threading.Event()
        self.addCleanup(gate.set)
        real = image_edit.load_edit_source
        done = []

        def slow(source, **kwargs):
            if not kwargs.get("pixels", True):  # "üzerine yazılabilir mi" denetiminin üst bilgi okuması sayılmaz
                return real(source, **kwargs)
            gate.wait(10)
            try:
                return real(source, **kwargs)
            finally:
                done.append(True)

        with mock.patch.object(image_edit, "load_edit_source", side_effect=slow):
            w.toggle_edit()
            self.assertTrue(w._edit_source_pending)
            w._edit_request_close()
            self.assertFalse(w._edit_on)
            w.toggle_edit()  # yeni oturum (yeni nesil)
            second_src = w._edit_src
            gate.set()
            self.assertTrue(wait(lambda: len(done) == 2, 15))
            self._source_ready()
        self.assertTrue(w._edit_file_source, "yeni oturum kendi kaynağını alır")
        self.assertIsNot(w._edit_src, second_src)

    def test_profiled_file_gets_a_display_transform_that_keeps_alpha(self) -> None:
        from PIL import ImageCms

        from app.ui.edit_session import PREVIEW_EDGE, file_preview_source, preview_size, to_display

        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        tagged = folder / "tagged.jpg"
        Image.new("RGB", (2400, 1200), (200, 90, 40)).save(tagged, icc_profile=icc, quality=95)
        array, transform = file_preview_source(tagged)
        self.assertEqual(array.shape, (960, PREVIEW_EDGE, 3), "dosyadan gelen kaynak da küçültülür")
        self.assertIsNotNone(transform, "profilli dosyada kare ekrana sRGB'ye çevrilir (görüntüleyici gibi)")
        shown = to_display(array, transform)
        self.assertEqual(shown.shape, array.shape)
        self.assertLessEqual(int(np.abs(shown.astype(int) - array.astype(int)).max()), 3, "sRGB -> sRGB: aynı renk")
        rgba = np.dstack([array[:20, :30], np.full((20, 30), 77, dtype=np.uint8)])
        out = to_display(rgba, transform)
        self.assertEqual(out.shape, (20, 30, 4))
        self.assertTrue((out[..., 3] == 77).all(), "saydamlık çevrimden etkilenmez")
        self.assertIs(to_display(array, None), array)
        plain = _make_jpg(folder / "plain.jpg")
        self.assertIsNone(file_preview_source(plain)[1])
        self.assertEqual(preview_size(4000, 3000), (PREVIEW_EDGE, 1440))
        self.assertEqual(preview_size(800, 600), (800, 600), "küçük görüntü büyütülmez")

    def test_rotation_only_overwrite_of_a_jpeg_is_lossless(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        calls = self._fake_save()
        MessageBox.set_test_hook(lambda box: MessageBox.StandardButton.Yes)
        w.edit_panel.btn_rot_right.click()
        with mock.patch.object(image_edit, "rotate_and_save", return_value=a) as lossless:
            w.edit_panel.btn_overwrite.click()
            self.assertTrue(wait(lambda: not w._edit_on))
            lossless.assert_called_once_with(a, 90)
        self.assertEqual(calls, [], "yalnızca döndürme: JPEG yeniden kodlanmaz")
        self.assertTrue(wait(lambda: w._can_edit()))
        # ton ayarı da varsa yeniden kodlama gerekir
        self._begin(a)
        w.edit_panel.btn_rot_right.click()
        self._set("exposure", 5)
        with mock.patch.object(image_edit, "rotate_and_save", side_effect=AssertionError("kayıpsız yol değil")):
            w.edit_panel.btn_overwrite.click()
            self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls, [(a, Adjust(exposure=5, rotation=90), a)])
        # kopya kaydı her zaman adjust_and_save'dir (özgün dosya yerinde kalır)
        calls.clear()
        self.assertTrue(wait(lambda: w._can_edit()))
        self._begin(a)
        w.edit_panel.btn_rot_left.click()
        with mock.patch.object(image_edit, "rotate_and_save", side_effect=AssertionError("kopyada kullanılmaz")):
            w.edit_panel.btn_save_copy.click()
            self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls[0][1], Adjust(rotation=270))
        self.assertNotEqual(calls[0][2], a)

    def test_copy_name_uses_the_interface_language(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self.addCleanup(w.set_language, "tr")
        w.set_language("en")
        self._begin(a)
        calls = self._fake_save()
        self._set("exposure", 9)
        w.edit_panel.btn_save_copy.click()
        self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls[0][2].name, "a (edited).jpg")
        self.assertEqual(w._toast.text(), "Edited copy saved: a (edited).jpg")

    def test_core_error_texts_are_localised(self) -> None:
        from app.core import export
        from app.ui.edit_session import core_error_text

        cases = {
            image_edit.UNSAFE_EDIT_OVERWRITE: "This file cannot be overwritten; save a copy instead.",
            ".heic biçiminde kaydetme desteklenmiyor": "Saving as .heic is not supported.",
            export.SAME_FILE_ERROR: "The source file cannot be overwritten. Choose another name or folder.",
            export.NO_AVIF_ERROR: "No AVIF encoder was found. Choose another format.",
            "bilinmeyen dışa aktarma biçimi: gif": "Unknown export format: gif",
        }
        for raw, english in cases.items():
            self.assertEqual(core_error_text(raw, "en"), english)
            self.assertTrue(core_error_text(raw, "tr").endswith(("." , "gif")), "Türkçede de arayüz cümlesi gösterilir")
        self.assertEqual(
            core_error_text(image_edit.UNSAFE_EDIT_OVERWRITE, "tr"), "Bu dosyanın üzerine yazılamıyor; kopya olarak kaydedin."
        )
        self.assertEqual(core_error_text("[WinError 5] Access is denied", "en"), "[WinError 5] Access is denied")
        # gerçek çekirdek hatası İngilizce arayüzde ham Türkçe metinle gösterilmez
        w = self.win
        (a,) = self._folder("a.jpg")
        self.addCleanup(w.set_language, "tr")
        w.set_language("en")
        self._begin(a)
        self._set("exposure", 20)
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        with mock.patch.object(image_edit, "adjust_and_save", side_effect=ValueError(image_edit.UNSAFE_EDIT_OVERWRITE)):
            w.edit_panel.btn_save_copy.click()
            self.assertTrue(wait(lambda: bool(shown)))
        self.assertEqual(shown[0], "Could not save the edit:\nThis file cannot be overwritten; save a copy instead.")

    # ---------------------------------------------------------------- kaydet
    def test_save_a_copy_writes_next_to_the_source_and_ends_the_session(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        calls = self._fake_save()
        self._set("exposure", 20)
        self._set("straighten", 1.5)
        expected = replace(Adjust(), exposure=20, straighten=1.5)
        w.edit_panel.btn_save_copy.click()
        self.assertTrue(w._edit_saving)
        self.assertFalse(w.edit_panel.btn_save_copy.isEnabled(), "kayıt sürerken ikinci kez basılamaz")
        self.assertTrue(wait(lambda: not w._edit_on), "kayıttan sonra oturum biter")
        self.assertEqual(len(calls), 1)
        source, adj, dest = calls[0]
        self.assertEqual(source, a)
        self.assertEqual(adj, expected)
        self.assertEqual(dest.parent, a.parent)
        self.assertEqual(dest.name, "a (düzenlenmiş).jpg")
        self.assertNotEqual(dest, a)
        self.assertFalse(w.edit_panel.isVisible(), "panel kapanır")
        self.assertEqual(w._toast.text(), w.t("edit_saved").format(dest.name))
        self.assertTrue(w._toast.is_visible())
        self.assertEqual(w.current_file(), a, "özgün fotoğraf gösterilmeye devam eder")
        self.assertTrue(
            wait(lambda: any(p.name == dest.name for p in w.image_files), 10), "yeni dosya klasör listesine eklenir"
        )

    def test_save_copy_failure_keeps_the_session(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self._set("exposure", 20)
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        with mock.patch.object(image_edit, "adjust_and_save", side_effect=OSError("disk dolu")):
            w.edit_panel.btn_save_copy.click()
            self.assertTrue(wait(lambda: bool(shown)), "hata kutusu gösterilmeli")
        self.assertTrue(w._edit_on, "hata olunca oturum ve ayarlar durur")
        self.assertFalse(w._edit_saving)
        self.assertEqual(w._edit_adj.exposure, 20)
        self.assertTrue(w.edit_panel.btn_save_copy.isEnabled())
        self.assertIn("disk dolu", shown[0])

    def test_overwrite_asks_first_then_reloads_the_file(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self.assertTrue(w._edit_overwrite_ok, "düz JPEG'in üzerine yazılabilir")
        calls = self._fake_save()
        self._set("contrast", 15)
        asked = []
        MessageBox.set_test_hook(lambda box: asked.append(box.text()) or MessageBox.StandardButton.No)
        w.edit_panel.btn_overwrite.click()
        self.assertEqual(len(asked), 1, "üzerine yazmadan önce sorulur")
        self.assertIn("a.jpg", asked[0])
        self.assertEqual(calls, [], "Hayır: hiçbir şey yazılmaz")
        self.assertTrue(w._edit_on)
        MessageBox.set_test_hook(lambda box: MessageBox.StandardButton.Yes)
        with mock.patch.object(w, "display_current", wraps=w.display_current) as reload:
            w.edit_panel.btn_overwrite.click()
            self.assertTrue(wait(lambda: not w._edit_on))
            self.assertTrue(wait(lambda: reload.called), "üzerine yazınca dosya yeniden yüklenir")
        self.assertEqual(calls, [(a, Adjust(contrast=15), a)])
        self.assertEqual(w._toast.text(), w.t("edit_overwritten"))
        self.assertFalse(w.edit_panel.isVisible())
        self.assertTrue(wait(lambda: w._can_edit()))

    def test_overwrite_is_disabled_with_a_reason_when_not_allowed(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        calls = self._fake_save()
        with mock.patch.object(image_edit, "can_overwrite_edit", return_value=False) as allowed:
            w.toggle_edit()
            self._source_ready()
            allowed.assert_called_once_with(a)
        self._set("exposure", 10)
        panel = w.edit_panel
        self.assertFalse(panel.btn_overwrite.isEnabled())
        self.assertEqual(panel.btn_overwrite.toolTip(), w.t("edit_overwrite_blocked"))
        self.assertTrue(panel.btn_save_copy.isEnabled())
        MessageBox.set_test_hook(lambda box: self.fail("sorulmamalı"))
        self.assertFalse(w._edit_save(overwrite=True))
        self.assertEqual(calls, [])

    def test_overwrite_check_runs_off_the_ui_thread_and_late_answers_are_dropped(self) -> None:
        """`can_overwrite_edit` dosyayı açar (yavaş / ağ sürücüsünde bekletir): oturum onu beklemeden açılır, yanıt
        gelene dek Üzerine Yaz kapalıdır; kapanmış oturumun yanıtı yeni oturuma uygulanmaz."""
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._open(a)
        gate = threading.Event()
        self.addCleanup(gate.set)
        threads, done = [], []

        def slow(path):
            threads.append(threading.get_ident())
            first = len(threads) == 1
            if first:
                gate.wait(10)
            done.append(first)
            return first  # ilk (yavaş) yanıt: yazılabilir; ikinci: yazılamaz

        MessageBox.set_test_hook(lambda box: self.fail("soru sorulmamalı"))
        calls = self._fake_save()
        with mock.patch.object(image_edit, "can_overwrite_edit", side_effect=slow):
            started = time.monotonic()
            w.toggle_edit()
            self.assertLess(time.monotonic() - started, 2.0, "oturum yanıtı beklemeden açılır")
            self.assertTrue(w._edit_on)
            self.assertTrue(w._edit_overwrite_pending)
            self._set("exposure", 10)
            panel = w.edit_panel
            self.assertFalse(panel.btn_overwrite.isEnabled(), "yanıt gelene dek kapalı")
            self.assertEqual(panel.btn_overwrite.toolTip(), w.t("edit_overwrite_tip"), "henüz 'yazılamıyor' denmez")
            self.assertTrue(panel.btn_save_copy.isEnabled())
            self.assertFalse(w._edit_save(overwrite=True))
            self.assertEqual(calls, [])
            self.assertTrue(wait(lambda: len(threads) == 1))
            self.assertNotEqual(threads[0], threading.get_ident(), "arayüz iş parçacığında çalışmaz")
            # Oturum kapanır, başka dosyada yenisi açılır; ilk yanıt sonra gelir.
            w._edit_end(restore=True)
            self._open(b)
            w.toggle_edit()
            self.assertTrue(wait(lambda: len(done) == 1 and not w._edit_overwrite_pending, 15))
            self.assertFalse(w._edit_overwrite_ok, "ikinci dosya: yazılamaz")
            gate.set()
            self.assertTrue(wait(lambda: len(done) == 2, 15))
            pump_until = time.monotonic() + 0.3
            while time.monotonic() < pump_until:
                QCoreApplication.processEvents()
            self.assertFalse(w._edit_overwrite_ok, "kapanmış oturumun geç yanıtı uygulanmaz")
            self._set("exposure", 10)
            self.assertFalse(panel.btn_overwrite.isEnabled())
            self.assertEqual(panel.btn_overwrite.toolTip(), w.t("edit_overwrite_blocked"))
            self._source_ready()

    def test_ctrl_s_saves_a_copy_instead_of_the_preview_pixmap(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        calls = self._fake_save()
        self._set("saturation", -30)
        with mock.patch("app.ui.main_window.QFileDialog.getSaveFileName", side_effect=AssertionError("pencere yok")):
            w.save_current_as()
        self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls[0][1], Adjust(saturation=-30))

    # ---------------------------------------------------------------- ayrılırken sorma
    def _dirty_session(self):
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2), "klasör taranmadı")
        self._set("exposure", 33)
        return a, b

    def test_unsaved_box_offers_three_answers(self) -> None:
        w = self.win
        seen = {}

        def hook(box):
            seen["title"] = box.windowTitle()
            seen["buttons"] = [b.text() for b in box.buttons()]
            return next(b for b in box.buttons() if b.text() == seen["pick"])

        MessageBox.set_test_hook(hook)
        for pick, want in ((w.t("edit_save_copy"), "save"), (w.t("edit_discard"), "discard")):
            seen["pick"] = pick
            self.assertEqual(w._edit_ask_unsaved(), want)
        self.assertEqual(seen["title"], w.t("edit_unsaved_title"))
        self.assertEqual(len(seen["buttons"]), 3)
        self.assertEqual(set(seen["buttons"]) - {w.t("edit_save_copy"), w.t("edit_discard")}, {"İptal"})
        MessageBox.set_test_hook(lambda box: None)  # Esc
        self.assertEqual(w._edit_ask_unsaved(), "cancel")
        MessageBox.set_test_hook(lambda box: MessageBox.StandardButton.Cancel)
        self.assertEqual(w._edit_ask_unsaved(), "cancel")

    def test_no_changes_means_no_question(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2))
        with mock.patch.object(w, "_edit_ask_unsaved") as ask:
            w.next_image()
            ask.assert_not_called()
        self.assertFalse(w._edit_on)
        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"))

    def test_navigation_asks_once_and_obeys_each_answer(self) -> None:
        w = self.win
        for answer in ("cancel", "discard", "save"):
            with self.subTest(answer=answer):
                a, b = self._dirty_session()
                calls = self._fake_save()
                with mock.patch.object(w, "_edit_ask_unsaved", return_value=answer) as ask:
                    w.next_image()
                    self.assertEqual(ask.call_count, 1, "bir kez sorulur")
                    if answer == "cancel":
                        self.assertTrue(w._edit_on, "vazgeç: oturum sürer")
                        self.assertEqual(w._edit_adj.exposure, 33)
                        self.assertEqual(w.current_file().name, "a.jpg")
                        self.assertEqual(calls, [])
                    elif answer == "discard":
                        self.assertFalse(w._edit_on)
                        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"))
                        self.assertEqual(calls, [])
                    else:
                        self.assertTrue(wait(lambda: not w._edit_on), "kopya kaydedilir, sonra geçilir")
                        self.assertEqual(len(calls), 1)
                        self.assertEqual(calls[0][0], a)
                        self.assertEqual(calls[0][1], Adjust(exposure=33))
                        self.assertNotEqual(calls[0][2], a, "ayrılırken kaydetme her zaman kopyadır")
                        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"), "kayıttan sonra gezinme sürer")
                    self.assertEqual(ask.call_count, 1, "ikinci kez sorulmaz")
                self._leave_session()

    def test_closing_the_panel_asks_and_obeys_each_answer(self) -> None:
        w = self.win
        for answer in ("cancel", "discard", "save"):
            with self.subTest(answer=answer):
                a, _b = self._dirty_session()
                calls = self._fake_save()
                base_w = w._edit_base.width()
                with mock.patch.object(w, "_edit_ask_unsaved", return_value=answer) as ask:
                    w.edit_panel.btn_close.click()
                    self.assertEqual(ask.call_count, 1)
                    if answer == "cancel":
                        self.assertTrue(w._edit_on)
                        self.assertTrue(w.edit_panel.isVisible())
                    else:
                        self.assertTrue(wait(lambda: not w._edit_on))
                        self.assertFalse(w.edit_panel.isVisible())
                        self.assertEqual(len(calls), 1 if answer == "save" else 0)
                        self.assertEqual(w.canvas.pixmap_item.pixmap().width(), base_w, "özgün görüntü geri gelir")
                        self.assertEqual(w.current_file().name, "a.jpg")
                self._leave_session()

    def test_escape_asks_and_obeys_each_answer(self) -> None:
        w = self.win
        for answer in ("cancel", "discard", "save"):
            with self.subTest(answer=answer):
                self._dirty_session()
                calls = self._fake_save()
                w.canvas.setFocus()
                with mock.patch.object(w, "_edit_ask_unsaved", return_value=answer) as ask:
                    QTest.keyClick(w, Qt.Key.Key_Escape)
                    self.assertEqual(ask.call_count, 1)
                    if answer == "cancel":
                        self.assertTrue(w._edit_on)
                    else:
                        self.assertTrue(wait(lambda: not w._edit_on))
                        self.assertEqual(len(calls), 1 if answer == "save" else 0)
                self._leave_session()

    def test_gallery_new_file_details_and_window_close_are_guarded(self) -> None:
        w = self.win
        a, b = self._dirty_session()
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="cancel") as ask:
            w.open_gallery()
            self.assertFalse(w._gallery_on, "vazgeç: galeri açılmaz")
            w.load_path(b)  # sürükle-bırak / Aç
            QCoreApplication.processEvents()
            self.assertEqual(w.current_file().name, "a.jpg")
            w.toggle_details()
            self.assertFalse(w._details_on)
            w.first_image()
            w.last_image()
            w.prev_image()
            w._on_strip_activated(1)
            self.assertEqual(w.current_file().name, "a.jpg")
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted(), "vazgeç: pencere kapanmaz")
            self.assertTrue(w.isVisible())
            self.assertEqual(ask.call_count, 8, "her ayrılma denemesinde bir kez sorulur")
            self.assertTrue(w._edit_on)
            self.assertEqual(w._edit_adj.exposure, 33)
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="discard"):
            w.open_gallery()
            self.assertTrue(w._gallery_on, "kaydetme: galeri açılır")
            self.assertFalse(w._edit_on)
            w.close_gallery()

    def test_drop_is_accepted_at_once_and_the_question_comes_after_the_callback(self) -> None:
        """Kipli "kaydedilmemiş değişiklik" kutusu bırakma geri çağrısının içinde açılırsa Gezgin yanıt verilene dek
        donar: bırakma hemen kabul edilir, dosya (ve soru) geri çağrıdan sonra gelir."""
        w = self.win
        a, b = self._dirty_session()

        def drop():
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(b))])
            event = QDropEvent(QPointF(60, 60), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier)
            event.ignore()
            w.dropEvent(event)
            return event, mime

        with mock.patch.object(w, "_edit_ask_unsaved", return_value="cancel") as ask:
            event, _mime = drop()
            self.assertEqual(ask.call_count, 0, "soru bırakma geri çağrısının içinde sorulmaz")
            self.assertTrue(event.isAccepted(), "bırakma hemen kabul edilir")
            self.assertEqual(w.current_file().name, "a.jpg")
            self.assertTrue(wait(lambda: ask.call_count == 1), "soru geri çağrıdan sonra sorulur")
            self.assertEqual(w.current_file().name, "a.jpg", "vazgeç: dosya değişmez")
            self.assertTrue(w._edit_on)
            # Tuvale / galeriye bırakma (FileDropMixin, file_dropped) da aynı kuyruktan geçer.
            w.canvas._drop_handler(str(b))
            self.assertEqual(ask.call_count, 1)
            self.assertTrue(wait(lambda: ask.call_count == 2))
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="discard") as ask:
            event, _mime = drop()
            self.assertEqual(ask.call_count, 0)
            self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"), "kaydetme: bırakılan dosya açılır")
            self.assertEqual(ask.call_count, 1)
            self.assertFalse(w._edit_on)

    def test_drop_without_a_session_still_opens_the_file(self) -> None:
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._open(a)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(b))])
        event = QDropEvent(QPointF(60, 60), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        w.dropEvent(event)
        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"))

    def test_window_close_with_save_closes_after_the_copy_is_written(self) -> None:
        w = self.win
        self._dirty_session()
        calls = self._fake_save()
        closed = []
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="save"), \
                mock.patch.object(w, "close", side_effect=lambda: closed.append(True)):
            event = QCloseEvent()
            w.closeEvent(event)
            self.assertFalse(event.isAccepted(), "kayıt bitene dek pencere açık kalır")
            self.assertTrue(wait(lambda: bool(closed)), "kayıt bitince pencere kapanır")
        self.assertEqual(len(calls), 1)
        self.assertFalse(w._edit_on)

    def test_leaving_is_refused_while_a_save_is_running(self) -> None:
        w = self.win
        self._dirty_session()
        gate = threading.Event()

        def slow(source, adj, dest):
            gate.wait(10)
            shutil.copy(source, dest)
            return dest

        with mock.patch.object(image_edit, "adjust_and_save", side_effect=slow), \
                mock.patch.object(w, "_edit_ask_unsaved") as ask:
            w.edit_panel.btn_save_copy.click()
            self.assertTrue(w._edit_saving)
            w.next_image()
            self.assertEqual(w.current_file().name, "a.jpg", "kayıt sürerken gezinilmez")
            ask.assert_not_called()
            gate.set()
            self.assertTrue(wait(lambda: not w._edit_on))

    # ---------------------------------------------------------------- dil, tema, cam
    def test_language_switch_retranslates_the_open_panel(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self.addCleanup(w.set_language, "tr")
        w.set_language("en")
        panel = w.edit_panel
        self.assertEqual(panel.title.text(), "Edit")
        self.assertEqual(panel.rows["exposure"].label.text(), "Exposure")
        self.assertEqual(panel.section_titles["light"].text(), "Light")
        self.assertEqual(panel.btn_save_copy.text(), "Save a Copy")
        self.assertEqual(panel.btn_overwrite.text(), "Overwrite")
        self.assertEqual(w.btn_edit.toolTip(), "Edit (E)")
        self._set("straighten", 2.5)
        self.assertEqual(panel.rows["straighten"].value_label.text(), "+2.5°")
        w.set_language("tr")
        self.assertEqual(panel.title.text(), "Düzenle")
        self.assertEqual(panel.rows["straighten"].value_label.text(), "+2,5°")
        self.assertTrue(w._edit_on, "dil değişimi oturumu bozmaz")
        self.assertEqual(w._edit_adj.straighten, 2.5)

    def test_theme_and_glass_switch_restyle_the_open_panel(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        panel = w.edit_panel
        old_theme, old_glass = w.theme, w.glass_look()
        self.addCleanup(w.set_glass_look, old_glass)
        self.addCleanup(w.set_theme, old_theme)
        seen = {}
        for theme in ("dark", "light"):
            w.set_theme(theme)
            p = theme_mod.palette(theme, w.accent)
            roles = panel.color_roles()
            self.assertEqual(roles["label"], p["text"])
            self.assertEqual(
                panel.rows["exposure"].slider.colors(), tuple(roles[k].lower() for k in ("track", "fill", "handle"))
            )
            seen[theme] = roles["label"]
            for glass in (True, False):
                w.set_glass_look(glass)
                self.assertEqual(panel._glass, glass)
                self.assertEqual(panel.autoFillBackground(), not glass)
                card, _edge = panel._card_colors()
                self.assertIn(card, panel.cards["light"].styleSheet())
        self.assertNotEqual(seen["dark"], seen["light"])
        self.assertTrue(w._edit_on)

    # ---------------------------------------------------------------- zor görüntüler
    def test_rgba_png_session_keeps_alpha_and_previews(self) -> None:
        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        png = folder / "logo.png"
        img = Image.new("RGBA", (240, 160), (200, 60, 40, 255))
        img.paste((0, 0, 0, 0), (0, 0, 80, 160))
        img.save(png)
        self._begin(png)
        self.assertEqual(w._edit_src.shape[2], 4, "saydamlık önizleme kaynağında korunur")
        self._set("exposure", 40)
        self._set("straighten", 4.0)
        self.assertTrue(wait(lambda: w._edit_last is not None and not w._edit_job_running and not w._edit_pending))
        self.assertTrue(w._edit_last.hasAlphaChannel())
        calls = self._fake_save()
        w.edit_panel.btn_save_copy.click()
        self.assertTrue(wait(lambda: not w._edit_on))
        self.assertEqual(calls[0][2].suffix, ".png", "saydam görüntünün kopyası PNG kalır")

    def test_huge_image_preview_source_is_small_and_fast(self) -> None:
        from app.ui.edit_session import PREVIEW_EDGE, array_to_qimage, preview_source, qimage_to_array

        huge = QImage(11600, 8700, QImage.Format.Format_Grayscale8)  # ~101 MP
        huge.fill(120)
        started = time.monotonic()
        src = preview_source(huge)
        elapsed = time.monotonic() - started
        self.assertEqual(src.shape, (round(8700 * PREVIEW_EDGE / 11600), PREVIEW_EDGE, 3))
        self.assertLess(elapsed, 3.0, "100 MP görüntüde oturum açılışı arayüzü dondurmamalı")
        self.assertEqual(int(src[10, 10, 0]), 120)
        small = QImage(30, 20, QImage.Format.Format_ARGB32)
        small.fill(0x80112233)
        arr = qimage_to_array(small)
        self.assertEqual(arr.shape, (20, 30, 4))
        self.assertEqual(tuple(int(v) for v in arr[0, 0]), (0x11, 0x22, 0x33, 0x80))
        back = array_to_qimage(arr)
        self.assertEqual((back.width(), back.height()), (30, 20))
        self.assertEqual(back.pixelColor(3, 3).alpha(), 0x80)

    def test_failed_preview_keeps_the_session_and_the_next_move_retries(self) -> None:
        """Tek bir kare hesaplanamadı (geçici bellek yetersizliği): ayarlar silinmez, kutu açılmaz, bir kez bildirilir."""
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self._set("contrast", 20)
        self.assertTrue(wait(lambda: w._edit_last is not None and not w._edit_job_running))
        good = w._edit_last
        MessageBox.set_test_hook(lambda box: self.fail("kare başına kutu açılmamalı"))
        with mock.patch.object(w, "_flash", wraps=w._flash) as flash:
            with mock.patch.object(adjust, "apply", side_effect=MemoryError("bellek yetmedi")) as bad:
                self._set("exposure", 10)
                self.assertTrue(wait(lambda: bad.call_count >= 1 and not w._edit_job_running and not w._edit_pending))
                self.assertTrue(w._edit_on, "oturum kapanmaz")
                self.assertTrue(w.edit_panel.isVisible())
                self.assertEqual(w._edit_adj, Adjust(contrast=20, exposure=10), "ayarlar korunur")
                self.assertEqual(w.edit_panel.rows["exposure"].value(), 10)
                self.assertEqual(w.edit_panel.rows["contrast"].value(), 20)
                self.assertIs(w._edit_last, good, "tuvalde son iyi kare kalır")
                self.assertEqual(flash.call_count, 1)
                self.assertEqual(flash.call_args.args[0], "Önizleme hesaplanamadı: bellek yetmedi")
                self.assertTrue(w.edit_panel.btn_save_copy.isEnabled(), "kaydetmek hâlâ mümkün")
                count = bad.call_count
                self._set("exposure", 12)
                self.assertTrue(wait(lambda: bad.call_count > count and not w._edit_job_running and not w._edit_pending))
                self.assertEqual(flash.call_count, 1, "art arda başarısızlıkta bir kez bildirilir")
            self._set("exposure", 14)  # sonraki hareket yeniden dener: bu kez olur
            self.assertTrue(wait(lambda: w._edit_last is not good and not w._edit_job_running))
            self.assertFalse(w._edit_preview_failed)
            self.assertEqual(flash.call_count, 1)
        self.assertEqual(w._edit_adj, Adjust(contrast=20, exposure=14))

    # ---------------------------------------------------------------- oturumda kapalı eylemler
    def test_copy_image_print_and_wallpaper_are_off_during_a_session(self) -> None:
        """Üçü de tuvaldeki pikseli kullanır; oturumda o, küçültülmüş düzenleme önizlemesidir."""
        from app.core import wallpaper
        from app.ui import main_window as mw

        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        clipboard = QApplication.clipboard()
        both = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        with mock.patch.object(clipboard, "setPixmap") as copied, \
                mock.patch("PyQt6.QtPrintSupport.QPrintDialog", side_effect=AssertionError("yazdırma açılmamalı")), \
                mock.patch.object(wallpaper, "supported", return_value=True), \
                mock.patch.object(wallpaper, "set_wallpaper") as set_wallpaper:
            for name, action in (
                ("kopyala", w._copy_image),
                ("yazdır", w._print_image),
                ("arka plan", w._set_as_wallpaper),
                ("Ctrl+Shift+C", lambda: QTest.keyClick(w, Qt.Key.Key_C, both)),
                ("Ctrl+P", lambda: QTest.keyClick(w, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)),
            ):
                with self.subTest(action=name):
                    w._toast.hide()
                    w.canvas.setFocus()
                    action()
                    self.assertEqual(w._toast.text(), "Önce düzenlemeyi kaydedin ya da kapatın")
            self.assertEqual(copied.call_count, 0)
            self.assertEqual(set_wallpaper.call_count, 0)
            captured = []

            class Spy(mw.QMenu):
                def exec(self, *_a, **_k):  # noqa: A003 — QMenu.exec
                    captured.append(self)

            def rows():
                captured.clear()
                with mock.patch.object(mw, "QMenu", Spy):
                    w.show_photo_menu(w.mapToGlobal(w.rect().center()))
                found = {}
                for menu in captured:
                    for act in menu.actions():
                        found[act.text()] = (act, menu)
                        if act.menu() is not None:
                            for sub in act.menu().actions():
                                found[sub.text()] = (sub, act.menu())
                return found

            found = rows()
            for key in ("copy_image", "print", "set_wallpaper"):
                with self.subTest(row=key):
                    act, menu = found[w.t(key)]
                    self.assertFalse(act.isEnabled(), "oturumda kapalı")
                    self.assertEqual(act.toolTip(), "Önce düzenlemeyi kaydedin ya da kapatın")
                    self.assertTrue(menu.toolTipsVisible())
            self.assertTrue(found[w.t("copy_file")][0].isEnabled(), "dosyayı kopyalamak diskteki dosyadır: açık")
            # Oturum bitince üçü de yeniden çalışır.
            w._edit_end(restore=True)
            found = rows()
            for key in ("copy_image", "print", "set_wallpaper"):
                self.assertTrue(found[w.t(key)][0].isEnabled(), key)
            w._copy_image()
            self.assertEqual(copied.call_count, 1)
            w._set_as_wallpaper()
            self.assertEqual(set_wallpaper.call_count, 1)

    # ---------------------------------------------------------------- klavye
    def _tab(self, back: bool = False):
        w = self.win
        target = w.focusWidget() or w
        if back:
            QTest.keyClick(target, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        else:
            QTest.keyClick(target, Qt.Key.Key_Tab)
        return w.focusWidget()

    def test_panel_controls_are_reachable_with_tab_in_order(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        panel = w.edit_panel
        sliders = [panel.rows[key].slider for key in (
            "exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness", "straighten")]
        geometry = [panel.btn_crop, panel.btn_markup, panel.btn_rot_left, panel.btn_rot_right]
        # Değişiklik yokken kaydetme düğmeleri kapalıdır: atlanır.
        w.canvas.setFocus()
        seen = [self._tab() for _ in range(17)]
        self.assertEqual(seen, [panel.btn_auto, panel.btn_before, *sliders, *geometry, panel.btn_close, w.canvas,
                                panel.btn_auto], "Tab: üstten alta, sonunda tuvale döner ve yeniden girer")
        # Değişiklik varken eylem satırı da sıradadır.
        self._set("exposure", 10)
        self.assertTrue(panel.btn_overwrite.isEnabled())
        panel.focus_control(panel.btn_rot_right)
        self.assertEqual([self._tab() for _ in range(5)],
                         [panel.btn_save_copy, panel.btn_overwrite, panel.btn_reset, panel.btn_close, w.canvas])
        self.assertEqual([self._tab(back=True) for _ in range(3)], [panel.btn_close, panel.btn_reset, panel.btn_overwrite],
                         "Shift+Tab geriye gider; tuvalden son denetime girer")
        # Odaktaki düğme kapanırsa (Sıfırla kendini kapatır) odak sıradaki kullanılabilir denetime geçer, kaybolmaz.
        panel.focus_control(panel.btn_reset)
        QTest.keyClick(panel.btn_reset, Qt.Key.Key_Return)
        self.assertEqual(w._edit_adj, w._edit_initial, "Enter düğmeyi çalıştırır")
        self.assertIs(w.focusWidget(), panel.btn_close)
        # Fare tıklaması odağı düğmeye taşımaz (görüntüleyicinin tuşları tıklayan için değişmez).
        w.canvas.setFocus()
        QTest.mouseClick(panel.btn_rot_right, Qt.MouseButton.LeftButton)
        self.assertEqual(w._edit_adj.rotation, 90)
        self.assertIs(w.focusWidget(), w.canvas)
        # Kırpma çerçevesi açıkken panel sırası devreye girmez; oturum bitince odak tuvale döner.
        panel.focus_control(panel.rows["contrast"].slider)
        self.assertIs(w.focusWidget(), panel.rows["contrast"].slider)
        w._edit_end(restore=True)
        self.assertIs(w.focusWidget(), w.canvas, "kapanan panelde odak kalmaz")

    def test_focused_panel_controls_keep_only_their_own_keys(self) -> None:
        """Kural: düğme Boşluk / Enter'ı, kaydırıcı ok / PgUp / PgDn / Home / End'i tutar; gerisi pencerenindir."""
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2))
        panel = w.edit_panel

        def kept(widget, key) -> bool:
            event = QKeyEvent(QEvent.Type.ShortcutOverride, key, Qt.KeyboardModifier.NoModifier)
            event.ignore()
            widget.event(event)
            return event.isAccepted()

        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.assertTrue(kept(panel.btn_auto, key), "Boşluk / Enter odaktaki düğmede kalır (oynat kısayoluna gitmez)")
        for key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_E, Qt.Key.Key_O, Qt.Key.Key_R, Qt.Key.Key_Escape,
                    Qt.Key.Key_Delete):
            self.assertFalse(kept(panel.btn_auto, key), "düğme başka tuş tutmaz")
        slider = panel.rows["exposure"].slider
        self.assertTrue(kept(slider, Qt.Key.Key_Left))
        for key in (Qt.Key.Key_Space, Qt.Key.Key_E, Qt.Key.Key_R, Qt.Key.Key_Escape):
            self.assertFalse(kept(slider, key), "kaydırıcı yalnızca gezinme tuşlarını tutar")
        # Boşluk ve Enter düğmeyi çalıştırır.
        with mock.patch.object(adjust, "auto_adjust", return_value=Adjust(exposure=7)) as auto:
            panel.focus_control(panel.btn_auto)
            QTest.keyClick(panel.btn_auto, Qt.Key.Key_Space)
            self.assertEqual(auto.call_count, 1)
            QTest.keyClick(panel.btn_auto, Qt.Key.Key_Enter)
            self.assertEqual(auto.call_count, 2)
        self.assertEqual(w._edit_adj.exposure, 7)
        self.assertTrue(wait(lambda: w._edit_last is not None and not w._edit_job_running))
        # "Önce": tuş basılı tutuldukça.
        panel.focus_control(panel.btn_before)
        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return):
            QTest.keyPress(panel.btn_before, key)
            self.assertTrue(w._edit_before, "basılıyken özgün görüntü")
            QTest.keyRelease(panel.btn_before, key)
            self.assertFalse(w._edit_before)
        QTest.keyPress(panel.btn_before, Qt.Key.Key_Space)
        self.assertTrue(w._edit_before)
        # Tuş basılıyken odak gitti (çevrim dışı pencere etkin olmadığından odak olayı elle gönderilir).
        QApplication.sendEvent(panel.btn_before, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
        self.assertFalse(w._edit_before, "odak gidince 'Önce' bırakılır")
        self.assertFalse(panel.btn_before.isDown())
        QTest.keyRelease(panel.btn_before, Qt.Key.Key_Space)
        self.assertFalse(w._edit_before)
        # Kaydırıcı: oklar değeri değiştirir, fotoğraf değişmez.
        panel.focus_control(slider)
        QTest.keyClick(slider, Qt.Key.Key_Right)
        self.assertEqual(w._edit_adj.exposure, 8)
        self.assertEqual(w.current_file().name, "a.jpg")
        # Pencerenin tuşları panel odaktayken de çalışır: R döndürür, O "Önce", E / Esc kapatmayı ister.
        QTest.keyClick(slider, Qt.Key.Key_R)
        self.assertEqual(w._edit_adj.rotation, 90)
        QTest.keyPress(slider, Qt.Key.Key_O)
        self.assertTrue(w._edit_before)
        QTest.keyRelease(slider, Qt.Key.Key_O)
        self.assertFalse(w._edit_before)
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="cancel") as ask:
            QTest.keyClick(slider, Qt.Key.Key_Escape)
            self.assertEqual(ask.call_count, 1, "Esc paneli kapatmayı ister (değişiklik var: sorar)")
            panel.focus_control(panel.btn_crop)
            QTest.keyClick(panel.btn_crop, Qt.Key.Key_Escape)
            self.assertEqual(ask.call_count, 2)
            QTest.keyClick(panel.btn_crop, Qt.Key.Key_Right)
            self.assertEqual(ask.call_count, 3, "düğme odaktayken ok tuşu gezinmedir (değişiklik var: sorar)")
            self.assertEqual(w.current_file().name, "a.jpg")
        self.assertTrue(w._edit_on)
        w._edit_reset()
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        panel.focus_control(panel.btn_crop)
        QTest.keyClick(panel.btn_crop, Qt.Key.Key_Right)  # değişiklik yok: sormadan sonraki fotoğraf
        self.assertTrue(wait(lambda: w.current_file().name == "b.jpg"))
        self.assertFalse(w._edit_on)

    def test_edit_keys_do_nothing_new_outside_a_session_or_in_the_rename_field(self) -> None:
        """E, O, R, L, Ctrl+S: 1.1.0'da E ve O boştu; R / L görünümü döndürür, Ctrl+S Farklı Kaydet'tir. Yeniden
        adlandırma kutusuna yazılan harfler pencereye ulaşmaz."""
        from PyQt6.QtWidgets import QLineEdit

        from app.ui.message_box import InputDialog

        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_R)
        self.assertEqual(w.canvas._rotation % 360, 90, "oturum dışında R görünümü döndürür (dosya / oturum değil)")
        QTest.keyClick(w, Qt.Key.Key_L)
        self.assertEqual(w.canvas._rotation % 360, 0)
        self.assertFalse(w._edit_on)
        with mock.patch("app.ui.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as save_as:
            QTest.keyClick(w, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(save_as.call_count, 1, "oturum dışında Ctrl+S: Farklı Kaydet")
            editor = QLineEdit()
            dlg = InputDialog(w, w.t("rename"), "Ad", editor)
            self.addCleanup(lambda: (dlg.close(), dlg.deleteLater(), _flush_deletes()))
            dlg.show()
            editor.setFocus()
            editor.clear()
            for key in (Qt.Key.Key_E, Qt.Key.Key_O, Qt.Key.Key_R, Qt.Key.Key_L):
                QTest.keyClick(editor, key)
            QTest.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(editor, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(save_as.call_count, 1)
        self.assertEqual(editor.text().lower(), "eorl", "harfler kutuya yazılır")
        self.assertFalse(w._edit_on, "E paneli açmadı")
        self.assertEqual(w.canvas._rotation % 360, 0, "R / L döndürmedi")

    # ---------------------------------------------------------------- Canlı Fotoğraf: otomatik oynatma
    @unittest.skipIf(not (SAMPLE_HEIC.is_file() and SAMPLE_MOV.is_file()), "örnek Canlı Fotoğraf yok")
    def test_autoplay_is_not_spent_during_a_session_and_fires_after_it(self) -> None:
        """Eşleşme oturum sürerken çözülürse otomatik oynatma hakkı harcanmaz, gezinme toleransı açılmaz; oturum bitince
        oynatma başlar."""
        w = self.win
        if self.mpv_mod is None:
            self.skipTest("libmpv yok")
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        heic = folder / SAMPLE_HEIC.name
        shutil.copy(SAMPLE_HEIC, heic)
        shutil.copy(SAMPLE_MOV, folder / SAMPLE_MOV.name)
        self._open(heic)
        self.assertTrue(wait(lambda: w.current_match is not None, 10), "Canlı Fotoğraf eşleşmedi")
        self.assertFalse(w._playing)
        w.toggle_edit()
        self.assertTrue(w._edit_on)
        self._source_ready()

        def restore() -> None:
            w.settings.setValue("autoplay_once", False)
            w._autoplay_armed = False
            if w._playing or w.player.is_paused:
                w._stop_playback()

        self.addCleanup(restore)
        w.settings.setValue("autoplay_once", True)
        w._autoplay_armed = True  # eşleşme şimdi çözülmüş gibi
        with mock.patch.object(w, "_open_nav_grace", wraps=w._open_nav_grace) as grace:
            w._maybe_autoplay()
            self.assertTrue(w._autoplay_armed, "oturumda hak harcanmaz")
            self.assertEqual(grace.call_count, 0, "gezinme toleransı açılmaz")
            self.assertFalse(w._playing or w._opening_play)
            self.assertTrue(w._edit_on)
            w._edit_request_close()  # değişiklik yok: sormadan kapanır
            self.assertFalse(w._edit_on)
            self.assertTrue(wait(lambda: w._playing or w._opening_play, 10), "oturum bitince otomatik oynatma başlar")
            self.assertFalse(w._autoplay_armed, "dosya başına bir kez")
            self.assertEqual(grace.call_count, 1)

    # ---------------------------------------------------------------- gördüğün = kaydettiğin (gerçek çekirdek)
    def test_ui_save_writes_exactly_what_the_session_describes(self) -> None:
        """Arayüzden kırpma + 90° döndürme + düzleştirme + ton birlikte; GERÇEK `adjust_and_save` kayıpsız PNG yazar.
        Kaydedilen pikseller `adjust.apply(tam pikseller, oturum)`, önizleme `adjust.apply(önizleme kaynağı, oturum,
        fast=True)` ile birebir aynıdır."""
        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        src = folder / "desen.png"
        rng = np.random.default_rng(7)
        yy, xx = np.mgrid[0:150, 0:240]
        pattern = np.stack([(xx * 255 // 239), (yy * 255 // 149), ((xx + yy) % 64) * 4], axis=-1).astype(np.int16)
        pattern += rng.integers(-12, 13, size=pattern.shape, dtype=np.int16)
        Image.fromarray(np.clip(pattern, 0, 255).astype(np.uint8)).save(src)
        before = src.read_bytes()
        self._begin(src)
        self.assertTrue(w._edit_file_source)
        full = np.asarray(image_edit.load_edit_source(src)[0].convert("RGB"))
        self.assertTrue(np.array_equal(w._edit_src, full), "küçük görüntüde önizleme kaynağı tam piksellerdir")
        self.assertEqual(w._edit_reduction, 1.0, "küçültme yok")
        panel = w.edit_panel
        panel.btn_rot_right.click()
        self._set("straighten", 3.5)
        self._set("exposure", 18)
        self._set("contrast", -12)
        self._set("shadows", 25)
        self._set("saturation", 30)
        self._set("temperature", -20)
        self._set("sharpness", 40)
        panel.btn_crop.click()
        self.assertTrue(wait(lambda: w._crop_active))
        w._crop_overlay.finished.emit((0.1, 0.15, 0.8, 0.9))
        session = w._edit_adj
        self.assertEqual(session, Adjust(exposure=18, contrast=-12, shadows=25, saturation=30, temperature=-20,
                                         sharpness=40, rotation=90, straighten=3.5, crop=(0.1, 0.15, 0.8, 0.9)))
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending and w._edit_last is not None))
        from app.ui.edit_session import qimage_to_array

        shown = qimage_to_array(w.canvas.pixmap_item.pixmap().toImage())[..., :3]
        expected_preview = adjust.apply(w._edit_src, session, fast=True)
        self.assertEqual(shown.shape, expected_preview.shape)
        self.assertTrue(np.array_equal(shown, expected_preview), "ekrandaki kare = apply(önizleme kaynağı, oturum, fast)")
        panel.btn_save_copy.click()  # gerçek adjust_and_save
        self.assertTrue(wait(lambda: not w._edit_on, 20), "kayıt bitmedi")
        dest = folder / "desen (düzenlenmiş).png"
        self.assertTrue(dest.is_file(), "kopya kaynağın yanına, kayıpsız biçimde yazılır")
        saved = np.asarray(Image.open(dest).convert("RGB"))
        expected = adjust.apply(full, session)
        self.assertEqual(saved.shape, expected.shape)
        self.assertTrue(np.array_equal(saved, expected), "kaydedilen = apply(tam pikseller, oturum)")
        self.assertEqual(src.read_bytes(), before, "özgün dosya değişmedi")
        # Önizleme (hızlı ara değerleme) ile kayıt aynı boyutta ve gözle ayırt edilemeyecek kadar yakın.
        self.assertEqual(expected_preview.shape, expected.shape)
        self.assertLess(float(np.abs(expected_preview.astype(int) - expected.astype(int)).mean()), 6.0)

    def test_u6_cropped_sharpened_preview_matches_the_saved_file(self) -> None:
        """1920 px'ten büyük fotoğraf kırpılıp keskinleştirilir; GERÇEK `adjust_and_save` kayıpsız PNG yazar. Önizleme
        çekirdeğe kaynağın küçültme katsayısını verir: ekrandaki kare kaydedilen dosyaya (aynı boyuta indirilince)
        katsayısız hesaptan belirgin biçimde yakındır."""
        import cv2

        from app.ui.edit_session import PREVIEW_EDGE, qimage_to_array

        w = self.win
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        src = folder / "buyuk.png"
        rng = np.random.default_rng(11)
        width, height = 3840, 2560
        # Doğal görüntüye benzer içerik: yumuşak geçiş + keskin kenarlar + ince doku (küçültülünce de kalan ayrıntı).
        coarse = rng.integers(40, 216, size=(height // 16, width // 16, 3), dtype=np.uint8)
        picture = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC).astype(np.int16)
        blocks = rng.integers(-40, 41, size=(height // 8, width // 8, 1), dtype=np.int16)
        picture += np.repeat(np.repeat(blocks, 8, axis=0), 8, axis=1)
        picture += rng.integers(-6, 7, size=picture.shape, dtype=np.int16)
        Image.fromarray(np.clip(picture, 0, 255).astype(np.uint8)).save(src, compress_level=1)
        self._begin(src)
        self.assertTrue(w._edit_file_source)
        self.assertEqual(max(w._edit_src.shape[:2]), PREVIEW_EDGE)
        self.assertAlmostEqual(w._edit_reduction, width / PREVIEW_EDGE, places=6, msg="özgün / önizleme uzun kenarı")
        self._set("sharpness", 100)
        w.edit_panel.btn_crop.click()
        self.assertTrue(wait(lambda: w._crop_active))
        w._crop_overlay.finished.emit((0.4, 0.4, 0.6, 0.6))
        session = w._edit_adj
        self.assertEqual(session, Adjust(sharpness=100, crop=(0.4, 0.4, 0.6, 0.6)))
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending and w._edit_last is not None))
        shown = qimage_to_array(w.canvas.pixmap_item.pixmap().toImage())[..., :3]
        with_factor = adjust.apply(w._edit_src, session, fast=True, reduction=w._edit_reduction)
        without = adjust.apply(w._edit_src, session, fast=True)
        self.assertTrue(np.array_equal(shown, with_factor), "ekrandaki kare küçültme katsayısıyla hesaplandı")
        self.assertFalse(np.array_equal(with_factor, without), "katsayı bu görüntüde fark yaratır")
        w.edit_panel.btn_save_copy.click()  # gerçek adjust_and_save
        self.assertTrue(wait(lambda: not w._edit_on, 30), "kayıt bitmedi")
        dest = folder / "buyuk (düzenlenmiş).png"
        self.assertTrue(dest.is_file())
        saved = np.asarray(Image.open(dest).convert("RGB"))
        full = np.asarray(image_edit.load_edit_source(src)[0].convert("RGB"))
        self.assertTrue(np.array_equal(saved, adjust.apply(full, session)), "kaydedilen = apply(tam pikseller, oturum)")
        self.assertEqual(saved.shape[:2], (512, 768))
        # Kaydı, önizleme kaynağının küçültüldüğü yöntemle (Lanczos) önizlemenin boyutuna indirip karşılaştır: ekranda
        # yan yana aynı boyutta görünen şey budur.
        small = np.asarray(
            Image.fromarray(saved).resize((shown.shape[1], shown.shape[0]), Image.Resampling.LANCZOS, reducing_gap=2.0)
        ).astype(np.int16)
        err_with = float(np.abs(shown.astype(np.int16) - small).mean())
        err_without = float(np.abs(without.astype(np.int16) - small).mean())
        # Ölçülen (Ara 2026): katsayıyla 0,53; katsayısız 4,28 (0..255 ölçeğinde ortalama mutlak fark).
        self.assertLess(err_with, 1.0, f"önizleme kayıtla aynı keskinlikte ({err_with:.2f})")
        self.assertGreater(err_without, err_with * 3, f"katsayısız önizleme kayıttan keskin ({err_without:.2f})")

    # ---------------------------------------------------------------- ikinci inceleme (U1-U5)
    @unittest.skipIf(not (SAMPLE_HEIC.is_file() and SAMPLE_MOV.is_file()), "örnek Canlı Fotoğraf yok")
    def test_u1_opening_playback_is_cancelled_and_cannot_start_in_a_session(self) -> None:
        """Otomatik oynatma henüz AÇILIRKEN E'ye basılırsa video önizlemenin üstünü kaplamaz."""
        w = self.win
        if self.mpv_mod is None:
            self.skipTest("libmpv yok")
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        heic = folder / SAMPLE_HEIC.name
        shutil.copy(SAMPLE_HEIC, heic)
        shutil.copy(SAMPLE_MOV, folder / SAMPLE_MOV.name)
        self._open(heic)
        self.assertTrue(wait(lambda: w.current_match is not None, 10), "Canlı Fotoğraf eşleşmedi")
        self.addCleanup(lambda: w._stop_playback() if (w._playing or w._opening_play or w.player.is_paused) else None)
        w.toggle_live_playback()
        self.assertTrue(w._opening_play, "oynatma açılıyor (henüz başlamadı)")
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertTrue(w._edit_on, "E oturumu açar")
        self.assertFalse(w._opening_play, "açılmakta olan oynatma iptal edilir")
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        self.assertFalse(w._playing, "oturumda video başlamaz")
        self.assertIs(w.stage.stack.currentWidget(), w.canvas, "tuvalde önizleme durur")
        w._on_playback_started()  # durdurmadan önce yola çıkmış geç "başladı" sinyali
        self.assertFalse(w._playing)
        self.assertFalse(w._opening_play)
        self.assertIs(w.stage.stack.currentWidget(), w.canvas)
        self.assertTrue(w._edit_on)
        self.assertTrue(w.edit_panel.isVisible())

    def test_u2_edit_waits_for_a_running_rotation_save(self) -> None:
        """"Döndürmeyi kaydet" bitince dosya yeniden yüklenir; o sırada açılmış bir oturum sormadan kapanırdı."""
        w = self.win
        (a,) = self._folder("a.jpg")
        self._open(a)
        w.canvas.rotate_step(90)
        gate = threading.Event()
        self.addCleanup(gate.set)
        done = []

        def slow(path, degrees):
            gate.wait(10)
            done.append(degrees)
            return path

        with mock.patch.object(image_edit, "rotate_and_save", side_effect=slow):
            w._save_rotation()
            w.canvas.setFocus()
            QTest.keyClick(w, Qt.Key.Key_E)
            self.assertFalse(w._edit_on, "döndürme kaydı sürerken oturum açılmaz")
            self.assertEqual(w._toast.text(), w.t("edit_saving"), "neden açılmadığı söylenir")
            w.btn_edit.click()
            self.assertFalse(w._edit_on)
            gate.set()
            self.assertTrue(wait(lambda: done == [90] and w._toast.text() == w.t("rotate_saved"), 10))
        self.assertTrue(wait(lambda: w._can_edit(), 10))
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertTrue(w._edit_on, "kayıt bitince oturum açılabilir")
        # Kayıt başarısız olursa da kilit kalkar.
        w._edit_end(restore=True)
        w.canvas.rotate_step(90)
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        with mock.patch.object(image_edit, "rotate_and_save", side_effect=OSError("yazılamadı")):
            w._save_rotation()
            self.assertTrue(wait(lambda: bool(shown), 10))
        QTest.keyClick(w, Qt.Key.Key_E)
        self.assertTrue(w._edit_on)

    def _external_delete(self, path: pathlib.Path) -> None:
        """Dosyayı "başka bir program" siler ve klasör yeniden listelenir (izleyicinin yaptığı)."""
        w = self.win
        real = w._on_folder_listed
        with mock.patch.object(w, "_on_folder_listed", side_effect=real) as listed:
            os.remove(path)
            w._dir_watch_timer.stop()
            w._rescan_active_folder()
            self.assertTrue(wait(lambda: listed.call_count >= 1, 10), "klasör yeniden listelenmedi")
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.01)

    def test_u2_file_deleted_by_another_program_keeps_the_session(self) -> None:
        w = self.win
        a, b = self._dirty_session()
        data = a.read_bytes()
        MessageBox.set_test_hook(lambda box: self.fail("kutu açılmamalı"))
        self._external_delete(a)
        self.assertTrue(w._edit_on, "ayarlar sessizce atılmaz: oturum açık kalır")
        self.assertEqual(w._edit_adj, Adjust(exposure=33))
        self.assertEqual(w.current_file(), a, "pencere hâlâ düzenlenen dosyayı gösterir")
        self.assertTrue(w.edit_panel.isVisible())
        panel = w.edit_panel
        self.assertFalse(panel.btn_overwrite.isEnabled(), "olmayan dosyanın üzerine yazılamaz")
        self.assertEqual(panel.btn_overwrite.toolTip(), w.t("edit_source_missing"))
        self.assertEqual(w._toast.text(), w.t("edit_source_missing"), "durum bir kez bildirilir")
        self.assertTrue(panel.btn_save_copy.isEnabled())
        # Dosya yokken kopya kaydı denenirse: neden olmadığı söylenir, oturum kalır.
        calls = self._fake_save()
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        panel.btn_save_copy.click()
        self.assertEqual(shown, [w.t("edit_source_missing")])
        self.assertEqual(calls, [])
        self.assertTrue(w._edit_on)
        self.assertFalse(w._edit_saving)
        # Dosya geri konunca (Geri Dönüşüm Kutusu'ndan) kopya kaydedilir.
        a.write_bytes(data)
        MessageBox.set_test_hook(lambda box: self.fail("kutu açılmamalı"))
        panel.btn_save_copy.click()
        self.assertTrue(wait(lambda: not w._edit_on, 10))
        self.assertEqual(calls, [(a, Adjust(exposure=33), a.with_name("a (düzenlenmiş).jpg"))])

    def test_u2_closing_the_session_of_a_deleted_file_asks_then_shows_the_next_file(self) -> None:
        w = self.win
        a, b = self._dirty_session()
        self._external_delete(a)
        self.assertTrue(w._edit_on)
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="cancel") as ask:
            w.edit_panel.btn_close.click()
            self.assertEqual(ask.call_count, 1, "kapatırken her zamanki gibi sorulur")
            self.assertTrue(w._edit_on)
        with mock.patch.object(w, "_edit_ask_unsaved", return_value="discard"):
            w.edit_panel.btn_close.click()
        self.assertFalse(w._edit_on)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "b.jpg", 10),
                        "oturum bitince silinen dosya listeden düşer, sıradaki gösterilir")
        self.assertEqual([p.name for p in w.image_files], ["b.jpg"])

    def test_u2_clean_session_of_a_deleted_file_just_ends(self) -> None:
        """Kaydedilmemiş ayar yoksa kaybedilecek bir şey de yok: 1.1'deki gibi sıradaki dosya gösterilir."""
        w = self.win
        a, b = self._folder("a.jpg", "b.jpg")
        self._begin(a)
        self.assertTrue(wait(lambda: len(w.image_files) == 2), "klasör taranmadı")
        MessageBox.set_test_hook(lambda box: self.fail("kutu açılmamalı"))
        self._external_delete(a)
        self.assertFalse(w._edit_on)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "b.jpg", 10))
        self.assertEqual([p.name for p in w.image_files], ["b.jpg"])

    def test_u2_cancel_in_the_unsaved_prompt_always_cancels(self) -> None:
        """Soru açıkken oturum başka bir yoldan bitse bile Vazgeç bekleyen işi (gezinme, silme) durdurur."""
        w = self.win
        for choice, proceeds in (("cancel", False), ("save", False), ("discard", True)):
            with self.subTest(choice=choice):
                a, b = self._dirty_session()

                def ask(answer=choice):
                    w._edit_end(restore=True)  # soru açıkken oturum bitti
                    return answer

                with mock.patch.object(w, "_edit_ask_unsaved", side_effect=ask):
                    w.next_image()
                QCoreApplication.processEvents()
                self.assertFalse(w._edit_on)
                self.assertEqual(w.current_file().name, "b.jpg" if proceeds else "a.jpg")

    def test_u3_enter_applies_and_escape_cancels_the_crop_whatever_has_focus(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        panel = w.edit_panel
        calls = self._fake_save()
        slider = panel.rows["exposure"].slider
        # Kaydırıcıya tıklanınca odak çerçeveden gider: Enter yine de kırpmayı uygular.
        panel.btn_crop.click()
        self.assertTrue(w._crop_active)
        w._crop_overlay.set_frac((0.2, 0.2, 0.8, 0.8))
        QTest.mouseClick(slider, Qt.MouseButton.LeftButton)
        self.assertIs(w.focusWidget(), slider)
        QTest.keyClick(slider, Qt.Key.Key_Return)
        self.assertFalse(w._crop_active, "Enter kırpmayı uygular (odak kaydırıcıda)")
        for got, want in zip(w._edit_adj.crop, (0.2, 0.2, 0.8, 0.8)):
            self.assertAlmostEqual(got, want, places=3)
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))

        def recrop(frac):
            w._start_crop()
            self.assertTrue(wait(lambda: w._crop_active), "çerçeve açılmadı")
            w._crop_overlay.set_frac(frac)

        # Odaktaki panel düğmesinde Enter: yalnızca kırpma uygulanır, düğme ÇALIŞMAZ (tek tuş = tek eylem).
        recrop((0.1, 0.1, 0.6, 0.6))
        panel.focus_control(panel.btn_save_copy)
        QTest.keyClick(panel.btn_save_copy, Qt.Key.Key_Enter)
        self.assertFalse(w._crop_active)
        for got, want in zip(w._edit_adj.crop, (0.1, 0.1, 0.6, 0.6)):
            self.assertAlmostEqual(got, want, places=3)
        self.assertEqual(calls, [], "Enter aynı anda kaydetmedi")
        self.assertTrue(w._edit_on)
        self.assertFalse(w._edit_saving)
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        with mock.patch.object(adjust, "auto_adjust", return_value=Adjust(exposure=7)) as auto:
            recrop((0.3, 0.3, 0.9, 0.9))
            panel.focus_control(panel.btn_auto)
            QTest.keyClick(panel.btn_auto, Qt.Key.Key_Return)
            self.assertFalse(w._crop_active)
            self.assertEqual(auto.call_count, 0, "Enter aynı anda Otomatik'i çalıştırmadı")
            self.assertAlmostEqual(w._edit_adj.crop[0], 0.3, places=3)
            self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
            # Çerçeve kapalıyken Enter yine düğmenindir.
            QTest.keyClick(panel.btn_auto, Qt.Key.Key_Return)
            self.assertEqual(auto.call_count, 1)
        self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))
        # Esc: odak nerede olursa olsun yalnızca çerçeveyi kapatır (panel açık kalır, soru sorulmaz).
        for control in (slider, panel.btn_reset):
            recrop((0.4, 0.4, 0.7, 0.7))
            panel.focus_control(control)
            with mock.patch.object(w, "_edit_ask_unsaved", side_effect=AssertionError("sorulmamalı")):
                QTest.keyClick(control, Qt.Key.Key_Escape)
            self.assertFalse(w._crop_active)
            self.assertTrue(w._edit_on)
            self.assertAlmostEqual(w._edit_adj.crop[0], 0.3, places=3, msg="iptal: önceki kırpma kalır")
            self.assertTrue(wait(lambda: not w._edit_job_running and not w._edit_pending))

    def test_u4_before_is_released_when_a_popup_or_dialog_can_swallow_the_key_release(self) -> None:
        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        fake = _FakeApply()
        with mock.patch.object(adjust, "apply", fake):
            self._set("exposure", 25)
            self.assertTrue(wait(lambda: self._pixel()[0] == 125))
            w.canvas.setFocus()
            # Açılır menü (ör. sağ tık): tuş bırakma menüye gider.
            QTest.keyPress(w, Qt.Key.Key_O)
            self.assertTrue(w._edit_before)
            menu = QMenu(w)
            menu.addAction("x")
            menu.popup(QPoint(0, 0))
            QCoreApplication.processEvents()
            self.assertFalse(w._edit_before, "menü açılınca 'Önce' bırakılır")
            self.assertEqual(self._pixel()[0], 125)
            QTest.keyRelease(menu, Qt.Key.Key_O)
            menu.hide()
            menu.deleteLater()
            # Kipli pencere.
            QTest.keyPress(w, Qt.Key.Key_O)
            self.assertTrue(w._edit_before)
            dlg = QDialog(w)
            dlg.setModal(True)
            dlg.show()
            QCoreApplication.processEvents()
            self.assertFalse(w._edit_before, "kipli pencere açılınca 'Önce' bırakılır")
            dlg.close()
            dlg.deleteLater()
            QTest.keyRelease(w, Qt.Key.Key_O)
            # Bırakma başka bir pencereye gitti.
            QTest.keyPress(w, Qt.Key.Key_O)
            self.assertTrue(w._edit_before)
            other = QDialog(w)
            QApplication.sendEvent(other, QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_O, Qt.KeyboardModifier.NoModifier))
            self.assertFalse(w._edit_before, "tuş nerede bırakılırsa bırakılsın 'Önce' biter")
            other.deleteLater()
            # Paneldeki düğme klavyeyle basılıyken menü açılırsa düğme de bırakılır ve yeniden kullanılabilir.
            panel = w.edit_panel
            panel.focus_control(panel.btn_before)
            QTest.keyPress(panel.btn_before, Qt.Key.Key_Space)
            self.assertTrue(w._edit_before)
            menu = QMenu(w)
            menu.addAction("x")
            menu.popup(QPoint(0, 0))
            QCoreApplication.processEvents()
            self.assertFalse(w._edit_before)
            self.assertFalse(panel.btn_before.isDown())
            menu.hide()
            menu.deleteLater()
            QTest.keyRelease(panel.btn_before, Qt.Key.Key_Space)
            QTest.keyPress(panel.btn_before, Qt.Key.Key_Space)
            self.assertTrue(w._edit_before, "düğme yeniden çalışır")
            QTest.keyRelease(panel.btn_before, Qt.Key.Key_Space)
            self.assertFalse(w._edit_before)
            # Olağan kullanım bozulmadı: basılı tutarken başka olaylar 'Önce'yi bırakmaz.
            w.canvas.setFocus()
            QTest.keyPress(w, Qt.Key.Key_O)
            QTest.mouseMove(w.canvas, QPoint(40, 40))
            QCoreApplication.processEvents()
            self.assertTrue(w._edit_before)
            QTest.keyRelease(w, Qt.Key.Key_O)
            self.assertFalse(w._edit_before)
            wait(lambda: not w._edit_job_running)

    def test_u5_leaving_during_a_save_says_why_and_does_not_close_later(self) -> None:
        w = self.win
        a, b = self._dirty_session()
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(source, adj, dest):
            gate.wait(10)
            shutil.copy(source, dest)
            return pathlib.Path(dest)

        with mock.patch.object(image_edit, "adjust_and_save", side_effect=slow):
            w.edit_panel.btn_save_copy.click()
            self.assertTrue(w._edit_saving)
            for name, attempt in (("pencereyi kapat", None), ("sonraki", w.next_image), ("panel", w._edit_request_close)):
                with self.subTest(attempt=name):
                    w._flash("başka bir bildirim")
                    if attempt is None:
                        event = QCloseEvent()
                        w.closeEvent(event)
                        self.assertFalse(event.isAccepted(), "kayıt sürerken pencere kapanmaz")
                    else:
                        attempt()
                    self.assertEqual(w._toast.text(), w.t("edit_saving"), "neden olmadığı söylenir")
                    self.assertTrue(w._edit_on)
                    self.assertEqual(w.current_file().name, "a.jpg")
            gate.set()
            self.assertTrue(wait(lambda: not w._edit_on, 10))
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            QCoreApplication.processEvents()
        self.assertTrue(w.isVisible(), "kayıt bitince pencere kendiliğinden kapanmaz")
        self.assertEqual(w.current_file().name, "a.jpg", "bekleyen gezinme de yapılmaz")

    # ---------------------------------------------------------------- dışa aktarma girişi
    def test_export_is_blocked_while_edits_are_unsaved(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        (a,) = self._folder("a.jpg")
        self._begin(a)
        self.assertFalse(w._export_blocked_by_edit(), "değişiklik yokken dışa aktarılabilir")
        self._set("exposure", 12)
        self.assertTrue(w._export_blocked_by_edit())
        with mock.patch("app.ui.export_dialog.ExportDialog", side_effect=AssertionError("pencere açılmamalı")):
            w.export_current()
        self.assertEqual(w._toast.text(), w.t("export_edit_first"))
        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003 — QMenu.exec
                captured.append(self)

        with mock.patch.object(mw, "QMenu", Spy):
            w.show_photo_menu(w.mapToGlobal(w.rect().center()))
            w.show_settings_menu()
        for menu in captured:
            row = next(act for act in menu.actions() if act.text() == w.t("export"))
            self.assertFalse(row.isEnabled(), "kaydedilmemiş düzenleme varken Dışa Aktar kapalı")
            self.assertEqual(row.toolTip(), w.t("export_edit_first"))
            self.assertTrue(menu.toolTipsVisible())


if __name__ == "__main__":
    unittest.main()
