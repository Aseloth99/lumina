"""Görüntüdeki yazıyı kopyalama: "Metni Kopyala" (T, sağ tık > Kopyala) ve `--cli ocr`.

Denetlenenler:
* Pencere: gösterilen fotoğraftaki yazı arka planda tanınır, panoya kopyalanır, kapsülde "Göster" ile düzeltilebilir
  pencerede açılır; ekrandaki döndürme uygulanır; tanıma sürerken başka dosyaya geçilirse sonuç atılır; hata kodları
  kullanıcı metnine çevrilir; video ve düzenleme oturumunda kullanılmaz; menü satırı yalnızca OCR varken çıkar.
* Komut satırı: `ocr` metni, satır kutularını ve kullanılan dili verir; video / eksik dosya / OCR'siz sistem hatası.
* TR/EN metinleri.

Motor testleri (gerçek Windows OCR) motor yoksa atlanır; motoru taklit eden testler her yerde çalışır.
Çalıştırma (proje kökünden):  python -m unittest discover -s tests -p test_ocr_ui.py -v
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, QEvent, QSettings  # noqa: E402
from PyQt6.QtGui import QImage, QPixmap, QTextCursor  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu  # noqa: E402

from app.core import ocr  # noqa: E402
from app.resources.locales import t  # noqa: E402
from app.ui import ocr_ui  # noqa: E402

ENGINE = ocr.supported()


def _pump(ms: int = 0) -> None:
    end = time.monotonic() + ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if time.monotonic() >= end:
            break
        time.sleep(0.004)


def _font(size: int):
    from PIL import ImageFont

    for name in ("arial.ttf", "segoeui.ttf"):
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _text_image(lines: list[str], size=(900, 260), rotate: int = 0):
    """Beyaz zemine siyah yazı (PIL). `rotate`: görüntü saat yönünün TERSİNE bu kadar döndürülür (yan duran yazı)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = _font(44)
    for i, line in enumerate(lines):
        draw.text((30, 30 + i * 90), line, fill="black", font=font)
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor="white")
    return img


def _fake_result(text: str) -> ocr.OcrResult:
    lines = tuple(
        ocr.OcrLine(line, (0.0, float(i * 10), 50.0, 9.0), (ocr.OcrWord(line, (0.0, float(i * 10), 50.0, 9.0)),))
        for i, line in enumerate(text.splitlines())
    )
    return ocr.OcrResult(text, lines, "tr", 0.0)


class PreviewTextTest(unittest.TestCase):
    def test_joins_lines_and_cuts_long_text(self) -> None:
        self.assertEqual(ocr_ui.preview_text("  Merhaba \n\n dünya "), "Merhaba dünya")
        long = "a" * 100
        out = ocr_ui.preview_text(long, limit=20)
        self.assertEqual(len(out), 20)
        self.assertTrue(out.endswith("…"))

    def test_locales_exist_in_both_languages(self) -> None:
        keys = ("copy_text", "ocr_busy", "ocr_copied", "ocr_copied_one", "ocr_show", "ocr_none", "ocr_failed",
                "ocr_unavailable", "ocr_no_language", "ocr_too_small", "ocr_title", "ocr_hint", "ocr_copy",
                "ocr_copied_button", "ocr_close")
        for lang in ("tr", "en"):
            for key in keys:
                self.assertNotEqual(t(key, lang), key, (lang, key))
        self.assertEqual(t("copy_text", "tr"), "Metni Kopyala")
        self.assertEqual(t("copy_text", "en"), "Copy Text")
        for lang in ("tr", "en"):
            self.assertIn("{n}", t("ocr_copied", lang))
            self.assertIn("{text}", t("ocr_copied", lang))
            self.assertIn("{text}", t("ocr_copied_one", lang))
        # Türkçe metinler tek terimle: "metin" (menüdeki "Metni Kopyala" ile aynı); Windows 10 ve 11'de geçerli dil ipucu
        for key in ("ocr_busy", "ocr_copied", "ocr_copied_one", "ocr_none", "ocr_failed", "ocr_unavailable",
                    "ocr_no_language", "ocr_too_small", "ocr_title", "ocr_hint"):
            self.assertNotIn("yazı", t(key, "tr").lower(), key)
        self.assertIn("Dil bölümünden", t("ocr_no_language", "tr"))
        self.assertIn("Language section", t("ocr_no_language", "en"))


class OcrWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui import main_window as mw

        cls.mw = mw
        cls.win = mw.MainWindow()
        cls.win.resize(1000, 700)
        cls.win.show()
        _pump(40)

    @classmethod
    def tearDownClass(cls) -> None:
        dlg = cls.win._ocr_dialog
        if dlg is not None:
            dlg.close()
            dlg.deleteLater()
        cls.win._ocr_cancel()
        cls.win.pool.waitForDone(10_000)
        cls.win.hide()
        cls.win.deleteLater()
        _pump(40)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.win.canvas._rotation = 0
        self.addCleanup(self._close_dialog)

    def _close_dialog(self) -> None:
        dlg = self.win._ocr_dialog
        if dlg is not None:
            dlg.close()
            _pump(20)

    def _show(self, img, name: str = "yazi.png") -> pathlib.Path:
        win = self.win
        path = pathlib.Path(self._tmp.name) / name
        img.save(path)
        win._bump_load_token()  # önceki bir testin display_current yüklemesi geç gelip tuvali değiştirmesin
        win.image_files = [path]
        win.current_idx = 0
        win._display_path = path
        win._shown_image = None  # tuvaldeki görüntü bu dosyanınki (bkz. _canvas_shows)
        win.stage.stack.setCurrentWidget(win.canvas)
        win.canvas.set_pixmap(QPixmap(str(path)))
        _pump(20)
        return path

    def _wait_job(self, timeout: float = 20.0) -> None:
        end = time.monotonic() + timeout
        while self.win._ocr_busy and time.monotonic() < end:
            _pump(10)
        self.assertFalse(self.win._ocr_busy, "tanıma zamanında bitmedi")

    @unittest.skipUnless(ENGINE, "Windows OCR yok")
    def test_text_is_copied_and_shown_in_the_editable_window(self) -> None:
        win = self.win
        self._show(_text_image(["Lumina reads this text", "Second line here"]))
        QApplication.clipboard().setText("eski")
        self.assertTrue(win._ocr_offered())
        with mock.patch.object(win, "_flash", wraps=win._flash) as flash:
            win.copy_text_from_image()
            self.assertEqual(flash.call_args_list[0].args[0], win.t("ocr_busy"))
            self._wait_job()
        copied = QApplication.clipboard().text()
        self.assertIn("Lumina", copied)
        self.assertIn("Second", copied)
        self.assertEqual(len(copied.splitlines()), 2)
        args = flash.call_args_list[-1].args
        self.assertEqual(args[0], win.t("ocr_copied").format(n=2, text=ocr_ui.preview_text(copied)))
        self.assertEqual(args[1], win.t("ocr_show"))
        args[2]()  # "Göster"
        _pump(30)
        dlg = win._ocr_dialog
        self.assertIsNotNone(dlg)
        self.assertEqual(dlg.text.toPlainText(), copied)
        self.assertEqual(dlg.windowTitle(), win.t("ocr_title"))
        # Seçim varsa yalnızca seçim, yoksa tümü kopyalanır; düğme kısa süre "Kopyalandı" der.
        cursor = dlg.text.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(6, QTextCursor.MoveMode.KeepAnchor)
        dlg.text.setTextCursor(cursor)
        dlg.copy_text()
        self.assertEqual(QApplication.clipboard().text(), copied[:6])
        self.assertEqual(dlg.btn_copy.text(), win.t("ocr_copied_button"))
        dlg.text.setPlainText("düzeltilmiş\nmetin")
        dlg.copy_text()
        self.assertEqual(QApplication.clipboard().text(), "düzeltilmiş\nmetin")

    @unittest.skipUnless(ENGINE, "Windows OCR yok")
    def test_view_rotation_is_applied_before_recognition(self) -> None:
        win = self.win
        # Yazı yan duruyor (saat yönünün tersine 90°); kullanıcı görünümü saat yönünde 90° döndürüp düzeltmiş.
        self._show(_text_image(["Sideways words appear"], size=(800, 140), rotate=90), "yan.png")
        win.canvas._rotation = 90
        win.copy_text_from_image()
        self._wait_job()
        self.assertIn("Sideways", QApplication.clipboard().text())

    @unittest.skipUnless(ENGINE, "Windows OCR yok")
    def test_blank_image_says_no_text_and_keeps_the_clipboard(self) -> None:
        from PIL import Image

        win = self.win
        self._show(Image.new("RGB", (400, 300), "white"), "bos.png")
        QApplication.clipboard().setText("dokunulmadı")
        with mock.patch.object(win, "_flash") as flash:
            win.copy_text_from_image()
            self._wait_job()
        self.assertEqual(QApplication.clipboard().text(), "dokunulmadı")
        self.assertEqual(flash.call_args.args[0], win.t("ocr_none"))

    def test_result_of_a_file_left_behind_is_dropped(self) -> None:
        win = self.win
        first = self._show(_text_image(["one"]), "a.png")
        second = pathlib.Path(self._tmp.name) / "b.png"
        _text_image(["two"]).save(second)
        started = threading.Event()
        release = threading.Event()

        def slow(*_a, **_k):
            started.set()
            release.wait(10)
            return _fake_result("eski dosyanın yazısı")

        QApplication.clipboard().setText("önceki")
        with mock.patch.object(ocr, "supported", lambda: True), \
                mock.patch.object(ocr, "recognize_bgra", slow), \
                mock.patch.object(win, "_flash") as flash:
            win.copy_text_from_image()
            self.assertTrue(started.wait(10))
            win.image_files = [first, second]
            win.current_idx = 1  # kullanıcı sonraki dosyaya geçti
            release.set()
            self._wait_job()
        self.assertEqual(QApplication.clipboard().text(), "önceki", "eski dosyanın yazısı panoya yazılmaz")
        self.assertEqual([c.args[0] for c in flash.call_args_list], [win.t("ocr_busy")])

    def test_error_codes_become_user_messages(self) -> None:
        win = self.win
        self._show(_text_image(["x"]), "e.png")
        cases = {
            "unsupported": "ocr_unavailable",
            "no_language": "ocr_no_language",
            "too_small": "ocr_too_small",
            "timeout": "ocr_failed",
            "failed": "ocr_failed",
        }
        for code, key in cases.items():
            def boom(*_a, _code=code, **_k):
                raise ocr.OcrError(_code)

            with mock.patch.object(ocr, "supported", lambda: True), \
                    mock.patch.object(ocr, "recognize_bgra", boom), \
                    mock.patch.object(win, "_flash") as flash:
                win.copy_text_from_image()
                self._wait_job()
            self.assertEqual(flash.call_args.args[0], win.t(key), code)

    def test_unexpected_worker_error_does_not_escape(self) -> None:
        win = self.win
        self._show(_text_image(["x"]), "u.png")
        with mock.patch.object(ocr, "supported", lambda: True), \
                mock.patch.object(ocr, "recognize_bgra", side_effect=RuntimeError("iç hata")), \
                mock.patch.object(win, "_flash") as flash:
            win.copy_text_from_image()
            self._wait_job()
        self.assertEqual(flash.call_args.args[0], win.t("ocr_failed"))

    def test_cancelled_job_reports_nothing(self) -> None:
        signals = ocr_ui._OcrSignals()
        got = []
        signals.failed.connect(lambda job, code: got.append(code))
        cancel = threading.Event()
        cancel.set()
        job = ocr_ui.OcrJob(1, QPixmap(50, 50).toImage(), 0, cancel, signals)
        job.setAutoDelete(False)
        job.run()
        _pump(10)
        self.assertEqual(got, ["cancelled"])

    def test_unavailable_engine_tells_the_user(self) -> None:
        win = self.win
        self._show(_text_image(["x"]), "n.png")
        with mock.patch.object(ocr, "supported", lambda: False), mock.patch.object(win, "_flash") as flash:
            self.assertFalse(win._ocr_offered())
            win.copy_text_from_image()
        self.assertFalse(win._ocr_busy)
        self.assertEqual(flash.call_args.args[0], win.t("ocr_unavailable"))

    def test_not_for_videos_or_during_an_edit_session(self) -> None:
        win = self.win
        path = self._show(_text_image(["x"]), "v.png")
        video = path.with_suffix(".mp4")
        video.write_bytes(b"\0" * 64)
        win.image_files = [video]
        with mock.patch.object(ocr, "supported", lambda: True):
            self.assertFalse(win._ocr_offered())
            win.copy_text_from_image()
            self.assertFalse(win._ocr_busy)
            win.image_files = [path]
            with mock.patch.object(win, "_edit_on", True), mock.patch.object(win, "_flash") as flash:
                win.copy_text_from_image()
            self.assertFalse(win._ocr_busy)
            flash.assert_called_once_with(win.t("edit_close_first"))

    def _photo_menu(self) -> QMenu:
        captured: list[QMenu] = []

        def fake_exec(menu, *_a, **_k):
            captured.append(menu)

        with mock.patch.object(QMenu, "exec", new=fake_exec):
            self.win.show_photo_menu(self.win.mapToGlobal(self.win.rect().center()))
        return captured[0]

    def test_copy_menu_has_copy_text_with_t_only_when_ocr_exists(self) -> None:
        win = self.win
        self._show(_text_image(["x"]), "m.png")

        def copy_rows(menu: QMenu):
            sub = next(a.menu() for a in menu.actions() if a.menu() is not None and a.text() == win.t("copy"))
            return {a.text(): a for a in sub.actions()}

        with mock.patch.object(ocr, "supported", lambda: True):
            rows = copy_rows(self._photo_menu())
        self.assertIn(win.t("copy_text"), rows)
        act = rows[win.t("copy_text")]
        self.assertEqual(act.shortcut().toString(), "T")
        self.assertTrue(act.isEnabled())
        with mock.patch.object(ocr, "supported", lambda: False):
            rows = copy_rows(self._photo_menu())
        self.assertNotIn(win.t("copy_text"), rows)

    def _slow_job(self):
        """Motor taklidi: iptal edilene (ya da bırakılana) dek bekler; gördüğü iptal olayını saklar."""
        state = {"started": threading.Event(), "release": threading.Event(), "cancel": None, "language": "unset"}

        def slow(*_a, cancel=None, language=None, **_k):
            state["cancel"] = cancel
            state["language"] = language
            state["started"].set()
            end = time.monotonic() + 10
            while time.monotonic() < end:
                if cancel is not None and cancel.is_set():
                    raise ocr.OcrError("cancelled")
                if state["release"].is_set():
                    return _fake_result("bayat sonuç")
                time.sleep(0.01)
            raise ocr.OcrError("timeout")

        return state, slow

    def test_navigation_cancels_the_job_and_hides_the_busy_notice(self) -> None:
        win = self.win
        first = self._show(_text_image(["one"]), "nav1.png")
        second = pathlib.Path(self._tmp.name) / "nav2.png"
        _text_image(["two"]).save(second)
        state, slow = self._slow_job()
        QApplication.clipboard().setText("önceki")
        with mock.patch.object(ocr, "supported", lambda: True), mock.patch.object(ocr, "recognize_bgra", slow):
            win.copy_text_from_image()
            self.assertTrue(state["started"].wait(10))
            self.assertTrue(win._toast.is_visible())
            self.assertEqual(win._toast.text(), win.t("ocr_busy"))
            win.image_files = [first, second]
            win.current_idx = 1
            win.display_current()  # kullanıcı sonraki dosyaya geçti
            self.assertFalse(win._ocr_busy)
            self.assertTrue(state["cancel"].is_set(), "süren tanıma iptal edilir")
            self.assertFalse(win._toast.is_visible() and win._toast.text() == win.t("ocr_busy"),
                             "'okunuyor' kapsülü hemen kalkar")
            _pump(300)
        win.pool.waitForDone(10_000)  # display_current'in başlattığı yükleme bitsin (sonraki testleri etkilemesin)
        _pump(50)
        self.assertEqual(QApplication.clipboard().text(), "önceki")

    def test_ending_the_edit_session_cancels_the_job(self) -> None:
        win = self.win
        self._show(_text_image(["edit"]), "edit.png")
        state, slow = self._slow_job()
        with mock.patch.object(ocr, "supported", lambda: True), mock.patch.object(ocr, "recognize_bgra", slow):
            win.copy_text_from_image()
            self.assertTrue(state["started"].wait(10))
            win._edit_abort()
            self.assertFalse(win._ocr_busy)
            self.assertTrue(state["cancel"].is_set())
            _pump(300)

    def test_result_for_a_replaced_canvas_image_of_the_same_file_is_dropped(self) -> None:
        win = self.win
        path = self._show(_text_image(["same"]), "same.png")
        state, slow = self._slow_job()
        QApplication.clipboard().setText("önceki")
        with mock.patch.object(ocr, "supported", lambda: True), mock.patch.object(ocr, "recognize_bgra", slow), \
                mock.patch.object(win, "_flash") as flash:
            win.copy_text_from_image()
            self.assertTrue(state["started"].wait(10))
            # Aynı dosya yeniden çizildi (uygulamadaki gibi QImage'dan; QPixmap(dosya) Qt önbelleğinden aynı nesneyi
            # verirdi): tuvalde başka bir görüntü nesnesi
            win.canvas.set_pixmap(QPixmap.fromImage(QImage(str(path))))
            state["release"].set()
            self._wait_job()
        self.assertEqual(QApplication.clipboard().text(), "önceki")
        self.assertEqual([c.args[0] for c in flash.call_args_list], [win.t("ocr_busy")])

    def test_the_ui_language_is_preferred_when_installed(self) -> None:
        win = self.win
        self._show(_text_image(["dil"]), "dil.png")
        asked = []
        for ui_lang, picked in (("en", "en-US"), ("tr", None)):
            state, slow = self._slow_job()
            state["release"].set()

            def pick(preferred, _picked=picked):
                asked.append(list(preferred))
                return _picked

            with mock.patch.object(ocr, "supported", lambda: True), mock.patch.object(ocr, "recognize_bgra", slow), \
                    mock.patch.object(ocr, "pick_language", pick), mock.patch.object(win, "lang", ui_lang), \
                    mock.patch.object(win, "_flash"):
                win.copy_text_from_image()
                self._wait_job()
            self.assertEqual(state["language"], picked, ui_lang)
        self.assertEqual(asked, [["en"], ["tr"]])

    def test_plain_argb32_is_premultiplied_and_the_image_is_released(self) -> None:
        from PyQt6.QtGui import QColor, QImage

        img = QImage(64, 48, QImage.Format.Format_ARGB32)
        img.fill(QColor(200, 100, 50, 128))
        seen = {}

        def capture(data, width, height, stride=None, language=None, cancel=None, **_k):
            seen["px"] = bytes(data[:4])
            seen["size"] = (width, height, stride)
            return _fake_result("x")

        signals = ocr_ui._OcrSignals()
        job = ocr_ui.OcrJob(1, img, 0, threading.Event(), signals)
        job.setAutoDelete(False)
        with mock.patch.object(ocr, "recognize_bgra", capture):
            job.run()
        b, g, r, a = seen["px"]
        self.assertEqual(a, 128)
        self.assertLessEqual(abs(r - 100), 2, seen["px"])  # 200 * 128 / 255
        self.assertLessEqual(abs(g - 50), 2, seen["px"])
        self.assertLessEqual(abs(b - 25), 2, seen["px"])
        self.assertEqual(seen["size"], (64, 48, 256))
        self.assertIsNone(job.image, "piksel kopyası alındıktan sonra görüntü tutulmaz")

    def test_t_key_is_bound(self) -> None:
        from PyQt6.QtGui import QShortcut

        keys = {s.key().toString() for s in self.win.findChildren(QShortcut)}
        self.assertIn("T", keys)


