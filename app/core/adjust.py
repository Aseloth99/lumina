"""Fotoğraf ayarları (düzenleme paneli): pozlama, kontrast, açık/koyu tonlar, doygunluk, sıcaklık, keskinlik,
düzleştirme, 90° döndürme ve kırpma. Widget yok, Qt yok: yalnızca numpy + OpenCV (ikisi de ilk kullanımda yüklenir).

Sıra (canlı önizleme ile kayıt AYNI işlevden geçer): döndürme -> düzleştirme -> kırpma -> ton -> keskinlik.

Ton hesabı kayan noktada yapılır ve yalnızca BİR kez 8 bite yuvarlanır (şeritlenme olmasın):

* pozlama: doğrusal ışıkta kazanç (uçlarda ±2 durak); aydınlatırken beyaza yumuşak bir "omuz" ile yaklaşır (kırpmaz),
* kontrast: orta gri çevresinde S eğrisi (siyah ve beyaz sabit),
* açık / koyu tonlar: parlaklık (luma) üzerinde maskeli eğri; renk oranı korunur (gökyüzü grileşmez),
* sıcaklık: kırmızı ve mavi ters yönde, nötr grinin parlaklığı sabit,
* doygunluk: luma çevresinde ölçekleme (-100 = tam gri, R == G == B),
* keskinlik: parlaklık üzerinde bulanık maske (renk saçağı yapmaz); yarıçap görüntü boyutuyla ölçeklenir ki küçük
  önizleme ile tam çözünürlüklü kayıt ekranda aynı görünsün.

Büyük görüntüler yatay şeritlere bölünüp iş parçacıklarında işlenir (numpy/OpenCV GIL'i bırakır): sürgü sürüklenirken
hızlıdır, 50 MP'lik bir fotoğraf kaydedilirken de bellek şişmez. Şerit bölümü yalnızca boyuta bağlıdır: sonuç
makineden makineye değişmez.
"""

from __future__ import annotations

import math
import os
import threading
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # numpy / cv2 yalnızca kullanılınca (işlev içinde) yüklenir: ana pencere açılışını yavaşlatmasın
    import numpy as np

TONE_FIELDS: tuple[str, ...] = (
    "exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness",
)
STRAIGHTEN_LIMIT = 15.0
RANGES: dict[str, tuple[float, float]] = {
    "exposure": (-100, 100),
    "contrast": (-100, 100),
    "highlights": (-100, 100),
    "shadows": (-100, 100),
    "saturation": (-100, 100),
    "temperature": (-100, 100),
    "sharpness": (0, 100),
    "straighten": (-STRAIGHTEN_LIMIT, STRAIGHTEN_LIMIT),
}

LUMA = (0.2126, 0.7152, 0.0722)  # Rec.709 (sRGB) parlaklık ağırlıkları: R, G, B

# ---- ayar sabitleri (sürgü ±100 iken etki) --------------------------------------------------------------------------
EXPOSURE_STOPS = 2.0      # pozlama: ±2 durak
_EXPOSURE_KNEE = 0.5      # doğrusal ışıkta omuzun başladığı düzey (altı saf kazanç)
_CONTRAST_SLOPE = 3.0     # kontrast: orta grideki eğim (−100'de 1/3)
_HIGHLIGHT_GAMMA = 2.0    # açık tonlar: maskelenen üs eğrisi (−100'de x^2, +100'de x^(1/2))
_HIGHLIGHT_MASK = (0.30, 0.95)  # 0,30'un (8 bitte 76) altı HİÇ oynamaz
_SHADOW_SLOPE = 2.5       # koyu tonlar: siyahtaki eğim (+100'de 2,5; −100'de 1/2,5)
_SHADOW_MASK = (0.0, 0.75)      # 0,75'in (8 bitte 191) üstü HİÇ oynamaz
_RATIO_MIX = 0.5          # aydınlatırken: 1 = saf oran (renk canlı kalır, taşabilir), 0 = saf ekleme (solar)
_TEMPERATURE_GAIN = 1.3   # sıcaklık: kırmızı x1.3, mavi /1.3 (sonra parlaklık eşitlenir)
_SHARPEN_AMOUNT = 1.8
_SHARPEN_SIGMA_PER_PX = 1.0 / 2400.0  # uzun kenarın pikseli başına sigma: ÜST SINIR YOK (önizleme = kayıt)
_SHARPEN_SIGMA_MIN = 0.6  # 1440 px'in altı: daha küçük sigmada bulanık maske hiçbir şey yapmaz

_STRIP_PIXELS = 262_144   # şerit başına yaklaşık piksel (kayan nokta ara belleği önbelleğe sığsın)
_WARP_LIMIT = 32_766      # cv2.warpAffine kısa tam sayı eşlem kullanır: daha büyük kenarlarda Pillow'a düşülür
_ZERO = (0.0, 0.0, 0.0, 0.0)


def _np():
    import numpy

    return numpy


def _cv():
    import cv2

    return cv2


def _to_int(value, lo: float, hi: float) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number):
        return 0
    return int(min(max(round(number), lo), hi))


