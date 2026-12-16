"""Fotoğraf ayarları çekirdeği (app/core/adjust.py): ton sürgüleri, keskinlik, döndürme, düzleştirme, kırpma, otomatik.

Qt gerekmez; görüntüler bellekte üretilir. Kurallar:

* kimlik: ayarsız `apply` pikselleri bit bit korur; ton alanları 0 iken `apply_tone` hiçbir şeyi değiştirmez,
* her sürgü tekdüzedir, ±100'de belirgin, ±30'da ölçülüdür; siyah siyah, beyaz beyaz kalır (pozlama / sıcaklık dışında),
* düzleştirme boş köşe bırakmaz, en-boy oranını korur, 0° tam kimliktir,
* otomatik öneri iyi pozlanmış görüntüde küçük, karanlıkta pozlamayı / koyu tonları, soluk görüntüde kontrastı artırır;
  düz zeminli belgeye / slayta dokunmaz, düz siyah / beyaz kenarlığı ölçmez, açık tonları patlatmaz, kontrastı düşürmez,
* keskinlik ve saydamlıklı düzleştirme önizlemede (fast=True, küçük görüntü) ve kayıtta aynı sonucu verir; kırpılmış
  önizlemede bunun için `reduction` (önizleme kaynağının küçültme katsayısı) verilir.

Çalıştırma (proje kökünden):  python -m unittest tests.test_adjust -v
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import subprocess
import sys
import time
import tracemalloc
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from app.core import adjust, image_edit  # noqa: E402
from app.core.adjust import LUMA, RANGES, TONE_FIELDS, Adjust  # noqa: E402

LUMA_ROW = np.array(LUMA, dtype=np.float64)


def photo(height: int = 240, width: int = 360, seed: int = 7) -> np.ndarray:
    """Fotoğraf benzeri RGB: yumuşak geçişler + doku + gürültü; tüm ton aralığını kullanır, ortalaması orta griye yakın."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    u, v = xx / width, yy / height
    luma = 0.5 + 0.34 * np.sin(2.3 * np.pi * u + 0.4) * np.cos(1.7 * np.pi * v) + 0.14 * np.sin(9 * np.pi * (u + v))
    red = luma + 0.10 * np.sin(3 * np.pi * v)
    green = luma + 0.06 * np.cos(4 * np.pi * u)
    blue = luma - 0.10 * np.sin(2 * np.pi * (u - v))
    rgb = np.stack([red, green, blue], axis=2) * 255.0 + rng.normal(0.0, 5.0, (height, width, 3))
    return np.clip(rgb, 0, 255).astype(np.uint8)


def gray_ramp() -> np.ndarray:
    """1x256 gri rampa: sütun i = (i, i, i)."""
    return np.repeat(np.arange(256, dtype=np.uint8)[None, :, None], 3, axis=2)


def gray(value: int, adj: Adjust) -> np.ndarray:
    return adjust.apply_tone(np.full((2, 2, 3), value, dtype=np.uint8), adj)[0, 0]


def luma_of(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., :3].astype(np.float64) @ LUMA_ROW


def to_linear(value: float) -> float:
    c = value / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


class AdjustValueTest(unittest.TestCase):
    def test_contract_constants(self) -> None:
        self.assertEqual(
            TONE_FIELDS, ("exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness")
        )
        self.assertEqual(set(RANGES), set(TONE_FIELDS) | {"straighten"})
        for name in ("exposure", "contrast", "highlights", "shadows", "saturation", "temperature"):
            self.assertEqual(RANGES[name], (-100, 100))
        self.assertEqual(RANGES["sharpness"], (0, 100))
        self.assertEqual(RANGES["straighten"], (-15.0, 15.0))
        self.assertEqual(
            [f.name for f in dataclasses.fields(Adjust)],
            [*TONE_FIELDS, "straighten", "rotation", "crop"],
        )

    def test_default_is_identity_and_frozen(self) -> None:
        adj = Adjust()
        self.assertTrue(adj.is_identity())
        self.assertTrue(adj.tone_is_identity())
        with self.assertRaises(dataclasses.FrozenInstanceError):
            adj.exposure = 5  # type: ignore[misc]
        self.assertEqual(Adjust(exposure=3), Adjust(exposure=3))
        self.assertEqual(hash(Adjust(crop=(0.1, 0.2, 0.9, 0.8))), hash(Adjust(crop=(0.1, 0.2, 0.9, 0.8))))

    def test_identity_checks_per_field(self) -> None:
        for name in TONE_FIELDS:
            adj = Adjust(**{name: 10})
            self.assertFalse(adj.is_identity(), name)
            self.assertFalse(adj.tone_is_identity(), name)
        for adj in (Adjust(straighten=0.5), Adjust(rotation=90), Adjust(crop=(0.1, 0.0, 1.0, 1.0))):
            self.assertFalse(adj.is_identity(), adj)
            self.assertTrue(adj.tone_is_identity(), adj)
        self.assertTrue(Adjust(crop=(0.0, 0.0, 1.0, 1.0)).is_identity(), "tam çerçeve kırpma hiçbir şeyi değiştirmez")
        self.assertTrue(Adjust(rotation=360).is_identity())
        self.assertTrue(Adjust(sharpness=-20).is_identity(), "aralık dışı keskinlik 0'a çekilir")

    def test_clamped_forces_every_field_into_range(self) -> None:
        wild = Adjust(
            exposure=500, contrast=-500, highlights=101, shadows=-101, saturation=1e9, temperature=-1e9,  # type: ignore[arg-type]
            sharpness=-5, straighten=99.0, rotation=450, crop=(-0.5, 0.2, 7.0, 0.9),
        ).clamped()
        self.assertEqual(
            (wild.exposure, wild.contrast, wild.highlights, wild.shadows, wild.saturation, wild.temperature),
            (100, -100, 100, -100, 100, -100),
        )
        self.assertEqual(wild.sharpness, 0)
        self.assertEqual(wild.straighten, 15.0)
        self.assertEqual(wild.rotation, 90)
        self.assertEqual(wild.crop, (0.0, 0.2, 1.0, 0.9))
        self.assertEqual(Adjust(sharpness=250, straighten=-99).clamped(), Adjust(sharpness=100, straighten=-15.0))
        for name in TONE_FIELDS:
            self.assertIsInstance(getattr(Adjust(**{name: 12.6}).clamped(), name), int)  # type: ignore[arg-type]

    def test_clamped_normalises_rotation_and_odd_values(self) -> None:
        for given, expected in ((0, 0), (90, 90), (180, 180), (270, 270), (360, 0), (-90, 270), (-180, 180), (450, 90),
                                (91, 90), (134, 90), (136, 180), (720, 0)):
            self.assertEqual(Adjust(rotation=given).clamped().rotation, expected, given)
        nan = Adjust(exposure=float("nan"), straighten=float("nan"), rotation=float("inf")).clamped()  # type: ignore[arg-type]
        self.assertEqual((nan.exposure, nan.straighten, nan.rotation), (0, 0.0, 0))
        self.assertEqual(Adjust(crop=(0.9, 0.8, 0.1, 0.2)).clamped().crop, (0.1, 0.2, 0.9, 0.8), "ters verilen kutu düzelir")
        self.assertIsNone(Adjust(crop=None).clamped().crop)
        self.assertEqual(Adjust(exposure=20, crop=(0.1, 0.1, 0.5, 0.5)).clamped(), Adjust(exposure=20, crop=(0.1, 0.1, 0.5, 0.5)))

    def test_module_has_no_qt_and_loads_numpy_lazily(self) -> None:
        source = (ROOT / "app" / "core" / "adjust.py").read_text(encoding="utf-8")
        self.assertNotIn("PyQt", source)
        code = (
            "import sys; import app.core.adjust as a; a.Adjust(exposure=5).clamped().is_identity();"
            "print(int('numpy' in sys.modules), int('cv2' in sys.modules), int(any(m.startswith('PyQt') for m in sys.modules)))"
        )
        out = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=120
        )
        self.assertEqual(out.stdout.split(), ["0", "0", "0"], out.stderr)


