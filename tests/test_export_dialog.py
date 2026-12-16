"""Dışa Aktar penceresi (1.2): seçenekler -> `ExportOptions`, tahmin satırı (gecikmeli, en yenisi kazanır), hedef
seçimi, kaynağın korunması, hatırlanan ayarlar; ana penceredeki giriş noktaları.

Dosya ve ileti pencereleri taklit edilir (kalıcı pencere testte koşuyu kilitler).

Çalıştırma (proje kökünden):  python -m unittest tests.test_export_dialog -v
"""

from __future__ import annotations

import os
import pathlib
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

from PIL import Image  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt, QThreadPool, pyqtSignal  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402

from app.core import export  # noqa: E402
from app.core.export import ExportOptions, ExportResult  # noqa: E402
from app.ui.message_box import MessageBox  # noqa: E402

MB = 1024 * 1024
_REAL_ESTIMATE = export.estimate  # testler `export.estimate`i taklitle değiştirir; gerçek olan burada saklanır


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


def wait(predicate, timeout=8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return bool(predicate())


def pump(ms: int) -> None:
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _flush_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


def _make_jpg(path: pathlib.Path, size=(400, 260)) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (70, 110, 160))
    for x in range(0, size[0], 20):
        img.paste((min(255, x), 90, 30), (x, 0, x + 9, size[1] // 2))
    img.save(path, quality=90)
    return path


class _FakeEstimate:
    """`export.estimate` yerine: çağrıları kaydeder, istenirse bekler, seçeneklere göre sahte sonuç döndürür."""

    def __init__(self, fits: bool = True) -> None:
        self.calls: list[ExportOptions] = []
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()
        self.fits = fits
        self.error: Exception | None = None

    def __call__(self, source, opts, image=None):
        self.calls.append(opts)
        self.started.set()
        self.gate.wait(10)
        if self.error is not None:
            raise self.error
        # boyut kaliteyle orantılı: hangi isteğin sonucu gösterildiği metinden anlaşılır
        return ExportResult(None, 2400, 1600, int(opts.quality * 0.1 * MB), opts.quality, self.fits)


class _DialogCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        cls._work = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls.app = QApplication.instance() or QApplication([])
        cls.work = pathlib.Path(cls._work.name)

    @classmethod
    def tearDownClass(cls) -> None:
        _flush_deletes()
        QThreadPool.globalInstance().waitForDone(10_000)
        cls._ini.cleanup()
        cls._work.cleanup()

    def setUp(self) -> None:
        self.addCleanup(MessageBox.set_test_hook, None)
        self.folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        self.source = _make_jpg(self.folder / "foto.jpg")
        self.settings = QSettings(str(self.folder / "ayar.ini"), QSettings.Format.IniFormat)
        self.fake = _FakeEstimate()
        patcher = mock.patch.object(export, "estimate", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.fake.gate.set)

    def _dialog(self, lang: str = "tr", source: pathlib.Path | None = None):
        from app.ui.export_dialog import ExportDialog

        dlg = ExportDialog(None, source or self.source, settings=self.settings, lang=lang)
        self.addCleanup(self._dispose, dlg)
        return dlg

    def _dispose(self, dlg) -> None:
        self.fake.gate.set()
        wait(lambda: not dlg._job_running, 12)
        dlg._busy = False
        dlg.done(0)
        dlg.deleteLater()
        _flush_deletes()

    def _settle(self, dlg) -> None:
        """Bekleyen tahmin bitsin (gecikme + iş)."""
        self.assertTrue(wait(lambda: not dlg._timer.isActive() and not dlg._job_running and not dlg._pending))


class ExportOptionsTest(_DialogCase):
    def test_dialog_uses_the_shared_chrome_and_control_styles(self) -> None:
        from app.ui.chrome_dialog import ChromeDialog

        dlg = self._dialog()
        self.assertIsInstance(dlg, ChromeDialog)
        self.assertEqual(dlg.windowTitle(), "Dışa Aktar")
        self.assertEqual(dlg.btn_export.property("class"), "primary")
        self.assertEqual(dlg.btn_cancel.property("class"), "secondary")
        self.assertEqual(dlg.combo_format.objectName(), "card_control")
        self.assertEqual(dlg.combo_size.objectName(), "card_control")
        self.assertEqual(dlg.chk_limit.objectName(), "card_checkbox")
        self.assertEqual(dlg.chk_strip.objectName(), "card_checkbox")
        self.assertEqual(dlg.card_format.objectName(), "setting_card")
        self.assertEqual(
            [dlg.combo_format.itemText(i) for i in range(dlg.combo_format.count())], ["JPEG", "PNG", "WebP", "AVIF"]
        )
        self.assertEqual([dlg.combo_format.itemData(i) for i in range(4)], list(export.FORMATS))
        self.assertEqual(dlg.chk_strip.text(), "Konum bilgisini çıkar")
        self.assertEqual(dlg.chk_limit.text(), "Boyut sınırı")
        en = self._dialog("en")
        self.assertEqual(en.windowTitle(), "Export")
        self.assertEqual(en.chk_strip.text(), "Remove location")
        self.assertEqual(en.chk_limit.text(), "Size limit")
        self.assertEqual(en.btn_export.text(), "Export")
        self.assertEqual(
            [en.combo_size.itemText(i) for i in range(3)], ["Original size", "Long edge (px)", "Percent (%)"]
        )

    def test_defaults_map_to_default_options(self) -> None:
        dlg = self._dialog()
        self.assertEqual(dlg.options(), ExportOptions())
        self.assertFalse(dlg.edit_size.isEnabled(), "özgün boyutta sayı kutusu kapalı")
        self.assertFalse(dlg.edit_limit.isEnabled(), "sınır kapalıyken MB kutusu kapalı")

    def test_every_control_reaches_export_options(self) -> None:
        dlg = self._dialog()
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("webp"))
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("long_edge"))
        self.assertTrue(dlg.edit_size.isEnabled())
        dlg.edit_size.setText("1600")
        dlg.slider_quality.setValue(72)
        dlg.chk_limit.setChecked(True)
        self.assertTrue(dlg.edit_limit.isEnabled())
        dlg.edit_limit.setText("1,5")  # Türkçe ondalık virgül
        dlg.chk_strip.setChecked(True)
        self.assertEqual(
            dlg.options(),
            ExportOptions(fmt="webp", long_edge=1600, percent=None, quality=72, strip_location=True,
                          max_bytes=int(1.5 * MB)),
        )
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("percent"))
        dlg.edit_size.setText("40")
        opts = dlg.options()
        self.assertEqual((opts.long_edge, opts.percent), (None, 40), "yüzde seçiliyken uzun kenar verilmez")
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("long_edge"))
        self.assertEqual(dlg.edit_size.text(), "1600", "kip değişince o kipin son değeri geri gelir")
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("original"))
        opts = dlg.options()
        self.assertEqual((opts.long_edge, opts.percent), (None, None))
        dlg.chk_limit.setChecked(False)
        self.assertIsNone(dlg.options().max_bytes)

    def test_half_typed_and_out_of_range_numbers_are_clamped(self) -> None:
        dlg = self._dialog()
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("percent"))
        dlg.edit_size.setText("")  # yazarken boşaldı: eski değer korunur
        self.assertEqual(dlg.options().percent, 50)
        dlg.edit_size.setText("250")
        self.assertEqual(dlg.options().percent, 100)
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("long_edge"))
        dlg.edit_size.setText("3")
        self.assertEqual(dlg.options().long_edge, 16)
        dlg.chk_limit.setChecked(True)
        dlg.edit_limit.setText("abc")
        self.assertEqual(dlg.options().max_bytes, 2 * MB, "okunamayan değer eskisini korur")
        dlg.edit_limit.setText("0")
        self.assertEqual(dlg.options().max_bytes, int(round(0.05 * MB)))
        dlg._normalize_edits()
        self.assertEqual(dlg.edit_limit.text(), "0,05")
        self.assertEqual(dlg.edit_size.text(), "16")

    def test_png_disables_quality(self) -> None:
        dlg = self._dialog()
        dlg.show()
        self.assertTrue(dlg.slider_quality.isEnabled())
        self.assertFalse(dlg.lbl_quality_hint.isVisible())
        self.assertEqual(dlg.lbl_quality_value.text(), "85")
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("png"))
        self.assertFalse(dlg.slider_quality.isEnabled(), "PNG kayıpsız: kalite sürgüsü kapalı")
        self.assertTrue(dlg.lbl_quality_hint.isVisible(), "neden kapalı olduğu yazılır")
        self.assertNotEqual(dlg.lbl_quality_value.text(), "85")
        self.assertEqual(dlg.options().fmt, "png")
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("avif"))
        self.assertTrue(dlg.slider_quality.isEnabled())
        self.assertFalse(dlg.lbl_quality_hint.isVisible())
        dlg.slider_quality.setValue(60)
        self.assertEqual(dlg.lbl_quality_value.text(), "60")
        dlg.hide()

    def test_size_text_is_localised(self) -> None:
        from app.ui.export_dialog import format_size

        self.assertEqual(format_size(int(1.8 * MB), "tr"), "1,8 MB")
        self.assertEqual(format_size(int(1.8 * MB), "en"), "1.8 MB")
        self.assertEqual(format_size(640 * 1024, "tr"), "640 KB")
        self.assertEqual(format_size(10, "en"), "1 KB")


