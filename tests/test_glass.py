"""Cam görünümü (Ayarlar > Genel > Tema > "Cam görünümü"; app/ui/glass.py, theme.glass_tokens/glass_stylesheet).

Denetlenenler:
* Kapalıyken eski görünüm birebir: stil sayfası aynı metin, kapsül QFrame ile aynı pikseller, hiçbir hesap yok.
* Ayar varsayılan açık, kaydedilir, Ayarlar penceresinden değişir (TR/EN metinleri var).
* Bulanıklık görüntü/görünüm başına BİR kez hesaplanır; boyama hiçbir zaman hesap başlatmaz.
* Boyutlandırma birleştirilir (sürerken hesap yok, durulunca bir kez); elle boyutlandırma/sürükleme sırasında ertelenir.
* Kontrast: camın her pikseli, paletin yazı renkleriyle her fotoğrafta 4,5:1 (renk küpü taraması, karışımlar, kart ve
  düğme örtüleri, video üstündeki düz dolgu); gerçek katmanın pikselleri de sınır içinde.
* Video oynarken cam o bölgede düz dolguya döner (kare kare iş yok).
* Boyama süresi: hazır katmanla bir cam yüzey birkaç milisaniyenin altında.

Çalıştırma (proje kökünden):  python -m unittest tests.test_glass -v
Ekran açmaz (offscreen) ve kullanıcının gerçek ayarlarına dokunmaz (geçici INI).
"""

from __future__ import annotations

import os
import pathlib
import re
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

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QPoint, QSettings, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPixmap, QRadialGradient  # noqa: E402
from PyQt6.QtWidgets import QApplication, QFrame  # noqa: E402

from app.resources import theme  # noqa: E402
from app.ui import glass  # noqa: E402

W709 = np.asarray(glass._W709)


def _lum(rgb) -> np.ndarray:
    """sRGB (0..1) → göreli parlaklık (tam formül)."""
    return (glass._to_linear(np.clip(rgb, 0.0, 1.0)) * W709).sum(axis=-1)