class ProbeCacheTest(unittest.TestCase):
    """`supported()` yalnızca kesin yanıtı önbelleğe alır (geçici hata uygulama açıkken OCR'yi kalıcı kapatmasın)."""

    def tearDown(self) -> None:
        ocr._reset_cache()

    def _probe_with(self, error):
        calls = []

        def api():
            calls.append(1)
            raise error

        ocr._reset_cache()
        with mock.patch.object(ocr, "_api", api):
            first = ocr.supported()
            second = ocr.supported()
        return first, second, len(calls)

    def test_class_not_registered_is_cached(self) -> None:
        self.assertEqual(self._probe_with(ocr.OcrError("failed", "x", hresult=-2147221164)), (False, False, 1))

    def test_other_platforms_are_cached(self) -> None:
        self.assertEqual(self._probe_with(OSError("not Windows")), (False, False, 1))

    def test_a_transient_failure_is_tried_again(self) -> None:
        self.assertEqual(self._probe_with(ocr.OcrError("failed", "x", hresult=0x8001010E)), (False, False, 2))
        self.assertEqual(self._probe_with(RuntimeError("?")), (False, False, 2))

    @unittest.skipUnless(ENGINE, "Windows OCR yok")
    def test_success_is_cached(self) -> None:
        ocr._reset_cache()
        self.assertTrue(ocr.supported())
        with mock.patch.object(ocr, "_api", side_effect=AssertionError("önbellekten gelmeliydi")):
            self.assertTrue(ocr.supported())


