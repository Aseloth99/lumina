"""app.core.ocr: Windows'un yerleşik OCR motoru (Windows.Media.Ocr) üstündeki ctypes/WinRT katmanı.

Motor testleri gerçek Windows OCR motoruyla çalışır (Qt yok); motor yoksa atlanır. Yazılar Pillow ile gerçek Windows
yazı tipleriyle (Arial / Segoe UI) beyaz zemine siyah çizilir. Saf işlevler (dil eşleme, platform yokken davranış)
motor olmadan da test edilir.
"""

from __future__ import annotations

import ctypes
import gc
import os
import pathlib
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from app.core import ocr  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = None

WINDOWS = sys.platform == "win32"
FONTS = pathlib.Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
OCR_PY = str(ROOT / "app" / "core" / "ocr.py")
ENGINE = WINDOWS and Image is not None and ocr.supported()
LANGS = ocr.available_languages() if ENGINE else []
EN = ocr.pick_language(["en-US", "en"]) if ENGINE else None


def _font(size: int, name: str = "arial.ttf"):
    path = FONTS / name
    if not path.exists():
        path = FONTS / "segoeui.ttf"
    return ImageFont.truetype(str(path), size)


def _canvas(width: int, height: int, items, mode: str = "RGB", bg="white", fg="black", size: int = 40):
    """`items`: [(x, y, metin)]. Döner: (görüntü, [çizilen metnin sınır kutusu])."""
    img = Image.new(mode, (width, height), bg)
    draw = ImageDraw.Draw(img)
    font = _font(size)
    boxes = []
    for x, y, text in items:
        draw.text((x, y), text, fill=fg, font=font)
        boxes.append(draw.textbbox((x, y), text, font=font))
    return img, boxes


def _bgra(img) -> bytes:
    return img.convert("RGBA").tobytes("raw", "BGRA")


def _words(result) -> list[str]:
    return [word.text.lower().strip(".,:;!?") for line in result.lines for word in line.words]


def _hits(result, expected) -> int:
    pool = _words(result)
    hits = 0
    for word in expected:
        if word.lower() in pool:
            pool.remove(word.lower())
            hits += 1
    return hits


def _rects(result) -> list:
    return [word.rect for line in result.lines for word in line.words]