def _ratio(la, lb) -> np.ndarray:
    hi, lo = np.maximum(la, lb), np.minimum(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _rgba(text: str) -> tuple[np.ndarray, float]:
    m = re.fullmatch(r"rgba\(\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)\s*\)", text.strip())
    assert m, text
    return np.asarray([float(m.group(i)) / 255.0 for i in (1, 2, 3)]), float(m.group(4))


def _cube(n: int = 17) -> np.ndarray:
    ax = np.linspace(0.0, 1.0, n)
    return np.stack(np.meshgrid(ax, ax, ax, indexing="ij"), axis=-1).reshape(-1, 3)


def _toned(cube: np.ndarray, tokens: dict) -> np.ndarray:
    out = glass.tone_rgb(
        cube, saturation=tokens["saturation"], tint=tokens["tint"], tint_amount=tokens["tint_amount"],
        lift=tokens["lift"], lum_max=tokens["lum_max"], lum_min=tokens["lum_min"],
    )
    return np.round(np.asarray(out, dtype=np.float64) * 255.0) / 255.0  # 8 bitlik katman


class GlassTokensTest(unittest.TestCase):
    """Pencere açmadan: stil sayfası ve kontrast."""

    CASES = [(t, a) for t in ("dark", "light") for a in theme.ACCENTS]

    def test_default_is_on(self) -> None:
        self.assertIs(theme.GLASS_DEFAULT, True)

    def test_off_stylesheet_is_exactly_the_old_one(self) -> None:
        for name, accent in self.CASES:
            base = theme._base_stylesheet(name, accent)
            self.assertEqual(theme.build_stylesheet(name, accent), base, (name, accent))
            self.assertEqual(theme.build_stylesheet(name, accent, glass=False), base, (name, accent))
            on = theme.build_stylesheet(name, accent, glass=True)
            self.assertTrue(on.startswith(base), "cam kuralları yalnızca sona eklenir")
            self.assertGreater(len(on), len(base))

    def test_glass_rules_keep_shapes_and_close_hover(self) -> None:
        """Ekler yalnızca zemin/kenar rengi değiştirir: köşe yarıçapı, dolgu, boyut kuralları ve kapat düğmesinin
        kırmızısı aynı kalır."""
        for name, accent in self.CASES:
            extra = theme.glass_stylesheet(name, accent)
            self.assertNotIn("border-radius", extra.replace("/* ---- cam görünümü ---- */", ""))
            self.assertNotRegex(extra, r"\b(min-|max-)?(width|height)\s*:")
            self.assertNotIn("padding", extra)
            self.assertRegex(extra, r"QPushButton#closeBtn:hover, QPushButton#detailsClose:hover \{\s*background: #ef4444;")

    def test_glass_pixels_keep_text_contrast_for_any_photo(self) -> None:
        """Camın her rengi (fotoğraf ne olursa olsun): paletin bütün yazı renkleri 4,5:1."""
        cube = _cube(17)
        for name, accent in self.CASES:
            p, tokens = theme.palette(name, accent), theme.glass_tokens(name, accent)
            lum = _lum(_toned(cube, tokens))
            for ink in theme.GLASS_INKS:
                worst = float(_ratio(theme.luminance(p[ink]), lum).min())
                self.assertGreaterEqual(worst, 4.5, f"{name}/{accent}: {ink} {worst:.2f}")

    def test_mixed_glass_pixels_keep_contrast(self) -> None:
        """Büyütme/kenar yumuşatma iki cam rengini karıştırır: en zor iki rengin ortası da 4,5:1 (açık temada sRGB
        karışımı parlaklığı düşürür; GLASS_SAFETY_LIGHT bunu karşılar)."""
        cube = _cube(13)
        for name, accent in self.CASES:
            p, tokens = theme.palette(name, accent), theme.glass_tokens(name, accent)
            toned = _toned(cube, tokens)
            lum = _lum(toned)
            # sınıra en yakın renkler (en zor olanlar) birbirleriyle yarı yarıya karışır
            edge = toned[np.argsort(-lum if tokens["is_dark"] else lum)[:400]]
            mids = ((edge[:, None, :] + edge[None, :, :]) / 2.0).reshape(-1, 3)
            mlum = _lum(mids)
            for ink in theme.GLASS_INKS:
                worst = float(_ratio(theme.luminance(p[ink]), mlum).min())
                self.assertGreaterEqual(worst, 4.5, f"{name}/{accent}: {ink} {worst:.2f}")

    def test_veils_on_glass_keep_contrast(self) -> None:
        """Ayrıntı kartları (başlık vurgu, anahtar soluk, değer yazı rengi) ve kabarık/basılı düğmeler (simge ve yazı
        renkleri) camın en zor renginde de okunur."""
        cube = _cube(11)
        button_inks = ("text", "ink", "ink2")
        veils = {
            "card": theme.GLASS_INKS,
            "btn_top": button_inks, "btn_bottom": button_inks,
            "btn_hover_top": button_inks, "btn_hover_bottom": button_inks,
            "btn_press_top": button_inks, "btn_press_bottom": button_inks,
            "sys_hover_top": button_inks, "sys_hover_bottom": button_inks,
        }
        for name, accent in self.CASES:
            p, tokens = theme.palette(name, accent), theme.glass_tokens(name, accent)
            toned = _toned(cube, tokens)
            for veil, inks in veils.items():
                color, alpha = _rgba(tokens[veil])
                lum = _lum(toned * (1.0 - alpha) + color * alpha)
                for ink in inks:
                    worst = float(_ratio(theme.luminance(p[ink]), lum).min())
                    self.assertGreaterEqual(worst, 4.5, f"{name}/{accent}: {veil} {ink} {worst:.2f}")

    def test_card_veil_never_lowers_contrast(self) -> None:
        """Kart örtüsü yazının tersi yönde: koyu temada koyulaştırır, açık temada açar."""
        for name in ("dark", "light"):
            color, _alpha = _rgba(theme.glass_tokens(name)["card"])
            if name == "dark":
                self.assertEqual(color.max(), 0.0)
            else:
                self.assertEqual(color.min(), 1.0)

    def test_flat_fill_over_video_keeps_contrast(self) -> None:
        """Video oynarken/boş ekranda cam düz yarı saydam dolgudur: altında bembeyaz ya da simsiyah kare olsa da 4,5:1."""
        for name, accent in self.CASES:
            p, tokens = theme.palette(name, accent), theme.glass_tokens(name, accent)
            r, g, b, a = tokens["fallback"]
            fill = np.asarray((r, g, b)) / 255.0
            alpha = a / 255.0
            for under in (np.zeros(3), np.ones(3)):
                lum = float(_lum(fill * alpha + under * (1.0 - alpha)))
                for ink in theme.GLASS_INKS:
                    ratio = float(_ratio(theme.luminance(p[ink]), lum))
                    self.assertGreaterEqual(ratio, 4.5, f"{name}/{accent}: {ink} {ratio:.2f}")

    def test_active_and_selected_buttons_stay_readable(self) -> None:
        """İçe göçük açık düğmeler: simge 3:1, yazı 4,5:1 (gradyanın iki ucunda); Sığdır/Doldur seçili dolgusu 4,5:1."""
        for name, accent in self.CASES:
            p, t = theme.palette(name, accent), theme.glass_tokens(name, accent)
            for stop in ("active_top", "active_bottom", "active_hover_top", "active_hover_bottom"):
                self.assertGreaterEqual(theme.contrast(t["active_ink"], t[stop]), 3.0, (name, accent, stop))
                self.assertGreaterEqual(theme.contrast(t["active_text"], t[stop]), 4.5, (name, accent, stop))
            for stop in ("fill_top", "fill_bottom", "fill_hover_top", "fill_hover_bottom"):
                self.assertGreaterEqual(theme.contrast(p["on_fill"], t[stop]), 4.5, (name, accent, stop))
            self.assertEqual(t["active_ink"].lower(), p["active_ink"].lower(), "açık simgenin rengi iki görünümde aynı")

    def test_tone_is_bounded_and_blur_is_stable(self) -> None:
        tokens = theme.glass_tokens("dark", "red")
        white = glass.tone_rgb(np.ones((1, 3)), saturation=1.5, tint="#161616", tint_amount=0.1, lift=0.1,
                               lum_max=tokens["lum_max"], lum_min=0.0)
        self.assertLessEqual(float(_lum(white)[0]), tokens["lum_max"] * 1.02)
        flat = np.full((20, 30, 4), 0.5, dtype=np.float32)
        self.assertTrue(np.allclose(glass.box_blur(flat, 4), 0.5, atol=1e-5), "düz renk bulanıklıkta değişmez")
        spot = np.zeros((41, 41, 4), dtype=np.float32)
        spot[20, 20] = 1.0
        out = glass.box_blur(spot, 3)
        self.assertAlmostEqual(float(out[..., 0].sum()), 1.0, places=3)
        self.assertEqual(np.unravel_index(int(out[..., 0].argmax()), out.shape[:2]), (20, 20))

    def test_layer_size_is_capped(self) -> None:
        self.assertEqual(glass.layer_scale(1000, 700), glass.SCALE)
        for w, h in ((2560, 1440), (3840, 2160), (7680, 4320)):
            s = glass.layer_scale(w, h)
            self.assertLessEqual(max(w, h) / s, glass.LAYER_MAX)

    def test_locales(self) -> None:
        from app.resources.locales import LOCALES

        self.assertEqual(LOCALES["tr"]["glass_look"], "Cam Görünümü")
        self.assertEqual(LOCALES["en"]["glass_look"], "Glass Look")
        for lang in ("tr", "en"):
            self.assertTrue(LOCALES[lang]["glass_look_desc"].strip())


def _photo(w: int, h: int, seed: int = 0) -> QPixmap:
    """Renkli sentetik fotoğraf (doygun, parlak ve karanlık bölgeler)."""
    img = QImage(w, h, QImage.Format.Format_RGB32)
    p = QPainter(img)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0.0, QColor("#ffffff" if seed % 2 == 0 else "#12c2e9"))
    g.setColorAt(0.5, QColor("#ff00ff"))
    g.setColorAt(1.0, QColor("#ffff00"))
    p.fillRect(img.rect(), g)
    r = QRadialGradient(w * 0.3, h * 0.4, h * 0.35)
    r.setColorAt(0.0, QColor(0, 255, 0))
    r.setColorAt(1.0, QColor(0, 255, 0, 0))
    p.fillRect(img.rect(), r)
    p.fillRect(int(w * 0.6), int(h * 0.1), int(w * 0.2), int(h * 0.8), QColor("#000000" if seed % 2 == 0 else "#ffffff"))
    p.end()
    return QPixmap.fromImage(img)