@unittest.skipUnless(sys.platform == "win32", "Windows")
class OcrCliTest(unittest.TestCase):
    def _run(self, *args: str):
        from app import cli
        from app.core.cli_io import ListWriter

        writer = ListWriter()
        code = cli.main(list(args), writer=writer)
        return code, writer.lines

    def test_help_lists_ocr(self) -> None:
        code, lines = self._run("help")
        self.assertEqual(code, 0)
        names = [c["name"] for c in lines[-1]["commands"]]
        self.assertIn("ocr", names)
        code, lines = self._run("help", "ocr")
        self.assertEqual(code, 0)
        text = json.dumps(lines[-1])
        self.assertIn("--lang", text)

    @unittest.skipUnless(ENGINE, "Windows OCR yok")
    def test_reads_text_lines_and_boxes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "yazi.png"
            _text_image(["Lumina reads this text", "Çağrı Işık Gölü"]).save(path)
            code, lines = self._run("ocr", str(path), "--lang", "tr")
        self.assertEqual(code, 0, lines)
        result = lines[-1]
        self.assertTrue(result["ok"])
        self.assertEqual(result["language"], "tr")
        self.assertIn("tr", result["languages"])
        self.assertEqual((result["width"], result["height"]), (900, 260))
        self.assertIn("Lumina", result["text"])
        self.assertIn("Gölü", result["text"])
        self.assertEqual(len(result["lines"]), 2)
        first, second = result["lines"]
        self.assertLess(first["y"], second["y"])
        for line in result["lines"]:
            self.assertGreaterEqual(line["x"], 0)
            self.assertLessEqual(line["x"] + line["width"], 900)
        self.assertEqual([p["stage"] for p in lines[:-1]], ["reading", "recognizing"])

    def test_video_and_missing_file_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            video = pathlib.Path(tmp) / "klip.mp4"
            video.write_bytes(b"\0" * 32)
            code, lines = self._run("ocr", str(video))
            self.assertEqual(code, 1)
            self.assertEqual(lines[-1]["error"]["code"], "unsupported_type")
            code, lines = self._run("ocr", str(pathlib.Path(tmp) / "yok.png"))
            self.assertEqual(code, 2)
            self.assertEqual(lines[-1]["error"]["code"], "path_not_found")

    def test_engine_errors_map_to_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "a.png"
            _text_image(["x"], size=(200, 100)).save(path)
            with mock.patch.object(ocr, "supported", lambda: False):
                code, lines = self._run("ocr", str(path))
            self.assertEqual((code, lines[-1]["error"]["code"]), (1, "ocr_unavailable"))
            for engine_code, cli_code in (("no_language", "ocr_no_language"), ("too_small", "too_small"),
                                          ("timeout", "ocr_failed"), ("failed", "ocr_failed")):
                with mock.patch.object(ocr, "supported", lambda: True), \
                        mock.patch.object(ocr, "recognize_pil", side_effect=ocr.OcrError(engine_code)):
                    code, lines = self._run("ocr", str(path))
                self.assertEqual((code, lines[-1]["error"]["code"]), (1, cli_code), engine_code)
            path.write_bytes(b"not an image")
            with mock.patch.object(ocr, "supported", lambda: True):
                code, lines = self._run("ocr", str(path))
            self.assertEqual((code, lines[-1]["error"]["code"]), (1, "cannot_read"))


if __name__ == "__main__":
    unittest.main()
