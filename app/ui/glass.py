"""Cam görünümü ("Cam görünümü" / "Glass look", Ayarlar > Genel > Tema; varsayılan açık).

Fotoğrafın üstünde/çevresinde yüzen yüzeyler (üst kapsüller, alt kontrol çubuğu, ekran üstü bilgi kapsülleri, ayrıntı
paneli) arkalarındaki fotoğrafın bulanık, hafif renklendirilmiş ve doygunlaştırılmış hâlini gösterir.

Windows 10'da Mica/akrilik yok ve canlı bulanıklık (her karede) takılır. Bu yüzden:

* `GlassBackdrop`, gösterilen görüntünün küçük bir kopyasını (uzun kenar en çok SOURCE_MAX px) görüntü başına BİR KEZ,
  arka plan iş parçacığında çıkarır.
* Görünüm durulunca (görüntü, pencere boyutu, yakınlaştırma/kaydırma, tam ekran; son değişiklikten SETTLE_MS sonra)
  pencerenin 1/SCALE'i boyunda (uzun kenar en çok LAYER_MAX) iki küçük katman hazırlar; bu da arka planda (numpy kutu
  bulanıklığı, birkaç ms):
    - ortam (ambient, yalnızca pencere modunda): görüntü pencereyi kaplayacak ölçekte, çok bulanık, temanın zeminine
      bastırılmış. Pencerenin zemini olur: kapsüllerin arkasında gerçekten fotoğraf durur.
    - cam: ortam (tam ekranda siyah) + sahne + görüntünün ekranda göründüğü hâli; bulanık, doygun, renklendirilmiş ve
      kontrast için parlaklığı sınırlanmış (theme.glass_tokens: yazılar her fotoğrafta 4,5:1).
* Cam yüzeyler boyanırken hazır katmandan kendi altlarına düşen parçayı büyüterek çizer: boyamada bulanıklık işi yok.
  Pencere sürüklenirken (katman pencereye göredir) hiçbir şey hesaplanmaz; boyutlandırılırken eski katman yeni boya
  esnetilir, boyut durulunca bir kez yeniden hesaplanır.
* Yeni katman eskisinin üstünde FADE_MS içinde belirir (fotoğraf değişince zemin sıçramaz; geçiş yalnızca hazır iki
  katmanı karıştırarak boyar). Tema/vurgu değişince geçişsiz, hemen yeniden tonlanır.
* Video yüzeyi (mpv) katmanda saydamdır: video oynarken cam orada düz, yarı saydam dolguya döner (kare kare iş yok).
* Görüntü yokken (boş ekran) cam yüzeyler aynı düz dolguyu kullanır.

Ayar kapalıyken hiçbir şey hesaplanmaz ve hiçbir yüzey farklı çizilmez (eski görünüm birebir).
"""

from __future__ import annotations

import math
import time

from PyQt6.QtCore import (
    QEvent, QObject, QPoint, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, QVariantAnimation, pyqtSignal,
)
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QTransform
from PyQt6.QtWidgets import QFrame, QWidget

from app.core.qt_safe import safe_emit
from app.resources import theme as theme_mod

SCALE = 8  # katmanlar pencerenin (en az) 1/8'i boyunda
LAYER_MAX = 256  # katmanın uzun kenarı en çok (çok büyük pencerede oran büyür; iş sabit kalır)
SOURCE_MAX = 320  # görüntünün küçük kopyası: uzun kenar (px)
SETTLE_MS = 140  # son görünüm değişikliğinden bu kadar sonra (boyutlandırma sürerken her olay yeniden kurar)
FADE_MS = 220  # yeni katman eskisinin üstüne bu sürede belirir (fotoğraf değişince zemin sıçramaz)

_W709 = (0.2126, 0.7152, 0.0722)


# ---------------------------------------------------------------------------------------------------------------
# Renk ve bulanıklık (numpy; katman en çok ~320x180 px: birkaç milisaniye, arka planda)
# ---------------------------------------------------------------------------------------------------------------
def _np():
    import numpy as np  # noqa: PLC0415 — yalnızca cam hesaplanırken (açılışı yavaşlatmasın)

    return np