def _pump(ms: int = 0) -> None:
    end = time.monotonic() + ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if time.monotonic() >= end:
            break
        time.sleep(0.005)


class GlassWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()
        cls.win.resize(1000, 700)
        cls.win.show()
        _pump(50)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.glass_backdrop.wait_idle(3000)
        cls.win.hide()
        cls.win.deleteLater()
        _pump(50)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        w = self.win
        if not w.glass_look():
            w.set_glass_look(True)
        self.show_photo(_photo(1800, 1200))

    def show_photo(self, pix: QPixmap) -> None:
        w = self.win
        w.stage.stack.setCurrentWidget(w.canvas)
        w.canvas.set_pixmap(pix)
        self.assertTrue(w.glass_backdrop.wait_idle(3000))
        _pump(20)

    @property
    def bd(self) -> glass.GlassBackdrop:
        return self.win.glass_backdrop

    # -- ayar
    def test_setting_defaults_on_persists_and_off_restores_old_look(self) -> None:
        w = self.win
        self.assertTrue(w.glass_look(), "varsayılan açık")
        self.assertTrue(self.bd.enabled)
        self.assertTrue(self.bd.has_ambient() and self.bd.has_layer())
        w.set_glass_look(False)
        try:
            self.assertFalse(w.settings.value("glass_look", True, type=bool))
            self.assertFalse(w._setting_bool("glass_look", True), "kaydedildi")
            self.assertFalse(self.bd.enabled)
            self.assertFalse(self.bd.has_layer() or self.bd.has_ambient(), "katmanlar bırakılır")
            resolved = w._resolved_theme()
            self.assertEqual(w.styleSheet(), theme._base_stylesheet(resolved, w.accent), "eski stil sayfası birebir")
            self.assertTrue(w.details.autoFillBackground(), "ayrıntı paneli eski düz zeminine döner")
            # kapalıyken görüntü/boyut değişince hiçbir iş yapılmaz
            before = (self.bd.computes, self.bd.source_jobs, self.bd.layer_jobs)
            w.canvas.set_pixmap(_photo(900, 600, seed=3))
            w.resize(1040, 720)
            _pump(glass.SETTLE_MS * 2)
            self.assertEqual((self.bd.computes, self.bd.source_jobs, self.bd.layer_jobs), before)
            self.assertFalse(self.bd.is_busy())
        finally:
            w.set_glass_look(True)
            w.resize(1000, 700)
        self.assertTrue(w.settings.value("glass_look", False, type=bool))
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertTrue(self.bd.has_layer())

    def test_off_capsule_paints_exactly_like_a_plain_frame(self) -> None:
        w = self.win
        frames = []
        for cls in (glass.GlassFrame, QFrame):
            f = cls(w.container)
            f.setObjectName("navBar")
            f.setProperty("role", "glass")
            f.setGeometry(400, 300, 140, 36)
            f.show()
            frames.append(f)
        try:
            w.set_glass_look(False)
            _pump(10)
            a, b = (f.grab().toImage() for f in frames)
            self.assertEqual(a, b, "kapalıyken cam kapsül = QFrame")
            w.set_glass_look(True)
            self.bd.wait_idle(3000)
            _pump(10)
            a, b = (f.grab().toImage() for f in frames)
            self.assertNotEqual(a, b, "açıkken cam çizilir")
        finally:
            for f in frames:
                f.hide()
                f.deleteLater()
            w.set_glass_look(True)
            _pump(10)

    def test_settings_dialog_checkbox(self) -> None:
        from app.ui.settings_dialog import SettingsDialog

        w = self.win
        dlg = SettingsDialog(w)
        try:
            self.assertEqual(dlg.chk_glass.objectName(), "card_checkbox")
            self.assertTrue(dlg.chk_glass.isChecked())
            self.assertEqual(dlg.chk_glass.text(), w.t("glass_look"))
            dlg.show()
            dlg._switch_tab(dlg.PAGE_APPEARANCE)
            _pump(30)
            # 1.3: Görünüm sayfasında tema satırının hemen altındaki satır, açıklamasıyla (aynı kartta)
            chk, combo = dlg.chk_glass, dlg.combo_theme
            top = lambda wdg: wdg.mapTo(dlg, wdg.rect().topLeft()).y()  # noqa: E731
            self.assertGreater(top(chk), top(combo) + combo.height())
            self.assertIs(chk.parentWidget().parentWidget(), combo.parentWidget().parentWidget(), "aynı kart")
            self.assertEqual(chk.parentWidget().lbl_sub.text(), w.t("glass_look_desc"))
            dlg.chk_glass.setChecked(False)
            self.assertFalse(w.glass_look())
            self.assertFalse(w.settings.value("glass_look", True, type=bool))
            dlg.chk_glass.setChecked(True)
            self.assertTrue(w.glass_look())
        finally:
            dlg.deleteLater()
            _pump(10)
        self.bd.wait_idle(3000)

    # -- bir kez hesap
    def test_blur_is_computed_once_per_image_not_per_paint(self) -> None:
        w = self.win
        computes, sources, layers = self.bd.computes, self.bd.source_jobs, self.bd.layer_jobs
        for _ in range(25):
            for widget in (w.container, w.nav_bar, w.brand_bar, w.file_chip, w.details, w.bottom_dock, w.dock_wrap):
                widget.repaint()
            w._osd.host.repaint()
        _pump(glass.SETTLE_MS * 2)
        self.assertEqual((self.bd.computes, self.bd.source_jobs, self.bd.layer_jobs), (computes, sources, layers),
                         "boyama hesap başlatmaz")
        # yeni görüntü: bir küçük kopya + bir katman
        self.show_photo(_photo(1600, 1000, seed=1))
        self.assertEqual(self.bd.source_jobs, sources + 1)
        self.assertEqual(self.bd.computes, computes + 1)
        # aynı görüntü yeniden bildirilirse iş yok
        w.canvas.image_changed.emit()
        _pump(glass.SETTLE_MS * 2)
        self.assertEqual(self.bd.source_jobs, sources + 1)

    def test_zoom_burst_is_coalesced(self) -> None:
        w = self.win
        computes = self.bd.computes
        for _ in range(8):
            w.canvas.zoom_by(1.1)
            _pump(5)
        self.assertEqual(self.bd.computes, computes, "yakınlaştırma sürerken hesap yok")
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertEqual(self.bd.computes, computes + 1, "durulunca bir kez")
        w.canvas.fit_in_window()
        self.bd.wait_idle(3000)

    def test_resize_is_debounced(self) -> None:
        w = self.win
        computes = self.bd.computes
        layer_before = self.bd.layer()
        for i in range(12):
            w.resize(1000 + 13 * i, 700 + 7 * i)
            _pump(int(glass.SETTLE_MS * 0.4))
            self.assertEqual(self.bd.computes, computes, f"boyutlandırma sürerken hesap yok ({i})")
            self.assertIs(self.bd.layer(), layer_before, "eski katman esnetilir")
        self.assertTrue(self.bd.is_pending())
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertEqual(self.bd.computes, computes + 1, "boyut durulunca bir kez")
        w.resize(1000, 700)
        self.bd.wait_idle(3000)

    def test_manual_resize_and_move_defer_the_blur(self) -> None:
        w = self.win
        for flag, value in (("_resize_edge", Qt.Edge.RightEdge), ("_move_origin", QPoint(10, 10))):
            computes = self.bd.computes
            setattr(w, flag, value)
            try:
                self.bd.schedule()
                _pump(glass.SETTLE_MS * 3)
                self.assertEqual(self.bd.computes, computes, f"{flag}: sürerken hesap yok")
                self.assertTrue(self.bd.is_pending(), f"{flag}: bitince yapılmak üzere bekler")
            finally:
                setattr(w, flag, None)
            self.assertTrue(self.bd.wait_idle(3000))
            self.assertEqual(self.bd.computes, computes + 1, f"{flag}: bitince bir kez")

    def test_window_move_needs_no_blur(self) -> None:
        """Katman pencereye göredir: pencere taşınınca hiçbir şey hesaplanmaz."""
        w = self.win
        computes = self.bd.computes
        w.move(w.x() + 40, w.y() + 20)
        _pump(glass.SETTLE_MS * 2)
        self.bd.wait_idle(3000)
        self.assertEqual(self.bd.computes, computes)

    def test_new_photo_fades_in_without_extra_work(self) -> None:
        """Fotoğraf değişince yeni zemin eskisinin üstünde kısa sürede belirir (sıçrama yok); geçiş yalnızca hazır iki
        katmanı karıştırarak boyar: ek hesap yok."""
        w = self.win
        w.canvas.set_pixmap(_photo(1500, 1000, seed=1))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and self.bd._prev_glass is None:
            _pump(5)
        self.assertIsNotNone(self.bd._prev_glass, "eski cam geçiş boyunca altta kalır")
        self.assertIsNotNone(self.bd._prev_ambient, "eski zemin de")
        computes, layers = self.bd.computes, self.bd.layer_jobs
        self.assertLess(self.bd._fade, 1.0)
        for _ in range(5):
            w.container.repaint()
            w.nav_bar.repaint()
            _pump(10)
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertIsNone(self.bd._prev_ambient)
        self.assertIsNone(self.bd._prev_glass)
        self.assertEqual(self.bd._fade, 1.0)
        self.assertEqual((self.bd.computes, self.bd.layer_jobs), (computes, layers), "geçiş hesap yapmaz")

    def test_theme_change_retones_immediately(self) -> None:
        """Tema/vurgu değişince eski tonlu katman tek kare bile kalmaz (açık temada koyu cam okunmazdı)."""
        w = self.win
        accent = w.accent
        w.set_theme("dark")
        self.bd.wait_idle(3000)
        try:
            for name in ("light", "dark"):
                computes = self.bd.computes
                w.set_theme(name)
                self.assertEqual(self.bd.computes, computes + 1, f"{name}: hemen yeniden tonlanır")
                self.assertIsNone(self.bd._prev_glass, "tema değişiminde karışım yok")
                tokens = theme.glass_tokens(name, w.accent)
                px = self.bd.layer().pixelColor(2, 2)
                lum = float(_lum(np.asarray([[px.redF(), px.greenF(), px.blueF()]]))[0])
                if name == "dark":
                    self.assertLessEqual(lum, tokens["lum_max"] * 1.03)
                else:
                    self.assertGreaterEqual(lum, tokens["lum_min"] * 0.99)
            computes = self.bd.computes
            w.set_accent("red" if accent != "red" else "blue")
            self.assertEqual(self.bd.computes, computes + 1, "vurgu değişince de hemen")
        finally:
            w.set_theme("dark")
            w.set_accent(accent)
            self.bd.wait_idle(3000)

    # -- kontrast (gerçek katman)
    def test_real_layer_pixels_respect_the_contrast_bounds(self) -> None:
        w = self.win
        try:
            for name in ("dark", "light"):
                w.set_theme(name)
                self.bd.wait_idle(3000)
                self.show_photo(_photo(1700, 1100, seed=0 if name == "dark" else 1))
                tokens = theme.glass_tokens(name, w.accent)
                for layer in (self.bd.layer(),):
                    img = layer.convertToFormat(QImage.Format.Format_RGBA8888)
                    ptr = img.constBits()
                    ptr.setsize(img.sizeInBytes())
                    arr = np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine())
                    arr = arr[:, : img.width() * 4].reshape(img.height(), img.width(), 4)
                    opaque = arr[..., 3] == 255
                    self.assertTrue(opaque.any())
                    lum = _lum(arr[..., :3][opaque] / 255.0)
                    if tokens["is_dark"]:
                        self.assertLessEqual(float(lum.max()), tokens["lum_max"] * 1.03, name)
                    else:
                        self.assertGreaterEqual(float(lum.min()), tokens["lum_min"] * 0.99, name)
        finally:
            w.set_theme("dark")
            self.bd.wait_idle(3000)

    # -- video
    def test_video_area_falls_back_to_the_flat_fill(self) -> None:
        w = self.win
        player = w.player.widget
        w.stage.stack.setCurrentWidget(player)
        try:
            self.assertTrue(self.bd.wait_idle(3000))
            layer = self.bd.layer()
            self.assertIsNotNone(layer, "ortam (pencere zemini) aynı kalır")
            center = player.mapTo(w.container, player.rect().center())
            scale = glass.layer_scale(w.container.width(), w.container.height())
            px = layer.pixelColor(int(center.x() / scale), int(center.y() / scale))
            self.assertEqual(px.alpha(), 0, "video yüzeyi katmanda saydam: düz dolgu görünür")
            corner = layer.pixelColor(2, 2)
            self.assertEqual(corner.alpha(), 255, "videonun dışı yine fotoğrafın bulanık hâli")
            jobs = self.bd.layer_jobs
            for _ in range(20):  # video kareleri: hiçbir şey hesaplanmaz
                player.update()
                w._osd.host.repaint()
                _pump(5)
            self.assertEqual(self.bd.layer_jobs, jobs)
        finally:
            w.stage.stack.setCurrentWidget(w.canvas)
            self.bd.wait_idle(3000)

    def test_fullscreen_glass_floats_over_the_photo(self) -> None:
        """Tam ekranda kapsüller ayrı şeffaf pencerelerde fotoğrafın üstünde: pencere zemini (ortam) yok, cam katmanı
        fotoğraftan; çıkınca ortam geri gelir."""
        w = self.win
        w.showFullScreen()
        try:
            _pump(100)
            self.assertTrue(self.bd.wait_idle(3000))
            self.assertTrue(w.isFullScreen())
            self.assertFalse(self.bd.has_ambient(), "tam ekranda pencere zemini siyah kalır")
            self.assertTrue(self.bd.has_layer())
            self.assertIsNot(w.brand_bar.window(), w, "kapsül üst pencerede")
            self.assertTrue(glass.glass_active(w.brand_bar), "üst penceredeki kapsül ana pencerenin camını bulur")
            self.assertFalse(w.brand_bar.grab().toImage().isNull())
        finally:
            w.showNormal()
            _pump(100)
            self.bd.wait_idle(3000)
        self.assertTrue(self.bd.has_ambient(), "pencere modunda ortam geri gelir")

    def test_empty_state_uses_the_flat_fill(self) -> None:
        w = self.win
        w.canvas.clear_image()
        w.stage.stack.setCurrentWidget(w.empty)
        try:
            self.assertTrue(self.bd.wait_idle(3000))
            self.assertFalse(self.bd.has_layer())
            self.assertFalse(self.bd.has_ambient())
            img = w.nav_bar.grab().toImage()
            self.assertFalse(img.isNull())
        finally:
            self.show_photo(_photo(1800, 1200))

    # -- süre
    def test_paint_budget_with_the_cached_layer(self) -> None:
        w = self.win
        self.assertTrue(self.bd.has_layer())
        budgets = ((w.nav_bar, 4.0), (w.brand_bar, 4.0), (w.bottom_dock, 6.0), (w.details, 8.0))
        for widget, budget in budgets:
            target = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
            widget.render(target, QPoint(0, 0))  # ısınma
            runs = 15
            t0 = time.perf_counter()
            for _ in range(runs):
                target.fill(0)
                widget.render(target, QPoint(0, 0))
            ms = (time.perf_counter() - t0) / runs * 1000.0
            self.assertLess(ms, budget, f"{widget.objectName()}: {ms:.2f} ms")

    def test_layer_compute_is_small_and_off_the_ui_thread(self) -> None:
        """Katman küçük (uzun kenar <= LAYER_MAX) ve arka planda hazırlanır; arayüz iş parçacığı yalnızca geometri
        toplar."""
        spec = self.bd._capture()
        self.assertLessEqual(max(spec["bw"], spec["bh"]), glass.LAYER_MAX)
        t0 = time.perf_counter()
        for _ in range(20):
            self.bd._capture()
        self.assertLess((time.perf_counter() - t0) / 20 * 1000.0, 2.0)
        jobs = self.bd.layer_jobs
        self.bd.recompute()
        self.assertTrue(self.bd.is_busy(), "hesap arka planda sürüyor")
        self.assertEqual(self.bd.layer_jobs, jobs + 1)
        self.assertTrue(self.bd.wait_idle(3000))
        self.bd.recompute(sync=True)
        self.assertLess(self.bd.last_compute_ms, 200.0)

    # -- inceleme düzeltmeleri
    def test_old_photo_blur_never_lands_under_the_new_one(self) -> None:
        """Yeni görüntü gelince eski görüntünün uçuştaki katman işi geçersizdir; küçük kopya gelmeden katman
        hesaplanmaz (eski küçük kopya yeni görünüme eşlenmez). Fotoğraf başına tam bir küçük kopya, bir katman."""
        w = self.win
        w.canvas.set_pixmap(_photo(1500, 1000, seed=1))
        self.assertTrue(self.bd.wait_idle(3000))
        self.bd.recompute()  # A için katman işi uçuşta
        stale_gen = self.bd._layer_gen
        self.assertTrue(self.bd._layer_pending)
        sources, layers, computes = self.bd.source_jobs, self.bd.layer_jobs, self.bd.computes
        w.canvas.set_pixmap(_photo(1500, 1000, seed=2))  # B
        self.assertNotEqual(self.bd._layer_gen, stale_gen, "A'nın sonucu B'nin altına düşmez")
        self.assertFalse(self.bd._layer_pending)
        self.bd.recompute(sync=True)  # küçük kopya yokken: eski kopyayla hesap yapılmaz
        self.bd._on_settled()  # durulma: yalnızca küçük kopya işi başlar
        self.assertEqual(self.bd.layer_jobs, layers)
        self.bd._on_settled()  # küçük kopya uçuşta: yine katman yok
        self.assertEqual(self.bd.layer_jobs, layers)
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertEqual(self.bd.source_jobs, sources + 1)
        self.assertEqual(self.bd.layer_jobs, layers + 1)
        self.assertEqual(self.bd.computes, computes + 1, "B için tam bir katman")
        self.assertEqual(self.bd._source_key, w.canvas.pixmap_item.pixmap().cacheKey())

    def _screen_pixels(self, points) -> list[tuple[int, int, int]]:
        """Pencerenin GERÇEK arka belleğindeki pikseller (grab() her şeyi sıfırdan çizer, kısmi boyama hatasını gizler)."""
        img = self.app.primaryScreen().grabWindow(int(self.win.winId())).toImage()
        return [img.pixelColor(x, y).getRgb()[:3] for x, y in points]

    def test_stage_ground_does_not_depend_on_the_previous_photo(self) -> None:
        """Hata (1.0.18, yeniden üretildi): sahne saydamdır, boşluklarında (dar fotoğrafın iki yanı) pencere zeminindeki
        bulanık "ortam" katmanı görünür; katman yenilenince sahne bölgesi yeniden boyanmıyordu ve ÖNCEKİ fotoğrafın
        rengi kalıyordu (aynı fotoğraf soldan ve sağdan gelince farklı zeminle görünüyordu).

        1.1: boşluklar O ANKİ fotoğrafın bulanığıyla dolar (düz siyah/beyaz şerit yok). Pencerenin gerçek arka belleği
        sıfırdan çizimle aynıdır ve önceki fotoğraftan bağımsızdır."""
        w = self.win

        def flat(color: str) -> QPixmap:
            img = QImage(500, 1800, QImage.Format.Format_RGB32)
            img.fill(QColor(color))
            return QPixmap.fromImage(img)

        a = flat("#2060c0")
        so = w.stage.mapTo(w, QPoint(0, 0))
        y = so.y() + w.stage.height() // 2
        points = [(so.x() + 30, y), (so.x() + w.stage.width() - 30, y)]  # fotoğrafın solunda ve sağında sahne

        def near(p, q) -> bool:
            return all(abs(x - z) <= 2 for x, z in zip(p, q))

        seen = []
        for previous in ("#00ff00", "#ff0000", "#f0f0f0"):
            self.show_photo(flat(previous))
            _pump(260)  # ortam geçişi bitsin: eski zemin belleğe yazılmış olsun
            self.show_photo(a)
            _pump(260)
            screen = self._screen_pixels(points)
            fresh = [w.grab().toImage().pixelColor(*pt).getRgb()[:3] for pt in points]
            for got, want in zip(screen, fresh):
                self.assertTrue(near(got, want), f"arka bellek eski zemini tutuyor: {got} != {want} (önceki {previous})")
            seen.append(screen)
        for pixels in seen[1:]:
            for got, want in zip(pixels, seen[0]):
                self.assertTrue(near(got, want), f"zemin önceki fotoğrafa bağlı: {seen}")
        r, g, b = seen[0][0]
        self.assertGreater(b, r + 12, f"boşluk fotoğrafın (mavi) bulanığıyla dolmalı, düz gri/siyah değil: {seen[0]}")
        stage = QColor(theme.palette(w._resolved_theme(), w.accent)["stage"]).getRgb()[:3]
        self.assertFalse(near(seen[0][0], stage), "düz sahne rengi değil")

    def test_fast_browsing_does_no_glass_work(self) -> None:
        """Tuşa basılı tutarak gezinme: her görüntüde iş kuyruğa girmez (tam boy görüntüler bekletilmez); durulunca
        yalnızca SONUNCU için bir küçük kopya ve bir katman."""
        w = self.win
        sources, layers = self.bd.source_jobs, self.bd.layer_jobs
        photos = [_photo(1200 + i, 800, seed=i) for i in range(12)]
        for pix in photos:
            w.canvas.set_pixmap(pix)
            _pump(glass.SETTLE_MS // 5)
        self.assertEqual((self.bd.source_jobs, self.bd.layer_jobs), (sources, layers), "gezinirken iş yok")
        self.assertTrue(self.bd.wait_idle(3000))
        self.assertEqual((self.bd.source_jobs, self.bd.layer_jobs), (sources + 1, layers + 1))
        self.assertEqual(self.bd._source_key, photos[-1].cacheKey())

    def test_gif_of_the_same_size_refreshes_the_blur(self) -> None:
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow yok")
        w = self.win
        paths = []
        for i, color in enumerate(((220, 30, 30), (30, 60, 220))):
            frames = [Image.new("RGB", (320, 200), color), Image.new("RGB", (320, 200), tuple(c // 2 for c in color))]
            path = pathlib.Path(self._tmp.name) / f"anim{i}.gif"
            frames[0].save(path, save_all=True, append_images=frames[1:], duration=400, loop=0)
            paths.append(path)
        emitted = []

        def on_changed() -> None:
            emitted.append(1)

        w.canvas.image_changed.connect(on_changed)
        try:
            for path in paths:
                before = len(emitted)
                w.canvas.set_gif(str(path))
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and len(emitted) == before:
                    _pump(10)
                self.assertGreater(len(emitted), before, f"{path.name}: ilk kare görüntü değişikliği bildirir")
                self.assertTrue(self.bd.wait_idle(3000))
            key = self.bd._source_key
            frames_seen = len(emitted)
            _pump(900)  # sonraki kareler: bildirim yok, iş yok
            self.assertEqual(len(emitted), frames_seen)
            self.assertEqual(self.bd._source_key, key)
        finally:
            w.canvas.image_changed.disconnect(on_changed)
            w.canvas.stop_gif()
            # QMovie dosyayı açık tutar: ertelenmiş silmeler şimdi işlensin (geçici klasör silinebilsin)
            from PyQt6.QtCore import QEvent

            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            self.show_photo(_photo(1800, 1200))

    def test_theme_change_survives_a_failing_recompute(self) -> None:
        w = self.win
        original = glass.compute_layers

        def boom(spec):
            raise RuntimeError("deneme")

        w.set_theme("dark")
        self.assertTrue(self.bd.wait_idle(3000))
        finished = []
        real_retranslate = w.retranslate_ui
        w.retranslate_ui = lambda: (finished.append(1), real_retranslate())  # apply_theme'den sonraki adım
        glass.compute_layers = boom
        try:
            w.set_theme("light")
            self.assertEqual(finished, [1], "tema değişimi yarım kalmaz")
            self.assertIsNone(self.bd.layer(), "hata: cam düz dolguya döner")
            self.assertEqual(self.bd._theme, "light")
            self.assertFalse(self.bd.is_busy())
        finally:
            glass.compute_layers = original
            del w.retranslate_ui
            w.set_theme("dark")
            self.bd.recompute(sync=True)
        self.assertIsNotNone(self.bd.layer())

    def test_luts_are_built_safely_from_many_threads(self) -> None:
        import threading

        saved = dict(glass._LUTS)
        glass._LUTS.clear()
        results, errors = [], []

        def work():
            try:
                lin, srgb = glass._luts()
                results.append((len(lin), len(srgb)))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        try:
            threads = [threading.Thread(target=work) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(errors, [])
            self.assertEqual(results, [(glass._LUT_LIN_N, glass._LUT_SRGB_N)] * 8)
        finally:
            glass._LUTS.clear()
            glass._LUTS.update(saved)

    def test_layer_maps_back_without_rounding_drift(self) -> None:
        """Katman mantıksal boyla (bw/k) ölçeklenir, pencere boyuna esnetilmez: ceil(cw*k) yuvarlaması katmandaki bir
        kenarı (ör. temizlenen video dikdörtgeni) pencerede kaydırmaz."""
        from PyQt6.QtCore import QPointF, QRectF

        w = self.win
        checked = 0
        try:
            for width in (1017, 1021, 1145):
                w.resize(width, 701)
                _pump(20)
                self.assertTrue(self.bd.wait_idle(3000))
                spec = self.bd._capture()
                cw, ch = w.container.width(), w.container.height()
                bw, bh, k = spec["bw"], spec["bh"], spec["k"]
                if abs(bw - cw * k) < 0.2:
                    continue  # bu boyda yuvarlama yok
                edge_layer = int((cw - 24) * k)  # katmanda tam piksel sınırı
                x0 = edge_layer / k  # pencerede olması gereken yer
                stretched = edge_layer * cw / float(bw)  # pencere boyuna esnetilseydi
                self.assertGreater(abs(stretched - x0), 1.5, "ön koşul: esnetme burada belirgin kayardı")
                layer = QImage(bw, bh, QImage.Format.Format_ARGB32_Premultiplied)
                layer.fill(QColor("#ffffff"))
                p = QPainter(layer)
                p.fillRect(QRectF(edge_layer, 0, bw - edge_layer, bh), QColor("#000000"))
                p.end()
                out = QImage(cw, ch, QImage.Format.Format_ARGB32_Premultiplied)
                out.fill(QColor("#808080"))
                p = QPainter(out)
                self.bd._draw_layer(p, layer, QPointF(0, 0), glass.layer_meta(spec))
                p.end()
                row = ch // 2
                crossing = next(x for x in range(cw) if out.pixelColor(x, row).red() < 128)
                self.assertLessEqual(abs(crossing - x0), 1.0, f"{width}: kenar {crossing}, beklenen {x0}")
                checked += 1
        finally:
            w.resize(1000, 700)
            _pump(20)
            self.assertTrue(self.bd.wait_idle(3000))
        self.assertGreater(checked, 0)

    def test_shutdown_stops_all_glass_work(self) -> None:
        bd = glass.GlassBackdrop(self.win)
        bd.configure(True, "dark", None)
        self.assertTrue(bd.wait_idle(3000))
        bd.shutdown()
        jobs = (bd.source_jobs, bd.layer_jobs, bd.computes)
        bd.schedule()
        bd.source_changed()
        bd.recompute()
        bd.configure(True, "light", None)
        _pump(glass.SETTLE_MS * 2)
        self.assertFalse(bd.is_busy())
        self.assertEqual((bd.source_jobs, bd.layer_jobs, bd.computes), jobs)
        bd.deleteLater()

    def test_glass_edge_path_is_cached_per_shape(self) -> None:
        w = self.win
        glass._EDGE_CACHE.clear()
        w.nav_bar.repaint()
        built = glass.EDGE_STATS["built"]
        self.assertGreaterEqual(built, 1)
        for _ in range(10):
            w.nav_bar.repaint()
            w.brand_bar.repaint()
        self.assertLessEqual(glass.EDGE_STATS["built"], built + 1, "aynı biçim için yol yeniden kurulmaz")


if __name__ == "__main__":
    unittest.main()