class ExportEstimateTest(_DialogCase):
    def test_estimate_runs_off_the_ui_thread_after_a_pause(self) -> None:
        from app.ui import export_dialog

        self.assertGreaterEqual(export_dialog.ESTIMATE_DELAY_MS, 200)
        main_thread = threading.get_ident()
        threads = []
        real = self.fake.__call__

        def spy(source, opts, image=None):
            threads.append(threading.get_ident())
            return real(source, opts, image)

        with mock.patch.object(export, "estimate", spy):
            dlg = self._dialog()
            self.assertEqual(dlg.lbl_estimate.text(), "Hesaplanıyor…")
            self.assertEqual(self.fake.calls, [], "pencere açılır açılmaz değil, kısa bir beklemeden sonra")
            self.assertTrue(wait(lambda: len(self.fake.calls) == 1))
            self._settle(dlg)
        self.assertNotEqual(threads[0], main_thread, "tahmin arayüz iş parçacığında koşmaz")
        self.assertEqual(self.fake.calls[0], ExportOptions())
        self.assertEqual(dlg.lbl_estimate.text(), "≈ 8,5 MB · 2400 × 1600")

    def test_rapid_changes_are_debounced_into_one_estimate(self) -> None:
        dlg = self._dialog()
        self._settle(dlg)
        self.fake.calls.clear()
        for value in (80, 70, 60, 50, 40):
            dlg.slider_quality.setValue(value)
            pump(20)
        self.assertEqual(self.fake.calls, [], "sürgü oynarken iş başlamaz")
        self.assertEqual(dlg.lbl_estimate.text(), "Hesaplanıyor…")
        self.assertTrue(wait(lambda: len(self.fake.calls) == 1))
        self._settle(dlg)
        pump(350)
        self.assertEqual([c.quality for c in self.fake.calls], [40], "yalnızca son değer hesaplanır")
        self.assertEqual(dlg.lbl_estimate.text(), "≈ 4,0 MB · 2400 × 1600")

    def test_newest_request_wins_over_a_slow_older_one(self) -> None:
        dlg = self._dialog()
        self._settle(dlg)
        self.fake.calls.clear()
        self.fake.started.clear()
        self.fake.gate.clear()
        dlg.slider_quality.setValue(90)
        self.assertTrue(wait(lambda: self.fake.started.is_set()), "ilk iş başlamadı")
        dlg.slider_quality.setValue(30)  # iş sürerken seçenek değişti
        self.assertTrue(wait(lambda: dlg._pending), "yeni istek sıraya girmeli")
        self.assertEqual(len(self.fake.calls), 1, "aynı anda tek iş çalışır")
        shown = []
        orig = dlg._set_estimate
        with mock.patch.object(dlg, "_set_estimate", side_effect=lambda text, state="": (shown.append(text), orig(text, state))):
            self.fake.gate.set()
            self._settle(dlg)
            self.assertTrue(wait(lambda: len(self.fake.calls) == 2))
            self._settle(dlg)
        self.assertEqual([c.quality for c in self.fake.calls], [90, 30])
        self.assertNotIn("≈ 9,0 MB · 2400 × 1600", shown, "eski isteğin sonucu hiç gösterilmez")
        self.assertEqual(dlg.lbl_estimate.text(), "≈ 3,0 MB · 2400 × 1600")

    def test_unreachable_limit_is_said_plainly(self) -> None:
        self.fake.fits = False
        dlg = self._dialog()
        dlg.chk_limit.setChecked(True)
        self._settle(dlg)
        self.assertTrue(wait(lambda: dlg.lbl_estimate.text().startswith("Boyut sınırına inilemiyor")))
        self.assertIn("8,5 MB", dlg.lbl_estimate.text())
        self.assertEqual(dlg.lbl_estimate.property("state"), "warn")
        self.fake.fits = True
        dlg.slider_quality.setValue(50)
        self._settle(dlg)
        self.assertTrue(wait(lambda: dlg.lbl_estimate.text() == "≈ 5,0 MB · 2400 × 1600"))
        self.assertEqual(dlg.lbl_estimate.property("state"), "")

    def test_estimate_failure_shows_a_line_not_a_box(self) -> None:
        self.fake.error = ValueError("AVIF kodlayıcı bulunamadı")
        MessageBox.set_test_hook(lambda box: self.fail("tahmin hatası kutu açmamalı"))
        dlg = self._dialog()
        self.assertTrue(wait(lambda: dlg.lbl_estimate.text() == "Boyut hesaplanamadı"))
        self.assertIn("AVIF", dlg.lbl_estimate.toolTip())
        self.assertTrue(dlg.btn_export.isEnabled(), "dışa aktarmayı yine de deneyebilir")

    def test_late_result_after_close_is_dropped(self) -> None:
        dlg = self._dialog()
        self._settle(dlg)
        self.fake.started.clear()
        self.fake.gate.clear()
        dlg.slider_quality.setValue(10)
        self.assertTrue(wait(lambda: self.fake.started.is_set()))
        dlg.reject()
        self.assertTrue(dlg._closed)
        text = dlg.lbl_estimate.text()
        self.fake.gate.set()
        self.assertTrue(wait(lambda: not dlg._job_running))
        self.assertEqual(dlg.lbl_estimate.text(), text, "kapanan pencereye geç sonuç yazılmaz")
        calls = len(self.fake.calls)
        dlg.request_estimate()
        pump(400)
        self.assertEqual(len(self.fake.calls), calls, "kapandıktan sonra yeni iş başlamaz")

    def test_decoded_source_is_reused_between_estimates(self) -> None:
        from app.ui import export_dialog

        seen = []

        def spy(source, opts, image=None):
            seen.append(image)
            return ExportResult(None, 400, 260, 1000, opts.quality, True)

        with mock.patch.object(export, "estimate", spy):
            dlg = self._dialog()
            self.assertTrue(wait(lambda: len(seen) == 1))
            self._settle(dlg)
            dlg.slider_quality.setValue(40)
            self.assertTrue(wait(lambda: len(seen) == 2))
            self._settle(dlg)
        self.assertIsNotNone(seen[0], "kaynak bir kez çözülüp tahminlere verilir")
        self.assertIs(seen[0], seen[1], "ikinci tahmin dosyayı yeniden çözmez")
        self.assertEqual(seen[0].size, (400, 260))
        with mock.patch.object(export_dialog, "CACHE_PIXELS", 1000):
            cache: dict = {}
            self.assertIsNone(export_dialog.cached_source_image(self.source, cache), "çok büyük kaynak bellekte tutulmaz")
        self.assertIsNone(export_dialog.cached_source_image(self.folder / "yok.jpg", {}), "çözülemeyen dosya: çekirdek yükler")