def _to_linear(c):
    """sRGB → doğrusal ışık (tam formül; testler ve tablolar için)."""
    np = _np()
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _to_srgb(c):
    np = _np()
    c = np.clip(np.asarray(c, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)


_LUT_LIN_N = 4096  # sRGB → doğrusal: 8 bitlik çıktıdan çok daha ince
_LUT_SRGB_N = 16384  # doğrusal → sRGB: karanlık uçta da adım < 1/255
_LUTS: dict = {}


def _luts():
    # Arka plan işleri aynı anda çağırabilir: tablolar yerelde kurulur, sözlüğe tek adımda konur ("srgb" en son
    # eklenir; varsa ikisi de hazırdır). Aynı anda iki kez kurulsa da sonuç aynıdır.
    if "srgb" not in _LUTS:
        np = _np()
        lin = _to_linear(np.linspace(0.0, 1.0, _LUT_LIN_N)).astype(np.float32)
        srgb = _to_srgb(np.linspace(0.0, 1.0, _LUT_SRGB_N)).astype(np.float32)
        _LUTS.update(lin=lin, srgb=srgb)
    return _LUTS["lin"], _LUTS["srgb"]


def _lut(c, table, n: int):
    np = _np()
    idx = np.clip(c, 0.0, 1.0) * float(n - 1)
    idx += 0.5
    return np.take(table, idx.astype(np.int32))


def tone_rgb(rgb, *, saturation: float, tint: str, tint_amount: float, lift: float, lum_max: float, lum_min: float):
    """sRGB (0..1, son eksen RGB) renklere cam işlemi: doygunluk, renk örtüsü, buzlanma (beyaza hafif çekme), son
    olarak parlaklık sınırı (renk tonu korunur). Sonuç her zaman lum_min <= göreli parlaklık <= lum_max (tablo
    yuvarlamasıyla birlikte; payı theme.GLASS_SAFETY karşılar)."""
    np = _np()
    lin_lut, srgb_lut = _luts()
    rgb = np.asarray(rgb, dtype=np.float32)
    w = np.asarray(_W709, dtype=np.float32)
    luma = rgb @ w
    luma = luma[..., None]
    rgb = np.clip(luma + (rgb - luma) * np.float32(saturation), 0.0, 1.0)
    tr, tg, tb = theme_mod._rgb(tint)
    tint_v = np.asarray((tr / 255.0, tg / 255.0, tb / 255.0), dtype=np.float32)
    rgb = rgb + (tint_v - rgb) * np.float32(tint_amount)
    if lift:
        rgb = rgb + (1.0 - rgb) * np.float32(lift)
    lin = _lut(rgb, lin_lut, _LUT_LIN_N)
    lum = (lin @ w)[..., None]
    if lum_max < 1.0:
        lin = lin * np.minimum(np.float32(1.0), np.float32(lum_max) / np.maximum(lum, np.float32(1e-6)))
        lum = (lin @ w)[..., None]
    if lum_min > 0.0:
        t = np.clip((np.float32(lum_min) - lum) / np.maximum(1.0 - lum, np.float32(1e-6)), 0.0, 1.0)
        lin = lin + (1.0 - lin) * t
    return _lut(lin, srgb_lut, _LUT_SRGB_N)


def _box_axis(a, r: int, axis: int):
    np = _np()
    n = a.shape[axis]
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float32)
    hi = [slice(None)] * a.ndim
    lo = [slice(None)] * a.ndim
    hi[axis] = slice(2 * r + 1, 2 * r + 1 + n)
    lo[axis] = slice(0, n)
    out = c[tuple(hi)] - c[tuple(lo)]
    out *= np.float32(1.0 / (2 * r + 1))
    return out


def box_blur(a, radius: int, passes: int = 3):
    """Kenarı uzatılmış kutu bulanıklığı (3 geçiş ~ Gauss). `a`: (h, w, kanal) float32."""
    if radius <= 0:
        return a
    for _ in range(passes):
        a = _box_axis(a, radius, 0)
        a = _box_axis(a, radius, 1)
    return a


def image_to_array(img: QImage):
    """QImage → (h, w, 4) float32, önçarpımlı RGBA (0..1)."""
    np = _np()
    img = img.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    raw = np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, : w * 4].reshape(h, w, 4)
    return raw.astype(np.float32) * np.float32(1.0 / 255.0)


def array_to_image(a) -> QImage:
    """(h, w, 4) önçarpımlı RGBA (0..1) → boyamaya hazır ARGB32_Premultiplied QImage (veriyi sahiplenir)."""
    np = _np()
    b = np.clip(a, 0.0, 1.0) * np.float32(255.0)
    b += np.float32(0.5)
    b = np.ascontiguousarray(b.astype(np.uint8))
    h, w = b.shape[:2]
    data = b.tobytes()
    img = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied)
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)  # kopya: `data` ömründen bağımsız


def tone_layer(a, tokens: dict, ambient: bool = False):
    """Önçarpımlı RGBA katmana cam/ortam işlemi (saydam bölgeler saydam kalır)."""
    np = _np()
    alpha = a[..., 3:4]
    safe = np.maximum(alpha, np.float32(1e-4))
    rgb = np.clip(a[..., :3] / safe, 0.0, 1.0)
    if ambient:
        out = tone_rgb(
            rgb, saturation=tokens["ambient_saturation"], tint=tokens["ambient_tint"],
            tint_amount=tokens["ambient_tint_amount"], lift=0.0,
            lum_max=tokens["ambient_lum_max"], lum_min=tokens["ambient_lum_min"],
        )
    else:
        out = tone_rgb(
            rgb, saturation=tokens["saturation"], tint=tokens["tint"], tint_amount=tokens["tint_amount"],
            lift=tokens["lift"], lum_max=tokens["lum_max"], lum_min=tokens["lum_min"],
        )
    return np.concatenate([out * alpha, alpha], axis=-1)