def _to_unit(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return min(max(number, 0.0), 1.0)


@dataclass(frozen=True)
class Adjust:
    """Bir fotoğrafa uygulanacak düzenleme. Değişmez: sürgü her oynadığında `dataclasses.replace` ile yenisi üretilir."""

    exposure: int = 0       # -100..100
    contrast: int = 0       # -100..100
    highlights: int = 0     # -100..100 (eksi: parlak alanları kurtarır)
    shadows: int = 0        # -100..100 (artı: koyu alanları açar)
    saturation: int = 0     # -100..100 (-100 = gri tonlama)
    temperature: int = 0    # -100..100 (artı = daha sıcak)
    sharpness: int = 0      # 0..100
    straighten: float = 0.0  # derece, -15..15; artı = görüntü içeriği saat yönünde döner
    rotation: int = 0       # 0/90/180/270 saat yönünde; İLK uygulanır
    crop: tuple[float, float, float, float] | None = None  # (sol, üst, sağ, alt) 0..1: döndürme + düzleştirme SONRASI

    def clamped(self) -> Adjust:
        """Her alan kendi aralığına çekilmiş kopya; döndürme 0/90/180/270'e yuvarlanır."""
        values: dict = {name: _to_int(getattr(self, name), *RANGES[name]) for name in TONE_FIELDS}
        try:
            angle = float(self.straighten)
        except (TypeError, ValueError):
            angle = 0.0
        if not math.isfinite(angle):
            angle = 0.0
        values["straighten"] = min(max(angle, -STRAIGHTEN_LIMIT), STRAIGHTEN_LIMIT) + 0.0  # -0.0 -> 0.0
        try:
            turn = float(self.rotation)
        except (TypeError, ValueError):
            turn = 0.0
        values["rotation"] = (int(round(turn / 90.0)) * 90) % 360 if math.isfinite(turn) else 0
        crop = None
        if self.crop is not None:
            try:
                left, top, right, bottom = (_to_unit(v) for v in self.crop)
            except (TypeError, ValueError):
                left = top = right = bottom = None
            if left is not None:
                crop = (min(left, right), min(top, bottom), max(left, right), max(top, bottom))
        values["crop"] = crop
        return Adjust(**values)

    def tone_is_identity(self) -> bool:
        """Yedi ton / keskinlik alanının hepsi 0 mı? (`apply_tone` pikselleri değiştirmez.)"""
        return all(_to_int(getattr(self, name), *RANGES[name]) == 0 for name in TONE_FIELDS)

    def is_identity(self) -> bool:
        """Uygulanınca hiçbir şey değişmiyor mu?"""
        c = self.clamped()
        full_crop = c.crop is None or (c.crop[0] <= 0.0 and c.crop[1] <= 0.0 and c.crop[2] >= 1.0 and c.crop[3] >= 1.0)
        return c.tone_is_identity() and c.straighten == 0.0 and c.rotation == 0 and full_crop


# --------------------------------------------------------------------------------------------------------- eğriler
def _srgb_to_linear(v):
    np = _np()
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(v):
    np = _np()
    v = np.clip(v, 0.0, 1.0)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1.0 / 2.4) - 0.055)


def _smoothstep(edge0: float, edge1: float, x):
    np = _np()
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _bias(t, slope_at_one: float):
    """Schlick eğrisi: 0 -> 0, 1 -> 1; eğim 1'de `slope_at_one`, 0'da tersi. Her yerde sonlu eğim, tekdüze artan."""
    return t / ((slope_at_one - 1.0) * (1.0 - t) + 1.0)


def _exposure_curve(x, value: int):
    """sRGB kodlu 0..1 -> 0..1. Doğrusal ışıkta 2^durak kazanç. Karartırken saf kazanç (beyaz griye iner, gerçek pozlama
    gibi); aydınlatırken diz noktasına kadar saf kazanç, üstünde beyaza tam oturan yumuşak omuz (kırpma yok)."""
    if value == 0:
        return x
    np = _np()
    gain = 2.0 ** (EXPOSURE_STOPS * value / 100.0)
    lin = _srgb_to_linear(x)
    if gain <= 1.0:
        return _linear_to_srgb(lin * gain)
    knee = _EXPOSURE_KNEE
    t = lin * gain
    slope = (gain - knee) / (1.0 - knee)  # omuzun başındaki eğim: diz noktasında türev süreklidir
    u = np.clip((t - knee) / (gain - knee), 0.0, 1.0)
    shoulder = knee + (1.0 - knee) * (slope * u) / (1.0 + (slope - 1.0) * u)
    return _linear_to_srgb(np.where(t <= knee, t, shoulder))


def _contrast_curve(x, value: int):
    """Orta gri (0,5) çevresinde S eğrisi; 0 ve 1 sabit. Eksi değerde ters S (düzleştirir ama siyahı siyah bırakır)."""
    if value == 0:
        return x
    np = _np()
    slope = _CONTRAST_SLOPE ** (value / 100.0)
    low = 0.5 * _bias(np.clip(2.0 * x, 0.0, 1.0), slope)
    high = 1.0 - 0.5 * _bias(np.clip(2.0 - 2.0 * x, 0.0, 1.0), slope)
    return np.where(x < 0.5, low, high)


def _highlight_curve(y, value: int):
    """Parlaklık 0..1 -> 0..1: yalnızca açık tonlar oynar (maske koyu tonlarda tam 0), beyaz sabit."""
    if value == 0:
        return y
    np = _np()
    power = _HIGHLIGHT_GAMMA ** (-value / 100.0)
    mask = _smoothstep(*_HIGHLIGHT_MASK, y)
    return y + mask * (np.power(y, power) - y)


def _shadow_curve(y, value: int):
    """Parlaklık 0..1 -> 0..1: yalnızca koyu tonlar oynar (maske açık tonlarda tam 0), siyah sabit, siyahta eğim sonlu
    (gürültü patlamaz)."""
    if value == 0:
        return y
    slope_at_zero = _SHADOW_SLOPE ** (value / 100.0)
    mask = 1.0 - _smoothstep(*_SHADOW_MASK, y)
    return y + mask * (_bias(y, 1.0 / slope_at_zero) - y)


def _luma_curve(y, highlights: int, shadows: int):
    return _shadow_curve(_highlight_curve(y, highlights), shadows)


@lru_cache(maxsize=64)
def _channel_lut(exposure: int, contrast: int):
    """Pozlama + kontrast: kanal başına aynı eğri. 256 girişli, 0..255 ölçekli float64."""
    np = _np()
    x = np.arange(256, dtype=np.float64) / 255.0
    lut = _contrast_curve(_exposure_curve(x, exposure), contrast) * 255.0
    lut.setflags(write=False)
    return lut