class ExportRunTest(_DialogCase):
    def _fake_export(self, error: Exception | None = None):
        calls = []
        self.require_fit: list[bool] = []

        def fake(source, dest, opts, image=None, *, require_fit=False):
            calls.append((pathlib.Path(source), pathlib.Path(dest), opts))
            self.require_fit.append(require_fit)
            if error is not None:
                raise error
            pathlib.Path(dest).write_bytes(b"x" * 2048)
            return ExportResult(pathlib.Path(dest), 1600, 1040, int(1.8 * MB), opts.quality, True)

        patcher = mock.patch.object(export, "export_image", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def _pick(self, answer):
        """Kaydetme penceresini taklit et; çağrı bağımsız değişkenlerini kaydeder."""
        asked = []

        def fake(parent, title, start, name_filter):
            asked.append((title, pathlib.Path(start), name_filter))
            return (str(answer) if answer else "", name_filter)

        patcher = mock.patch("app.ui.export_dialog.QFileDialog.getSaveFileName", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def test_export_asks_for_a_destination_and_runs_in_a_worker(self) -> None:
        out_dir = self.folder / "cikti"
        out_dir.mkdir()
        dest = out_dir / "paylasim.webp"
        asked = self._pick(dest)
        calls = self._fake_export()
        dlg = self._dialog()
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("webp"))
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("long_edge"))
        dlg.edit_size.setText("1600")
        dlg.slider_quality.setValue(70)
        dlg.chk_strip.setChecked(True)
        got = []
        dlg.exported.connect(got.append)
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: bool(got)), "dışa aktarma bitmedi")
        want = ExportOptions(fmt="webp", long_edge=1600, quality=70, strip_location=True)
        self.assertEqual(calls, [(self.source, dest, want)])
        self.assertEqual(got[0].path, dest)
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted.value, "başarıdan sonra pencere kapanır")
        title, start, name_filter = asked[0]
        self.assertEqual(title, "Dışa Aktar")
        self.assertEqual(start, self.folder / "foto.webp", "ad kaynağın adından, klasör kaynağın klasöründen önerilir")
        self.assertEqual(name_filter, "WebP Resim (*.webp)")
        # seçenekler ve klasör hatırlanır
        from app.ui import export_dialog as ed

        self.settings.sync()
        self.assertEqual(self.settings.value(ed.KEY_FMT), "webp")
        self.assertEqual(pathlib.Path(self.settings.value(ed.KEY_DIR)), out_dir)
        again = self._dialog()
        self.assertEqual(again.options(), want, "yeni pencere son seçeneklerle açılır")
        self.assertEqual(again.edit_size.text(), "1600")
        again.btn_export.click()
        self.assertTrue(wait(lambda: len(calls) == 2))
        self.assertEqual(asked[1][1].parent, out_dir, "son klasör önerilir")
        self.assertNotEqual(asked[1][1], dest, "var olan dosyanın adı önerilmez")

    def test_controls_are_locked_while_exporting_and_the_dialog_stays(self) -> None:
        dest = self.folder / "out.jpg"
        self._pick(dest)
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(source, dest_path, opts, image=None, *, require_fit=False):
            gate.wait(10)
            return ExportResult(pathlib.Path(dest_path), 400, 260, 5000, 85, True)

        with mock.patch.object(export, "export_image", side_effect=slow):
            dlg = self._dialog()
            self._settle(dlg)
            dlg.btn_export.click()
            self.assertTrue(dlg._busy)
            self.assertEqual(dlg.lbl_estimate.text(), "Dışa aktarılıyor…")
            for widget in (dlg.btn_export, dlg.btn_cancel, dlg.combo_format, dlg.slider_quality, dlg.chk_limit):
                self.assertFalse(widget.isEnabled())
            dlg.reject()  # Esc / ✕
            self.assertFalse(dlg._closed, "dosya yazılırken pencere kapanmaz")
            dlg.btn_export.click()
            gate.set()
            self.assertTrue(wait(lambda: dlg._closed))
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted.value)

    def test_source_is_never_the_destination(self) -> None:
        calls = self._fake_export()
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        before = self.source.read_bytes()
        for answer in (self.source, self.folder / "FOTO.JPG", self.folder / "foto"):
            with self.subTest(answer=answer.name):
                self._pick(answer)
                dlg = self._dialog()
                dlg.btn_export.click()
                pump(60)
                self.assertEqual(calls, [], "kaynağın üzerine yazılmaz")
                self.assertFalse(dlg._busy)
                self.assertFalse(dlg._closed, "pencere açık kalır: başka ad seçilebilir")
                self.assertEqual(shown[-1], "Kaynak dosyanın üzerine yazılamaz. Başka bir ad ya da klasör seçin.")
        self.assertEqual(len(shown), 3)
        self.assertEqual(self.source.read_bytes(), before)

    def test_real_export_leaves_the_source_untouched(self) -> None:
        """Gerçek çekirdekle uçtan uca: tahmin = yazılan boyut, kaynak değişmez, yeni dosya okunur."""
        patcher = mock.patch.object(export, "estimate", _REAL_ESTIMATE)  # setUp'taki taklidin yerine gerçeği
        patcher.start()
        self.addCleanup(patcher.stop)
        dest = self.folder / "kucuk.jpg"
        self._pick(dest)
        before = self.source.read_bytes()
        dlg = self._dialog()
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("percent"))
        dlg.edit_size.setText("50")
        dlg._on_size_edited()
        self._settle(dlg)
        self.assertTrue(wait(lambda: dlg._last_estimate is not None))
        estimate = dlg._last_estimate
        got = []
        dlg.exported.connect(got.append)
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: bool(got)))
        self.assertEqual(self.source.read_bytes(), before, "kaynak dosyaya dokunulmaz")
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.stat().st_size, got[0].size_bytes)
        self.assertEqual(estimate.size_bytes, got[0].size_bytes, "tahmin edilen boyut yazılan boyuttur")
        with Image.open(dest) as im:
            self.assertEqual(im.size, (200, 130))

    def test_completed_name_that_already_exists_is_asked_with_the_apps_own_box(self) -> None:
        """Sistem penceresi YAZILAN adı (a.png) sordu; uzantı eklenince hedef a.png.jpg oldu. O adda bir dosya varsa
        kullanıcı onu değiştirmeyi kabul etmedi: ayrıca sorulur, Hayır'da dosyaya dokunulmaz."""
        calls = self._fake_export()
        other = self.folder / "a.png.jpg"
        other.write_bytes(b"baska bir dosya")
        self._pick(self.folder / "a.png")
        asked = []
        MessageBox.set_test_hook(lambda box: asked.append(box.text()) or MessageBox.StandardButton.No)
        dlg = self._dialog()
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("jpeg"))
        dlg.btn_export.click()
        pump(60)
        self.assertEqual(asked, ["a.png.jpg zaten var. Üzerine yazılsın mı?"])
        self.assertEqual(calls, [], "Hayır: hiçbir şey yazılmaz")
        self.assertEqual(other.read_bytes(), b"baska bir dosya")
        self.assertFalse(dlg._busy)
        self.assertFalse(dlg._closed, "pencere açık kalır: başka bir ad seçilebilir")
        MessageBox.set_test_hook(lambda box: asked.append(box.text()) or MessageBox.StandardButton.Yes)
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: len(calls) == 1), "Evet: o ada yazılır")
        self.assertEqual(calls[0][1], other)
        self.assertEqual(len(asked), 2)
        self.assertTrue(wait(lambda: dlg._closed))

    def test_name_confirmed_by_the_system_dialog_is_not_asked_twice(self) -> None:
        calls = self._fake_export()
        existing = self.folder / "var.jpg"
        existing.write_bytes(b"eski")
        self._pick(existing)  # ad değişmedi: üzerine yazmayı sistem penceresi sordu
        MessageBox.set_test_hook(lambda box: self.fail("ikinci kez sorulmamalı"))
        dlg = self._dialog()
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("jpeg"))
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: len(calls) == 1))
        self.assertEqual(calls[0][1], existing)

    def test_failed_export_never_deletes_an_existing_destination(self) -> None:
        """Sınır tutmadı / yazılamadı: hedefte duran eski dosya silinmez (çekirdek yazmadan hata verir)."""
        for error in (ValueError(export.LIMIT_ERROR), OSError("disk dolu")):
            with self.subTest(error=str(error)):
                existing = self.folder / "eski.jpg"
                existing.write_bytes(b"eski icerik")
                self._fake_export(error)
                self._pick(existing)
                shown = []
                MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
                dlg = self._dialog()
                dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("jpeg"))
                got = []
                dlg.exported.connect(got.append)
                dlg.btn_export.click()
                self.assertTrue(wait(lambda: bool(shown)))
                self.assertEqual(existing.read_bytes(), b"eski icerik")
                self.assertEqual(got, [])
                self.assertFalse(dlg._closed)

    def test_missing_or_wrong_suffix_is_completed(self) -> None:
        calls = self._fake_export()
        for answer, want in (("rapor", "rapor.jpg"), ("rapor.png", "rapor.png.jpg"), ("rapor.JPEG", "rapor.JPEG")):
            with self.subTest(answer=answer):
                calls.clear()
                self._pick(self.folder / "alt" / answer)
                (self.folder / "alt").mkdir(exist_ok=True)
                dlg = self._dialog()
                dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("jpeg"))
                dlg.btn_export.click()
                self.assertTrue(wait(lambda: len(calls) == 1))
                self.assertEqual(calls[0][1].name, want)
                self.assertTrue(wait(lambda: dlg._closed))

    def test_cancelled_file_dialog_does_nothing(self) -> None:
        calls = self._fake_export()
        self._pick(None)
        dlg = self._dialog()
        dlg.btn_export.click()
        pump(60)
        self.assertEqual(calls, [])
        self.assertFalse(dlg._busy)
        self.assertFalse(dlg._closed)
        self.assertIsNone(self.settings.value("export_dir"), "vazgeçilince ayar yazılmaz")

    def test_unreachable_limit_is_never_written(self) -> None:
        """Güncel tahmin "sığmıyor" diyorsa hedef bile sorulmaz; tahmin yokken çekirdek `require_fit` ile yazmadan
        LIMIT_ERROR verir ve aynı ileti gösterilir."""
        calls = self._fake_export(ValueError(export.LIMIT_ERROR))
        asked = self._pick(self.folder / "x.jpg")
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        self.fake.fits = False
        dlg = self._dialog()
        dlg.chk_limit.setChecked(True)
        self._settle(dlg)
        self.assertTrue(wait(lambda: dlg._last_estimate is not None and not dlg._last_estimate.fits))
        dlg.btn_export.click()
        self.assertEqual(shown, ["Bu boyut sınırına inilemiyor. Sınırı yükseltin ya da kapatın."])
        self.assertEqual(asked, [], "hedef bile sorulmaz")
        self.assertEqual(calls, [])
        self.assertFalse(dlg._busy)
        self.assertFalse(dlg._closed)
        # Seçenek değişti, yeni tahmin henüz gelmedi: çekirdek yazmadan reddeder.
        dlg.slider_quality.setValue(40)
        self.assertNotEqual(dlg._last_estimate_opts, dlg.options(), "eldeki tahmin eski seçeneklerin")
        got = []
        dlg.exported.connect(got.append)
        dlg.btn_export.click()
        self.assertEqual(len(asked), 1)
        self.assertTrue(wait(lambda: len(shown) == 2), "sığmıyor iletisi gösterilmeli")
        self.assertEqual(shown[1], "Bu boyut sınırına inilemiyor. Sınırı yükseltin ya da kapatın.")
        self.assertEqual(self.require_fit, [True], "çekirdekten 'sığmıyorsa yazma' istenir")
        self.assertEqual(got, [], "duyurulmaz")
        self.assertFalse((self.folder / "x.jpg").exists())
        self.assertFalse(dlg._closed)
        self.assertTrue(wait(lambda: dlg.lbl_estimate.text().startswith("Boyut sınırına inilemiyor")))
        self.assertTrue(dlg.btn_export.isEnabled())

    def test_every_export_asks_the_core_to_refuse_an_unmet_limit(self) -> None:
        calls = self._fake_export()
        self._pick(self.folder / "y.jpg")
        dlg = self._dialog()
        dlg.chk_limit.setChecked(True)
        got = []
        dlg.exported.connect(got.append)
        dlg.btn_export.click()  # tahmin beklenmeden
        self.assertTrue(wait(lambda: bool(got)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2].max_bytes, 2 * MB)
        self.assertEqual(self.require_fit, [True])

    def test_real_core_refuses_an_impossible_limit_without_writing(self) -> None:
        """Gerçek çekirdekle: 1 baytlık sınır tutmaz; hedefteki eski dosya olduğu gibi kalır."""
        dest = self.folder / "hedef.jpg"
        dest.write_bytes(b"eski icerik")
        self._pick(dest)
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        dlg = self._dialog("en")
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("jpeg"))
        opts = replace(dlg.options(), max_bytes=1)
        with mock.patch.object(type(dlg), "options", return_value=opts), \
                mock.patch.object(type(dlg), "_known_unreachable", return_value=False):
            dlg.btn_export.click()
            self.assertTrue(wait(lambda: bool(shown), 20))
        self.assertEqual(shown, ["This size limit cannot be met. Raise the limit or turn it off."])
        self.assertEqual(dest.read_bytes(), b"eski icerik")
        self.assertFalse(dlg._closed)

    def test_core_errors_are_not_shown_raw_in_english(self) -> None:
        self._fake_export(ValueError(export.NO_AVIF_ERROR))
        self._pick(self.folder / "x.avif")
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        dlg = self._dialog("en")
        dlg.combo_format.setCurrentIndex(dlg.combo_format.findData("avif"))
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: bool(shown)))
        self.assertEqual(shown[0], "Export failed:\nNo AVIF encoder was found. Choose another format.")
        self.fake.error = ValueError(export.NO_AVIF_ERROR)
        dlg.slider_quality.setValue(50)
        self.assertTrue(wait(lambda: dlg.lbl_estimate.text() == "Could not calculate the size"))
        self.assertEqual(dlg.lbl_estimate.toolTip(), "No AVIF encoder was found. Choose another format.")

    def test_export_error_is_shown_and_the_dialog_recovers(self) -> None:
        calls = self._fake_export(OSError("disk dolu"))
        self._pick(self.folder / "x.jpg")
        shown = []
        MessageBox.set_test_hook(lambda box: shown.append(box.text()) or MessageBox.StandardButton.Ok)
        dlg = self._dialog()
        got = []
        dlg.exported.connect(got.append)
        dlg.btn_export.click()
        self.assertTrue(wait(lambda: bool(shown)), "hata kutusu gösterilmeli")
        self.assertIn("disk dolu", shown[0])
        self.assertTrue(shown[0].startswith("Dışa aktarılamadı"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(got, [])
        self.assertFalse(dlg._busy)
        self.assertFalse(dlg._closed, "pencere açık kalır: yeniden denenebilir")
        self.assertTrue(dlg.btn_export.isEnabled())
        self.assertTrue(dlg.combo_format.isEnabled())


# ====================================================================================================== ana pencere
class ExportEntryPointTest(unittest.TestCase):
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
        cls.win._resume = ResumeStore(cls.work / "resume.json")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.close()
        cls.win.deleteLater()
        _flush_deletes()
        cls._ini.cleanup()
        cls._work.cleanup()

    def _open(self, name: str = "a.jpg") -> pathlib.Path:
        w = self.win
        path = _make_jpg(pathlib.Path(tempfile.mkdtemp(dir=self.work)) / name)
        w.load_path(path)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file() == path))
        self.assertTrue(wait(lambda: w._can_edit()))
        return path

    def _fake_dialog(self, result=None):
        made = []

        class Fake(QObject):  # gerçek QObject: pencere kodu sip.isdeleted / deleteLater kullanır
            exported = pyqtSignal(object)

            def __init__(self, parent, source, **kwargs):
                super().__init__(parent)
                made.append((parent, pathlib.Path(source)))

            def exec(self):  # noqa: A003
                if result is not None:
                    self.exported.emit(result)
                return 1

        patcher = mock.patch("app.ui.export_dialog.ExportDialog", Fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return made

    def test_shortcut_and_menus_open_the_dialog_for_the_current_photo(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        path = self._open()
        made = self._fake_dialog()
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(made, [(w, path)], "Ctrl+Shift+X pencereyi açar")
        self.assertFalse(w._edit_on)
        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003 — QMenu.exec
                captured.append(self)

        with mock.patch.object(mw, "QMenu", Spy):
            w.show_photo_menu(w.mapToGlobal(w.rect().center()))
            w.show_settings_menu()
        for menu in captured:
            row = next((act for act in menu.actions() if act.text() == "Dışa Aktar…"), None)
            self.assertIsNotNone(row, "menüde Dışa Aktar… satırı olmalı")
            self.assertTrue(row.isEnabled())
            self.assertFalse(row.icon().isNull(), "satırın simgesi var")
            self.assertEqual(row.shortcut().toString(), "Ctrl+Shift+X")
            row.trigger()
        self.assertEqual(len(made), 3)

    def test_ctrl_e_still_reveals_in_explorer(self) -> None:
        w = self.win
        self._open()
        made = self._fake_dialog()
        _REVEALED.clear()
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(_REVEALED, [w.current_file()], "Ctrl+E eskisi gibi Gezgin'de gösterir (testte taklit)")
        self.assertEqual(made, [])
        self.assertFalse(w._edit_on)

    def test_ctrl_shift_e_and_ctrl_shift_s_keep_their_1_1_0_meaning(self) -> None:
        """1.1.0'da Ctrl+Shift+E Gezgin'de gösteriyor, Ctrl+Shift+S Farklı Kaydet'i açıyordu (Ctrl'lü E / S dalına
        düşerek). Dışa Aktar bu ikisini almaz (Ctrl+Shift+X)."""
        w = self.win
        self._open()
        made = self._fake_dialog()
        both = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        _REVEALED.clear()
        w.canvas.setFocus()
        QTest.keyClick(w, Qt.Key.Key_E, both)
        self.assertEqual(_REVEALED, [w.current_file()], "Ctrl+Shift+E: Gezgin'de göster (testte taklit)")
        with mock.patch("app.ui.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as save_as:
            QTest.keyClick(w, Qt.Key.Key_S, both)
            self.assertEqual(save_as.call_count, 1, "Ctrl+Shift+S: Farklı Kaydet")
        self.assertEqual(made, [], "ikisi de Dışa Aktar'ı açmaz")
        self.assertFalse(w._edit_on)

    def test_typing_in_the_dialog_fields_never_reaches_the_window_shortcuts(self) -> None:
        """Dışa aktarma penceresinin sayı kutularına yazılan E, O, R, L, Ctrl+S, Ctrl+Shift+X ana pencerede düzenleme
        açmaz, döndürmez, kaydetmez, ikinci bir pencere açmaz."""
        from app.ui.export_dialog import ExportDialog

        w = self.win
        path = self._open()
        _REVEALED.clear()
        dlg = ExportDialog(w, path)
        self.addCleanup(lambda: (wait(lambda: not dlg._job_running, 15), dlg.done(0), dlg.deleteLater(), _flush_deletes()))
        dlg.show()
        dlg.combo_size.setCurrentIndex(dlg.combo_size.findData("long_edge"))
        rotation = w.canvas._rotation
        both = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        with mock.patch.object(type(w), "export_current") as again, \
                mock.patch("app.ui.main_window.QFileDialog.getSaveFileName", return_value=("", "")) as save_as:
            for field in (dlg.edit_size, dlg.edit_limit):
                field.setFocus()
                for key in (Qt.Key.Key_E, Qt.Key.Key_O, Qt.Key.Key_R, Qt.Key.Key_L):
                    QTest.keyClick(field, key)
                QTest.keyClick(field, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(field, Qt.Key.Key_X, both)
                QTest.keyClick(field, Qt.Key.Key_E, both)
            self.assertEqual(again.call_count, 0)
            self.assertEqual(save_as.call_count, 0)
        self.assertFalse(w._edit_on, "E düzenleme panelini açmadı")
        self.assertEqual(w.canvas._rotation, rotation, "R / L döndürmedi")
        self.assertEqual(_REVEALED, [], "Ctrl+Shift+E Gezgin'i açmadı")

    def test_success_shows_a_toast_with_the_final_size(self) -> None:
        w = self.win
        path = self._open()
        dest = path.parent / "a.webp"
        self._fake_dialog(ExportResult(dest, 1600, 1040, int(1.8 * MB), 80, True))
        w.export_current()
        self.assertTrue(w._toast.is_visible())
        self.assertEqual(w._toast.text(), "Dışa aktarıldı: a.webp · 1,8 MB")
        w._toast.hide()

    def test_not_offered_for_gif_or_without_a_file(self) -> None:
        w = self.win
        made = self._fake_dialog()
        folder = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        gif = folder / "anim.gif"
        frames = [Image.new("P", (40, 30), i) for i in (1, 2)]
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0)
        w.load_path(gif)
        self.assertTrue(wait(lambda: w.current_file() is not None and w.current_file().name == "anim.gif"))
        self.assertFalse(w._can_export())
        w.export_current()
        self.assertEqual(made, [])

    def test_real_dialog_reads_theme_and_settings_from_the_window(self) -> None:
        from app.ui.export_dialog import ExportDialog

        w = self.win
        path = self._open()
        with mock.patch.object(export, "estimate", _FakeEstimate()):
            dlg = ExportDialog(w, path)
            try:
                self.assertIs(dlg._settings, w.settings)
                self.assertIs(dlg._pool, w.pool)
                self.assertEqual(dlg._lang, w.lang)
                self.assertEqual(dlg._theme, w._resolved_theme())
                self.assertIn("QComboBox#card_control", dlg.body_host.styleSheet())
                wait(lambda: not dlg._timer.isActive() and not dlg._job_running, 6)
            finally:
                dlg.done(0)
                dlg.deleteLater()
                _flush_deletes()


if __name__ == "__main__":
    unittest.main()