class IdentityTest(unittest.TestCase):
    def test_apply_without_adjustments_returns_an_equal_new_array(self) -> None:
        for channels in (3, 4):
            src = np.random.default_rng(channels).integers(0, 256, (37, 53, channels), dtype=np.uint8)
            keep = src.copy()
            for fast in (False, True):
                out = adjust.apply(src, Adjust(), fast=fast)
                self.assertTrue(np.array_equal(out, keep))
                self.assertFalse(np.shares_memory(out, src), "her zaman yeni dizi")
                self.assertEqual(out.dtype, np.uint8)
            self.assertTrue(np.array_equal(src, keep))

    def test_zero_tone_leaves_pixels_bit_identical(self) -> None:
        src = photo()
        for adj in (Adjust(), Adjust(straighten=7.0), Adjust(rotation=90, crop=(0.2, 0.2, 0.8, 0.8)), Adjust(sharpness=-3)):
            out = adjust.apply_tone(src, adj)
            self.assertTrue(np.array_equal(out, src), adj)
            self.assertFalse(np.shares_memory(out, src))

    def test_geometry_functions_return_new_arrays_too(self) -> None:
        src = photo(40, 60)
        for adj in (Adjust(), Adjust(crop=(0.0, 0.0, 0.5, 0.5)), Adjust(rotation=180)):
            self.assertFalse(np.shares_memory(adjust.apply_geometry(src, adj), src), adj)

    def test_read_only_input_is_accepted_and_never_modified(self) -> None:
        src = photo(64, 80)
        keep = src.copy()
        src.setflags(write=False)
        full = Adjust(exposure=20, contrast=10, highlights=-30, shadows=30, saturation=20, temperature=10, sharpness=40,
                      straighten=3.0, rotation=90, crop=(0.1, 0.1, 0.9, 0.9))
        adjust.apply(src, full)
        adjust.apply(src, full, fast=True)
        adjust.auto_adjust(src)
        self.assertTrue(np.array_equal(src, keep))

    def test_bad_input_is_rejected(self) -> None:
        for bad in (np.zeros((4, 4), np.uint8), np.zeros((4, 4, 2), np.uint8), np.zeros((4, 4, 3), np.float32),
                    np.zeros((0, 4, 3), np.uint8)):
            with self.assertRaises(ValueError):
                adjust.apply(bad, Adjust(exposure=5))
            with self.assertRaises(ValueError):
                adjust.apply_tone(bad, Adjust())