def layer_scale(width: int, height: int) -> int:
    """Katman küçültme oranı: en az SCALE; büyük pencerede katmanın uzun kenarı LAYER_MAX'ı geçmez (iş sabit kalır)."""
    return max(SCALE, math.ceil(max(width, height) / float(LAYER_MAX)))


def layer_meta(spec: dict) -> tuple[float, float, int, int]:
    """Katmanın pencerede kapladığı mantıksal boy (bw/k, bh/k; ceil yüzünden pencereden en çok bir katman pikseli
    büyük) ve hesaplandığı pencere boyu. Boyama bununla ölçekler: içerik (video dikdörtgeni, fotoğraf) piksel piksel
    yerine oturur; boyut durulana dek eski katman yeni boya orantılı esnetilir."""
    size = spec["size"]
    return spec["bw"] / spec["k"], spec["bh"] / spec["k"], max(1, size.width()), max(1, size.height())


def compute_layers(spec: dict):
    """(ortam | None, cam) katmanları. Saf işlev: yalnızca `spec` (GlassBackdrop._capture) okunur; arka planda çalışır."""
    tokens = spec["tokens"]
    src: QImage = spec["src"]
    bw, bh, k = spec["bw"], spec["bh"], spec["k"]
    blur_k = SCALE * k  # bulanıklık yarıçapı ekranda sabit: büyük pencerede katman küçülünce yarıçap da küçülür

    ambient = None
    if spec["ambient"]:
        # ortam çok bulanık: yarı çözünürlükte hesaplanır (dört kat az iş), boyamada zaten büyütülür
        aw, ah = max(2, (bw + 1) // 2), max(2, (bh + 1) // 2)
        img = QImage(aw, ah, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(spec["base"]))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        sw, sh = src.width(), src.height()
        cover = max(aw / sw, ah / sh)
        dw, dh = sw * cover, sh * cover
        p.drawImage(QRectF((aw - dw) / 2.0, (ah - dh) / 2.0, dw, dh), src)
        p.end()
        radius = max(1, round(tokens["ambient_radius"] * blur_k / 2.0))
        ambient = array_to_image(tone_layer(box_blur(image_to_array(img), radius), tokens, ambient=True))

    if ambient is not None:
        img = ambient.scaled(bw, bh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    else:
        img = QImage(bw, bh, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor("#000000"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    stage_rect = spec["stage_rect"]
    if stage_rect is not None:
        # Pencere modunda sahne saydamdır, üstünde yalnızca ince bir örtü vardır (Stage.paintEvent): cam da aynısını
        # görür. Tam ekranda sahne düz siyahtır.
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*tokens["stage_veil"]) if ambient is not None else QColor(spec["stage_color"]))
        p.drawRoundedRect(stage_rect, spec["stage_radius"], spec["stage_radius"])
    if spec["player_rect"] is None and spec["photo"] is not None:
        transform, clip = spec["photo"]
        p.setClipRect(clip)
        p.setTransform(transform)
        p.drawImage(QPointF(0, 0), src)
    p.end()
    radius = max(1, round(tokens["blur_radius"] * blur_k))
    glass = array_to_image(tone_layer(box_blur(image_to_array(img), radius), tokens))
    if spec["player_rect"] is not None:
        # video yüzeyi saydam (bulanıklıktan SONRA: çevresi camda kalır): cam orada düz yarı saydam dolgu olur
        # (video kare kare bulanıklaştırılmaz)
        p = QPainter(glass)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.fillRect(spec["player_rect"], Qt.GlobalColor.transparent)
        p.end()
    return ambient, glass


# ---------------------------------------------------------------------------------------------------------------
# Arka plan işleri (ortak havuz; sonuçlar nesil sayacıyla ayıklanır)
# ---------------------------------------------------------------------------------------------------------------
class _Signals(QObject):
    source_ready = pyqtSignal(object)  # (nesil, QImage | None)
    layer_ready = pyqtSignal(object)  # (nesil, ortam | None, cam | None, ms, layer_meta)


class _SourceJob(QRunnable):
    """Görüntünün küçük kopyası (görüntü başına bir kez)."""

    def __init__(self, gen: int, image: QImage, signals: _Signals) -> None:
        super().__init__()
        self.gen, self.image, self.signals = gen, image, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        out = None
        try:
            out = downscale_source(self.image)
        except Exception:  # noqa: BLE001 — cam düz dolguya döner
            out = None
        self.image = None
        safe_emit(self.signals, "source_ready", (self.gen, out))


def downscale_source(img: QImage) -> QImage | None:
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return None
    k = min(1.0, SOURCE_MAX / float(max(w, h)))
    tw, th = max(1, round(w * k)), max(1, round(h * k))
    if w > tw * 4 and h > th * 4:
        # çok büyük görüntü: önce hızlı ara boy (4x), sonra yumuşak küçültme (bulanıklık zaten gelecek)
        img = img.scaled(tw * 4, th * 4, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    out = img.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return out.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class _LayerJob(QRunnable):
    """Katmanlar (görünüm durulunca bir kez)."""

    def __init__(self, gen: int, spec: dict, signals: _Signals) -> None:
        super().__init__()
        self.gen, self.spec, self.signals = gen, spec, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            ambient, glass = compute_layers(self.spec)
        except Exception:  # noqa: BLE001 — cam düz dolguya döner
            ambient = glass = None
        meta = layer_meta(self.spec)
        self.spec = None
        safe_emit(self.signals, "layer_ready", (self.gen, ambient, glass, (time.perf_counter() - t0) * 1000.0, meta))


# ---------------------------------------------------------------------------------------------------------------
# Katmanlar
# ---------------------------------------------------------------------------------------------------------------
class GlassBackdrop(QObject):
    """Ana pencerenin cam katmanları (bkz. modül belgesi). Boyama hiçbir zaman hesap başlatmaz."""

    changed = pyqtSignal()

    def __init__(self, window) -> None:
        super().__init__(window)
        self._win = window
        self.enabled = False
        self._theme = "dark"
        self._accent: str | None = None
        self._tokens = theme_mod.glass_tokens("dark")
        self._source: QImage | None = None
        self._source_key: int | None = None
        self._source_gen = 0
        self._source_pending = False
        self._layer_gen = 0
        self._layer_pending = False
        self._source_dirty = False  # yeni görüntü: küçük kopya, gezinme durulunca çıkarılır
        self._video_frame = False  # kaynak oynayan videonun karesi mi (set_video_frame)
        self._closed = False  # pencere kapanıyor: hiçbir iş yeniden başlamaz
        self._ambient: QImage | None = None
        self._glass: QImage | None = None
        self._meta: tuple | None = None  # katmanların geometrisi (layer_meta)
        self._prev_meta: tuple | None = None
        # geçiş: eski katmanlar yenilerinin altında, yenisi `_fade` (0..1) saydamlıkla
        self._prev_ambient: QImage | None = None
        self._prev_glass: QImage | None = None
        self._fade = 1.0
        self._fader = QVariantAnimation(self)
        self._fader.setStartValue(0.0)
        self._fader.setEndValue(1.0)
        self._fader.setDuration(FADE_MS)
        self._fader.valueChanged.connect(self._on_fade_step)
        self._fader.finished.connect(self._on_fade_done)
        # testler/ölçüm
        self.computes = 0  # uygulanan katman sayısı
        self.source_jobs = 0
        self.layer_jobs = 0
        self.last_compute_ms = 0.0
        self._signals = _Signals(self)
        self._signals.source_ready.connect(self._on_source_ready)
        self._signals.layer_ready.connect(self._on_layer_ready)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SETTLE_MS)
        self._timer.timeout.connect(self._on_settled)

    @staticmethod
    def _pool() -> QThreadPool:
        # Ortak havuz: pencere silinirken (GIL tutulurken) kendi havuzunun süren işi beklemesi kilitlenme yapardı
        # (bkz. PhotoCanvas.shutdown). İşler birkaç milisaniye; sonuçları nesil sayacıyla ayıklanır.
        return QThreadPool.globalInstance()

    # -- durum
    def configure(self, enabled: bool, theme: str, accent: str | None) -> None:
        was_enabled, old_look = self.enabled, (self._theme, self._accent)
        self.enabled = bool(enabled)
        self._theme, self._accent = theme, accent
        self._tokens = theme_mod.glass_tokens(theme, accent)
        if not self.enabled or self._closed:
            self._timer.stop()
            self._stop_fade()
            self._ambient = self._glass = None
            self._meta = None
            self._source = None
            self._source_key = None
            self._video_frame = False
            self._source_pending = self._layer_pending = self._source_dirty = False
            self._source_gen += 1
            self._layer_gen += 1
            return
        if not was_enabled:
            self.source_changed()
            self.schedule()
        elif (theme, accent) != old_look:
            # Tema/vurgu değişti: eski tonlu katman yeni yazı renkleriyle okunmayabilir. Hemen, geçişsiz yenilenir
            # (tema değişimi zaten bütün pencereyi yeniden çizer; küçük katman birkaç ms). Hata temayı yarım
            # bırakmasın: cam düz dolguya döner.
            try:
                self.recompute(sync=True, fade=False)
            except Exception:  # noqa: BLE001
                self._layer_pending = False
                self._apply(None, None, 0.0, fade=False)

    def tokens(self) -> dict:
        return self._tokens

    def palette(self) -> dict:
        return theme_mod.palette(self._theme, self._accent)

    def has_ambient(self) -> bool:
        return self.enabled and self._ambient is not None

    def has_layer(self) -> bool:
        return self.enabled and self._glass is not None

    def layer(self) -> QImage | None:
        return self._glass if self.enabled else None

    def ambient(self) -> QImage | None:
        return self._ambient if self.enabled else None

    def shutdown(self) -> None:
        self._closed = True  # kapanış sürerken gelen olaylar (yeniden boyut, görüntü temizleme) iş başlatmaz
        self._timer.stop()
        self._stop_fade()
        self._source_gen += 1  # uçuştaki sonuçlar atılır
        self._layer_gen += 1
        self._source_pending = self._layer_pending = self._source_dirty = False

    # -- kaynak
    def _current_pixmap(self):
        canvas = getattr(self._win, "canvas", None)
        pix = canvas.pixmap_item.pixmap() if canvas is not None else None
        return None if pix is None or pix.isNull() else pix

    def source_changed(self) -> None:
        """Gösterilen görüntü değişti (ya da ayar açıldı). Eski görüntü için uçuştaki her iş geçersiz olur (eski
        fotoğrafın bulanığı yenisinin altına düşmez); küçük kopya gezinme DURULUNCA bir kez çıkarılır: hızlı gezinmede
        (tuşa basılı tutmak) hiç cam işi yapılmaz ve tam boy görüntüler kuyrukta bekletilmez."""
        if not self.enabled or self._closed:
            return
        if self._video_frame:
            return  # oynayan videonun karesi kaynak: tuvaldeki poster onu ezmez (set_video_frame(None) geri verir)
        pix = self._current_pixmap()
        key = pix.cacheKey() if pix is not None else None
        has_source = self._source is not None or self._source_pending or self._source_dirty
        if key is not None and key == self._source_key and has_source:
            return
        canvas = getattr(self._win, "canvas", None)
        if key is not None and has_source and getattr(canvas, "upgrading", False):
            # Aynı fotoğrafın tam çözünürlüğü geldi (hızlı kare / RAW önizlemesinin yerine): 320 px'lik bulanık
            # kaynak aynı kalır; yeniden çıkarıp katmanları baştan hesaplamak (ve geçiş) boşa iş olurdu.
            self._source_key = key
            return
        self._source_key = key
        self._source_gen += 1
        self._layer_gen += 1
        self._source_pending = self._layer_pending = False
        if key is None:
            self._source = None
            self._source_dirty = False
        else:
            self._source_dirty = True
        self.schedule()

    def set_video_frame(self, image: QImage | None) -> None:
        """Oynayan videonun küçük karesi (LivePlayer.grab_small_frame) kaynak olur: kenar şeritleri ve pencere zemini
        videonun o anki renkleriyle dolar. `None`: kaynak yeniden tuvaldeki görüntüdür (video bitti / fotoğrafa geçildi)."""
        if not self.enabled or self._closed:
            return
        if image is None or image.isNull():
            if self._video_frame:
                self._video_frame = False
                self._source_key = None
                self.source_changed()
            return
        self._video_frame = True
        self._source = image
        self._source_key = None
        self._source_gen += 1
        self._layer_gen += 1
        self._source_dirty = self._source_pending = self._layer_pending = False
        self.recompute()

    def has_video_frame(self) -> bool:
        return self._video_frame

    def _start_source_job(self) -> None:
        self._source_dirty = False
        pix = self._current_pixmap()
        if pix is None:
            self._source = None
            self._source_key = None
            self.recompute()
            return
        self._source_key = pix.cacheKey()
        self._source_gen += 1
        self._source_pending = True
        self.source_jobs += 1
        # Raster QPixmap'in toImage()'i veriyi kopyalamaz; işçi yalnızca okur.
        self._pool().start(_SourceJob(self._source_gen, pix.toImage(), self._signals))

    def _on_source_ready(self, result) -> None:
        gen, image = result
        if gen != self._source_gen or not self.enabled or self._closed:
            return
        self._source_pending = False
        self._source = image if image is not None and not image.isNull() else None
        if self._timer.isActive() or self._source_dirty:
            return  # görünüm bu arada yine değişti: zamanlayıcı durulunca hesaplar
        if self._interacting():
            self.schedule()
            return
        self.recompute()

    # -- zamanlama
    def schedule(self) -> None:
        """Görünüm değişti: son değişiklikten SETTLE_MS sonra BİR kez hesapla (art arda gelenler birleşir)."""
        if self.enabled and not self._closed:
            self._timer.start()

    def is_pending(self) -> bool:
        return self._timer.isActive()

    def is_busy(self) -> bool:
        return (
            self._timer.isActive() or self._source_pending or self._layer_pending or self._source_dirty
            or self._fader.state() == QVariantAnimation.State.Running
        )

    def wait_idle(self, ms: int = 3000) -> bool:
        """Testler/ölçüm: bekleyen hesap ve arka plan işleri bitene dek olay döngüsünü döndür."""
        from PyQt6.QtWidgets import QApplication

        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            QApplication.processEvents()
            if not self.is_busy():
                return True
            time.sleep(0.004)
        return not self.is_busy()

    def _interacting(self) -> bool:
        win = self._win
        return getattr(win, "_resize_edge", None) is not None or getattr(win, "_move_origin", None) is not None

    def _on_settled(self) -> None:
        if not self.enabled or self._closed:
            return
        if self._interacting():
            self._timer.start()  # elle boyutlandırma/sürükleme sürüyor: bitince
            return
        if self._source_dirty:
            self._start_source_job()  # katman, küçük kopya gelince (_on_source_ready) hesaplanır
            return
        if self._source_pending:
            return
        self.recompute()

    # -- hesap
    def _capture(self) -> dict | None:
        """Hesap için o anki görünüm (yalnızca geometri ve küçük kopya; ağır iş yok)."""
        win = self._win
        container = getattr(win, "container", None)
        if container is None or container.width() < 2 or container.height() < 2:
            return None
        cw, ch = container.width(), container.height()
        scale = layer_scale(cw, ch)
        k = 1.0 / scale
        fullscreen = bool(win.isFullScreen())
        stack = win.stage.stack
        current = stack.currentWidget()
        canvas = win.canvas
        player_widget = win.player.widget
        on_media = current is canvas or current is player_widget
        src = self._source if on_media else None
        pal = theme_mod.palette(self._theme, self._accent)
        spec = {
            "tokens": self._tokens, "src": src, "size": QSize(cw, ch),
            "bw": max(2, math.ceil(cw * k)), "bh": max(2, math.ceil(ch * k)), "k": k,
            "ambient": src is not None and not fullscreen, "base": pal["base"],
            "stage_rect": None, "stage_color": "#000000" if fullscreen else pal["stage"],
            "stage_radius": 0.0 if fullscreen else 12.0 * k, "player_rect": None, "photo": None,
        }
        if src is None:
            return spec
        stage = win.stage
        if stage.isVisible():
            so = stage.mapTo(container, QPoint(0, 0))
            spec["stage_rect"] = QRectF(so.x() * k, so.y() * k, stage.width() * k, stage.height() * k)
        if current is player_widget:
            vo = player_widget.mapTo(container, QPoint(0, 0))
            spec["player_rect"] = QRectF(vo.x() * k, vo.y() * k, player_widget.width() * k, player_widget.height() * k)
        else:
            pix = canvas.pixmap_item.pixmap()
            if not pix.isNull():
                vp = canvas.viewport()
                vo = vp.mapTo(container, QPoint(0, 0))
                to_item = QTransform.fromScale(pix.width() / src.width(), pix.height() / src.height())
                to_view = canvas.pixmap_item.sceneTransform() * canvas.viewportTransform()
                to_layer = QTransform().scale(k, k)
                to_layer.translate(vo.x(), vo.y())
                clip = QRectF(vo.x() * k, vo.y() * k, vp.width() * k, vp.height() * k)
                spec["photo"] = (to_item * to_view * to_layer, clip)
        return spec

    def recompute(self, sync: bool = False, fade: bool = True) -> None:
        """Katmanları şimdi hazırla (normalde zamanlayıcıdan, arka planda; `sync`: aynı iş parçacığında — tema
        değişimi, testler/ölçüm)."""
        if not self.enabled or self._closed:
            self._timer.stop()
            return
        if self._source_dirty or self._source_pending:
            # Yeni görüntünün küçük kopyası henüz yok: şimdi hesaplamak eski fotoğrafı yeni görünüme eşlerdi.
            # Küçük kopya gelince (_on_source_ready) hesaplanır.
            if self._source_dirty and not self._timer.isActive():
                self._timer.start()
            return
        self._timer.stop()
        spec = self._capture()
        if spec is None:
            return
        self._layer_gen += 1
        if spec["src"] is None:
            self._layer_pending = False
            self._apply(None, None, 0.0, fade=False)  # boş ekran / galeri: düz dolgu
            return
        if sync:
            t0 = time.perf_counter()
            self._layer_pending = False
            try:
                ambient, glass = compute_layers(spec)
            except Exception:  # noqa: BLE001 — tema değişimi yarım kalmasın: cam düz dolguya döner
                self._apply(None, None, 0.0, fade=False)
                return
            self._apply(ambient, glass, (time.perf_counter() - t0) * 1000.0, fade=fade, meta=layer_meta(spec))
            return
        self._layer_pending = True
        self.layer_jobs += 1
        self._pool().start(_LayerJob(self._layer_gen, spec, self._signals))

    def _on_layer_ready(self, result) -> None:
        gen, ambient, glass, ms, meta = result
        if gen != self._layer_gen or not self.enabled or self._closed:
            return
        self._layer_pending = False
        self._apply(ambient, glass, ms, meta=meta if glass is not None else None)

    def _apply(self, ambient, glass, ms: float, fade: bool = True, meta: tuple | None = None) -> None:
        self._stop_fade()
        if fade and glass is not None and self._glass is not None and self._win.isVisible():
            # pencere zemini ve cam yeni hâline kısa bir geçişle döner (tam ekranda yalnızca cam)
            self._prev_ambient = self._ambient if ambient is not None else None
            self._prev_glass = self._glass
            self._prev_meta = self._meta
            self._fade = 0.0
        self._ambient = ambient
        self._glass = glass
        self._meta = meta if glass is not None else None
        self.computes += 1
        self.last_compute_ms = ms
        if self._prev_glass is not None:
            self._fader.start()
        self.changed.emit()

    # -- geçiş (yalnızca hazır iki katmanı karıştırarak boyar; hesap yok)
    def _on_fade_step(self, value) -> None:
        self._fade = float(value)
        self.changed.emit()

    def _on_fade_done(self) -> None:
        self._prev_ambient = self._prev_glass = self._prev_meta = None
        self._fade = 1.0
        self.changed.emit()

    def _stop_fade(self) -> None:
        if self._fader.state() == QVariantAnimation.State.Running:
            self._fader.stop()
        self._prev_ambient = self._prev_glass = self._prev_meta = None
        self._fade = 1.0

    # -- boyama (hesap YOK)
    def _offset(self, widget: QWidget) -> QPointF | None:
        container = getattr(self._win, "container", None)
        if container is None:
            return None
        if widget.window() is container.window():
            return QPointF(widget.mapTo(container, QPoint(0, 0)))
        # tam ekran/ekran üstü kapsüller ayrı şeffaf üst pencerelerde: küresel konumdan
        d = widget.mapToGlobal(QPoint(0, 0)) - container.mapToGlobal(QPoint(0, 0))
        return QPointF(d)

    def _draw_layer(self, painter: QPainter, layer: QImage, offset: QPointF, meta: tuple | None) -> None:
        """Katmanı pencere boyuna büyütülmüş hâliyle, `offset` (yüzeyin pencerede nerede olduğu) kadar kaydırarak çizer.
        Çizim boyayıcının kırpma alanıyla sınırlıdır (yalnızca görünen pikseller örneklenir). Ölçek katmanın mantıksal
        boyundandır (layer_meta: 1/k, yuvarlama kayması yok); boyutlandırma sürerken eski katman yeni boya orantılı
        esnetilir (yeniden hesap boyut durulunca)."""
        container = self._win.container
        cw, ch = max(1, container.width()), max(1, container.height())
        if meta is not None:
            lw, lh, sw, sh = meta
            sx = lw * (cw / float(sw)) / float(layer.width())
            sy = lh * (ch / float(sh)) / float(layer.height())
        else:
            sx = cw / float(layer.width())
            sy = ch / float(layer.height())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(-offset.x(), -offset.y())
        painter.scale(sx, sy)
        painter.drawImage(QPointF(0, 0), layer)
        painter.restore()

    def _paint(self, painter: QPainter, widget: QWidget, layer: QImage | None, prev: QImage | None) -> bool:
        if not self.enabled or layer is None:
            return False
        offset = self._offset(widget)
        if offset is None:
            return False
        if prev is not None and self._fade < 1.0:
            self._draw_layer(painter, prev, offset, self._prev_meta)
            painter.save()
            painter.setOpacity(painter.opacity() * self._fade)
            self._draw_layer(painter, layer, offset, self._meta)
            painter.restore()
        else:
            self._draw_layer(painter, layer, offset, self._meta)
        return True

    def paint_layer(self, painter: QPainter, widget: QWidget) -> bool:
        """`widget`'ın altına düşen cam parçasını çizer (boyayıcı kırpılmış olmalı). Katman yoksa False."""
        return self._paint(painter, widget, self._glass, self._prev_glass)

    def paint_ambient(self, painter: QPainter, widget: QWidget) -> bool:
        # Ortam katmanı yarı çözünürlüklü ama cam katmanıyla aynı alanı kaplar (cam tabanı onun büyütülmüşüdür).
        return self._paint(painter, widget, self._ambient, self._prev_ambient)


def backdrop_for(widget: QWidget | None) -> GlassBackdrop | None:
    """Yüzeyin ait olduğu ana pencerenin cam katmanı (ayrı üst pencereler sahibine bağlıdır)."""
    w = widget
    for _ in range(8):
        if w is None:
            return None
        top = w.window()
        backdrop = getattr(top, "glass_backdrop", None)
        if isinstance(backdrop, GlassBackdrop):
            return backdrop
        w = top.parentWidget()
    return None


def glass_active(widget: QWidget | None) -> bool:
    backdrop = backdrop_for(widget)
    return backdrop is not None and backdrop.enabled


# ---------------------------------------------------------------------------------------------------------------
# Yüzey çizimi
# ---------------------------------------------------------------------------------------------------------------
def _qcolor(rgba) -> QColor:
    return QColor(*rgba)


_EDGE_CACHE: dict = {}
_EDGE_CACHE_MAX = 64
EDGE_STATS = {"built": 0}  # testler: üst kenar yolu kaç kez kuruldu


def _edge_path(path: QPainterPath) -> QPainterPath:
    """Yüzeyin üst 1 px iç kenarı (yol eksi 1 px aşağı kaymış kopyası). Yol cebri her boyamada pahalı: biçime göre
    önbelleklenir (aynı boydaki kapsüller aynı yolu paylaşır; boyut değişince yenisi kurulur)."""
    key = tuple(
        (round(e.x, 2), round(e.y, 2), e.type.value)
        for e in (path.elementAt(i) for i in range(path.elementCount()))
    )
    edge = _EDGE_CACHE.get(key)
    if edge is None:
        if len(_EDGE_CACHE) >= _EDGE_CACHE_MAX:
            _EDGE_CACHE.clear()
        inner = QPainterPath()
        inner.addPath(path.translated(0, 1.0))
        edge = path.subtracted(inner)
        _EDGE_CACHE[key] = edge
        EDGE_STATS["built"] += 1
    return edge


def paint_glass(painter: QPainter, widget: QWidget, path: QPainterPath, backdrop: GlassBackdrop) -> None:
    """Cam yüzey: arkadaki bulanık fotoğraf (yoksa düz yarı saydam dolgu), üstte 1 px açık iç kenar, ince çerçeve."""
    tokens = backdrop.tokens()
    rect = path.boundingRect()
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setClipPath(path)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(path, _qcolor(tokens["fallback"]))  # video/boş ekran; fotoğraf varsa katman tamamen örter
    backdrop.paint_layer(painter, widget)
    painter.restore()

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # üst iç kenar: ortada parlak, yanlara doğru sönen 1 px ışık (cam kalınlığı)
    hi = QLinearGradient(rect.left(), 0, rect.right(), 0)
    side, mid = _qcolor(tokens["highlight_side"]), _qcolor(tokens["highlight"])
    hi.setColorAt(0.0, side)
    hi.setColorAt(0.5, mid)
    hi.setColorAt(1.0, side)
    painter.setClipPath(path)
    painter.fillPath(_edge_path(path), hi)
    painter.setClipping(False)
    pen = QPen(_qcolor(tokens["border"]), 1.0)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


def paint_soft_shadow(painter: QPainter, rect: QRectF, radius: float, tokens: dict, dy: float = 2.0) -> None:
    """Yüzeyin altına yumuşak dış gölge: üst üste, giderek büyüyen ve sönen yuvarlak dikdörtgenler (bulanıklık yok)."""
    r, g, b = tokens["shadow"]
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    alphas = tokens["shadow_alphas"]
    for i in range(len(alphas) - 1, -1, -1):
        grow = float(i) * 1.6
        painter.setBrush(QColor(r, g, b, alphas[i]))
        painter.drawRoundedRect(rect.adjusted(-grow, -grow + dy, grow, grow + dy), radius + grow, radius + grow)
    painter.restore()


def capsule_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


class GlassFrame(QFrame):
    """Cam kapsül (stil sayfasında rolü "glass"). Cam görünümü kapalıyken QFrame'den farksızdır."""

    RADIUS = 18.0

    def paintEvent(self, event) -> None:  # noqa: N802
        backdrop = backdrop_for(self)
        if backdrop is not None and backdrop.enabled:
            painter = QPainter(self)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = min(self.RADIUS, rect.height() / 2.0)
            paint_glass(painter, self, capsule_path(rect, radius), backdrop)
            painter.end()
        super().paintEvent(event)


class GeometryWatcher(QObject):
    """İzlenen parçalardan biri boyut/yer değiştirince `callback` (GlassBackdrop.schedule: birleştirilir, hesap
    boyut durulunca bir kez yapılır)."""

    _TYPES = (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)

    def __init__(self, widgets, callback, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._callback = callback
        self.events = 0
        for w in widgets:
            w.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() in self._TYPES:
            self.events += 1
            self._callback()
        return False


class ShadowPainter(QObject):
    """Bir taşıyıcının (pencere zemini, alt çubuk sarmalayıcısı) boyamasına eklenir: cam açıkken önce ortamı
    (fotoğrafın çok bulanık hâli), sonra seçili çocuk yüzeylerin yumuşak gölgelerini çizer."""

    def __init__(self, host: QWidget, children, radius_of, ambient: bool = False) -> None:
        super().__init__(host)
        self._host = host
        self._children = children  # () -> list[QWidget]
        self._radius_of = radius_of  # (QWidget) -> float
        self._ambient = ambient
        host.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._host and event.type() == QEvent.Type.Paint:
            backdrop = backdrop_for(self._host)
            if backdrop is not None and backdrop.enabled:
                self._paint(backdrop, event)
        return False

    def _paint(self, backdrop: GlassBackdrop, event) -> None:
        host = self._host
        painter = QPainter(host)
        painter.setClipRegion(event.region())
        if self._ambient and backdrop.has_ambient() and not host.window().isFullScreen():
            # pencere zemini: yuvarlak köşeler içinde ortam (1.1: üstteki 2 px vurgu çizgisi kalktı)
            rect = QRectF(host.rect())
            clip = capsule_path(rect, 10.0)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
            backdrop.paint_ambient(painter, host)
            painter.restore()
        tokens = backdrop.tokens()
        for child in self._children():
            if child is None or not child.isVisible() or child.parentWidget() is not host:
                continue
            geo = QRectF(child.geometry())
            paint_soft_shadow(painter, geo, self._radius_of(child), tokens)
        painter.end()