@lru_cache(maxsize=64)
def _luma_tables(highlights: int, shadows: int):
    """Açık / koyu tonlar için parlaklığa göre çarpan ve ek (0..255 ölçeği): çıktı = kanal * çarpan + ek.

    Yeni parlaklık her iki biçimde de tam olarak eğrinin verdiği değerdir. Karartırken saf oran (kanal eksiye düşmez,
    renk korunur); aydınlatırken oran ile eklemenin karışımı (saf oran doygun renkleri taşırır, saf ekleme soldurur)."""
    np = _np()
    y = np.arange(256, dtype=np.float64) / 255.0
    target = _luma_curve(y, highlights, shadows)
    ratio = np.ones(256)
    ratio[1:] = target[1:] / y[1:]
    ratio[0] = _SHADOW_SLOPE ** (shadows / 100.0)  # siyahtaki eğim (0/0'ın sınırı)
    brighter = target > y
    scale = np.where(brighter, 1.0 + _RATIO_MIX * (ratio - 1.0), ratio)
    offset = np.where(brighter, (1.0 - _RATIO_MIX) * (target - y) * 255.0, 0.0)
    return scale.astype(np.float32), offset.astype(np.float32)


def _temperature_gains(value: int) -> tuple[float, float, float]:
    """Kanal kazançları (R, G, B): kırmızı ve mavi ters yönde; nötr grinin parlaklığı değişmesin diye eşitlenir."""
    if value == 0:
        return 1.0, 1.0, 1.0
    red = _TEMPERATURE_GAIN ** (value / 100.0)
    blue = 1.0 / red
    norm = LUMA[0] * red + LUMA[1] + LUMA[2] * blue
    return red / norm, 1.0 / norm, blue / norm


def _color_matrix(saturation: int, temperature: int):
    """3x3: önce sıcaklık kazançları, sonra doygunluk (luma çevresinde ölçekleme). Satır toplamı gri için 1'dir."""
    np = _np()
    amount = 1.0 + saturation / 100.0
    luma = np.array(LUMA, dtype=np.float64)
    sat = amount * np.eye(3) + (1.0 - amount) * np.tile(luma, (3, 1))
    return sat @ np.diag(_temperature_gains(temperature))


def _sharpen_sigma(width: int, height: int) -> float:
    """Bulanık maskenin yarıçapı uzun kenarla DOĞRU ORANTILI büyür: 48 MP'lik kayıt, 1920 px'lik önizlemesiyle aynı
    boyutta yan yana konunca aynı keskinlikte görünür. Üst sınır konmaz (eskiden 2,0'da kesiliyordu: 4800 px'in
    üstündeki fotoğraflar önizlemede görünenden az keskinleşiyordu). Alt sınır yalnızca 1440 px'ten küçük görüntüde
    devreye girer; önizleme büyütme yapmadığından o boyutta önizleme ile kayıt zaten aynı piksellerdir."""
    return max(max(width, height) * _SHARPEN_SIGMA_PER_PX, _SHARPEN_SIGMA_MIN)


def tone_curve(adj: Adjust):
    """Gri bir pikselin (R == G == B) ton ayarlarından sonraki değeri: 256 girişli float64 (0..255). Histogram
    önizlemesi ve otomatik ayar bununla hesaplanır; sıcaklık / doygunluk / keskinlik griyi değiştirmez."""
    np = _np()
    c = adj.clamped()
    base = _channel_lut(c.exposure, c.contrast) / 255.0
    return np.clip(_luma_curve(base, c.highlights, c.shadows), 0.0, 1.0) * 255.0


# ------------------------------------------------------------------------------------------------- iş parçacıkları
_pool = None
_pool_lock = threading.Lock()


def _executor():
    global _pool
    with _pool_lock:
        if _pool is None:
            from concurrent.futures import ThreadPoolExecutor

            _pool = ThreadPoolExecutor(max_workers=max(1, min(8, os.cpu_count() or 1)), thread_name_prefix="lumina-adjust")
        return _pool


def _strips(height: int, width: int, margin: int = 0) -> list[tuple[int, int]]:
    """Şeritler. `margin`: şeridin komşularından okuduğu satır (keskinlik); şerit en az dört katı yüksek tutulur ki
    çok geniş görüntüde (büyük sigma) iş çoğunlukla kenar payına gitmesin."""
    rows = max(16, _STRIP_PIXELS // max(1, width), 4 * margin)
    return [(top, min(top + rows, height)) for top in range(0, height, rows)]


def _run_strips(height: int, width: int, work, margin: int = 0) -> None:
    """`work(top, bottom)` her şerit için çağrılır; birden çok şerit varsa iş parçacıklarında."""
    strips = _strips(height, width, margin)
    if len(strips) == 1:
        work(*strips[0])
        return
    for future in [_executor().submit(work, top, bottom) for top, bottom in strips]:
        future.result()


# --------------------------------------------------------------------------------------------------------- denetim
def _checked(rgb):
    np = _np()
    arr = np.asarray(rgb)
    if arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] not in (3, 4) or arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError("görüntü uint8 ve YxGx3 (RGB) ya da YxGx4 (RGBA) olmalı")
    return arr


def _fresh(out, source):
    """Kaynakla bellek paylaşmayan, bitişik dizi (her zaman YENİ dizi döndürme sözü)."""
    np = _np()
    out = np.ascontiguousarray(out)
    return out.copy() if np.may_share_memory(out, source) else out