def _busy_page():
    """Motoru ~100+ ms meşgul eden 3000x2000 sayfa (60 satır)."""
    items = [(100 + (i % 3) * 950, 60 + (i // 3) * 95, f"Row {i} keeps the engine busy") for i in range(60)]
    return _canvas(3000, 2000, items, size=30)[0]


def _inside(test: unittest.TestCase, rect, width: int, height: int) -> None:
    x, y, w, h = rect
    test.assertGreaterEqual(x, 0)
    test.assertGreaterEqual(y, 0)
    test.assertGreater(w, 0)
    test.assertGreater(h, 0)
    test.assertLessEqual(x + w, width + 1e-3)
    test.assertLessEqual(y + h, height + 1e-3)


def _near_box(test: unittest.TestCase, rect, box, slack: float) -> None:
    """Dikdörtgenin merkezi çizilen metnin kutusunun (`slack` px genişletilmiş) içinde olmalı."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    left, top, right, bottom = box
    test.assertTrue(left - slack <= cx <= right + slack, (rect, box))
    test.assertTrue(top - slack <= cy <= bottom + slack, (rect, box))


# --------------------------------------------------------------------------------------------------------------------
# Saf işlevler ve platform dikişi (motor gerekmez)
# --------------------------------------------------------------------------------------------------------------------


class PickLanguageTests(unittest.TestCase):
    def _pick(self, preferred, available):
        with mock.patch.object(ocr, "available_languages", return_value=list(available)):
            return ocr.pick_language(preferred)

    def test_exact_match_case_insensitive(self):
        self.assertEqual(self._pick(["en-US"], ["en-GB", "en-US"]), "en-US")
        self.assertEqual(self._pick(["EN-us"], ["en-GB", "en-US"]), "en-US")
        self.assertEqual(self._pick(["tr"], ["en-US", "tr"]), "tr")

    def test_primary_subtag_match(self):
        self.assertEqual(self._pick(["tr-TR"], ["en-US", "tr"]), "tr")
        self.assertEqual(self._pick(["en"], ["tr", "en-US"]), "en-US")
        self.assertEqual(self._pick(["en-GB"], ["tr", "en-US"]), "en-US")
        self.assertEqual(self._pick(["tr_TR"], ["tr"]), "tr")

    def test_preference_order_wins(self):
        # İlk tercih yalnızca birincil alt etiketle eşleşse bile sonraki tercihin birebir eşleşmesinden önce gelir.
        self.assertEqual(self._pick(["en-GB", "tr"], ["tr", "en-US"]), "en-US")
        self.assertEqual(self._pick(["de-DE", "tr-TR", "en"], ["en-US", "tr"]), "tr")

    def test_longest_subtag_prefix(self):
        self.assertEqual(self._pick(["zh-Hant-HK"], ["zh-Hans-CN", "zh-Hant-TW"]), "zh-Hant-TW")
        self.assertEqual(self._pick(["zh"], ["zh-Hans-CN", "zh-Hant-TW"]), "zh-Hans-CN")

    def test_no_match(self):
        self.assertIsNone(self._pick(["de-DE", "fr"], ["en-US", "tr"]))
        self.assertIsNone(self._pick([], ["en-US"]))
        self.assertIsNone(self._pick(["", "  ", None], ["en-US"]))
        self.assertIsNone(self._pick(["en-US"], []))


class OcrErrorTests(unittest.TestCase):
    def test_codes(self):
        for code in ("unsupported", "no_language", "too_small", "cancelled", "timeout", "failed"):
            error = ocr.OcrError(code, "message")
            self.assertEqual(error.code, code)
            self.assertEqual(str(error), "message")
        self.assertEqual(ocr.OcrError("bogus").code, "failed")
        self.assertIsInstance(ocr.OcrError("failed"), Exception)


class UnsupportedPlatformTests(unittest.TestCase):
    def tearDown(self):
        ocr._reset_cache()

    def _assert_unsupported(self):
        ocr._reset_cache()
        self.assertFalse(ocr.supported())
        self.assertEqual(ocr.available_languages(), [])
        self.assertIsNone(ocr.pick_language(["en-US", "tr"]))
        with self.assertRaises(ocr.OcrError) as ctx:
            ocr.recognize_bgra(bytes(64 * 64 * 4), 64, 64)
        self.assertEqual(ctx.exception.code, "unsupported")
        if Image is not None:
            with self.assertRaises(ocr.OcrError) as ctx:
                ocr.recognize_pil(Image.new("RGB", (64, 64), "white"))
            self.assertEqual(ctx.exception.code, "unsupported")

    def test_other_platform(self):
        with mock.patch.object(sys, "platform", "linux"):
            self._assert_unsupported()

    def test_windll_missing(self):
        with mock.patch.object(ctypes, "WinDLL", None, create=True):
            self._assert_unsupported()

    def test_combase_load_failure(self):
        def broken(*_args, **_kwargs):
            raise OSError("combase.dll not found")

        with mock.patch.object(ctypes, "WinDLL", broken, create=True):
            self._assert_unsupported()

    def test_import_without_windll_in_fresh_process(self):
        """Modül, Windows API'si olmayan bir ortamda da içe aktarılır; içe aktarma Pillow/numpy yüklemez."""
        code = (
            "import ctypes, importlib.util, sys\n"
            "sys.platform = 'linux'\n"
            "for name in ('windll', 'WinDLL', 'WINFUNCTYPE', 'oledll', 'OleDLL', 'WinError'):\n"
            "    if hasattr(ctypes, name):\n"
            "        delattr(ctypes, name)\n"
            f"spec = importlib.util.spec_from_file_location('lumina_ocr_probe', {OCR_PY!r})\n"
            "ocr = importlib.util.module_from_spec(spec)\n"
            "sys.modules[spec.name] = ocr\n"
            "spec.loader.exec_module(ocr)\n"
            "heavy = [m for m in ('PIL', 'numpy') if m in sys.modules]\n"
            "print(ocr.supported(), ocr.available_languages(), ocr.pick_language(['en']), heavy)\n"
            "try:\n"
            "    ocr.recognize_bgra(bytes(64 * 64 * 4), 64, 64)\n"
            "except ocr.OcrError as error:\n"
            "    print(error.code)\n"
        )
        out = subprocess.run(
            [sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60, cwd=str(ROOT),
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["False", "[]", "None", "[]", "unsupported"])


class ImportCostTests(unittest.TestCase):
    def test_import_and_queries_do_not_load_pillow_or_numpy(self):
        code = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('lumina_ocr_probe', {OCR_PY!r})\n"
            "ocr = importlib.util.module_from_spec(spec)\n"
            "sys.modules[spec.name] = ocr\n"
            "spec.loader.exec_module(ocr)\n"
            "ocr.supported(); ocr.available_languages(); ocr.pick_language(['en'])\n"
            "print(sorted(m for m in ('PIL', 'numpy') if m in sys.modules))\n"
        )
        out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "[]")


@unittest.skipUnless(Image is not None, "Pillow yok")
class ScalingPlanTests(unittest.TestCase):
    def test_target_size(self):
        with mock.patch.object(ocr, "MAX_PIXELS", 12_500_000):
            self.assertEqual(ocr._target_size(1920, 1080, 10000), (1920, 1080))
            self.assertEqual(ocr._target_size(999, 500, 10000), (1998, 1000))  # küçük: 2x
            self.assertEqual(ocr._target_size(1000, 500, 10000), (1000, 500))
            self.assertEqual(ocr._target_size(12000, 400, 10000), (10000, 333))  # MaxImageDimension
            w, h = ocr._target_size(6000, 4000, 10000)  # piksel sınırı
            self.assertLessEqual(w * h, 12_500_000)
            self.assertAlmostEqual(w / h, 1.5, places=2)
        with mock.patch.object(ocr, "MAX_PIXELS", 0):
            self.assertEqual(ocr._target_size(6000, 4000, 10000), (6000, 4000))

    def test_bgra_and_pil_paths_produce_identical_pixels(self):
        """BGRA tamponu Pillow'a kanalları takaslı eşlenir; sonuç PIL yolundaki Bgra8 baytlarıyla birebir aynı olmalı."""
        img = Image.effect_noise((300, 120), 60).convert("RGB")
        red = img.getchannel(0)
        img = Image.merge("RGB", (red, Image.eval(red, lambda v: 255 - v), Image.new("L", img.size, 77)))
        bgra = img.convert("RGBA").tobytes("raw", "BGRA")
        for size in ((300, 120), (1200, 480)):  # 2x büyütme yolu ve 1200 px'de doğrudan yol
            source = img if size == (300, 120) else img.resize(size)
            data = bgra if size == (300, 120) else source.convert("RGBA").tobytes("raw", "BGRA")
            a = ocr._bgra_pixels(data, source.width, source.height, source.width * 4, 10000)
            b = ocr._pil_pixels(source, 10000)
            self.assertEqual(a[1:], b[1:])
            for channel in range(3):  # 4. bayt yok sayılır (alfa kipi Ignore; Pillow RGBX'te 255, BGRX'te 0 yazar)
                self.assertEqual(bytes(a[0])[channel::4], bytes(b[0])[channel::4])
        # Bgra8 baytları gerçekten B, G, R sırasında
        one = Image.new("RGB", (1200, 50), (10, 20, 30))
        pixels = ocr._pil_pixels(one, 10000)[0]
        self.assertEqual(bytes(pixels[:3]), bytes([30, 20, 10]))
        # Opak, ölçeksiz, dolgusuz bytes: kopyalanmadan aynı nesne motora gider
        data = one.convert("RGBA").tobytes("raw", "BGRA")
        self.assertIs(ocr._bgra_pixels(data, 1200, 50, 4800, 10000)[0], data)

    def test_pad_after_downscale(self):
        img = Image.new("L", (20000, 50), 255)
        size = ocr._target_size(*img.size, 10000)
        self.assertEqual(size, (10000, 25))
        work = ocr._resize_pad(img, size)
        self.assertEqual(work.size, (10000, ocr.MIN_EDGE))


# --------------------------------------------------------------------------------------------------------------------
# Gerçek motor
# --------------------------------------------------------------------------------------------------------------------


@unittest.skipUnless(ENGINE, "Windows OCR motoru yok")
class EngineTests(unittest.TestCase):
    def test_supported_and_languages(self):
        self.assertTrue(ocr.supported())
        self.assertTrue(LANGS)
        for tag in LANGS:
            self.assertIsInstance(tag, str)
            self.assertTrue(tag)
        self.assertEqual(ocr.pick_language([LANGS[0]]), LANGS[0])

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_english_two_lines(self):
        img, boxes = _canvas(900, 220, [(30, 30, "Lumina reads text 2026"), (30, 130, "Second line arrives later")])
        result = ocr.recognize_pil(img, language=EN)
        self.assertEqual(result.language, EN)
        self.assertGreaterEqual(_hits(result, ["Lumina", "reads", "text", "2026"]), 3, result.text)
        self.assertGreaterEqual(_hits(result, ["Second", "line", "arrives", "later"]), 3, result.text)
        self.assertEqual(len(result.lines), 2, result.text)
        self.assertEqual(result.text, "\n".join(line.text for line in result.lines))
        first, second = result.lines
        self.assertLess(first.rect[1] + first.rect[3] / 2, second.rect[1] + second.rect[3] / 2)  # dikey sıra
        for line, box in zip(result.lines, boxes):
            _inside(self, line.rect, 900, 220)
            _near_box(self, line.rect, box, 12)
            self.assertTrue(line.words)
            for word in line.words:
                _inside(self, word.rect, 900, 220)
            # Satır dikdörtgeni = sözcüklerin birleşimi
            x0 = min(w.rect[0] for w in line.words)
            x1 = max(w.rect[0] + w.rect[2] for w in line.words)
            self.assertAlmostEqual(line.rect[0], x0, places=3)
            self.assertAlmostEqual(line.rect[0] + line.rect[2], x1, places=3)
        self.assertTrue(result.angle is None or abs(result.angle) < 2.0, result.angle)

    @unittest.skipUnless("tr" in LANGS or ocr.pick_language(["tr"]), "Türkçe OCR dili kurulu değil")
    def test_turkish_letters(self):
        img, _ = _canvas(900, 140, [(30, 40, "Çağrı Işık Gölü Şişli")])
        result = ocr.recognize_pil(img, language="tr")
        self.assertEqual(result.language, ocr.pick_language(["tr"]))
        words = [w.text for line in result.lines for w in line.words]
        # 5 ayrı süreçte (1x ve 2x boyutta) dördü de her seferinde birebir doğru çıktı (noktalı/noktasız I, ğ, ş, ö, ç)
        for expected in ("Çağrı", "Işık", "Gölü", "Şişli"):
            self.assertIn(expected, words, result.text)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_bgra_matches_pil_and_honours_stride_padding(self):
        img, _ = _canvas(333, 120, [(10, 30, "Stride 42")], size=36)
        tight = _bgra(img)
        stride = 1336  # 333 * 4 = 1332 + 4 bayt dolgu
        padded = bytearray(stride * 120)
        for row in range(120):
            padded[row * stride:row * stride + 1332] = tight[row * 1332:(row + 1) * 1332]
            padded[row * stride + 1332:(row + 1) * stride] = b"\x00\x7f\xff\x13"  # çöp dolgu yok sayılmalı
        reference = ocr.recognize_pil(img, language=EN)
        for data in (bytes(padded), memoryview(padded), padded):
            result = ocr.recognize_bgra(data, 333, 120, stride=stride, language=EN)
            self.assertEqual(result.text, reference.text)
            self.assertEqual(_rects(result), _rects(reference))
        self.assertGreaterEqual(_hits(reference, ["Stride", "42"]), 2, reference.text)
        # Son satırın dolgusu eksik tampon da kabul edilir (stride*(h-1) + w*4)
        short = bytes(padded[: stride * 119 + 1332])
        self.assertEqual(ocr.recognize_bgra(short, 333, 120, stride=stride, language=EN).text, reference.text)

    def test_bgra_argument_errors(self):
        with self.assertRaises(ValueError):
            ocr.recognize_bgra(bytes(100 * 100 * 4), 100, 100, stride=396)
        with self.assertRaises(ValueError):
            ocr.recognize_bgra(bytes(100 * 99 * 4), 100, 100)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_premultiplied_transparency_composited_over_white(self):
        # Saydam zemin (önceden çarpılmış: 0,0,0,0) + opak siyah yazı. Beyaz zemine oturtulmasa siyah üstüne siyah olurdu.
        mask = Image.new("L", (700, 140), 0)
        draw = ImageDraw.Draw(mask)
        draw.text((20, 40), "Transparent label 77", fill=255, font=_font(40))
        zero = Image.new("L", mask.size, 0)
        bgra = Image.merge("RGBA", (zero, zero, zero, mask)).tobytes("raw", "RGBA")  # B=G=R=0, A=maske
        result = ocr.recognize_bgra(bgra, 700, 140, language=EN)
        self.assertGreaterEqual(_hits(result, ["Transparent", "label", "77"]), 2, result.text)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_colour_text_survives(self):
        # Parlaklığı yakın renk çifti: luma ile griye çevrilince motor hiçbir şey bulamıyor (denendi); renkli (Bgra8)
        # verildiği için okunur. BGRA yolu da aynı sonucu vermeli (kanal sırası doğru).
        img, _ = _canvas(1100, 140, [(20, 50, "Colour contrast check 314")], bg=(222, 170, 44), fg=(102, 244, 91))
        result = ocr.recognize_pil(img, language=EN)
        self.assertGreaterEqual(_hits(result, ["Colour", "contrast", "check", "314"]), 3, result.text)
        self.assertEqual(ocr.recognize_bgra(_bgra(img), 1100, 140, language=EN).text, result.text)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_downscale_beyond_max_dimension(self):
        _ok, max_dim = ocr._probe_engine()
        width = max_dim + 2000
        items = [(200, 150, "Left side words"), (width - 2400, 150, "Right edge 9081")]
        img, boxes = _canvas(width, 400, items, size=70)
        seen = []
        real = ocr._run_engine

        def spy(pixels, w, h, *args):
            seen.append((w, h))
            return real(pixels, w, h, *args)

        with mock.patch.object(ocr, "_run_engine", spy):
            result = ocr.recognize_bgra(_bgra(img), width, 400, language=EN)
        self.assertLessEqual(max(seen[0]), max_dim)
        self.assertGreaterEqual(_hits(result, ["Left", "side", "words", "Right", "edge", "9081"]), 5, result.text)
        for line in result.lines:
            _inside(self, line.rect, width, 400)
        right = [w for line in result.lines for w in line.words if w.text.lower() == "edge"]
        self.assertTrue(right, result.text)
        _near_box(self, right[0].rect, boxes[1], 40)  # kaynak piksellere geri ölçeklendi

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_pixel_cap_downscale_maps_rects_back(self):
        img, boxes = _canvas(2000, 1000, [(1300, 800, "Corner note 55")], size=60)
        seen = []
        real = ocr._run_engine

        def spy(pixels, w, h, *args):
            seen.append((w, h))
            return real(pixels, w, h, *args)

        with mock.patch.object(ocr, "MAX_PIXELS", 1_000_000), mock.patch.object(ocr, "_run_engine", spy):
            result = ocr.recognize_pil(img, language=EN)
        self.assertLessEqual(seen[0][0] * seen[0][1], 1_000_000)
        self.assertGreaterEqual(_hits(result, ["Corner", "note", "55"]), 2, result.text)
        self.assertEqual(len(result.lines), 1, result.text)
        _near_box(self, result.lines[0].rect, boxes[0], 12)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_small_image_is_upscaled_and_rects_map_back(self):
        img, boxes = _canvas(320, 70, [(8, 22, "Tiny label 314")], size=16)
        seen = []
        real = ocr._run_engine

        def spy(pixels, w, h, *args):
            seen.append((w, h))
            return real(pixels, w, h, *args)

        with mock.patch.object(ocr, "_run_engine", spy):
            result = ocr.recognize_pil(img, language=EN)
        self.assertEqual(seen, [(640, 140)])
        self.assertGreaterEqual(_hits(result, ["Tiny", "label", "314"]), 2, result.text)
        for line in result.lines:
            _inside(self, line.rect, 320, 70)
            _near_box(self, line.rect, boxes[0], 6)

    def test_too_small(self):
        for size in ((39, 200), (200, 39), (0, 0)):
            with self.assertRaises(ocr.OcrError) as ctx:
                ocr.recognize_bgra(bytes(max(1, size[0] * size[1] * 4)), size[0], size[1])
            self.assertEqual(ctx.exception.code, "too_small")
        with self.assertRaises(ocr.OcrError) as ctx:
            ocr.recognize_pil(Image.new("RGB", (30, 300), "white"))
        self.assertEqual(ctx.exception.code, "too_small")
        # Tam sınır kabul edilir
        result = ocr.recognize_pil(Image.new("RGB", (40, 40), "white"))
        self.assertEqual(result.lines, ())

    def test_blank_image(self):
        result = ocr.recognize_pil(Image.new("RGB", (800, 600), "white"))
        self.assertEqual(result.text, "")
        self.assertEqual(result.lines, ())
        self.assertIn(result.language, LANGS)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_pil_modes(self):
        base, _ = _canvas(700, 140, [(20, 40, "Modes work fine 808")])
        transparent = Image.new("RGBA", base.size, (0, 0, 0, 0))
        ImageDraw.Draw(transparent).text((20, 40), "Modes work fine 808", fill=(0, 0, 0, 255), font=_font(40))
        gray = base.convert("L")
        la = Image.merge("LA", (Image.new("L", base.size, 0), Image.eval(gray, lambda v: 255 - v)))
        wide16 = gray.convert("I").point(lambda v: v * 200).convert("I;16")  # 0..51000: 8 bite gerilmeli
        variants = {
            "RGBA": transparent,
            "L": gray,
            "P": base.convert("P"),
            "LA": la,
            "1": gray.convert("1"),
            "I": gray.convert("I"),
            "I;16": wide16,
            "F": gray.convert("F"),
            "CMYK": base.convert("CMYK"),
        }
        for mode, image in variants.items():
            with self.subTest(mode=mode):
                self.assertEqual(image.mode, mode)
                result = ocr.recognize_pil(image, language=EN)
                self.assertGreaterEqual(_hits(result, ["Modes", "work", "fine", "808"]), 3, (mode, result.text))
        self.assertEqual(transparent.mode, "RGBA")  # girdi değişmedi

    def test_cancel_preset(self):
        img, _ = _canvas(700, 140, [(20, 40, "Never read")])
        event = threading.Event()
        event.set()
        for call in (
            lambda: ocr.recognize_pil(img, cancel=event),
            lambda: ocr.recognize_bgra(_bgra(img), 700, 140, cancel=event),
        ):
            with self.assertRaises(ocr.OcrError) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "cancelled")

    def test_cancel_while_running(self):
        """Motor çalışırken kurulan iptal: IAsyncInfo.Cancel + Close, 'cancelled'; ardından motor kullanılabilir kalır."""
        img = _busy_page()
        data = _bgra(img)
        event = threading.Event()
        real_wait = ocr._wait
        states = []

        def wait(api, operation, cancel, deadline):
            info = api.query(operation, ocr._IID_IAsyncInfo, "IAsyncInfo")
            try:
                states.append(ocr._async_status(api, info))
            finally:
                api.release(info)
            cancel.set()
            return real_wait(api, operation, cancel, deadline)

        with mock.patch.object(ocr, "_wait", wait):
            with self.assertRaises(ocr.OcrError) as ctx:
                ocr.recognize_bgra(data, 3000, 2000, cancel=event)
        self.assertEqual(ctx.exception.code, "cancelled")
        self.assertEqual(states, [ocr._ASYNC_STARTED])
        self.assertTrue(ocr.recognize_pil(img).lines)

    def test_timeout(self):
        img, _ = _canvas(700, 140, [(20, 40, "Too late")])
        with self.assertRaises(ocr.OcrError) as ctx:
            ocr.recognize_pil(img, timeout=0)
        self.assertEqual(ctx.exception.code, "timeout")

    def test_timeout_while_running(self):
        img = _busy_page()
        real_wait = ocr._wait
        real_cancel = ocr._cancel_and_close
        cancelled = []

        def wait(api, operation, cancel, deadline):
            return real_wait(api, operation, cancel, time.monotonic() + 0.005)  # motor başladıktan hemen sonra dolar

        def cancel_and_close(api, info):
            cancelled.append(ocr._async_status(api, info))
            real_cancel(api, info)

        with mock.patch.object(ocr, "_wait", wait), mock.patch.object(ocr, "_cancel_and_close", cancel_and_close):
            with self.assertRaises(ocr.OcrError) as ctx:
                ocr.recognize_pil(img)
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertEqual(cancelled, [ocr._ASYNC_STARTED])  # gerçekten çalışırken iptal edildi

    def test_unknown_language_falls_back(self):
        img, _ = _canvas(800, 140, [(20, 40, "Fallback language 123")])
        result = ocr.recognize_pil(img, language="xx-YY")
        self.assertIn(result.language, LANGS)
        self.assertGreaterEqual(_hits(result, ["Fallback", "language", "123"]), 2, result.text)
        default = ocr.recognize_pil(img)
        self.assertEqual(result.language, default.language)

    def test_regional_tag_maps_to_installed_language(self):
        if "tr" in LANGS:
            img, _ = _canvas(600, 140, [(20, 40, "Ölçü 12")])
            self.assertEqual(ocr.recognize_pil(img, language="tr-TR").language, "tr")
        if EN:
            img, _ = _canvas(600, 140, [(20, 40, "Region 12")])
            self.assertEqual(ocr.recognize_pil(img, language=EN.split("-")[0]).language, EN)

    def test_no_language_installed(self):
        with mock.patch.object(ocr, "_list_languages", return_value=[]):
            with self.assertRaises(ocr.OcrError) as ctx:
                ocr.recognize_pil(Image.new("RGB", (200, 200), "white"))
        self.assertEqual(ctx.exception.code, "no_language")

    def test_hresult_failure_is_readable(self):
        with self.assertRaises(ocr.OcrError) as ctx:
            ocr._api().factory("Windows.Media.Ocr.NoSuchClass", ocr._IID_IOcrEngineStatics)
        self.assertEqual(ctx.exception.code, "failed")
        self.assertRegex(str(ctx.exception), r"HRESULT 0x[0-9A-F]{8}")

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_two_threads_concurrently(self):
        jobs = {
            "a": _canvas(800, 140, [(20, 40, "Alpha thread 1357")])[0],
            "b": _canvas(1200, 140, [(20, 40, "Bravo thread 2468")])[0],  # biri büyütülür, biri doğrudan gider
        }
        expected = {"a": ["Alpha", "thread", "1357"], "b": ["Bravo", "thread", "2468"]}
        barrier = threading.Barrier(2)
        results: dict[str, list] = {"a": [], "b": []}
        errors = []

        def work(key):
            try:
                barrier.wait(timeout=10)
                image = jobs[key]
                for _ in range(6):
                    results[key].append(ocr.recognize_bgra(_bgra(image), image.width, image.height, language=EN))
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        threads = [threading.Thread(target=work, args=(key,)) for key in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(errors, [])
        for key, items in results.items():
            self.assertEqual(len(items), 6)
            for result in items:
                self.assertGreaterEqual(_hits(result, expected[key]), 2, result.text)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_sta_thread(self):
        """Qt ana iş parçacığı gibi STA olan iş parçacığı: RoInitialize RPC_E_CHANGED_MODE döner, tanıma yine çalışır."""
        out = {}
        img, _ = _canvas(800, 140, [(20, 40, "Apartment check 4242")])

        def work():
            ole32 = ctypes.WinDLL("ole32")
            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            ole32.CoInitializeEx.restype = ctypes.c_long
            out["co"] = ole32.CoInitializeEx(None, 0x2) & 0xFFFFFFFF  # COINIT_APARTMENTTHREADED
            try:
                api = ocr._api()
                owned = api.initialize()
                if owned:
                    api.RoUninitialize()
                out["owned"] = owned
                out["result"] = ocr.recognize_pil(img, language=EN)
            except Exception as error:  # noqa: BLE001
                out["error"] = error
            finally:
                ole32.CoUninitialize()

        thread = threading.Thread(target=work)
        thread.start()
        thread.join(60)
        self.assertNotIn("error", out, out.get("error"))
        self.assertEqual(out["co"], 0)
        self.assertFalse(out["owned"])
        self.assertGreaterEqual(_hits(out["result"], ["Apartment", "check", "4242"]), 2, out["result"].text)

    def test_abi_interfaces(self):
        """Tablodaki her IID'yi gerçek nesnelerde QueryInterface ile, vtable yuvalarını getter'larla doğrular."""
        api = ocr._api()
        img, _ = _canvas(400, 100, [(10, 25, "ABI 7")], size=40)
        pixels = img.tobytes("raw", "BGRX")
        with ocr._Apartment(api):
            statics = api.factory(ocr._CLS_OCR_ENGINE, ocr._IID_IOcrEngineStatics)
            engine = bitmap = op = result = None
            held = []
            try:
                engine, tag = ocr._create_engine(api, statics, None)
                held.append(api.query(engine, ocr._IID_IOcrEngine, "IOcrEngine"))
                self.assertIn(tag, LANGS)
                bitmap = ocr._create_bitmap(api, pixels, 400, 100, ocr._PIXEL_BGRA8)
                held.append(api.query(bitmap, ocr._IID_ISoftwareBitmap, "ISoftwareBitmap"))
                values = []
                for slot in (
                    ocr._ISoftwareBitmap.get_BitmapPixelFormat, ocr._ISoftwareBitmap.get_BitmapAlphaMode,
                    ocr._ISoftwareBitmap.get_PixelWidth, ocr._ISoftwareBitmap.get_PixelHeight,
                ):
                    value = ctypes.c_int()
                    api.check(api.call(bitmap, slot, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(value)), "getter")
                    values.append(value.value)
                self.assertEqual(values, [ocr._PIXEL_BGRA8, ocr._ALPHA_IGNORE, 400, 100])
                op = api.out_ptr(engine, ocr._IOcrEngine.RecognizeAsync, "RecognizeAsync", (ctypes.c_void_p,), bitmap)
                result = ocr._wait(api, op, None, time.monotonic() + 30)
                held.append(api.query(result, ocr._IID_IOcrResult, "IOcrResult"))
                self.assertIn("ABI", api.get_string(result, ocr._IOcrResult.get_Text, "OcrResult.Text"))
                lines = api.out_ptr(result, ocr._IOcrResult.get_Lines, "Lines")
                held.append(lines)
                line = api.vector_at(lines, 0, "Lines")
                held.append(line)
                held.append(api.query(line, ocr._IID_IOcrLine, "IOcrLine"))
                words = api.out_ptr(line, ocr._IOcrLine.get_Words, "Words")
                held.append(words)
                word = api.vector_at(words, 0, "Words")
                held.append(word)
                held.append(api.query(word, ocr._IID_IOcrWord, "IOcrWord"))
                language = api.out_ptr(engine, ocr._IOcrEngine.get_RecognizerLanguage, "RecognizerLanguage")
                held.append(language)
                held.append(api.query(language, ocr._IID_ILanguage, "ILanguage"))
                self.assertEqual(ocr._language_tag(api, language), tag)
                crypto = api.factory(ocr._CLS_CRYPTO_BUFFER, ocr._IID_ICryptographicBufferStatics)
                held.append(crypto)
                buffer = api.out_ptr(
                    crypto, ocr._ICryptographicBufferStatics.CreateFromByteArray, "CreateFromByteArray",
                    (ctypes.c_uint32, ctypes.c_void_p), 3, ctypes.cast(ctypes.c_char_p(b"abc"), ctypes.c_void_p),
                )
                held.append(buffer)
                held.append(api.query(buffer, ocr._IID_IBuffer, "IBuffer"))
                length = ctypes.c_uint32()
                hr = api.call(buffer, ocr._IBuffer.get_Length, (ctypes.POINTER(ctypes.c_uint32),), ctypes.byref(length))
                api.check(hr, "IBuffer.Length")
                self.assertEqual(length.value, 3)
                held.append(api.factory(ocr._CLS_LANGUAGE, ocr._IID_ILanguageFactory))
                supported_flag = ctypes.c_bool()
                hr = api.call(
                    statics, ocr._IOcrEngineStatics.IsLanguageSupported, (ctypes.c_void_p, ctypes.POINTER(ctypes.c_bool)),
                    language, ctypes.byref(supported_flag),
                )
                api.check(hr, "IsLanguageSupported")
                self.assertTrue(supported_flag.value)
            finally:
                for ptr in reversed(held):
                    api.release(ptr)
                for ptr in (result, op, bitmap, engine, statics):
                    api.release(ptr)

    @unittest.skipUnless(EN, "İngilizce OCR dili kurulu değil")
    def test_no_handle_or_memory_growth(self):
        img, _ = _canvas(900, 160, [(20, 30, "Leak check line one"), (20, 95, "Second row 2026")])
        data = _bgra(img)
        for _ in range(5):  # ısınma: motor DLL'leri, dil modelleri
            ocr.recognize_bgra(data, 900, 160, language=EN)
        gc.collect()
        handles0, private0 = _process_handles(), _private_bytes()
        for _ in range(50):
            result = ocr.recognize_bgra(data, 900, 160, language=EN)
        gc.collect()
        handles1, private1 = _process_handles(), _private_bytes()
        self.assertGreaterEqual(_hits(result, ["Leak", "check", "line", "one"]), 3, result.text)
        self.assertLess(handles1 - handles0, 50, (handles0, handles1))
        self.assertLess(private1 - private0, 30 * 2**20, (private0, private1))


class _PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage",
        )
    ]


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.GetProcessHandleCount.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_uint32]
    return k32


def _process_handles() -> int:
    k32 = _kernel32()
    count = ctypes.c_uint32()
    if not k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(count)):
        raise ctypes.WinError(ctypes.get_last_error())
    return count.value


def _private_bytes() -> int:
    k32 = _kernel32()
    counters = _PMC()
    counters.cb = ctypes.sizeof(counters)
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.PrivateUsage


if __name__ == "__main__":
    unittest.main()