class ToneTest(unittest.TestCase):
    VALUES = tuple(range(-100, 101, 10))

    def _ramp(self, **fields: int) -> np.ndarray:
        return adjust.apply_tone(gray_ramp(), Adjust(**fields))[0, :, 0].astype(int)

    def test_every_slider_is_monotonic_along_a_ramp(self) -> None:
        for name in ("exposure", "contrast", "highlights", "shadows"):
            for value in self.VALUES:
                out = adjust.apply_tone(gray_ramp(), Adjust(**{name: value}))
                self.assertTrue(np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(out[..., 1], out[..., 2]))
                self.assertGreaterEqual(int(np.diff(out[0, :, 0].astype(int)).min()), 0, f"{name}={value}")

    def test_sliders_are_monotonic_in_their_value(self) -> None:
        ramp = gray_ramp()
        for name in ("exposure", "highlights", "shadows"):
            previous = None
            for value in range(-100, 101, 5):
                current = adjust.apply_tone(ramp, Adjust(**{name: value}))[0, :, 0].astype(int)
                if previous is not None:
                    self.assertGreaterEqual(int((current - previous).min()), 0, f"{name}: {value}")
                previous = current

    def test_exposure_spans_about_two_stops_each_way(self) -> None:
        up, down = self._ramp(exposure=100), self._ramp(exposure=-100)
        for level in (20, 40, 60):  # omuzun altında: tam kazanç
            self.assertAlmostEqual(to_linear(up[level]) / to_linear(level), 4.0, delta=0.5, msg=level)
        for level in (128, 200, 255):
            self.assertAlmostEqual(to_linear(down[level]) / to_linear(level), 0.25, delta=0.02, msg=level)
        self.assertEqual((up[0], up[255], down[0]), (0, 255, 0), "siyah siyah kalır; aydınlatırken beyaz beyaz kalır")

    def test_exposure_brightening_uses_a_shoulder_instead_of_clipping(self) -> None:
        up = self._ramp(exposure=100)
        # Saf 4x kazanç 137'nin üstündeki her değeri 255'e yapıştırırdı: omuz parlak tonları ayrı tutar.
        self.assertGreater(len(set(up[128:].tolist())), 25)
        self.assertLess(up[200], 255)
        self.assertTrue(np.all(np.diff(up[:250]) >= 0) and up[128] > 200)

    def test_exposure_is_gentle_at_thirty(self) -> None:
        self.assertTrue(15 <= self._ramp(exposure=30)[128] - 128 <= 45)
        self.assertTrue(15 <= 128 - self._ramp(exposure=-30)[128] <= 45)

    def test_contrast_pivots_around_mid_grey(self) -> None:
        for value in self.VALUES:
            out = self._ramp(contrast=value)
            self.assertLessEqual(abs(out[127] - 127), 1, value)
            self.assertLessEqual(abs(out[128] - 128), 1, value)
            self.assertEqual((out[0], out[255]), (0, 255), value)
        more, less = self._ramp(contrast=100), self._ramp(contrast=-100)
        self.assertLess(more[64], 64 - 20)
        self.assertGreater(more[192], 192 + 20)
        self.assertGreater(less[64], 64 + 20)
        self.assertLess(less[192], 192 - 20)
        mild = self._ramp(contrast=30)
        self.assertTrue(4 <= 64 - mild[64] <= 20 and 4 <= mild[192] - 192 <= 20)

    def test_highlights_move_bright_tones_only(self) -> None:
        for value in self.VALUES:
            out = self._ramp(highlights=value)
            self.assertTrue(np.array_equal(out[:65], np.arange(65)), f"koyu piksel oynamaz ({value})")
            self.assertLessEqual(int(np.abs(out[:77] - np.arange(77)).max()), 1)
            self.assertEqual((out[0], out[255]), (0, 255))
        recover, boost = self._ramp(highlights=-100), self._ramp(highlights=100)
        self.assertLess(recover[200], 200 - 25)
        self.assertGreater(boost[200], 200 + 12)
        self.assertTrue(3 <= 200 - self._ramp(highlights=-30)[200] <= 20)

    def test_shadows_move_dark_tones_only(self) -> None:
        for value in self.VALUES:
            out = self._ramp(shadows=value)
            self.assertTrue(np.array_equal(out[192:], np.arange(192, 256)), f"parlak piksel oynamaz ({value})")
            self.assertEqual((out[0], out[255]), (0, 255))
        lift, deepen = self._ramp(shadows=100), self._ramp(shadows=-100)
        self.assertGreater(lift[40], 40 + 25)
        self.assertLess(deepen[40], 40 - 15)
        self.assertTrue(3 <= self._ramp(shadows=30)[40] - 40 <= 20)

    def test_black_and_white_survive_every_combination(self) -> None:
        ends = np.array([[[0, 0, 0], [255, 255, 255]]], dtype=np.uint8)
        steps = (-100, -55, 0, 40, 100)
        for contrast in steps:
            for highlights in steps:
                for shadows in steps:
                    for saturation in (-100, 0, 100):
                        adj = Adjust(contrast=contrast, highlights=highlights, shadows=shadows, saturation=saturation)
                        self.assertTrue(np.array_equal(adjust.apply_tone(ends, adj), ends), adj)

    def test_luma_curve_is_monotonic_for_every_highlight_shadow_pair(self) -> None:
        y = np.linspace(0.0, 1.0, 2049)
        for highlights in self.VALUES:
            for shadows in self.VALUES:
                curve = adjust._luma_curve(y, highlights, shadows)
                self.assertGreater(float(np.diff(curve).min()) * 2048, 0.2, (highlights, shadows))
                self.assertAlmostEqual(float(curve[0]), 0.0, places=12)
                self.assertAlmostEqual(float(curve[-1]), 1.0, places=12)

    def test_highlight_recovery_keeps_the_colour_ratio(self) -> None:
        sky = np.full((4, 4, 3), (120, 170, 235), dtype=np.uint8)
        out = adjust.apply_tone(sky, Adjust(highlights=-100))[0, 0].astype(float)
        self.assertLess(out.sum(), 120 + 170 + 235 - 60, "belirgin biçimde kararır")
        self.assertAlmostEqual(out[0] / out[2], 120 / 235, delta=0.02, msg="gökyüzü grileşmez: kanal oranı aynı")
        self.assertAlmostEqual(out[1] / out[2], 170 / 235, delta=0.02)

    def test_saturation_minus_100_is_exact_greyscale_with_the_same_luma(self) -> None:
        src = np.random.default_rng(11).integers(0, 256, (300, 900, 3), dtype=np.uint8)  # iş parçacıklı yol
        out = adjust.apply_tone(src, Adjust(saturation=-100))
        self.assertTrue(np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(out[..., 1], out[..., 2]))
        self.assertLessEqual(float(np.abs(out[..., 0] - luma_of(src)).max()), 0.51)

    def test_saturation_scales_chroma_and_leaves_greys_alone(self) -> None:
        src = photo()
        chroma = lambda a: float(np.abs(a.astype(np.float64) - luma_of(a)[..., None]).mean())  # noqa: E731
        base = chroma(src)
        previous = -1.0
        for value in (-100, -60, -30, 0, 30, 60, 100):
            current = chroma(adjust.apply_tone(src, Adjust(saturation=value)))
            self.assertGreater(current, previous, value)
            previous = current
        self.assertAlmostEqual(chroma(adjust.apply_tone(src, Adjust(saturation=-50))), base * 0.5, delta=base * 0.06)
        self.assertLess(float(np.abs(luma_of(adjust.apply_tone(src, Adjust(saturation=30))) - luma_of(src)).mean()), 1.0)
        for value in (-100, -40, 55, 100):
            self.assertTrue(np.array_equal(adjust.apply_tone(gray_ramp(), Adjust(saturation=value)), gray_ramp()), value)

    def test_temperature_moves_red_and_blue_apart(self) -> None:
        previous_red, previous_blue = -1, 256
        for value in range(-100, 101, 10):
            red, green, blue = (int(v) for v in gray(128, Adjust(temperature=value)))
            self.assertGreaterEqual(red, previous_red)
            self.assertLessEqual(blue, previous_blue)
            previous_red, previous_blue = red, blue
            self.assertLessEqual(abs(green - 128), 8, f"yeşil kabaca sabit ({value})")
            self.assertLessEqual(abs(float(LUMA_ROW @ (red, green, blue)) - 128.0), 1.5, f"parlaklık sabit ({value})")
        warm, cool = gray(128, Adjust(temperature=100)).astype(int), gray(128, Adjust(temperature=-100)).astype(int)
        self.assertTrue(warm[0] > 128 + 20 and warm[2] < 128 - 20)
        self.assertTrue(cool[0] < 128 - 20 and cool[2] > 128 + 20)
        mild = gray(128, Adjust(temperature=30)).astype(int)
        self.assertTrue(3 <= mild[0] - 128 <= 15 and 3 <= 128 - mild[2] <= 20)

    def test_a_gradient_stays_smooth(self) -> None:
        """Kayan noktada hesap, tek yuvarlama: rampa tekdüze kalır, basamak atlamaz, düzlük oluşmaz."""
        mix = Adjust(exposure=30, contrast=20, highlights=-30, shadows=30, saturation=20, temperature=0)
        out = adjust.apply_tone(gray_ramp(), mix)[0, :, 0].astype(int)
        steps = np.diff(out)
        self.assertGreaterEqual(int(steps.min()), 0)
        self.assertLessEqual(int(steps.max()), 5)
        self.assertGreater(len(set(out.tolist())), 170)
        expected = np.rint(adjust.tone_curve(mix)).astype(int)
        self.assertLessEqual(int(np.abs(out - expected).max()), 1, "gri eğri = tone_curve")

    def test_matches_a_float64_reference(self) -> None:
        """OpenCV / float32 / şeritli yol, aynı formülün düz numpy float64 karşılığından en çok 1 düzey ayrılır."""
        src = photo(200, 300, seed=3)
        rng = np.random.default_rng(5)
        for _ in range(12):
            adj = Adjust(*(int(v) for v in rng.integers(-100, 101, 6)))
            lut = adjust._channel_lut(adj.exposure, adj.contrast)
            f = lut[src]
            if adj.highlights or adj.shadows:
                scale, offset = adjust._luma_tables(adj.highlights, adj.shadows)
                index = np.clip(np.rint(f @ LUMA_ROW), 0, 255).astype(int)
                f = f * scale[index][..., None].astype(np.float64) + offset[index][..., None].astype(np.float64)
            f = f @ adjust._color_matrix(adj.saturation, adj.temperature).T
            expected = np.clip(np.rint(f), 0, 255).astype(int)
            out = adjust.apply_tone(src, adj).astype(int)
            self.assertLessEqual(int(np.abs(out - expected).max()), 1, adj)

    def test_tone_order_is_exposure_then_contrast(self) -> None:
        both = adjust.apply_tone(gray_ramp(), Adjust(exposure=40, contrast=50))[0, :, 0].astype(int)
        x = np.arange(256) / 255.0
        expected = adjust._contrast_curve(adjust._exposure_curve(x, 40), 50) * 255.0
        self.assertLessEqual(float(np.abs(both - expected).max()), 0.51)

    def test_rgba_alpha_is_never_tone_changed(self) -> None:
        rng = np.random.default_rng(2)
        src = rng.integers(0, 256, (300, 900, 4), dtype=np.uint8)
        for adj in (Adjust(exposure=40), Adjust(saturation=-100), Adjust(highlights=-60, shadows=60, sharpness=80),
                    Adjust(temperature=70, contrast=-30)):
            out = adjust.apply_tone(src, adj)
            self.assertEqual(out.shape, src.shape)
            self.assertTrue(np.array_equal(out[..., 3], src[..., 3]), adj)
            self.assertTrue(np.array_equal(out[..., :3], adjust.apply_tone(np.ascontiguousarray(src[..., :3]), adj)), adj)

    def test_strips_and_threads_give_the_whole_image_result(self) -> None:
        src = photo(700, 900, seed=9)
        self.assertGreater(len(adjust._strips(700, 900)), 2)
        full = Adjust(exposure=15, contrast=20, highlights=-50, shadows=40, saturation=25, temperature=-20, sharpness=60)
        threaded = adjust.apply_tone(src, full)
        original = adjust._strips
        adjust._strips = lambda height, width, margin=0: [(0, height)]
        try:
            whole = adjust.apply_tone(src, full)
        finally:
            adjust._strips = original
        self.assertTrue(np.array_equal(threaded, whole))
        self.assertTrue(np.array_equal(threaded, adjust.apply_tone(src, full)), "aynı girdi, aynı çıktı")

    def test_strips_stay_exact_when_the_sharpen_radius_is_large(self) -> None:
        """Çok geniş görüntüde sigma büyür (üst sınır yok): şerit, komşudan okuduğu payın en az dört katı yüksektir ve
        sonuç yine tek parça işlenmiş görüntüyle bit bit aynıdır."""
        src = photo(500, 9000, seed=3)
        margin = int(np.ceil(3.0 * adjust._sharpen_sigma(9000, 500)))
        self.assertGreater(margin, 262_144 // 9000 // 4, "ölçüt gerçekten geniş paylı")
        strips = adjust._strips(500, 9000, margin)
        self.assertGreater(len(strips), 2)
        self.assertTrue(all(bottom - top >= 4 * margin for top, bottom in strips[:-1]))
        self.assertEqual((strips[0][0], strips[-1][1]), (0, 500))
        adj = Adjust(sharpness=100, shadows=30)
        threaded = adjust.apply_tone(src, adj)
        original = adjust._strips
        adjust._strips = lambda height, width, margin=0: [(0, height)]
        try:
            whole = adjust.apply_tone(src, adj)
        finally:
            adjust._strips = original
        self.assertTrue(np.array_equal(threaded, whole))

    def test_live_preview_speed(self) -> None:
        """1600x1067 önizlemede sürgü akıcı kalmalı (ölçülen: ~13 ms; sınır, yüklü makine için çok geniş tutuldu)."""
        src = photo(1067, 1600)
        full = Adjust(exposure=20, contrast=15, highlights=-40, shadows=35, saturation=25, temperature=10)
        adjust.apply_tone(src, full)
        best = min(self._timed(lambda: adjust.apply_tone(src, full)) for _ in range(5))
        self.assertLess(best, 0.25)
        tilted = dataclasses.replace(full, straighten=3.7)
        best = min(self._timed(lambda: adjust.apply(src, tilted, fast=True)) for _ in range(5))
        self.assertLess(best, 0.35)

    @staticmethod
    def _timed(fn) -> float:
        start = time.perf_counter()
        fn()
        return time.perf_counter() - start


class SharpenTest(unittest.TestCase):
    def test_flat_areas_are_untouched_and_edges_gain_contrast(self) -> None:
        flat = np.full((60, 80, 3), (90, 140, 200), dtype=np.uint8)
        self.assertTrue(np.array_equal(adjust.apply_tone(flat, Adjust(sharpness=100)), flat))
        edge = np.full((60, 80, 3), 90, dtype=np.uint8)
        edge[:, 40:] = 160
        out = adjust.apply_tone(edge, Adjust(sharpness=100)).astype(int)
        self.assertLess(out[30, 39, 0], 90, "kenarın koyu yanı koyulaşır")
        self.assertGreater(out[30, 40, 0], 160, "açık yanı açılır")
        self.assertTrue(np.array_equal(out[:, :30], edge[:, :30]) and np.array_equal(out[:, 50:], edge[:, 50:]))
        self.assertTrue(np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(out[..., 1], out[..., 2]), "renk saçağı yok")

    def test_strength_grows_with_the_slider(self) -> None:
        src = photo(120, 160)
        previous = 0.0
        for value in (0, 25, 50, 75, 100):
            diff = float(np.abs(adjust.apply_tone(src, Adjust(sharpness=value)).astype(int) - src).mean())
            if value == 0:
                self.assertEqual(diff, 0.0)
            else:
                self.assertGreater(diff, previous, value)
            previous = diff

    def test_radius_is_proportional_to_the_long_edge_with_no_upper_limit(self) -> None:
        self.assertEqual(adjust._sharpen_sigma(800, 600), 0.6, "alt sınır: 1440 px'in altı")
        self.assertAlmostEqual(adjust._sharpen_sigma(3600, 2400), 1.5)
        self.assertAlmostEqual(adjust._sharpen_sigma(4000, 12000), 5.0)
        self.assertAlmostEqual(adjust._sharpen_sigma(8000, 6000) / adjust._sharpen_sigma(1920, 1440), 8000 / 1920)
        self.assertAlmostEqual(adjust._sharpen_sigma(30000, 2000), 12.5, msg="panorama: kesilmez")

    def test_saved_sharpening_matches_the_preview_at_the_same_size(self) -> None:
        """7680x5760 (44 MP) kayıt ile onun 1920 px'lik önizlemesi, aynı boyuta getirilince aynı keskinliktedir.

        Eskiden sigma 2,0'da kesiliyordu: önizleme 4,8 düzey değişirken kayıt (aynı boyutta) 1,8 düzey değişiyordu.
        Hoşgörüler: iki sonuç ayrı ayrı 8 bite yuvarlanır (her biri ±0,5 düzey: ortalama fark ~0,35) ve önizlemedeki
        sigma 0,8'lik çekirdek, kayıttaki 3,2'lik çekirdeğin 4x4 ortalamasının kaba bir örneğidir. Ölçülen: etki 4,98'e
        karşı 4,96 düzey, ortalama fark 0,43, yüzde 99'luk fark 1. Eski kesmeyle ortalama fark 2,96 çıkar (sınırın 3,7 katı)."""
        import cv2

        rng = np.random.default_rng(5)
        width, height = 7680, 5760
        coarse = rng.integers(40, 216, (height // 16, width // 16, 3), dtype=np.uint8)
        full = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC)  # yumuşak doku
        cv2.rectangle(full, (width // 5, height // 5), (width // 2, height // 2), (230, 230, 225), -1)  # keskin kenarlar
        cv2.circle(full, (int(width * 0.7), int(height * 0.6)), height // 6, (25, 30, 40), -1)
        for i in range(12):
            x = int(width * (0.1 + 0.07 * i))
            cv2.line(full, (x, int(height * 0.8)), (x + width // 20, int(height * 0.95)), (250, 250, 250), width // 480)
        small = (width // 4, height // 4)
        preview = cv2.resize(full, small, interpolation=cv2.INTER_AREA)
        adj = Adjust(sharpness=100)

        def gap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
            return np.abs(a.astype(np.int16) - b.astype(np.int16))

        shown = adjust.apply(preview, adj, fast=True)
        saved = cv2.resize(adjust.apply(full, adj, fast=False), small, interpolation=cv2.INTER_AREA)
        del full
        effect_shown, effect_saved = float(gap(shown, preview).mean()), float(gap(saved, preview).mean())
        self.assertGreater(effect_shown, 3.0, "ölçüt görüntüsünde keskinlik belirgin")
        self.assertLess(abs(effect_shown - effect_saved) / effect_shown, 0.05, (effect_shown, effect_saved))
        difference = gap(shown, saved)
        self.assertLess(float(difference.mean()), 0.8)
        self.assertLessEqual(float(np.percentile(difference, 99)), 2.0)

    @staticmethod
    def _detailed(width: int, height: int) -> np.ndarray:
        """Keskinliğin belirgin olduğu görüntü: yumuşak doku + piksel düzeyinde ince doku + keskin çizgiler."""
        import cv2

        rng = np.random.default_rng(5)
        coarse = rng.integers(40, 216, (height // 16, width // 16, 3), dtype=np.uint8)
        image = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC).astype(np.int16)
        fine = cv2.resize(rng.integers(0, 60, (height // 3, width // 3), dtype=np.uint8), (width, height))
        image = np.clip(image + fine[..., None] - 30, 0, 255).astype(np.uint8)
        for i in range(40):
            x = int(width * (0.02 + 0.024 * i))
            colour = (250, 250, 250) if i % 2 else (15, 15, 20)
            cv2.line(image, (x, 0), (x + width // 20, height), colour, max(1, width // 900))
        return image

    def test_cropped_preview_matches_the_saved_sharpening_when_reduction_is_given(self) -> None:
        """Kırpılmış (ve düzleştirilmiş) fotoğrafın önizlemesi, `reduction` verilince kayıtla aynı keskinliktedir.

        4800x3200 özgün, 1920 px önizleme kaynağı (reduction 2,5). Kayıtta kırpılan parça az pikseldir, yarıçap 0,6
        piksellik alt sınıra iner; önizlemede aynı yarıçap 0,24 pikseldir. `reduction` verilmezse önizleme alt sınırı
        KENDİ pikselinde uygular ve kayıttan kat kat keskin görünür (ölçülen oran: yüzde 50 kırpmada 1,57, yüzde 20'de
        3,67). Verilince ölçülen: 0,94 / 0,93, düzleştirmeyle 0,86 (kırpmasız düzleştirmede de 0,93: ara değerleme)."""
        import cv2

        width, height = 4800, 3200
        full = self._detailed(width, height)
        preview = cv2.resize(full, (1920, 1280), interpolation=cv2.INTER_AREA)
        reduction = width / 1920

        def effect(a: np.ndarray, b: np.ndarray) -> float:
            return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())

        for share, straighten, without in ((0.5, 0.0, 1.4), (0.2, 0.0, 3.0), (0.5, 4.0, 1.4)):
            crop = (0.5 - share / 2, 0.5 - share / 2, 0.5 + share / 2, 0.5 + share / 2)
            plain = Adjust(crop=crop, straighten=straighten)
            sharp = dataclasses.replace(plain, sharpness=100)
            shown_plain = adjust.apply(preview, plain, fast=True)
            size = (shown_plain.shape[1], shown_plain.shape[0])
            saved = effect(
                cv2.resize(adjust.apply(full, sharp), size, interpolation=cv2.INTER_AREA),
                cv2.resize(adjust.apply(full, plain), size, interpolation=cv2.INTER_AREA),
            )
            shown = effect(adjust.apply(preview, sharp, fast=True, reduction=reduction), shown_plain)
            unscaled = effect(adjust.apply(preview, sharp, fast=True), shown_plain)
            self.assertGreater(saved, 1.0, "ölçüt görüntüsünde keskinlik belirgin")
            self.assertTrue(0.78 < shown / saved < 1.12, (share, straighten, shown, saved))
            self.assertGreater(unscaled / saved, without, "ölçüt ayırt edici: katsayısız önizleme fazla keskin")

    def test_reduction_defaults_to_full_resolution_and_ignores_bad_values(self) -> None:
        src = photo(300, 420, seed=2)
        adj = Adjust(sharpness=80, contrast=10)
        default = adjust.apply_tone(src, adj)
        for value in (1.0, 1, 0.5, 0.0, -3, float("nan"), float("inf"), None, "x"):
            self.assertTrue(np.array_equal(adjust.apply_tone(src, adj, reduction=value), default), value)
            self.assertTrue(np.array_equal(adjust.apply(src, adj, fast=True, reduction=value), default), value)
        # Büyük (alt sınıra takılmayan) görüntüde yarıçap zaten orantılıdır: katsayı sonucu değiştirir ama aynı sigmaya
        # denk gelen iki çağrı aynıdır; küçük görüntüde katsayı yarıçapı küçültür, etki azalır.
        softer = adjust.apply_tone(src, adj, reduction=3.0)
        change = lambda a: float(np.abs(a.astype(int) - adjust.apply_tone(src, Adjust(contrast=10)).astype(int)).mean())  # noqa: E731
        self.assertLess(change(softer), change(default) * 0.6)
        self.assertGreater(change(softer), 0.0, "çok küçük yarıçapta da keskinlik görünür (örneklenmiş Gauss'ta kaybolurdu)")
        flat = np.full((40, 60, 3), (90, 140, 200), dtype=np.uint8)
        self.assertTrue(np.array_equal(adjust.apply_tone(flat, Adjust(sharpness=100), reduction=4.0), flat))

    def test_small_radius_kernel_is_normalised_and_narrows_with_sigma(self) -> None:
        previous = 0.0
        for sigma in (0.1, 0.2, 0.35, 0.5, 0.59):
            kernel = adjust._small_kernel(sigma).astype(np.float64)
            self.assertEqual(kernel.shape, (2 * adjust._SMALL_TAPS + 1,))
            self.assertAlmostEqual(float(kernel.sum()), 1.0, places=5)
            self.assertTrue(np.allclose(kernel, kernel[::-1], atol=1e-6), "bakışımlı")
            spread = 1.0 - float(kernel[adjust._SMALL_TAPS])
            self.assertGreater(spread, previous, "sigma büyüdükçe merkezden komşulara daha çok ağırlık gider")
            previous = spread
        self.assertGreater(float(adjust._small_kernel(0.1)[adjust._SMALL_TAPS]), 0.95, "çok küçük sigma: neredeyse birim darbe")

    def test_strips_stay_exact_with_the_small_radius_kernel(self) -> None:
        src = photo(700, 900, seed=11)
        adj = Adjust(sharpness=100, shadows=20)
        threaded = adjust.apply_tone(src, adj, reduction=3.0)
        original = adjust._strips
        adjust._strips = lambda height, width, margin=0: [(0, height)]
        try:
            whole = adjust.apply_tone(src, adj, reduction=3.0)
        finally:
            adjust._strips = original
        self.assertTrue(np.array_equal(threaded, whole))


class GeometryTest(unittest.TestCase):
    ANGLES = (15.0, -15.0, 7.3, -7.3, 1.0, -0.5, 0.01, -0.01)
    SIZES = ((300, 200), (200, 300), (128, 128), (3, 2), (1, 1), (640, 37))

    def test_rotation_is_exact_and_lossless(self) -> None:
        src = np.random.default_rng(4).integers(0, 256, (20, 30, 3), dtype=np.uint8)
        for degrees in (90, 180, 270):
            out = adjust.apply_geometry(src, Adjust(rotation=degrees))
            self.assertTrue(np.array_equal(out, np.rot90(src, -(degrees // 90))), degrees)
        self.assertEqual(adjust.apply_geometry(src, Adjust(rotation=90)).shape, (30, 20, 3))
        back = adjust.apply_geometry(adjust.apply_geometry(src, Adjust(rotation=90)), Adjust(rotation=270))
        self.assertTrue(np.array_equal(back, src))
        marked = np.zeros((20, 30, 3), dtype=np.uint8)
        marked[0, 0] = 255
        self.assertTrue(np.all(adjust.apply(marked, Adjust(rotation=90))[0, -1] == 255), "saat yönünde: sol üst -> sağ üst")

    def test_zero_straighten_is_exact_identity(self) -> None:
        src = photo(50, 70)
        for fast in (False, True):
            self.assertTrue(np.array_equal(adjust.apply_geometry(src, Adjust(straighten=0.0), fast=fast), src))
            self.assertTrue(np.array_equal(adjust.apply_geometry(src, Adjust(straighten=-0.0), fast=fast), src))
        self.assertEqual(adjust.straightened_size(70, 50, 0.0), (70, 50))

    def test_straighten_leaves_no_empty_corner(self) -> None:
        colour = (37, 142, 211)
        for width, height in self.SIZES:
            solid = np.full((height, width, 3), colour, dtype=np.uint8)
            for angle in self.ANGLES:
                for fast in (False, True):
                    out = adjust.apply_geometry(solid, Adjust(straighten=angle), fast=fast)
                    self.assertTrue(np.all(out == np.array(colour, dtype=np.uint8)), (width, height, angle, fast))

    def test_straighten_samples_only_inside_the_source(self) -> None:
        """Kenar çoğaltmaya güvenmeden: çıktının dört köşe pikseli kaynağın içinden örneklenir."""
        for width, height in ((300, 200), (200, 300), (128, 128), (1600, 1067), (4032, 3024), (640, 37)):
            for angle in self.ANGLES:
                out_w, out_h = adjust.straightened_size(width, height, angle)
                (a, b, c), (d, e, f) = adjust._straighten_matrix(width, height, out_w, out_h, angle)
                for x in (0, out_w - 1):
                    for y in (0, out_h - 1):
                        sx, sy = a * x + b * y + c, d * x + e * y + f
                        self.assertTrue(-1e-6 <= sx <= width - 1 + 1e-6, (width, height, angle, sx))
                        self.assertTrue(-1e-6 <= sy <= height - 1 + 1e-6, (width, height, angle, sy))

    def test_straightened_size_matches_the_output_and_keeps_the_aspect_ratio(self) -> None:
        for width, height in self.SIZES:
            src = np.zeros((height, width, 3), dtype=np.uint8)
            for angle in self.ANGLES:
                out_w, out_h = adjust.straightened_size(width, height, angle)
                out = adjust.apply_geometry(src, Adjust(straighten=angle), fast=True)
                self.assertEqual(out.shape, (out_h, out_w, 3), (width, height, angle))
                self.assertTrue(1 <= out_w <= width and 1 <= out_h <= height)
                self.assertLessEqual(abs(out_w * height - out_h * width), max(width, height), "oran 1 px içinde aynı")
        self.assertEqual(adjust.straightened_size(1600, 1067, 40.0), adjust.straightened_size(1600, 1067, 15.0), "±15°'ye sıkışır")
        self.assertEqual(adjust.straightened_size(1600, 1067, 5.0), adjust.straightened_size(1600, 1067, -5.0))
        w15, _h = adjust.straightened_size(1600, 1067, 15.0)
        w1, _h = adjust.straightened_size(1600, 1067, 1.0)
        self.assertTrue(w15 < w1 < 1600)

    def test_positive_straighten_turns_the_content_clockwise(self) -> None:
        src = np.zeros((201, 301, 3), dtype=np.uint8)
        src[96:105, 226:235] = 255  # merkezin SAĞINDA parlak kare
        src[98:103, 148:153] = (255, 0, 0)  # merkezde kırmızı kare

        def centroid(image: np.ndarray, channel: int) -> tuple[float, float]:
            ys, xs = np.nonzero(image[..., channel] > 128)
            return float(xs.mean()) - (image.shape[1] - 1) / 2.0, float(ys.mean()) - (image.shape[0] - 1) / 2.0

        for fast in (False, True):
            dx, dy = centroid(adjust.apply_geometry(src, Adjust(straighten=10.0), fast=fast), 2)
            self.assertGreater(dy, 8.0, "saat yönünde: sağdaki nokta aşağı iner")
            self.assertAlmostEqual(dx, 79.5 * np.cos(np.radians(10.0)), delta=1.5)
            self.assertAlmostEqual(dy, 79.5 * np.sin(np.radians(10.0)), delta=1.5)
            dx, dy = centroid(adjust.apply_geometry(src, Adjust(straighten=-10.0), fast=fast), 2)
            self.assertLess(dy, -8.0)
            out = adjust.apply_geometry(src, Adjust(straighten=10.0), fast=fast)
            red = (out[..., 0] > 128) & (out[..., 1] < 100)
            ys, xs = np.nonzero(red)
            self.assertAlmostEqual(float(xs.mean()), (out.shape[1] - 1) / 2.0, delta=1.0, msg="merkez yerinde kalır")
            self.assertAlmostEqual(float(ys.mean()), (out.shape[0] - 1) / 2.0, delta=1.0)

    def test_fast_and_best_interpolation_agree_closely(self) -> None:
        src = photo(200, 300)
        fast = adjust.apply_geometry(src, Adjust(straighten=4.0), fast=True).astype(int)
        best = adjust.apply_geometry(src, Adjust(straighten=4.0), fast=False).astype(int)
        self.assertEqual(fast.shape, best.shape)
        self.assertLess(float(np.abs(fast - best).mean()), 4.0)

    def test_pillow_fallback_for_huge_images_matches_opencv(self) -> None:
        yy, xx = np.mgrid[0:120, 0:180]
        smooth = np.stack([xx * 1.2, yy * 2.0, (xx + yy) * 0.8], axis=2).astype(np.uint8)
        solid = np.full((40, 60, 4), (10, 200, 90, 255), dtype=np.uint8)
        reference = adjust.apply_geometry(smooth, Adjust(straighten=6.0), fast=True).astype(int)
        original = adjust._WARP_LIMIT
        adjust._WARP_LIMIT = 16
        try:
            fallback = adjust.apply_geometry(smooth, Adjust(straighten=6.0), fast=True).astype(int)
            best = adjust.apply_geometry(smooth, Adjust(straighten=6.0), fast=False)
            for angle in (15.0, -3.0, 0.01):
                for fast in (False, True):
                    out = adjust.apply_geometry(solid, Adjust(straighten=angle), fast=fast)
                    self.assertTrue(np.all(out == solid[0, 0]), (angle, fast))
        finally:
            adjust._WARP_LIMIT = original
        self.assertEqual(fallback.shape, reference.shape)
        self.assertEqual(best.shape, reference.shape)
        self.assertLessEqual(int(np.abs(fallback - reference).max()), 3)

    def test_crop_uses_the_crop_box_rules(self) -> None:
        src = np.random.default_rng(6).integers(0, 256, (40, 60, 3), dtype=np.uint8)
        for frac in ((0.1, 0.2, 0.9, 0.8), (0.0, 0.0, 0.5, 1.0), (0.333, 0.123, 0.667, 0.456), (-1.0, -1.0, 2.0, 2.0),
                     (0.5, 0.5, 0.5, 0.5), (0.99, 0.99, 1.0, 1.0)):
            left, top, right, bottom = image_edit.crop_box(60, 40, Adjust(crop=frac).clamped().crop)
            out = adjust.apply_geometry(src, Adjust(crop=frac))
            self.assertTrue(np.array_equal(out, src[top:bottom, left:right]), frac)
            self.assertTrue(out.shape[0] >= 1 and out.shape[1] >= 1)
        self.assertEqual(adjust.apply_geometry(src, Adjust(crop=(0.5, 0.5, 0.5, 0.5))).shape, (1, 1, 3), "en az 1x1")
        self.assertTrue(np.array_equal(adjust.apply_geometry(src, Adjust(crop=(0.1, 0.1, 0.5, 0.5)), with_crop=False), src))

    def test_crop_refers_to_the_rotated_and_straightened_image(self) -> None:
        src = np.random.default_rng(8).integers(0, 256, (50, 100, 3), dtype=np.uint8)
        out = adjust.apply_geometry(src, Adjust(rotation=90, crop=(0.0, 0.0, 1.0, 0.5)))
        self.assertTrue(np.array_equal(out, np.rot90(src, -1)[:50]))
        tilted = Adjust(rotation=270, straighten=5.0, crop=(0.25, 0.25, 0.75, 0.75))
        whole = adjust.apply_geometry(src, tilted, with_crop=False)
        left, top, right, bottom = image_edit.crop_box(whole.shape[1], whole.shape[0], tilted.crop)
        self.assertTrue(np.array_equal(adjust.apply_geometry(src, tilted), whole[top:bottom, left:right]))
        self.assertEqual(whole.shape[:2], adjust.straightened_size(50, 100, 5.0)[::-1])

    def test_alpha_follows_the_geometry(self) -> None:
        rng = np.random.default_rng(12)
        src = rng.integers(0, 256, (40, 60, 4), dtype=np.uint8)
        adj = Adjust(rotation=90, crop=(0.1, 0.2, 0.8, 0.9))
        out = adjust.apply_geometry(src, adj)
        self.assertEqual(out.shape[2], 4)
        for channel in range(4):
            plane = np.repeat(src[..., channel:channel + 1], 3, axis=2)
            self.assertTrue(np.array_equal(out[..., channel], adjust.apply_geometry(plane, adj)[..., 0]), channel)
        opaque = np.dstack([photo(60, 90), np.full((60, 90), 255, dtype=np.uint8)])
        for fast in (False, True):
            tilted = adjust.apply_geometry(opaque, Adjust(straighten=5.0), fast=fast)
            self.assertTrue(np.all(tilted[..., 3] == 255))
            rgb = adjust.apply_geometry(np.ascontiguousarray(opaque[..., :3]), Adjust(straighten=5.0), fast=fast)
            self.assertTrue(np.array_equal(tilted[..., :3], rgb), "opak RGBA = RGB ile aynı pikseller")

    def test_translucent_straighten_has_no_colour_fringe(self) -> None:
        """Saydam alanın (gizli) rengi kenarlara sızmaz: yarı saydam düz renk döndürülünce düz renk kalır."""
        solid = np.full((60, 90, 4), (200, 100, 50, 128), dtype=np.uint8)
        for angle in (15.0, -4.0):
            out = adjust.apply_geometry(solid, Adjust(straighten=angle))
            self.assertTrue(np.all(out == solid[0, 0]), angle)
        card = np.zeros((80, 120, 4), dtype=np.uint8)
        card[..., :3] = (0, 255, 0)  # saydam bölgenin gizli rengi: yeşil
        card[20:60, 30:90] = (220, 30, 30, 255)  # opak kırmızı kart
        out = adjust.apply_geometry(card, Adjust(straighten=8.0)).astype(int)
        visible = out[..., 3] > 40
        self.assertTrue(visible.any())
        self.assertLess(int(out[..., 1][visible].max()), 80, "kenar piksellerine yeşil karışmadı")

    @staticmethod
    def _disc(width: int, height: int, soft: float) -> np.ndarray:
        """Tam saydam SİYAH zemin (0, 0, 0, 0) üzerinde kırmızımsı daire; `soft` px genişliğinde yarı saydam kenar."""
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
        radius = np.hypot(xx - width / 2.0, yy - height / 2.0)
        alpha = np.clip((height / 3.0 - radius) / soft + 0.5, 0.0, 1.0) if soft else (radius < height / 3.0)
        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        rgba[..., 3] = np.rint(alpha * 255.0)
        rgba[rgba[..., 3] > 0, :3] = (255, 100, 1)
        return rgba

    @staticmethod
    def _on_white(rgba: np.ndarray) -> np.ndarray:
        pixels = rgba.astype(np.float64)
        return pixels[..., :3] * pixels[..., 3:4] / 255.0 + 255.0 - pixels[..., 3:4]

    def test_translucent_preview_and_save_agree_without_a_dark_fringe(self) -> None:
        """Önizleme (fast=True) de kayıt gibi ön çarpar: saydam zeminin siyahı kenara karışmaz. Eskiden önizlemede
        kenarın kırmızısı 16'ya düşüyor, kayıtta 255 kalıyordu: görülen ile kaydedilen farklıydı."""
        for soft in (0.0, 10.0):
            disc = self._disc(360, 240, soft)
            results = {}
            for fast in (True, False):
                out = adjust.apply(disc, Adjust(straighten=3.0), fast=fast)
                self.assertEqual(out.shape[2], 4)
                seen = out[..., 3] >= 1
                self.assertTrue(seen.any() and not seen.all())
                self.assertGreaterEqual(int(out[..., 0][seen].min()), 253, (soft, fast, "kırmızı koyulaşmadı"))
                self.assertTrue(96 <= int(out[..., 1][seen].min()) and int(out[..., 1][seen].max()) <= 104, (soft, fast))
                self.assertLessEqual(int(out[..., 2][seen].max()), 5, (soft, fast))
                self.assertEqual(int(out[..., 3].max()), 255)
                self.assertEqual(int(out[0, 0, 3]), 0, "köşe tam saydam kaldı")
                results[fast] = self._on_white(out)
            if soft:  # yumuşak kenarda iki ara değerleme (doğrusal / Lanczos) aynı görüntüyü verir
                difference = np.abs(results[True] - results[False])
                self.assertLess(float(difference.mean()), 0.05)
                self.assertLessEqual(float(difference.max()), 6.0)

    def test_translucent_values_survive_an_identity_warp(self) -> None:
        """Her saydamlık x her renk: ön çarpıp geri bölmek değerleri bozmaz (saydamlık tam; renk, saydamlık >= 8 iken tam)."""
        grid = np.zeros((256, 256, 4), dtype=np.uint8)
        grid[..., 3] = np.arange(256)[:, None]
        grid[..., 0] = np.arange(256)[None, :]
        grid[..., 1] = 255 - np.arange(256)[None, :]
        grid[..., 2] = 77
        out = adjust._straighten_translucent(grid, ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), 256, 256, False).astype(int)
        self.assertTrue(np.array_equal(out[..., 3], grid[..., 3]))
        error = np.abs(out[..., :3] - grid[..., :3])
        self.assertEqual(int(error[8:].max()), 0)
        self.assertLessEqual(int(error[1:8].max()), 2)
        self.assertTrue(np.all(out[0, :, :3] == 0), "tam saydam pikselin rengi siyah")

    def test_translucent_straighten_keeps_memory_bounded(self) -> None:
        """Saydamlıklı RGBA'yı tam kalitede düzleştirmenin bellek tepe noktası girdinin en çok 3,25 katıdır.

        Hesap: 16 bit saydamlık düzlemi + döndürülmüşü + bir renk düzlemi + döndürülmüşü (her biri girdinin yarısı = 2,0)
        + 8 bit RGBA çıktı (<= 1,0) = 3,0; küçük geçiciler için 0,25 pay. Ölçülen: 2,75 – 2,98. Eski kayan noktalı yol
        ~18 katıydı (12 MP'de 870 MB): büyük bir PNG kaydedilemiyordu."""
        disc = self._disc(2400, 1800, 8.0)
        adjust.apply(disc[:64, :64].copy(), Adjust(straighten=0.3))  # ilk çağrı yükleri (cv2 içe aktarma) ölçüme girmesin
        for fast in (False, True):
            tracemalloc.start()
            try:
                out = adjust.apply(disc, Adjust(straighten=0.3), fast=fast)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertGreater(out.nbytes, disc.nbytes * 0.95, "küçük açı: çıktı neredeyse girdi kadar")
            self.assertLess(peak / disc.nbytes, 3.25, fast)
            self.assertGreater(peak / disc.nbytes, 1.0, "tracemalloc numpy dizilerini gerçekten sayıyor")

    def test_apply_is_geometry_then_tone(self) -> None:
        src = photo(90, 140)
        adj = Adjust(exposure=25, contrast=-20, highlights=-40, shadows=30, saturation=35, temperature=-15, sharpness=50,
                     straighten=-6.5, rotation=270, crop=(0.05, 0.1, 0.95, 0.85))
        for fast in (False, True):
            expected = adjust.apply_tone(adjust.apply_geometry(src, adj, fast=fast), adj)
            self.assertTrue(np.array_equal(adjust.apply(src, adj, fast=fast), expected), fast)
        self.assertTrue(np.array_equal(adjust.apply(src, adj), adjust.apply(src, adj)), "kayıt yolu belirlenimci")
        rgba = np.dstack([src, np.full(src.shape[:2], 200, dtype=np.uint8)])
        out = adjust.apply(rgba, adj)
        self.assertEqual(out.shape[2], 4)
        self.assertEqual(out.shape[:2], adjust.apply(src, adj).shape[:2])

    def test_tiny_and_thin_images_work(self) -> None:
        rng = np.random.default_rng(0)
        full = Adjust(exposure=20, contrast=-15, highlights=-40, shadows=30, saturation=25, temperature=10, sharpness=60,
                      straighten=3.0, rotation=90, crop=(0.1, 0.1, 0.9, 0.9))
        for shape in ((1, 1), (1, 7), (7, 1), (2, 2), (1, 3000), (3000, 1), (17, 20000)):
            for channels in (3, 4):
                src = rng.integers(0, 256, (*shape, channels), dtype=np.uint8)
                for adj in (full, Adjust(sharpness=100), Adjust(saturation=-100), Adjust(highlights=50)):
                    for fast in (True, False):
                        out = adjust.apply(src, adj, fast=fast)
                        self.assertEqual((out.dtype, out.ndim, out.shape[2]), (np.uint8, 3, channels), (shape, adj))
                    self.assertEqual(adjust.apply_tone(src, adj).shape, src.shape, (shape, adj))

    def test_out_of_range_adjust_is_clamped_not_rejected(self) -> None:
        src = photo(40, 60)
        wild = Adjust(exposure=999, straighten=80.0, rotation=450, crop=(-3.0, 0.0, 9.0, 1.0))
        tame = Adjust(exposure=100, straighten=15.0, rotation=90, crop=(0.0, 0.0, 1.0, 1.0))
        self.assertTrue(np.array_equal(adjust.apply(src, wild), adjust.apply(src, tame)))


class AutoAdjustTest(unittest.TestCase):
    @staticmethod
    def _mean_luma(image: np.ndarray) -> float:
        return float(luma_of(image).mean()) / 255.0

    def _in_range(self, adj: Adjust) -> None:
        for name in TONE_FIELDS:
            low, high = RANGES[name]
            value = getattr(adj, name)
            self.assertIsInstance(value, int)
            self.assertTrue(low <= value <= high, (name, value))
        self.assertEqual((adj.straighten, adj.rotation, adj.crop), (0.0, 0, None), "geometri varsayılan kalır")
        self.assertEqual(adj, adj.clamped())

    def test_well_exposed_image_gets_a_small_suggestion(self) -> None:
        for seed in (1, 7, 21):
            src = photo(seed=seed)
            self.assertTrue(0.38 < self._mean_luma(src) < 0.58, "ölçüt görüntüsü gerçekten iyi pozlanmış")
            adj = adjust.auto_adjust(src)
            self._in_range(adj)
            for name in TONE_FIELDS:
                self.assertLessEqual(abs(getattr(adj, name)), 15, (seed, name, adj))

    def test_underexposed_image_is_brightened(self) -> None:
        src = photo()
        dark = (src.astype(np.float64) * 0.35).astype(np.uint8)
        adj = adjust.auto_adjust(dark)
        self._in_range(adj)
        self.assertGreater(adj.exposure, 30)
        self.assertGreaterEqual(adj.shadows, 0)
        before, after = self._mean_luma(dark), self._mean_luma(adjust.apply_tone(dark, adj))
        self.assertLess(before, 0.20)
        self.assertGreater(after, before + 0.10, "ortalama parlaklık belirgin biçimde ortaya yaklaşır")
        self.assertLess(abs(after - 0.45), abs(before - 0.45) - 0.10)
        self.assertLess(after, 0.60, "aşırıya kaçmaz")

    def test_backlit_image_gets_its_shadows_lifted(self) -> None:
        src = photo()
        backlit = src.copy()
        backlit[:, : src.shape[1] * 2 // 3] = (backlit[:, : src.shape[1] * 2 // 3].astype(np.float64) * 0.2).astype(np.uint8)
        backlit[:, src.shape[1] * 2 // 3:] = np.clip(backlit[:, src.shape[1] * 2 // 3:].astype(np.int32) + 90, 0, 255)
        adj = adjust.auto_adjust(backlit)
        self._in_range(adj)
        self.assertGreater(adj.shadows, 10)
        self.assertLessEqual(adj.exposure, 45, "beyaz noktası zaten yukarıda: pozlama sınırlı kalır")
        out = adjust.apply_tone(backlit, adj)
        shade = np.s_[:, : src.shape[1] * 2 // 3]
        self.assertGreater(self._mean_luma(out[shade]), self._mean_luma(backlit[shade]) * 1.15, "gölgedeki konu açılır")
        self.assertLessEqual(self._blown(out), self._blown(backlit) + 0.003, "parlak gökyüzü daha fazla patlamaz")

    @staticmethod
    def _blown(image: np.ndarray) -> float:
        return float((image[..., :3].max(axis=2) >= 250).mean())

    @staticmethod
    def _crushed(image: np.ndarray) -> float:
        return float((image[..., :3].min(axis=2) <= 5).mean())

    def test_high_key_image_is_neither_blown_nor_flattened(self) -> None:
        """Çok açık tonlu görüntü (ortalama 0,86-0,92): eskiden pozlama atlanıp orta griye göre kontrast +60 veriliyordu;
        tonlar beyaza sıkışıyor (standart sapma 14,5 -> 10,7), 250 ve üstü pikseller yüzde 0'dan 12,6'ya çıkıyordu."""
        base = photo(400, 600).astype(np.float64)
        for low, span in ((200, 0.20), (205, 0.17), (215, 0.15), (190, 0.25)):
            image = np.clip(base * span + low, 0, 255).astype(np.uint8)
            self.assertTrue(0.84 < self._mean_luma(image) < 0.93, "ölçüt görüntüsü gerçekten çok açık tonlu")
            adj = adjust.auto_adjust(image)
            self._in_range(adj)
            out = adjust.apply_tone(image, adj)
            self.assertLessEqual(self._blown(out), self._blown(image) + 0.003, (low, span, adj))
            self.assertGreaterEqual(float(luma_of(out).std()), float(luma_of(image).std()) * 0.999, (low, span, adj))
            self.assertLessEqual(self._mean_luma(out), self._mean_luma(image) + 0.004, (low, span, adj))

    def _framed(self, subject: np.ndarray, top: int, left: int, ground: int) -> tuple[np.ndarray, tuple]:
        """`subject`i her yandan düz `ground` renkli kenarlıkla çevirir: (görüntü, konunun dilimi)."""
        height, width = subject.shape[:2]
        image = np.full((height + 2 * top, width + 2 * left, 3), ground, dtype=np.uint8)
        where = np.s_[top:top + height, left:left + width]
        image[where] = subject
        return image, where

    def test_flat_black_borders_and_backgrounds_are_left_out_of_the_measurement(self) -> None:
        """Siyah fonda konu / sinema şeridi: eskiden şerit ortalamayı düşürüyor, iyi pozlanmış konuya pozlama +50..66 ve
        koyu tonlar +27..50 veriliyordu (konu ortalaması 141 -> 189). Artık yalnızca konu ölçülür."""
        subject = np.clip(photo(400, 600).astype(np.float64) * 0.75, 0, 200).astype(np.uint8)  # en parlak yeri 0,8'in altında
        alone = adjust.auto_adjust(subject)
        for label, top, left, ground in (
            ("siyah fon", 200, 300, 0), ("koyu gri fon", 200, 300, 8), ("sinema şeridi", 100, 0, 0),
            ("yan şeritler", 0, 150, 0), ("ince şerit", 45, 0, 0), ("video siyahı", 100, 0, 16),
        ):
            image, where = self._framed(subject, top, left, ground)
            adj = adjust.auto_adjust(image)
            self._in_range(adj)
            self.assertLessEqual(abs(adj.exposure - alone.exposure), 6, (label, adj, alone))
            self.assertLessEqual(abs(adj.shadows - alone.shadows), 6, (label, adj, alone))
            out = adjust.apply_tone(image, adj)
            self.assertLess(abs(self._mean_luma(out[where]) - self._mean_luma(subject)) * 255.0, 8.0, (label, adj))
            self.assertLessEqual(self._blown(out), self._blown(image) + 0.003, (label, adj))
            self.assertLessEqual(int(out[0, 0].max()), ground + 3, (label, "kenarlık koyu kaldı"))

    def test_dark_subject_inside_black_bars_is_still_brightened(self) -> None:
        subject = (photo(400, 600).astype(np.float64) * 0.22).astype(np.uint8)
        image, where = self._framed(subject, 100, 0, 0)
        adj = adjust.auto_adjust(image)
        self._in_range(adj)
        self.assertGreater(adj.exposure, 30)
        out = adjust.apply_tone(image, adj)
        self.assertGreater(self._mean_luma(out[where]), self._mean_luma(subject) + 0.08)
        self.assertLessEqual(self._blown(out), 0.003)

    def test_subject_on_a_white_background_is_not_darkened(self) -> None:
        subject = np.clip(photo(400, 600).astype(np.float64) * 0.6 + 60, 0, 255).astype(np.uint8)
        for top, left in ((200, 300), (100, 0), (40, 60)):
            image, where = self._framed(subject, top, left, 255)
            adj = adjust.auto_adjust(image)
            self._in_range(adj)
            self.assertGreaterEqual(adj.exposure, 0, adj)
            self.assertEqual(adj.highlights, 0, adj)
            out = adjust.apply_tone(image, adj)
            self.assertGreaterEqual(int(out[0, 0].min()), 250, "zemin beyaz kaldı")
            self.assertLess(abs(self._mean_luma(out[where]) - self._mean_luma(subject)) * 255.0, 8.0, adj)

    def test_suggestion_never_clips_or_flattens_any_kind_of_image(self) -> None:
        """Güvenlik kuralı, türü ne olursa olsun: patlamış / tıkanmış piksel oranı artmaz (binde üç hoşgörü), parlaklık
        yayılımı düşmez (yalnızca koyu / açık ton önerisinde en çok yüzde 5 daralabilir)."""
        base = photo(300, 450, seed=3).astype(np.float64)
        rng = np.random.default_rng(17)
        images = [np.clip(base * gain + offset, 0, 255).astype(np.uint8)
                  for gain in (0.12, 0.25, 0.4, 0.6, 0.8, 1.0, 1.25) for offset in (-40, 0, 40, 90, 150, 200)]
        images += [np.clip(base * 0.5 + 100 + rng.normal(0, spread, base.shape), 0, 255).astype(np.uint8) for spread in (2, 20, 60)]
        half = base.copy()
        half[:, :225] *= 0.15
        half[:, 225:] = half[:, 225:] * 0.4 + 150
        images.append(np.clip(half, 0, 255).astype(np.uint8))
        saturated = base.copy()
        saturated[..., 0] = np.clip(saturated[..., 0] * 1.6 + 40, 0, 255)  # tek kanalı sınıra yakın renkli görüntü
        images.append((saturated * 0.9).astype(np.uint8))
        suggested = 0
        for index, image in enumerate(images):
            adj = adjust.auto_adjust(image)
            self._in_range(adj)
            if adj.tone_is_identity():
                continue
            suggested += 1
            out = adjust.apply_tone(image, adj)
            self.assertLessEqual(self._blown(out), self._blown(image) + 0.003, (index, adj))
            self.assertLessEqual(self._crushed(out), self._crushed(image) + 0.003, (index, adj))
            floor = 0.95 if adj.shadows or adj.highlights else 0.999
            self.assertGreaterEqual(float(luma_of(out).std()), float(luma_of(image).std()) * floor, (index, adj))
        self.assertGreater(suggested, 10, "ölçüt kümesi öneri üretiyor (kural boşuna sağlanmıyor)")

    def test_flat_image_gets_more_contrast(self) -> None:
        flat = (photo().astype(np.float64) * 0.3 + 90.0).astype(np.uint8)
        adj = adjust.auto_adjust(flat)
        self._in_range(adj)
        self.assertGreaterEqual(adj.contrast, 25)
        spread = lambda a: float(np.percentile(luma_of(a), 98) - np.percentile(luma_of(a), 2))  # noqa: E731
        self.assertGreater(spread(adjust.apply_tone(flat, adj)), spread(flat) * 1.3)

    @staticmethod
    def _page(share: float, paper: int = 250, ink: int = 20, height: int = 400, width: int = 600) -> np.ndarray:
        """Düz zeminde yatay "yazı" satırları: piksellerin `share` kadarı mürekkep."""
        page = np.full((height, width, 3), paper, dtype=np.uint8)
        rows = max(1, int(round(height * share)))
        page[np.linspace(10, height - 10, rows).astype(int)] = ink
        return page

    def test_white_document_is_not_darkened_whatever_the_ink_share(self) -> None:
        """Eskiden mürekkep yüzde 5'in altındayken (yüzde 5'lik "siyah noktası" kâğıda düşüyordu) sayfa "fazla
        pozlanmış fotoğraf" sanılıp pozlama -38..-40 öneriliyor, kâğıt 250'den ~200'e iniyordu."""
        for share in (0.005, 0.01, 0.02, 0.045, 0.06, 0.15):
            for paper in (250, 235):
                page = self._page(share, paper=paper)
                measured = float((page[..., 0] == 20).mean())
                self.assertAlmostEqual(measured, share, delta=0.003, msg="ölçüt sayfasında mürekkep oranı doğru")
                adj = adjust.auto_adjust(page)
                self._in_range(adj)
                self.assertGreaterEqual(adj.exposure, 0, (share, paper, adj))
                self.assertEqual(adj.highlights, 0, (share, paper, adj))
                out = adjust.apply_tone(page, adj)
                self.assertGreaterEqual(int(out[..., :3][page[..., 0] == paper].min()), paper, (share, paper, "kâğıt parlak kaldı"))
                self.assertLessEqual(int(out[..., :3][page[..., 0] == 20].max()), 24, (share, paper, "mürekkep koyu kaldı"))

    def test_unevenly_lit_page_and_blank_page_are_not_darkened(self) -> None:
        ramp = np.linspace(170, 245, 600).astype(np.uint8)  # soldan sağa aydınlanan kâğıt: düz bant yok
        page = np.repeat(np.repeat(ramp[None, :, None], 400, axis=0), 3, axis=2)
        page[100:108] = 30
        blank = np.full((300, 400, 3), 247, dtype=np.uint8)
        for image in (page, blank):
            adj = adjust.auto_adjust(image)
            self._in_range(adj)
            out = adjust.apply_tone(image, adj).astype(int)
            paper = image[..., 0] > 100
            self.assertTrue(np.all(out[paper] >= image[paper].astype(int)), adj)

    def test_dark_slide_with_white_text_is_not_blown_out(self) -> None:
        """Siyah slaytta az beyaz yazı: ortalama çok düşük diye pozlama + koyu tonlar verilirse zemin griye çıkar."""
        for share in (0.002, 0.015, 0.05, 0.2):
            for ground in (0, 12, 30):
                slide = self._page(share, paper=ground, ink=255)
                adj = adjust.auto_adjust(slide)
                self._in_range(adj)
                out = adjust.apply_tone(slide, adj).astype(int)
                self.assertLessEqual(int(out[slide[..., 0] == ground].max()), ground + 3, (share, ground, adj))
                self.assertGreaterEqual(int(out[slide[..., 0] == 255].min()), 250, (share, ground, adj))
        # Karşı örnek: pikselleri dar bir koyu bantta toplanmış ama PARLAK yeri olmayan fotoğraf slayt değildir: aydınlatılır.
        murky = (photo(300, 400).astype(np.float64) * 0.12).astype(np.uint8)
        self.assertGreater(adjust.auto_adjust(murky).exposure, 30)

    def test_deterministic_and_never_out_of_range(self) -> None:
        rng = np.random.default_rng(99)
        samples = [
            np.zeros((30, 40, 3), np.uint8),
            np.full((30, 40, 3), 255, np.uint8),
            np.full((1, 1, 3), 128, np.uint8),
            np.full((30, 40, 3), (255, 0, 0), np.uint8),
            rng.integers(0, 256, (64, 64, 3), dtype=np.uint8),
            rng.integers(0, 40, (64, 64, 3), dtype=np.uint8),
            rng.integers(215, 256, (64, 64, 3), dtype=np.uint8),
            rng.integers(0, 256, (64, 64, 4), dtype=np.uint8),
            photo(900, 1300, seed=4),  # alt örneklenen yol
        ]
        for sample in samples:
            first = adjust.auto_adjust(sample)
            self._in_range(first)
            self.assertEqual(first, adjust.auto_adjust(sample.copy()), "aynı görüntü, aynı öneri")
            adjust.apply_tone(sample, first)
        with self.assertRaises(ValueError):
            adjust.auto_adjust(np.zeros((4, 4), np.uint8))

    def test_rgba_suggestion_ignores_alpha(self) -> None:
        src = photo(80, 120)
        dark = (src.astype(np.float64) * 0.35).astype(np.uint8)
        rgba = np.dstack([dark, np.random.default_rng(1).integers(0, 256, dark.shape[:2], dtype=np.uint8)])
        self.assertEqual(adjust.auto_adjust(rgba), adjust.auto_adjust(dark))


if __name__ == "__main__":
    unittest.main()