# --------------------------------------------------------------------------------------------------------- ton
def _reduction(value) -> float:
    """Önizleme küçültme katsayısı: özgün uzun kenar / verilen dizinin uzun kenarı. 1'in altı ve bozuk değer 1 sayılır."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 1.0
    return value if math.isfinite(value) and value > 1.0 else 1.0


_SMALL_TAPS = 4  # küçük sigma çekirdeği: her yanda dört komşu


@lru_cache(maxsize=64)
def _small_kernel(sigma: float):
    """Sigması 0,6 pikselin ALTINDAKİ Gauss için ayrık çekirdek (yalnızca küçültülmüş önizlemede gerekir).

    Örneklenmiş Gauss burada çöker (sigma 0,2'de komşu ağırlığı milyonda bir: keskinlik önizlemede hiç görünmezdi).
    Bunun yerine Gauss'un frekans yanıtı exp(−s²w²/2), görüntünün taşıyabildiği banda (|w| <= pi) kesilip geri
    dönüştürülür: sigma küçüldükçe birim darbeye, büyüdükçe örneklenmiş Gauss'a yaklaşır. Toplamı 1'dir."""
    np = _np()
    omega = np.linspace(0.0, math.pi, 2001)
    response = np.exp(-0.5 * (sigma * omega) ** 2)
    step = omega[1] - omega[0]
    taps = []
    for k in range(-_SMALL_TAPS, _SMALL_TAPS + 1):
        values = response * np.cos(omega * k)
        taps.append(float((values.sum() - 0.5 * (values[0] + values[-1])) * step / math.pi))  # yamuk kuralı
    kernel = np.array(taps, dtype=np.float64)
    return (kernel / kernel.sum()).astype(np.float32)


def _tone(arr, c: Adjust, reduction: float = 1.0):
    """`arr`: bitişik uint8 YxGx3/4. Ton + keskinlik uygulanmış YENİ dizi; ton ayarı yoksa `arr`'ın kendisi.

    `reduction`: `arr` özgün görüntünün kaç kat küçültülmüşü (önizleme). Keskinliğin yarıçapı KAYDEDİLECEK görüntünün
    pikselleriyle hesaplanır, sonra bu diziye ölçeklenir: 0,6 piksellik alt sınır kaydın pikselindedir, önizlemenin
    değil. Yoksa kırpılmış bir fotoğrafın önizlemesi (az piksel, sınıra takılır) kayıttan kat kat keskin görünürdü."""
    if c.tone_is_identity():
        return arr
    np, cv2 = _np(), _cv()
    height, width, channels = arr.shape
    rgb = arr if channels == 3 else np.ascontiguousarray(arr[..., :3])
    out = np.empty_like(arr)
    if channels == 4:
        out[..., 3] = arr[..., 3]  # saydamlık ton ayarından etkilenmez
    target = out if channels == 3 else None

    lut = _channel_lut(c.exposure, c.contrast)
    use_luma = c.highlights != 0 or c.shadows != 0

    if not use_luma and c.saturation == 0 and c.sharpness == 0:
        # Yalnızca kanal başına eğriler (pozlama, kontrast, sıcaklık): tek 8 bit tablo, tek yuvarlama.
        gains = np.array(_temperature_gains(c.temperature), dtype=np.float64)
        table = np.clip(np.rint(lut[:, None] * gains[None, :]), 0, 255).astype(np.uint8).reshape(256, 1, 3)
        result = cv2.LUT(rgb, table)
        if target is None:
            out[..., :3] = result
            return out
        return result

    lut32 = lut.astype(np.float32)
    matrix = _color_matrix(c.saturation, c.temperature)
    use_matrix = c.saturation != 0 or c.temperature != 0
    matrix32 = matrix.astype(np.float32)
    luma_row = np.array([LUMA], dtype=np.float32)
    scale_table, offset_table = _luma_tables(c.highlights, c.shadows) if use_luma else (None, None)
    amount = _SHARPEN_AMOUNT * c.sharpness / 100.0
    sigma = _sharpen_sigma(width * reduction, height * reduction) / reduction
    small = sigma < _SHARPEN_SIGMA_MIN  # yalnızca reduction > 1 iken olur
    margin = (_SMALL_TAPS if small else int(math.ceil(3.0 * sigma))) if amount > 0 else 0
    kernel = _small_kernel(round(sigma, 4)) if small and amount > 0 else None
    ksize = 2 * margin + 1

    def work(top: int, bottom: int) -> None:
        first, last = max(0, top - margin), min(height, bottom + margin)  # keskinlik komşu satırlara bakar
        f = cv2.LUT(rgb[first:last], lut32)  # float32, 0..255
        if use_luma:
            index = cv2.convertScaleAbs(cv2.transform(f, luma_row))  # parlaklık, 8 bite yuvarlanmış dizin
            cv2.multiply(f, cv2.cvtColor(cv2.LUT(index, scale_table), cv2.COLOR_GRAY2BGR), dst=f)
            cv2.add(f, cv2.cvtColor(cv2.LUT(index, offset_table), cv2.COLOR_GRAY2BGR), dst=f)
        if use_matrix:
            f = cv2.transform(f, matrix32)
        if amount > 0:
            np.clip(f, 0.0, 255.0, out=f)
            y = cv2.transform(f, luma_row)
            blurred = cv2.GaussianBlur(y, (ksize, ksize), sigma) if kernel is None else cv2.sepFilter2D(y, -1, kernel, kernel)
            detail = cv2.subtract(y, blurred)
            detail *= amount
            cv2.add(f, cv2.cvtColor(detail, cv2.COLOR_GRAY2BGR), dst=f)
            f = f[top - first:f.shape[0] - (last - bottom)]
        # Tek yuvarlama: 8 bite doyurarak (0..255) en yakın tam sayıya.
        out[top:bottom, :, :3] = cv2.add(f, _ZERO, dtype=cv2.CV_8U)

    _run_strips(height, width, work, margin)
    return out


def apply_tone(rgb, adj: Adjust, *, reduction: float = 1.0):
    """Yalnızca ton (pozlama, kontrast, açık tonlar, koyu tonlar, sıcaklık, doygunluk) + keskinlik. YENİ dizi döner;
    yedi alanın hepsi 0 ise pikseller bit bit aynıdır. RGBA'da saydamlık düzlemine dokunulmaz.

    `reduction`: bkz. `apply`. `rgb` geometrisi uygulanmış (kırpılmış) önizlemeyse de katsayı aynıdır: önizleme
    KAYNAĞININ küçültme oranı."""
    arr = _checked(rgb)
    return _fresh(_tone(_np().ascontiguousarray(arr), adj.clamped(), _reduction(reduction)), arr)


# --------------------------------------------------------------------------------------------------------- geometri
def _clamp_angle(degrees: float) -> float:
    try:
        angle = float(degrees)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(angle):
        return 0.0
    return min(max(angle, -STRAIGHTEN_LIMIT), STRAIGHTEN_LIMIT)


def straightened_size(width: int, height: int, degrees: float) -> tuple[int, int]:
    """Düzleştirmeden sonra kalan piksel boyutu: `degrees` kadar döndürülmüş görüntünün içine sığan, aynı en-boy
    oranındaki en büyük eksenlere paralel dikdörtgen (boş köşe içermez). Açı ±15°'ye sıkıştırılır (`Adjust` gibi)."""
    width, height = int(width), int(height)
    angle = _clamp_angle(degrees)
    if angle == 0.0 or width < 1 or height < 1:
        return width, height
    theta = math.radians(abs(angle))
    ratio = max(width / height, height / width)
    scale = 1.0 / (math.cos(theta) + ratio * math.sin(theta))
    return max(1, int(math.floor(width * scale + 1e-9))), max(1, int(math.floor(height * scale + 1e-9)))


def _straighten_matrix(width: int, height: int, out_w: int, out_h: int, angle: float):
    """Çıktı pikseli -> kaynak pikseli (ters eşlem), piksel merkezleriyle. Artı açı: içerik ekranda saat yönünde döner."""
    theta = math.radians(angle)
    cos, sin = math.cos(theta), math.sin(theta)
    cx, cy = out_w / 2.0 - 0.5, out_h / 2.0 - 0.5
    return (
        (cos, sin, width / 2.0 - 0.5 - cos * cx - sin * cy),
        (-sin, cos, height / 2.0 - 0.5 + sin * cx - cos * cy),
    )


def _warp(arr, matrix, out_w: int, out_h: int, fast: bool):
    """`arr`: uint8 YxGxK ya da tek düzlem (YxG; uint8 / uint16)."""
    np, cv2 = _np(), _cv()
    height, width = arr.shape[:2]
    if max(width, height, out_w, out_h) > _WARP_LIMIT:
        return _warp_pillow(arr, matrix, out_w, out_h, fast)
    # Önizlemede çift kübik: çift doğrusal görüntüyü yumuşatıyor, düzleştirilmiş önizlemede keskinlik kayıttakinin
    # dörtte üçü kadar görünüyordu (1600x1067'de ~2 ms yerine ~5 ms).
    flags = (cv2.INTER_CUBIC if fast else cv2.INTER_LANCZOS4) | cv2.WARP_INVERSE_MAP
    m = np.array(matrix, dtype=np.float64)
    return cv2.warpAffine(arr, m, (out_w, out_h), flags=flags, borderMode=cv2.BORDER_REPLICATE)


def _warp_pillow(arr, matrix, out_w: int, out_h: int, fast: bool):
    """Çok geniş panoramalar (kenar > 32766 px) için: Pillow'un afin dönüşümü (aynı ters eşlem, piksel merkezli)."""
    np = _np()
    from PIL import Image

    (a, b, c), (d, e, f) = matrix
    # Pillow çıktı pikselinin merkezini (x + 0.5) kullanır ve kaynakta da merkez tabanlıdır: yarım piksel düzeltmesi.
    coeffs = (a, b, c + 0.5 - 0.5 * a - 0.5 * b, d, e, f + 0.5 - 0.5 * d - 0.5 * e)
    resample = Image.Resampling.BILINEAR if fast else Image.Resampling.BICUBIC

    def one(plane):
        if plane.dtype == np.uint8:
            source = Image.fromarray(np.ascontiguousarray(plane))
            return np.asarray(source.transform((out_w, out_h), Image.Transform.AFFINE, coeffs, resample=resample))
        # 16 bit düzlem (ön çarpılmış saydamlık): Pillow'da kayan nokta ("F") olarak dönüştürülür, sonra geri yuvarlanır.
        source = Image.fromarray(plane.astype(np.float32))
        moved = np.asarray(source.transform((out_w, out_h), Image.Transform.AFFINE, coeffs, resample=resample))
        return np.clip(np.rint(moved), 0, np.iinfo(plane.dtype).max).astype(plane.dtype)

    if arr.ndim == 2:
        return one(arr)
    # düzlem düzlem: dev görüntüde bellek tepe noktası küçük kalsın
    return np.stack([one(arr[..., index]) for index in range(arr.shape[2])], axis=2)


def _straighten_translucent(arr, matrix, out_w: int, out_h: int, fast: bool):
    """Saydamlığı olan RGBA: renk saydamlıkla ÖN ÇARPILIP döndürülür, sonra geri bölünür. Yoksa tam saydam piksellerin
    (çoğu PNG'de siyah) rengi kenarlara karışır ve koyu bir saçak oluşur. Önizleme de kayıt da bu yoldan geçer: ikisi
    yalnızca ara değerleme çekirdeğinde ayrılır.

    Bellek: kayan noktaya çevrilmez. Her renk düzlemi SIRAYLA, 16 bit tam sayıda işlenir. Tepe noktası girdinin
    yaklaşık 3 katıdır (16 bit saydamlık + döndürülmüşü + bir renk düzlemi + onun döndürülmüşü: dördü de girdinin
    yarısı kadar; + çıktı). Eski kayan noktalı yol 18 katına çıkıyor, 12 MP'lik bir PNG'de 870 MB istiyordu.

    Sayılar yarıya indirilir (renk x saydamlık / 2 <= 32513): Lanczos keskin kenarda yüzde birkaç taşar; 16 bitin
    tepesinde saydamlık kırpılıp renk kırpılmasaydı oran bozulur, kenardaki mat pikseller açılırdı. Yarım bitlik kayıp
    yalnızca saydamlığı 8/255'in altındaki piksellerde, en çok 2 düzeydir; mat bölge düz döndürmeyle aynıdır (±1)."""
    np, cv2 = _np(), _cv()
    height, width = arr.shape[:2]

    def wide(index: int):
        plane = np.empty((height, width), dtype=np.uint16)
        np.copyto(plane, arr[..., index])
        return plane

    alpha = wide(3)
    alpha_w = _warp(cv2.multiply(alpha, 127.5), matrix, out_w, out_h, fast)  # tam mat = 32512
    out = np.empty((out_h, out_w, 4), dtype=np.uint8)
    cv2.insertChannel(cv2.convertScaleAbs(alpha_w, alpha=2.0 / 255.0), out, 3)  # en yakına yuvarlar, 255'te doyar
    for index in range(3):
        plane = wide(index)
        plane = _warp(cv2.multiply(plane, alpha, dst=plane, scale=0.5), matrix, out_w, out_h, fast)
        # renk = ön çarpılmış / saydamlık; saydamlığın 0 olduğu yerde OpenCV 0 verir (tam saydam piksel: siyah).
        cv2.insertChannel(cv2.divide(plane, alpha_w, scale=255.0, dtype=cv2.CV_8U), out, index)
        del plane
    return out


def _straighten(arr, angle: float, fast: bool):
    height, width, channels = arr.shape
    out_w, out_h = straightened_size(width, height, angle)
    matrix = _straighten_matrix(width, height, out_w, out_h, angle)
    if channels == 4 and int(arr[..., 3].min()) < 255:
        return _straighten_translucent(arr, matrix, out_w, out_h, fast)
    return _warp(arr, matrix, out_w, out_h, fast)


def _geometry(arr, c: Adjust, with_crop: bool, fast: bool):
    """Döndürme -> düzleştirme -> kırpma. Sonuç `arr` ile bellek paylaşabilir (görünüm)."""
    np = _np()
    out = arr
    if c.rotation:
        out = np.ascontiguousarray(np.rot90(out, -(c.rotation // 90)))  # tam 90° adımlar: kayıpsız
    if c.straighten != 0.0:
        out = _straighten(np.ascontiguousarray(out), c.straighten, fast)
    if with_crop and c.crop is not None:
        from app.core.image_edit import crop_box  # kırpma kutusu "Kırp" özelliğiyle aynı kuralla hesaplanır

        left, top, right, bottom = crop_box(out.shape[1], out.shape[0], c.crop)
        out = out[top:bottom, left:right]
    return out


def apply_geometry(rgb, adj: Adjust, *, with_crop: bool = True, fast: bool = False):
    """Yalnızca döndürme + düzleştirme (+ `with_crop` ise kırpma). YENİ dizi döner."""
    arr = _checked(rgb)
    return _fresh(_geometry(arr, adj.clamped(), with_crop, fast), arr)


def apply(rgb, adj: Adjust, *, fast: bool = False, reduction: float = 1.0):
    """Sıra: döndürme -> düzleştirme (açı kadar döndür, sonra boş köşe içermeyen, aynı en-boy oranındaki en büyük
    dikdörtgene kırp) -> kırpma -> ton (pozlama, kontrast, açık tonlar, koyu tonlar, sıcaklık, doygunluk) -> keskinlik.

    `rgb`: uint8 YxGx3 (RGB) ya da YxGx4 (RGBA; saydamlık geometriyle taşınır, ton ayarından etkilenmez). Aynı kanal
    sayısında YENİ bir uint8 dizi döner. `fast=True` canlı önizleme içindir (ucuz ara değerleme); `fast=False` kayıt.

    `reduction`: `rgb` özgün görüntünün küçültülmüş bir kopyasıysa (önizleme) küçültme katsayısı =
    özgünün uzun kenarı / `rgb`'nin uzun kenarı (ikisi de gösterim yönünde, kırpmadan ÖNCE; örn. 6000 / 1920 = 3,125).
    Tam çözünürlükte 1 (varsayılan). Yalnızca keskinliği etkiler: yarıçap kaydedilecek dosyanın pikseliyle hesaplanır,
    böylece kırpılmış / düzleştirilmiş önizleme de kayıtla aynı keskinlikte görünür."""
    arr = _checked(rgb)
    c = adj.clamped()
    out = _np().ascontiguousarray(_geometry(arr, c, True, fast))
    return _fresh(_tone(out, c, _reduction(reduction)), arr)


# --------------------------------------------------------------------------------------------------------- otomatik
_AUTO_SAMPLE_PIXELS = 200_000
_AUTO_MID = 0.44          # hedef ortalama parlaklık (sRGB kodlu)
_AUTO_FLAT_BAND = 16      # düzey: bu genişlikteki tek bir bant piksellerin yarısını tutuyorsa "düz zemin" vardır
_AUTO_FLAT_SHARE = 0.5
_AUTO_FAR = 0.35          # düz zeminden bu kadar uzakta içerik (yazı) varsa görüntü bir belge / slayt / ekran görüntüsüdür
_AUTO_FAR_WHITE = 0.80    # koyu zeminde "yazı" sayılacak en düşük parlaklık (az pozlanmış fotoğrafta bu kadar parlak yer olmaz)
_AUTO_PAGE_MEDIAN = 0.80  # ortancası bundan parlak görüntü (eşit aydınlanmamış sayfa, kar) karartılmaz
_AUTO_BORDER_BAND = 6     # düzey: kenarlık / fon bu kadar dar bir banttır (düz renk + JPEG gürültüsü)
_AUTO_BORDER_SHARE = 0.15  # görüntünün en az bu kadarını kaplayan düz siyah / beyaz bant ölçüme katılmaz
_AUTO_BORDER_ENDS = (0.20, 0.80)  # yalnızca uçlardaki (koyu / parlak) düz bantlar kenarlık sayılır
_AUTO_SUBJECT_MIN = 0.05  # kenarlık çıkınca geriye bundan azı kalıyorsa ölçecek konu yoktur: dokunulmaz
_AUTO_BLOWN = 250         # bu düzey ve üstü "patlamış", _AUTO_CRUSHED ve altı "tıkanmış" sayılır
_AUTO_CRUSHED = 5
_AUTO_CLIP_SLACK = 0.002  # öneri, patlamış / tıkanmış piksel oranını en çok bu kadar artırabilir (binde iki)
_AUTO_RANGE_SLACK = 0.95  # koyu / açık ton önerisi genel yayılımı en çok yüzde 5 daraltabilir
_AUTO_STEPS = (1.0, 0.75, 0.5, 0.25)  # güvenlik denetiminden geçmeyen öneri bu oranlarla küçültülür; hiçbiri geçmezse boş


def _percentile(cumulative, levels, fraction: float) -> float:
    np = _np()
    return float(levels[min(int(np.searchsorted(cumulative, fraction)), 255)])


def _densest_band(hist, width: int) -> tuple[int, float]:
    """(başlangıç düzeyi, pay): `width` düzey genişliğindeki en kalabalık bant."""
    np = _np()
    padded = np.concatenate(([0.0], np.cumsum(hist)))
    band = padded[width:] - padded[:-width]  # band[i] = hist[i : i + width] toplamı
    start = int(np.argmax(band))
    return start, float(band[start])


def _without_flat_borders(hist):
    """(ölçüm histogramı, çıkarılan bantlar [(ilk düzey, son düzey + 1)]): uçlardaki büyük, DÜZ siyah / beyaz bantlar
    (sinema şeridi, siyah fon, beyaz stüdyo zemini) çıkarılmış ve yeniden 1'e ölçeklenmiş. Geriye ölçülecek konu
    kalmıyorsa histogram None.

    "Düz": bant 6 düzeyden dar, görüntünün en az yüzde 15'i ve iki yanındaki komşu bantların en az üç katı kalabalık
    (az pozlanmış bir fotoğrafın koyu tonları böyle sivri değildir: yayılır, o yüzden çıkarılmaz)."""
    work = hist.copy()
    width = _AUTO_BORDER_BAND
    removed: list[tuple[int, int]] = []
    for _ in range(2):  # en çok iki bant: biri koyu, biri parlak uçta olabilir
        start, share = _densest_band(work, width)
        ground = (start + (width - 1) / 2.0) / 255.0
        beside = max(float(work[max(0, start - width):start].sum()), float(work[start + width:start + 2 * width].sum()))
        if share < _AUTO_BORDER_SHARE or _AUTO_BORDER_ENDS[0] < ground < _AUTO_BORDER_ENDS[1] or beside > share / 3.0:
            break
        work[start:start + width] = 0.0
        removed.append((start, start + width))
    left = float(work.sum())
    if left < _AUTO_SUBJECT_MIN:
        return None, removed
    return work / left, removed


def auto_adjust(rgb) -> Adjust:
    """Parlaklık dağılımına bakıp yalnızca ton alanlarını önerir (geometri varsayılan kalır). Rastgelelik yok: aynı
    görüntü hep aynı öneriyi verir. İyi pozlanmış görüntüde öneri küçüktür (ölü bölgeler). Kuşkuda AZ yapar.

    * düz zeminli grafik (beyaz sayfada yazı, siyah slaytta yazı, ekran görüntüsü): HİÇ dokunulmaz. Zemin ortalamayı
      belirler; "ortalamayı düzelt" mantığı sayfayı griye çeker ya da slaytı ağartırdı. Mürekkep oranı fark etmez,
    * büyük düz siyah / beyaz kenarlık ya da fon (sinema şeridi, siyah zeminde konu) ÖLÇÜME KATILMAZ: yalnızca konu
      ölçülür. Yoksa şerit ortalamayı düşürür, zaten iyi pozlanmış konu ağartılırdı,
    * pozlama: ortalama düşükse artırılır; beyaz noktası zaten yukarıdaysa (gece çekimi, arkadan ışık) sınırlı kalır.
      Yalnızca geniş dağılımlı, siyahı olmayan, ortancası da parlak olmayan (soluk / fazla pozlanmış) fotoğrafta azaltılır,
    * koyu tonlar: pozlamadan sonra hâlâ karanlıksa ya da görüntünün büyük bölümü koyuysa açılır,
    * açık tonlar: parlak alan genişse biraz kısılır (görüntünün çoğu beyazsa, örn. belge, dokunulmaz),
    * kontrast: dağılım darsa (soluk görüntü) artırılır.

    Güvenlik denetimi (öneri bunlardan geçene dek küçültülür, geçemezse boş döner):

    * patlamamış açık tonlar patlatılmaz, tıkanmamış koyu tonlar tıkanmaz (250 ve üstü / 5 ve altı piksel oranı en çok
      binde iki artabilir; öneri örnek piksellere gerçekten uygulanıp en parlak / en koyu kanala bakılır),
    * görüntünün kontrastı düşürülmez: ne konunun parlaklık yayılımı (standart sapma) ne de ayrıntı kontrastı (ton
      eğrisinin, piksellerin bulunduğu yerdeki ortalama eğimi) azalır. Örn. çok açık tonlu bir görüntüde orta griye
      göre kontrast eğrisi tonları beyaza sıkıştırır: öneri geri çekilir. Tek ayrıcalık: koyu tonları açan / açık
      tonları kısan öneri yayılımı en çok yüzde 5 daraltabilir (işi budur); ayrıntı kontrastı onda da düşemez,
    * pozlama açık tonları patlatıyorsa pozlamasız (yalnızca koyu / açık ton, kontrast) öneri denenir."""
    np, cv2 = _np(), _cv()
    arr = _checked(rgb)
    step = max(1, int(math.sqrt(arr.shape[0] * arr.shape[1] / _AUTO_SAMPLE_PIXELS)))
    sample = np.ascontiguousarray(arr[::step, ::step, :3])
    luma = cv2.transform(sample, np.array([LUMA], dtype=np.float32))
    whole = np.bincount(luma.ravel(), minlength=256).astype(np.float64)
    whole /= max(whole.sum(), 1.0)
    levels = np.arange(256, dtype=np.float64) / 255.0

    # 0) düz zeminli grafik: en kalabalık dar bant ve ondan uzaktaki içerik
    cumulative = np.cumsum(whole)
    start, share = _densest_band(whole, _AUTO_FLAT_BAND)
    ground = (start + (_AUTO_FLAT_BAND - 1) / 2.0) / 255.0
    darkest = _percentile(cumulative, levels, 0.001)
    brightest = _percentile(cumulative, levels, 0.999)
    if share >= _AUTO_FLAT_SHARE and (
            brightest >= max(ground + _AUTO_FAR, _AUTO_FAR_WHITE) or darkest <= ground - _AUTO_FAR):
        return Adjust()

    # Bundan sonra yalnızca KONU ölçülür (düz kenarlık / fon dışarıda).
    hist, borders = _without_flat_borders(whole)
    if hist is None:
        return Adjust()
    cumulative = np.cumsum(hist)
    mean = float(hist @ levels)
    flat = _densest_band(hist, _AUTO_FLAT_BAND)[1] >= _AUTO_FLAT_SHARE
    median = _percentile(cumulative, levels, 0.5)

    def mean_after(candidate: Adjust) -> float:
        return float(hist @ tone_curve(candidate)) / 255.0

    # 1) pozlama
    exposure = 0
    deficit = _AUTO_MID - mean
    if deficit > 0.05:
        goal = mean + (deficit - 0.05) * 0.9
        white = max(_percentile(cumulative, levels, 0.995), 1.0 / 255.0)
        headroom = math.log2(float(_srgb_to_linear(np.float64(0.92))) / float(_srgb_to_linear(np.float64(white))))
        limit = int(min(100.0, max(0.0, headroom) / EXPOSURE_STOPS * 100.0 + 20.0))
        low, high = 0, limit
        while low < high:  # en küçük yeterli pozlama (ortalama pozlamayla tekdüze artar)
            middle = (low + high) // 2
            if mean_after(Adjust(exposure=middle)) >= goal:
                high = middle
            else:
                low = middle + 1
        exposure = low
    elif (deficit < -0.18 and _percentile(cumulative, levels, 0.05) > 0.20
          and not flat and median < _AUTO_PAGE_MEDIAN):
        # Parlak VE siyahı olmayan (soluk, fazla pozlanmış) fotoğraf. Parlak zemin (sayfa, kar, stüdyo fonu) karartılmaz:
        # yüzde 5'lik siyah noktası tek başına yetmez, mürekkebi yüzde 5'ten az olan sayfada o da kâğıttır.
        goal = mean - (-deficit - 0.18) * 0.6
        low, high = -60, 0
        while low < high:
            middle = (low + high + 1) // 2
            if mean_after(Adjust(exposure=middle)) <= goal:
                low = middle
            else:
                high = middle - 1
        exposure = low

    def rest(given: int) -> tuple[float, float, float, float]:
        """Pozlama `given` iken geri kalan öneri: (pozlama, kontrast, açık tonlar, koyu tonlar)."""
        after = tone_curve(Adjust(exposure=given)) / 255.0  # düzey -> pozlamadan sonraki düzey (tekdüze)
        mean1 = float(hist @ after)
        dark = float(hist[after < 0.18].sum())
        bright = float(hist[after > 0.90].sum())
        low2 = float(after[min(int(np.searchsorted(cumulative, 0.02)), 255)])
        high98 = float(after[min(int(np.searchsorted(cumulative, 0.98)), 255)])
        # 2) koyu tonlar  3) açık tonlar  4) kontrast
        shadows = 60.0 * max(0.0, dark - 0.35) + 150.0 * max(0.0, (_AUTO_MID - mean1) - 0.05)
        # Yarıdan fazlası parlaksa (ya da ortancası parlaksa: eşit aydınlanmamış sayfa) bu bir belge / ekran görüntüsü /
        # kar manzarasıdır: beyaz zemin griye çekilmez.
        highlights = -150.0 * max(0.0, bright - 0.10) if bright <= 0.5 and median < _AUTO_PAGE_MEDIAN else 0.0
        # Düz zeminde yüzde 2 / 98 noktaları ikisi de zemindir: "dar dağılım" sanılıp kontrast verilmez.
        contrast = 0.0 if flat else 160.0 * max(0.0, 0.62 - (high98 - low2))
        return float(given), min(contrast, 60.0), max(highlights, -40.0), min(shadows, 50.0)

    plans = [rest(exposure)]
    if exposure > 0:
        plans.append(rest(0))  # pozlama açık tonları patlatıyorsa: pozlamasız, yalnızca koyu tonlarla (arkadan ışık)
    if not any(any(plan) for plan in plans):
        return Adjust()

    # 5) güvenlik denetimi. Öneri ÖRNEK PİKSELLERE gerçekten uygulanır: renkli piksellerde en parlak kanal gri ton
    # eğrisinin öngördüğünden fazla açılabilir (koyu ton oranı bütün kanalları çarpar), eğriden tahmin yetmez.
    luma_row = np.array([LUMA], dtype=np.float32)
    subject = np.ones(luma.shape, dtype=bool)
    for first, last in borders:
        subject &= (luma < first) | (luma >= last)

    def clipped(pixels) -> tuple[float, float]:
        return float((pixels.max(axis=2) >= _AUTO_BLOWN).mean()), float((pixels.min(axis=2) <= _AUTO_CRUSHED).mean())

    blown_before, crushed_before = clipped(sample)
    spread_before = float(luma[subject].std())

    def safe(candidate: Adjust) -> bool:
        result = _tone(sample, candidate)
        blown, crushed = clipped(result)
        if blown > blown_before + _AUTO_CLIP_SLACK or crushed > crushed_before + _AUTO_CLIP_SLACK:
            return False
        spread = float(cv2.transform(result, luma_row)[subject].std())
        slope = float(hist @ np.gradient(tone_curve(candidate)))  # piksellerin olduğu yerde ortalama eğim: ayrıntı kontrastı
        # Koyu tonları açmak / açık tonları kısmak işin gereği iki ucu birbirine yaklaştırır (genel yayılım biraz düşer),
        # karşılığında o bölgenin ayrıntısı açılır: yayılımda yüzde 5'e kadar izin var, ayrıntı kontrastı yine düşemez.
        slack = _AUTO_RANGE_SLACK if candidate.shadows or candidate.highlights else 0.999
        return spread >= spread_before * slack and slope >= 0.999

    for factor in _AUTO_STEPS:
        for wanted in plans:
            candidate = Adjust(
                exposure=int(round(wanted[0] * factor)),
                contrast=int(round(wanted[1] * factor)),
                highlights=int(round(wanted[2] * factor)),
                shadows=int(round(wanted[3] * factor)),
            ).clamped()
            if not candidate.tone_is_identity() and safe(candidate):
                return candidate
    return Adjust()
