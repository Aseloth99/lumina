"""Düzenleme oturumu (1.2) ve dışa aktarma girişi: ana pencereye katılan mixin.

Oturum TEK bir `Adjust` değeridir. Panel açıkken kırpma ve 90° döndürme dosya yazmaz: kırpmanın onayı `crop`
alanını, döndürme düğmeleri `rotation` alanını değiştirir; her şeyi tek bir Kaydet yazar (`image_edit.adjust_and_save`,
tam çözünürlükte, `EditWorker` ile arka planda). Panel dışında kırpma ve "döndürmeyi kaydet" eskisi gibi çalışır.

Önizleme: kaynak uzun kenarı en çok PREVIEW_EDGE olacak şekilde bir kez küçültülür; `adjust.apply(kaynak, adj,
fast=True)` ortak iş havuzunda koşar. Oturum, ekrandaki görüntüden üretilen kaynakla ANINDA açılır; arka planda dosya
`image_edit.load_edit_source` ile (kaydın kullandığı piksellerle, kendi renk uzayında) yeniden yüklenir ve kaynak onunla
değiştirilir: önizleme ile kayıt aynı piksellerden başlar. Geniş gamlı dosyada kare ekrana sRGB'ye çevrilerek konur
(görüntüleyicinin kendisi gibi). Aynı anda tek iş çalışır, o sürerken yalnızca EN SON
istek bekletilir (sürüklerken arayüz donmaz); oturum nesli (`_edit_gen`) ve istek numarası geç gelen kareleri atar
(Sıfırla'dan ya da oturum kapandıktan sonra eski kare gösterilmez).
"""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QRunnable, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QWidget

from app.core.edit_worker import EditWorker
from app.core.image_loader import same_path_text
from app.core.matcher import VIDEO_EXTS
from app.core.qt_safe import safe_emit
from app.core.win_shell import reveal_in_explorer
from app.resources.locales import translate_error
from app.ui.chrome_widgets import polish as _polish
from app.ui.edit_panel import EditPanel
from app.ui.message_box import MessageBox
from app.ui.svg_overlay import is_svg_path

PREVIEW_EDGE = 1920  # önizleme kaynağının uzun kenarı (px)
_NOT_EDITABLE = (".gif", ".livp")
_FULL_CROP_EPS = 0.002  # çerçeve görüntünün tamamıysa kırpma yok sayılır
_AUTO_ALWAYS = ("exposure", "contrast", "highlights", "shadows")  # Otomatik'in her zaman yazdığı alanlar


# ---------------------------------------------------------------------------------------------------- yardımcılar
def qimage_to_array(image: QImage):
    """QImage -> uint8 (Y, G, 3) ya da saydamlık varsa (Y, G, 4) kopya."""
    import numpy as np

    alpha = image.hasAlphaChannel()
    fmt = QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888
    conv = image if image.format() == fmt else image.convertToFormat(fmt)
    w, h, bpl, ch = conv.width(), conv.height(), conv.bytesPerLine(), 4 if alpha else 3
    ptr = conv.constBits()
    ptr.setsize(bpl * h)
    return np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, : w * ch].reshape(h, w, ch).copy()


def array_to_qimage(array) -> QImage:
    """uint8 (Y, G, 3|4) -> kendi belleğine sahip QImage (iş parçacığında çağrılabilir)."""
    import numpy as np

    a = np.ascontiguousarray(array, dtype=np.uint8)
    if a.ndim == 2:
        a = np.ascontiguousarray(np.stack([a, a, a], axis=-1))
    h, w, ch = a.shape
    fmt = QImage.Format.Format_RGBA8888 if ch == 4 else QImage.Format.Format_RGB888
    return QImage(a.data, w, h, w * ch, fmt).copy()


def preview_source(image: QImage, edge: int = PREVIEW_EDGE):
    """Önizleme kaynağı: uzun kenar en çok `edge`. Çok büyük görüntü (ör. 100 MP) önce hızlı örneklemeyle iki katına,
    sonra yumuşak küçültmeyle hedefe iner: arayüz iş parçacığında bile milisaniyeler sürer."""
    w, h = image.width(), image.height()
    long_edge = max(w, h)
    if long_edge > edge:
        if long_edge > edge * 2:
            image = image.scaled(
                max(1, round(w * edge * 2 / long_edge)), max(1, round(h * edge * 2 / long_edge)),
                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation,
            )
        image = image.scaled(
            max(1, round(w * edge / long_edge)), max(1, round(h * edge / long_edge)),
            Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
        )
    return qimage_to_array(image)


def preview_size(width: int, height: int, edge: int = PREVIEW_EDGE) -> tuple[int, int]:
    """Önizleme kaynağının boyutu: uzun kenar en çok `edge` (asla büyütmez)."""
    long_edge = max(width, height)
    if long_edge <= edge:
        return int(width), int(height)
    return max(1, round(width * edge / long_edge)), max(1, round(height * edge / long_edge))


def reduction_of(full_width: int, full_height: int, array) -> float:
    """Önizleme kaynağının küçültme katsayısı (`adjust.apply(..., reduction=)`): özgünün uzun kenarı / kaynağın uzun
    kenarı; en az 1. Keskinliğin yarıçapı bununla KAYDEDİLECEK dosyanın pikseline göre hesaplanır."""
    try:
        long_edge = max(int(array.shape[0]), int(array.shape[1]))
        return max(1.0, max(int(full_width), int(full_height)) / long_edge) if long_edge > 0 else 1.0
    except Exception:  # noqa: BLE001 — bilinmiyorsa küçültme yok sayılır
        return 1.0


def file_preview_source(path: Path, edge: int = PREVIEW_EDGE):
    """Dosyadan önizleme kaynağı (iş parçacığında çağrılır): `load_edit_source` kaydın kullandığı pikselleri verir.
    Döner: (uint8 dizi, ekrana çevirme dönüşümü | None). Dönüşüm, dosyanın ICC profili varsa profil -> sRGB'dir."""
    return file_preview_source_scaled(path, edge)[:2]


def file_preview_source_scaled(path: Path, edge: int = PREVIEW_EDGE):
    """`file_preview_source` + küçültme katsayısı: (dizi, dönüşüm | None, özgün uzun kenar / dizinin uzun kenarı)."""
    import numpy as np
    from PIL import Image

    from app.core import image_edit

    img, meta = image_edit.load_edit_source(Path(path))
    full = img.size
    size = preview_size(img.width, img.height, edge)
    if size != img.size:
        img = img.resize(size, Image.Resampling.LANCZOS, reducing_gap=2.0)
    transform = None
    icc = meta.get("icc_profile")
    if icc:
        try:
            import io

            from PIL import ImageCms

            transform = ImageCms.buildTransform(
                ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), "RGB", "RGB"
            )
        except Exception:  # noqa: BLE001 — bozuk profil: görüntüleyici de çevirmeden gösterir
            transform = None
    array = np.array(img, dtype=np.uint8)
    return array, transform, reduction_of(full[0], full[1], array)


def to_display(array, transform):
    """Kareyi ekran renklerine (sRGB) çevir; dönüşüm yoksa ya da başarısızsa olduğu gibi döner. Saydamlık korunur."""
    if transform is None:
        return array
    try:
        import numpy as np
        from PIL import Image, ImageCms

        rgb = Image.fromarray(np.ascontiguousarray(array[..., :3]))
        converted = np.asarray(ImageCms.applyTransform(rgb, transform))
        if array.shape[2] == 4:
            return np.dstack([converted, array[..., 3]])
        return converted
    except Exception:  # noqa: BLE001
        return array


_FORMAT_ERROR = re.compile(r"^(?P<ext>\S+) biçiminde kaydetme desteklenmiyor$")
_EXPORT_FORMAT_ERROR = "bilinmeyen dışa aktarma biçimi:"


def core_error_text(err: str, lang: str | None = None) -> str:
    """Çekirdeğin (düzenleme / dışa aktarma) Türkçe hata metnini arayüz diline çevirir: bilinen durumlar yerel metne
    eşlenir, gerisi `translate_error`dan geçer (işletim sistemi iletileri olduğu gibi kalır)."""
    from app.core import export, image_edit
    from app.resources.locales import t

    text = (err or "").strip()
    if text == image_edit.UNSAFE_EDIT_OVERWRITE:
        return t("edit_overwrite_blocked", lang)
    if text == export.SAME_FILE_ERROR:
        return t("export_same_file", lang)
    if text == export.NO_AVIF_ERROR:
        return t("export_err_no_avif", lang)
    if text == getattr(export, "LIMIT_ERROR", None):
        return t("export_limit_unreachable", lang)
    match = _FORMAT_ERROR.match(text)
    if match:
        return t("edit_err_format", lang).format(match.group("ext"))
    if text.startswith(_EXPORT_FORMAT_ERROR):
        return t("export_err_format", lang).format(text[len(_EXPORT_FORMAT_ERROR):].strip())
    return translate_error(err, lang)


def rotate_crop(crop, degrees: int):
    """Kırpma oranlarını görüntüyle birlikte çevirir (`degrees`: saat yönünde, 90'ın katı)."""
    if crop is None:
        return None
    l, t, r, b = crop
    for _ in range((int(degrees) // 90) % 4):
        l, t, r, b = 1.0 - b, l, 1.0 - t, r  # 90° saat yönü: (x, y) -> (1 - y, x)
    return (l, t, r, b)


class _PreviewSignals(QObject):
    ready = pyqtSignal(object)  # (nesil, istek, QImage | None, hata metni)


class _PreviewJob(QRunnable):
    def __init__(
        self, gen: int, req: int, source, adj, signals: _PreviewSignals, display=None, reduction: float = 1.0
    ) -> None:
        super().__init__()
        self.gen, self.req, self.source, self.adj, self.signals = gen, req, source, adj, signals
        self.display = display
        self.reduction = float(reduction)
        self.setAutoDelete(True)

    def run(self) -> None:
        image, err = None, ""
        try:
            from app.core import adjust

            # Küçültme yoksa (çoğu test sahtesi ve 1920 px'e sığan her fotoğraf) çağrı eskisiyle aynıdır.
            extra = {"reduction": self.reduction} if self.reduction > 1.0 else {}
            image = array_to_qimage(
                to_display(adjust.apply(self.source, self.adj, fast=True, **extra), self.display)
            )
        except Exception as exc:  # noqa: BLE001 — kullanıcıya gösterilir, oturum kapanır
            err = str(exc) or type(exc).__name__
        self.source = None
        safe_emit(self.signals, "ready", (self.gen, self.req, image, err))


class _SourceSignals(QObject):
    ready = pyqtSignal(object)  # (nesil, dizi | None, ekran dönüşümü | None, küçültme katsayısı)


class _SourceJob(QRunnable):
    """Önizleme kaynağını dosyadan (kaydın kullandığı piksellerle) arka planda yükler."""

    def __init__(self, gen: int, path: Path, signals: _SourceSignals) -> None:
        super().__init__()
        self.gen, self.path, self.signals = gen, path, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        array, transform, reduction = None, None, 1.0
        try:
            array, transform, reduction = file_preview_source_scaled(self.path)
        except Exception:  # noqa: BLE001 — yüklenemezse oturum ekrandaki görüntüden üretilen kaynakla sürer
            array, transform, reduction = None, None, 1.0
        safe_emit(self.signals, "ready", (self.gen, array, transform, reduction))


class _BeforeWatch(QObject):
    """"Önce" basılı tutulurken (yalnızca o sürede) uygulamaya takılan süzgeç: tuş bırakma olayının ana pencereye
    ulaşmayabileceği her durumda "Önce"yi bırakır: açılır menü ya da kipli pencere açıldı, pencere / uygulama
    etkinliğini yitirdi, O tuşu başka bir pencerede bırakıldı. Olayları yutmaz."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        kind = event.type()
        release = False
        if kind == QEvent.Type.Show:
            if isinstance(obj, QWidget) and obj.isWindow() and (
                obj.windowType() == Qt.WindowType.Popup or obj.isModal()
            ):
                release = True
        elif kind == QEvent.Type.KeyRelease:
            release = event.key() == Qt.Key.Key_O and not event.isAutoRepeat()
        elif kind == QEvent.Type.WindowDeactivate:
            release = obj is self._window
        elif kind == QEvent.Type.ApplicationDeactivate:
            release = True
        if release:
            self._window._edit_release_before()
        return False


class _OverwriteSignals(QObject):
    ready = pyqtSignal(object)  # (nesil, üzerine yazılabilir mi)


class _OverwriteJob(QRunnable):
    """`can_overwrite_edit` dosyayı açar ve gömülü video arar: yavaş / ağ sürücüsünde arayüzü bekletmesin."""

    def __init__(self, gen: int, path: Path, signals: _OverwriteSignals) -> None:
        super().__init__()
        self.gen, self.path, self.signals = gen, path, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            from app.core import image_edit

            ok = bool(image_edit.can_overwrite_edit(self.path))
        except Exception:  # noqa: BLE001 — okunamayan dosyada yalnızca kopya kaydedilir
            ok = False
        safe_emit(self.signals, "ready", (self.gen, ok))


# ---------------------------------------------------------------------------------------------------- mixin
class EditSessionMixin:
    _edit_on = False
    _edit_adj = None
    _edit_initial = None
    _edit_path: Path | None = None
    _edit_base: QImage | None = None  # oturum açılırken gösterilen (tam boy) görüntü: iptalde geri konur
    _edit_src = None  # önizleme kaynağı (numpy)
    _edit_reduction = 1.0  # kaynağın küçültme katsayısı: özgün uzun kenar / kaynağın uzun kenarı (keskinlik için)
    _edit_display = None  # kaynağın renk uzayından ekrana (sRGB) dönüşüm; yoksa None
    _edit_file_source = False  # kaynak dosyadan (load_edit_source) geldi mi
    _edit_source_pending = False  # dosyadan kaynak yükleniyor
    _edit_initial_img: QImage | None = None  # devralınan görünüm döndürmesi uygulanmış "önce" görüntüsü
    _edit_last: QImage | None = None  # son önizleme karesi
    _edit_taken_rotation = 0
    _edit_touched = False  # tuvaldeki görüntü oturum tarafından değiştirildi mi
    _edit_gen = 0
    _edit_req = 0
    _edit_min_req = 0
    _edit_job_running = False
    _edit_pending = False
    _edit_crop_mode = False
    _edit_before = False
    _edit_saving = False
    _edit_overwrite_ok = False
    _edit_overwrite_pending = False  # can_overwrite_edit yanıtı bekleniyor (o zamana dek Üzerine Yaz kapalı)
    _edit_crop_wait = False  # kırpma çerçevesi kırpılmamış kareyi bekliyor
    _edit_preview_failed = False  # son önizleme başarısızdı (bildirim bir kez gösterilir)
    _edit_autoplay_held = False  # oturum sürerken ertelenen Canlı Fotoğraf otomatik oynatması
    _edit_source_gone = False  # düzenlenen dosya oturum sürerken diskten kayboldu (başka bir program sildi / taşıdı)
    _edit_before_watch = None  # "Önce" basılıyken tuş bırakmanın kaçabileceği olayları izleyen süzgeç
    _dropped_path: str | None = None

    # ------------------------------------------------------------------ kurulum
    def _build_edit_panel(self) -> EditPanel:
        panel = EditPanel()
        panel.closed.connect(self._edit_request_close)
        panel.value_changed.connect(self._on_edit_value)
        panel.auto_requested.connect(self._edit_auto)
        panel.before_held.connect(self._edit_set_before)
        panel.crop_requested.connect(self._edit_crop_from_panel)
        panel.rotate_requested.connect(self._edit_rotate)
        panel.save_copy_requested.connect(self._edit_save_copy)
        panel.overwrite_requested.connect(self._edit_overwrite)
        panel.reset_requested.connect(self._edit_reset)
        self._edit_signals = _PreviewSignals(self)
        self._edit_signals.ready.connect(self._on_edit_preview)
        self._edit_source_signals = _SourceSignals(self)
        self._edit_source_signals.ready.connect(self._on_edit_source)
        self._edit_overwrite_signals = _OverwriteSignals(self)
        self._edit_overwrite_signals.ready.connect(self._on_edit_overwrite_checked)
        return panel

    def _edit_texts(self) -> dict[str, str]:
        t = self.t
        texts = {key: t(f"edit_{key}") for key in (
            "exposure", "contrast", "highlights", "shadows", "saturation", "temperature", "sharpness", "straighten",
            "sec_light", "sec_colour", "sec_detail", "sec_geometry", "row_reset_tip", "auto", "auto_tip", "before",
            "before_tip", "crop", "overwrite", "overwrite_tip", "reset", "reset_tip",
        )}
        texts["save_copy"] = t("edit_save_copy")
        texts["save_copy_tip"] = f"{t('edit_save_copy')} (Ctrl+S)"
        texts["rot_left"] = f"{t('rot_left')} (L)"
        texts["rot_right"] = f"{t('rot_right')} (R)"
        texts["close"] = f"{t('close_edit')} (Esc)"
        return texts

    def _retranslate_edit_panel(self) -> None:
        panel = getattr(self, "edit_panel", None)
        if panel is None:
            return
        panel.set_heading(self.t("edit_title"))
        panel.set_texts(self._edit_texts(), self.lang)
        if self._edit_on:
            self._edit_sync_overwrite()
        if hasattr(self, "btn_edit"):
            self.btn_edit.setToolTip(f"{self.t('edit')} (E)")

    # ------------------------------------------------------------------ uygunluk
    @staticmethod
    def _edit_supported(path: Path | None) -> bool:
        """Düzenlenebilen dosya türü: kırpma aracının kabul ettikleri (video, GIF, .livp değil); SVG vektördür, o da değil."""
        if path is None:
            return False
        suffix = path.suffix.lower()
        return suffix not in VIDEO_EXTS and suffix not in _NOT_EDITABLE and not is_svg_path(path)

    def _can_edit(self) -> bool:
        path = self.current_file()
        shown = getattr(self, "_shown_image", None)
        display = getattr(self, "_display_path", None)
        return bool(
            path is not None
            and self._edit_supported(path)
            and path.is_file()
            and not self._gallery_on
            and not self._playing
            and not self._opening_play
            and not self.player.is_paused
            and not self.canvas.pixmap_item.pixmap().isNull()
            and shown is not None
            and display is not None
            and same_path_text(shown[0], display)
            and not shown[1].isNull()
        )

    def _sync_edit_button(self) -> None:
        """Düzenle düğmesi Kırp düğmesiyle aynı dosyalarda görünür (SVG hariç)."""
        if hasattr(self, "btn_edit"):
            self.bottom_dock.set_wanted(self.btn_edit, self._edit_supported(self.current_file()))

    def _side_panel_open(self) -> bool:
        """Sağ yuvada bir panel (Ayrıntılar ya da Düzenle) açık mı: alt çubuk ve kapsüller buna göre yerleşir."""
        details = getattr(self, "details", None)
        panel = getattr(self, "edit_panel", None)
        return bool((details is not None and details.isVisible()) or (panel is not None and panel.isVisible()))

    # ------------------------------------------------------------------ aç / kapat
    def toggle_edit(self) -> None:
        if self._edit_on:
            self._edit_request_close()
            return
        if self._gallery_on or self.current_file() is None or not self._edit_supported(self.current_file()):
            return
        if getattr(self, "_rotation_saving", False):
            # "Döndürmeyi kaydet" bitince dosya yeniden yüklenir (oturum sormadan kapanırdı) ve döndürme hem dosyada
            # hem oturumda olurdu: kayıt bitene dek oturum açılmaz.
            self._flash(self.t("edit_saving"))
            return
        if self._playing or self._opening_play or self.player.is_paused:
            # Canlı Fotoğraf oynuyorsa ya da AÇILIYORSA önce durur: açılmakta olan video sonradan önizlemenin üstünü
            # kaplamasın (oturumda Boşluk onu durduramaz).
            self._stop_playback()
        if self._crop_active:
            self._cancel_crop()
        if not self._can_edit():
            return
        self._stop_slideshow()
        if self._details_on:
            self.hide_details()  # iki panel aynı yuvada: biri açılınca öbürü kapanır
        if self._full_image_missing():  # hızlı kare gösteriliyorsa oturum tam çözünürlükle başlasın
            return
        self._edit_begin()

    def _edit_begin(self) -> None:
        from app.core import adjust

        path = self.current_file()
        base = self._shown_image[1]
        rotation = int(self.canvas._rotation) % 360
        try:
            source = preview_source(base)
            initial = adjust.Adjust(rotation=rotation)
            initial_img = array_to_qimage(adjust.apply(source, initial, fast=True)) if rotation else None
        except Exception as exc:  # noqa: BLE001 — bellek yetmedi / çekirdek reddetti: oturum açılmaz
            MessageBox.warning(self, self.t("error"), self.t("edit_unavailable").format(core_error_text(str(exc), self.lang)))
            return
        self._edit_overwrite_ok = False  # yanıt iş havuzundan gelir (dosyayı açar): o zamana dek kapalı
        self._edit_overwrite_pending = True
        self._edit_gen += 1
        self._edit_on = True
        self._edit_path = path
        self._edit_base = base
        self._edit_src = source
        # Dosyadan kaynak gelene dek özgün boyut = ekrandaki görüntünün boyutu (RAW'ın gömülü önizlemesinde yaklaşık).
        self._edit_reduction = reduction_of(base.width(), base.height(), source)
        self._edit_display = None
        self._edit_file_source = False
        self._edit_initial = initial
        self._edit_adj = initial
        self._edit_initial_img = initial_img
        self._edit_last = None
        self._edit_taken_rotation = rotation
        self._edit_touched = False
        self._edit_pending = False
        self._edit_crop_mode = False
        self._edit_before = False
        self._edit_saving = False
        self._edit_crop_wait = False
        self._edit_preview_failed = False
        self._edit_autoplay_held = False
        self._edit_source_gone = False
        self._edit_min_req = self._edit_req
        panel = self.edit_panel
        try:
            panel.set_ranges({k: v for k, v in adjust.RANGES.items() if k in panel.rows})
        except Exception:  # noqa: BLE001 — sınırlar yoksa panelin kendi aralıkları kalır
            pass
        if rotation:
            # Görünüm döndürmesi oturuma devralındı: tuvalin döndürmesi sıfırlanır, döndürme görüntünün içindedir
            # (iki kez uygulanmaz). İptalde geri konur.
            self.canvas.rotate_step(-rotation)
            self._edit_show(initial_img)
        self._edit_sync_panel()
        # Yanıt gelene dek Üzerine Yaz kapalıdır ama "yazılamıyor" denmez (neden boş: olağan ipucu görünür).
        panel.set_state(busy=False, crop=False, overwrite_ok=False, overwrite_reason="")
        panel.setVisible(True)
        self.btn_edit.setProperty("active", "true")
        _polish(self.btn_edit)
        self._after_side_panel_change()
        # Kaydın kullanacağı pikseller arka planda yüklenir; gelince önizleme kaynağı onunla değişir.
        self._edit_source_pending = True
        self.pool.start(_OverwriteJob(self._edit_gen, path, self._edit_overwrite_signals))
        self.pool.start(_SourceJob(self._edit_gen, path, self._edit_source_signals))

    def _on_edit_overwrite_checked(self, result) -> None:
        gen, ok = result
        if not self._edit_on or gen != self._edit_gen:
            return  # kapanmış oturumun yanıtı
        self._edit_overwrite_pending = False
        self._edit_overwrite_ok = bool(ok)
        self._edit_sync_overwrite()

    def _edit_sync_overwrite(self) -> None:
        """Üzerine Yaz düğmesi: yanıt beklenirken kapalı (nedensiz), dosya kayıpsa ya da yazılamıyorsa nedeniyle kapalı."""
        if self._edit_source_gone:
            self.edit_panel.set_state(overwrite_ok=False, overwrite_reason=self.t("edit_source_missing"))
        elif self._edit_overwrite_pending:
            self.edit_panel.set_state(overwrite_ok=False, overwrite_reason="")
        else:
            self.edit_panel.set_state(
                overwrite_ok=self._edit_overwrite_ok, overwrite_reason=self.t("edit_overwrite_blocked")
            )

    def _edit_keep_missing_source(self, files: list, old_idx: int) -> bool:
        """Klasör yeniden listelendi (`_on_folder_listed`). Düzenlenen dosya listede yoksa (başka bir program sildi ya
        da taşıdı) oturum SORMADAN KAPATILMAZ: dosya listede yerinde tutulur (pencere onu göstermeyi sürdürür), Üzerine
        Yaz kapanır ve durum bir kez bildirilir. Dosya geri konursa kopya kaydedilebilir; kullanıcı paneli kapatırken
        her zamanki soru sorulur. Oturum bitince klasör yeniden listelenir ve kayıp dosya düşer. True: dosya kayıp.
        Kaydedilmemiş ayar yoksa (kaybedilecek bir şey yok) eskisi gibi davranılır: oturum biter, sıradaki gösterilir."""
        path = self._edit_path
        if not self._edit_on or path is None:
            return False
        listed = any(same_path_text(str(item), str(path)) for item in files)
        if not listed:
            if not (self._edit_dirty() or self._edit_saving or self._edit_source_gone):
                return False
            files.insert(min(max(int(old_idx), 0), len(files)), path)
        gone = not path.is_file()
        if gone != self._edit_source_gone:
            self._edit_source_gone = gone
            self._edit_sync_overwrite()
            if gone:
                self._flash(self.t("edit_source_missing"), msec=6000)
        return gone

    def _on_edit_source(self, result) -> None:
        gen, array, transform, reduction = result
        if not self._edit_on or gen != self._edit_gen:
            return  # kapanmış oturumun kaynağı
        self._edit_source_pending = False
        if array is None:
            return
        self._edit_src, self._edit_display, self._edit_file_source = array, transform, True
        self._edit_reduction = reduction
        if self._edit_taken_rotation:
            self._edit_refresh_initial_image()
        if self._edit_taken_rotation or self._edit_preview_adj() != self._edit_initial:
            self._edit_request_preview(strict=True)

    def _edit_refresh_initial_image(self) -> None:
        """Devralınan görünüm döndürmesi uygulanmış "önce" görüntüsünü geçerli kaynaktan yeniden üretir."""
        try:
            from app.core import adjust

            self._edit_initial_img = array_to_qimage(
                to_display(adjust.apply(self._edit_src, self._edit_initial, fast=True), self._edit_display)
            )
        except Exception:  # noqa: BLE001 — eskisi kalır
            pass

    def _edit_end(self, restore: bool = True, rotation: int | None = None) -> None:
        """Oturumu bitir. `restore`: tuvale oturumdan önceki görüntü (ve görünüm döndürmesi) geri konur; yeni dosya
        yüklenecekse (gezinme, üzerine yazma) gerekmez. Uçuştaki önizleme sonuçları nesil değiştiği için atılır."""
        if not self._edit_on:
            return
        self._edit_on = False
        self._edit_gen += 1
        self._edit_pending = False
        self._edit_before = False
        self._edit_saving = False
        self._edit_crop_mode = False
        self._edit_crop_wait = False
        self._edit_preview_failed = False
        self._edit_source_pending = False
        self._edit_overwrite_pending = False
        self._edit_overwrite_ok = False
        self._edit_display = None
        self._edit_stop_before_watch()
        self.edit_panel.release_before()
        source_gone, self._edit_source_gone = self._edit_source_gone, False
        if self._crop_active:
            self._cancel_crop()
        base, touched = self._edit_base, self._edit_touched
        view_rotation = self._edit_taken_rotation if rotation is None else int(rotation) % 360
        self._edit_base = self._edit_src = self._edit_last = self._edit_initial_img = None
        self._edit_reduction = 1.0
        self._edit_path = None
        self._edit_touched = False
        panel = self.edit_panel
        panel.set_state(busy=False, crop=False, can_save=False, dirty=False)
        had_focus = panel.isAncestorOf(self.focusWidget()) if self.focusWidget() is not None else False
        panel.hide()
        if had_focus:
            self.canvas.setFocus()  # klavye odağı gizlenen panelde kalmasın
        self.btn_edit.setProperty("active", "false")
        _polish(self.btn_edit)
        if restore and touched and base is not None:
            self.canvas.replace_image(base)
            if view_rotation:
                self.canvas.rotate_step(view_rotation)
        self._after_side_panel_change()
        if source_gone:
            self._dir_watch_timer.start(0)  # klasör değişmiş gibi yeniden listele: yerinde tutulan kayıp dosya düşsün
        if self._edit_autoplay_held:
            # Oturum sürerken eşleşen Canlı Fotoğraf: otomatik oynatma harcanmadı, oturum bitince denenir. Ertelenir:
            # oturum gezinme / pencere kapanışı için bittiyse o iş önce tamamlansın.
            self._edit_autoplay_held = False
            QTimer.singleShot(0, self._edit_retry_autoplay)

    def _edit_retry_autoplay(self) -> None:
        if not self._edit_on and self.isVisible():
            self._maybe_autoplay()  # İşaretle açıldıysa yeniden ertelenir, o kapanınca denenir

    def _edit_abort(self) -> None:
        """Başka bir dosya gösterilmek üzere: oturum sessizce biter, tuvale dokunulmaz."""
        cancel_ocr = getattr(self, "_ocr_cancel", None)
        if cancel_ocr is not None:
            cancel_ocr()  # süren metin tanıma bu görüntünün değil
        self._edit_end(restore=False)

    def _after_side_panel_change(self) -> None:
        self.stage.layout_chrome()
        if self.canvas._fitted:
            QTimer.singleShot(0, self.canvas.fit_in_window)

    # ------------------------------------------------------------------ durum
    def _edit_dirty(self) -> bool:
        """Oturum açıldığından beri bir şey değişti mi (ayrılırken sorulur)."""
        return bool(self._edit_on and self._edit_adj != self._edit_initial)

    def _edit_can_save(self) -> bool:
        """Kaydedilecek bir değişiklik var mı. Devralınan görünüm döndürmesi de kaydedilebilir bir değişikliktir."""
        return bool(self._edit_on and not self._edit_adj.is_identity())

    def _edit_sync_panel(self, values: bool = True) -> None:
        panel = self.edit_panel
        if values:
            panel.set_values({key: getattr(self._edit_adj, key) for key in panel.rows})
        panel.set_state(can_save=self._edit_can_save(), dirty=self._edit_dirty())

    def _edit_set_adj(self, adj, strict: bool = False, values: bool = True) -> None:
        self._edit_adj = adj.clamped()
        self._edit_sync_panel(values=values)
        self._edit_request_preview(strict=strict)

    # ------------------------------------------------------------------ panel olayları
    def _on_edit_value(self, key: str, value: float) -> None:
        if not self._edit_on or self._edit_saving:
            return
        self._edit_before = False
        value = float(value) if key == "straighten" else int(round(value))
        if getattr(self._edit_adj, key) == value:
            return
        self._edit_set_adj(replace(self._edit_adj, **{key: value}), values=False)

    def _edit_auto(self) -> None:
        if not self._edit_on or self._edit_saving:
            return
        from app.core import adjust

        try:
            auto = adjust.auto_adjust(self._edit_src)
        except Exception as exc:  # noqa: BLE001
            MessageBox.warning(self, self.t("error"), self.t("edit_unavailable").format(core_error_text(str(exc), self.lang)))
            return
        # Öneri ışık alanlarını her zaman değiştirir; önermediği alanlar (ör. keskinlik) kullanıcının bıraktığı gibi kalır.
        tone = {
            name: getattr(auto, name)
            for name in adjust.TONE_FIELDS
            if name in _AUTO_ALWAYS or getattr(auto, name) != 0
        }
        self._edit_set_adj(replace(self._edit_adj, **tone), strict=True)

    def _edit_reset(self) -> None:
        if not self._edit_on or self._edit_saving:
            return
        if self._crop_active:
            self._cancel_crop()
        self._edit_crop_cancel_wait()
        self._edit_set_adj(self._edit_initial, strict=True)

    def _edit_rotate(self, degrees: int) -> None:
        """Oturumda 90° döndürme: dosyaya yazılmaz, `rotation` değişir (kırpma çerçevesi görüntüyle birlikte döner)."""
        if not self._edit_on or self._edit_saving or self._crop_active or self._edit_crop_wait:
            return
        deg = (int(degrees) // 90 * 90) % 360
        if not deg:
            return
        adj = self._edit_adj
        self._edit_set_adj(
            replace(adj, rotation=(adj.rotation + deg) % 360, crop=rotate_crop(adj.crop, deg)), strict=True
        )

    def _edit_crop_from_panel(self) -> None:
        if self._edit_on and not self._edit_saving:
            self._start_crop()

    def _edit_crop_prepare(self) -> bool:
        """Oturumda kırpma istendi (`_start_crop` çağırır). True: çerçeve ŞİMDİ açılmaz. Oturumda zaten bir kırpma varsa
        tuvalde kırpılmış kare durur; çerçeve onun üstünde bir an bile görünmesin diye önce kırpılmamış kare istenir,
        gelince çerçeve açılır (`_edit_crop_ready`). False: tuvaldeki kare kırpılmamış, çerçeve hemen açılabilir."""
        if self._edit_saving or self._edit_crop_wait:
            return True
        if self._edit_crop_mode or self._edit_adj.crop is None:
            return False
        self._edit_set_before(False)
        self._edit_crop_mode = True
        self._edit_crop_wait = True
        self.edit_panel.set_state(crop=True)
        self._edit_request_preview(strict=True)
        return True

    def _edit_crop_ready(self) -> None:
        """Kırpılmamış kare tuvalde: bekleyen çerçeve açılır."""
        self._edit_crop_wait = False
        self._start_crop()
        if not self._crop_active:  # açılamadı: kırpılmış önizlemeye dönülür
            self._edit_crop_mode = False
            self.edit_panel.set_state(crop=False)
            self._edit_request_preview(strict=True)

    def _edit_crop_cancel_wait(self) -> None:
        if self._edit_crop_wait:
            self._edit_crop_wait = False
            self._edit_crop_mode = False
            self.edit_panel.set_state(crop=False)

    def _edit_crop_opened(self, overlay) -> None:
        """Oturumda kırpma çerçevesi açıldı: kırpılmamış (döndürülmüş + düzleştirilmiş + tonlanmış) önizlemede çalışır
        ve oturumun geçerli kırpmasından başlar."""
        prepared = self._edit_crop_mode  # kırpılmamış kare zaten tuvalde (`_edit_crop_prepare`)
        self._edit_crop_mode = True
        if self._edit_adj.crop is not None:
            overlay.set_frac(self._edit_adj.crop)
        self.edit_panel.set_state(crop=True)
        if not prepared:
            self._edit_request_preview(strict=True)

    def _edit_crop_finished(self, frac) -> None:
        """Çerçeve onaylandı (`frac`) ya da iptal edildi (None): dosya yazılmaz, kırpma oturumda saklanır."""
        self._edit_crop_mode = False
        self.edit_panel.set_state(crop=False)
        adj = self._edit_adj
        if frac is not None:
            l, t, r, b = (min(1.0, max(0.0, float(v))) for v in frac)
            full = l <= _FULL_CROP_EPS and t <= _FULL_CROP_EPS and r >= 1.0 - _FULL_CROP_EPS and b >= 1.0 - _FULL_CROP_EPS
            adj = replace(adj, crop=None if full else (l, t, r, b))
        self._edit_set_adj(adj, strict=True)

    def _edit_set_before(self, on: bool) -> None:
        """"Önce" basılı: özgün görüntü; bırakınca son önizleme."""
        on = bool(on)
        if not self._edit_on or on == self._edit_before:
            return
        self._edit_before = on
        if on:
            self._edit_start_before_watch()
        else:
            self._edit_stop_before_watch()
        if self._edit_last is None:
            return  # tuvalde zaten özgün görüntü var
        if on:
            self._edit_show(self._edit_initial_img if self._edit_initial_img is not None else self._edit_base)
        else:
            self._edit_show(self._edit_last)

    def _edit_release_before(self) -> None:
        """"Önce"yi bırak: tuş / düğme bırakma olayı gelmese de (menü, kipli pencere, odak kaybı) takılı kalmaz."""
        self.edit_panel.release_before()  # klavyeyle basılı tutulan panel düğmesi de bırakılır
        self._edit_set_before(False)

    def _edit_start_before_watch(self) -> None:
        if self._edit_before_watch is None:
            self._edit_before_watch = _BeforeWatch(self)
        QApplication.instance().installEventFilter(self._edit_before_watch)

    def _edit_stop_before_watch(self) -> None:
        if self._edit_before_watch is not None:
            QApplication.instance().removeEventFilter(self._edit_before_watch)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_O and not event.isAutoRepeat() and self._edit_before:
            self._edit_set_before(False)
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ------------------------------------------------------------------ önizleme
    def _edit_preview_adj(self):
        adj = self._edit_adj
        return replace(adj, crop=None) if self._edit_crop_mode else adj

    def _edit_request_preview(self, strict: bool = False) -> None:
        """Yeni önizleme iste. `strict`: bundan eski isteklerin kareleri gösterilmez (Sıfırla, Otomatik, döndür, kırp);
        kaydırıcı sürüklenirken ara kareler gösterilir."""
        if not self._edit_on:
            return
        self._edit_req += 1
        if strict:
            self._edit_min_req = self._edit_req
        if self._edit_preview_adj() == self._edit_initial:
            # Hiçbir ayar yok: iş başlatılmaz, özgün görüntü hemen geri gelir; uçuştaki kareler eskidir.
            self._edit_min_req = self._edit_req + 1
            self._edit_pending = False
            self._edit_last = None
            if self._edit_touched and not self._edit_before:
                self._edit_show(self._edit_initial_img if self._edit_initial_img is not None else self._edit_base)
            if self._edit_crop_wait:
                self._edit_crop_ready()
            return
        if self._edit_job_running:
            self._edit_pending = True  # süren iş bitince yalnızca en son durum hesaplanır
            return
        self._edit_dispatch()

    def _edit_dispatch(self) -> None:
        self._edit_pending = False
        self._edit_job_running = True
        self.pool.start(_PreviewJob(
            self._edit_gen, self._edit_req, self._edit_src, self._edit_preview_adj(), self._edit_signals,
            self._edit_display, self._edit_reduction,
        ))

    def _on_edit_preview(self, result) -> None:
        gen, req, image, err = result
        self._edit_job_running = False
        current = self._edit_on and gen == self._edit_gen
        if self._edit_on and self._edit_pending:
            self._edit_dispatch()  # sıradaki (en son) durum hesaplanmaya başlasın
        if not current or req < self._edit_min_req:
            return  # kapanmış oturumun ya da Sıfırla öncesinin karesi
        if image is None or image.isNull():
            # Tek bir kare hesaplanamadı (ör. geçici bellek yetersizliği): oturum ve kaydırıcı değerleri KALIR, tuvalde
            # son iyi kare durur. Bildirim art arda başarısızlıkta bir kez gösterilir (kare başına kutu yok); sonraki
            # kaydırıcı hareketi yeniden dener.
            self._edit_crop_cancel_wait()
            if not self._edit_preview_failed:
                self._edit_preview_failed = True
                self._flash(self.t("edit_preview_fail").format(core_error_text(err, self.lang)), msec=4000)
            return
        self._edit_preview_failed = False
        self._edit_last = image
        if not self._edit_before:
            self._edit_show(image)
        if self._edit_crop_wait:
            self._edit_crop_ready()

    def _edit_show(self, image: QImage) -> None:
        """Kareyi tuvale koy: yakınlaştırma/kaydırma korunur, boyut değiştiyse (düzleştirme, kırpma) yeniden sığar."""
        self._edit_touched = True
        self.canvas.replace_image(image)

    def _edit_take_upgrade(self, path: str, qimage: QImage) -> bool:
        """RAW'ın tam çözünürlüğü oturum sürerken geldi: taban yenilenir, önizleme bozulmaz."""
        if not self._edit_on:
            return False
        self._edit_base = qimage
        if not self._edit_file_source:  # dosyadan kaynak henüz gelmediyse geçici kaynak da yenilenir
            try:
                self._edit_src = preview_source(qimage)
                self._edit_reduction = reduction_of(qimage.width(), qimage.height(), self._edit_src)
            except Exception:  # noqa: BLE001
                pass
        if self._edit_taken_rotation:
            self._edit_refresh_initial_image()
        if self._edit_last is None and not self._edit_taken_rotation:
            if not self._edit_before:
                self.canvas.replace_image(qimage)  # tuvalde taban var: iyi sürümüyle değişir (RAW: renkler farklı olabilir)
        else:
            self._edit_request_preview(strict=True)
        return True

    # ------------------------------------------------------------------ kaydet
    def _edit_save_copy(self) -> None:
        self._edit_save(overwrite=False)

    def _edit_overwrite(self) -> None:
        self._edit_save(overwrite=True)

    def _edit_copy_dest(self, path: Path, has_alpha: bool) -> Path:
        from app.core import image_edit

        dest = Path(image_edit.edited_copy_path(path, has_alpha, self.t("edit_suffix")))  # ek, arayüz dilinde
        if not os.access(dest.parent, os.W_OK):  # salt okunur klasör: kırpma gibi Resimler'e
            dest = image_edit.unique_path(self._frame_save_dir(path), dest.stem, dest.suffix)
        return dest

    @staticmethod
    def _edit_rotation_only(adj, path: Path) -> bool:
        """Oturumda yalnızca 90° döndürme mi var ve dosya kayıpsız döndürülebilen bir JPEG mi?"""
        from app.core import image_edit

        only = adj.rotation != 0 and replace(adj, rotation=0).is_identity()
        return bool(only and path.suffix.lower() in image_edit.JPEG_EXTS and image_edit.can_rotate_save(path))

    def _edit_confirm_overwrite(self, path: Path) -> bool:
        reply = MessageBox.question(
            self,
            self.t("edit_overwrite_title"),
            self.t("edit_overwrite_confirm").format(path.name),
            MessageBox.StandardButton.Yes | MessageBox.StandardButton.No,
            MessageBox.StandardButton.No,
        )
        return reply == MessageBox.StandardButton.Yes

    def _edit_save(self, overwrite: bool, then=None) -> bool:
        """Oturumu tam çözünürlükte yaz. `then`: başarıyla kaydedilip oturum kapandıktan sonra çağrılır (ayrılma)."""
        if not self._edit_on or self._edit_saving or not self._edit_can_save():
            return False
        from app.core import image_edit

        path = self._edit_path
        if not path.is_file():
            # Dosya başka bir programca silinmiş / taşınmış: kayıt onu okur. Oturum kalır; geri konunca kaydedilir.
            if not self._edit_source_gone:
                self._edit_source_gone = True
                self._edit_sync_overwrite()
            MessageBox.warning(self, self.t("error"), self.t("edit_source_missing"))
            return False
        if self._edit_source_gone:  # geri konmuş
            self._edit_source_gone = False
            self._edit_sync_overwrite()
        if overwrite and (not self._edit_overwrite_ok or not self._edit_confirm_overwrite(path)):
            return False
        if not self._edit_on:  # onay kutusu açıkken oturum kapanmış olabilir
            return False
        if self._crop_active:
            self._cancel_crop()
        adj = self._edit_adj.clamped()
        try:
            dest = path if overwrite else self._edit_copy_dest(path, bool(self._edit_base.hasAlphaChannel()))
        except Exception as exc:  # noqa: BLE001
            MessageBox.warning(self, self.t("error"), self.t("edit_fail").format(core_error_text(str(exc), self.lang)))
            return False
        self._edit_saving = True
        self._edit_before = False
        self.edit_panel.set_state(busy=True)
        self._flash(self.t("edit_saving"), msec=15_000)
        gen = self._edit_gen
        if overwrite and self._edit_rotation_only(adj, path):
            # Yalnızca 90° döndürme + JPEG: yeniden kodlamadan (kayıpsız) yazılır, "Döndürmeyi Kaydet" gibi.
            work = lambda: image_edit.rotate_and_save(path, adj.rotation)  # noqa: E731
        else:
            work = lambda: image_edit.adjust_and_save(path, adj, dest)  # noqa: E731
        worker = EditWorker(work, self._next_edit_token())
        worker.signals.done.connect(
            lambda _res, err, _tok, d=dest, g=gen, o=overwrite, fn=then: self._on_edit_saved(err, d, g, o, fn)
        )
        self.pool.start(worker)
        return True

    def _on_edit_saved(self, err: str, dest: Path, gen: int, overwrite: bool, then=None) -> None:
        live = self._edit_on and gen == self._edit_gen
        if live:
            self._edit_saving = False
        if err:
            self._toast.hide()
            if live:
                self.edit_panel.set_state(busy=False)
            MessageBox.warning(self, self.t("error"), self.t("edit_fail").format(core_error_text(err, self.lang)))
            return
        if overwrite:
            if live:
                self._edit_end(restore=False)
            self._flash(self.t("edit_overwritten"))
            current = self.current_file()
            if current is not None and current == dest:
                self.display_current()  # dosya değişti: yeniden yükle (önbellek dosya zamanına bakar, "döndürmeyi kaydet" gibi)
        else:
            if live:
                self._edit_end(restore=True)
            self._flash(
                self.t("edit_saved").format(dest.name), self.t("show"), lambda d=dest: reveal_in_explorer(d), msec=5000
            )
        if then is not None and live:
            then()

    # ------------------------------------------------------------------ ayrılma
    def _edit_ask_unsaved(self) -> str:
        """Kaydedilmemiş değişiklik sorusu: "save" | "discard" | "cancel" (uygulamanın kendi kutusu)."""
        box = MessageBox(self)
        box.setIcon(MessageBox.Icon.Question)
        box.setWindowTitle(self.t("edit_unsaved_title"))
        box.setText(self.t("edit_unsaved_text"))
        save = box.addButton(self.t("edit_save_copy"), MessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(self.t("edit_discard"), MessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(MessageBox.StandardButton.Cancel)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        if sip.isdeleted(box):
            return "cancel"
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is save:
            return "save"
        if clicked is discard:
            return "discard"
        return "cancel"

    def _edit_guard(self, proceed=None) -> bool:
        """Oturumdan ayrılmadan önce çağrılır (gezinme, panel/pencere kapatma, galeri, yeni dosya). True: ayrılınabilir
        (oturum bitti). False: kalınır: kullanıcı vazgeçti ya da "Kopya olarak kaydet" başladı; kayıt bitince `proceed`
        çağrılır. Değişiklik yoksa sormadan bitirir."""
        if not self._edit_on:
            return True
        if self._edit_saving:
            # Kayıt sürüyor: ayrılma yapılmaz ve nedeni söylenir. Bitince pencere / gezinme kendiliğinden sürmez
            # (uygulamada süren başka işler için de böyle bir bekleyip-kapanma yok); kullanıcı yeniden dener.
            self._flash(self.t("edit_saving"), msec=15_000)
            return False
        if not self._edit_dirty():
            self._edit_end(restore=True)
            return True
        if not self._edit_can_save():
            # Devralınan görünüm döndürmesi geri alınmış: kaydedilecek bir şey yok, görünen hâl kalır.
            self._edit_end(restore=True, rotation=0)
            return True
        choice = self._edit_ask_unsaved()
        if not self._edit_on:
            # Soru açıkken oturum başka bir yoldan bitti: yalnızca "Kaydetme" bekleyen işi sürdürür. Vazgeç her zaman
            # vazgeçer; "Kopya olarak kaydet" de sürdürmez (kaydedilecek oturum kalmadı, onaylanmamış iş yapılmaz).
            return choice == "discard"
        if choice == "discard":
            self._edit_end(restore=True)
            return True
        if choice == "save":
            self._edit_save(overwrite=False, then=proceed)
        return False

    def _queue_dropped(self, local_path: str) -> None:
        """Bırakılan dosya sürükle-bırak geri çağrısının DIŞINDA yüklenir: kaydedilmemiş düzenleme sorusu (kipli kutu)
        geri çağrının içinde açılırsa kaynak uygulama (Gezgin) yanıt verilene dek donar."""
        self._dropped_path = local_path
        QTimer.singleShot(0, self._load_dropped)

    def _load_dropped(self) -> None:
        path, self._dropped_path = self._dropped_path, None
        if path:
            self.load_path(path)

    def focusNextPrevChild(self, next_: bool) -> bool:  # noqa: N802
        """Tab / Shift+Tab: düzenleme paneli açıkken odak panelin denetimleri arasında sırayla gezer; tuvalden panele
        girer, sıranın sonunda tuvale döner (klavye kuralı: `edit_panel._PanelButton`). Kırpma çerçevesi açıkken ve
        panel kapalıyken Qt'nin olağan sırası geçerlidir."""
        panel = getattr(self, "edit_panel", None)
        if self._edit_on and panel is not None and panel.isVisible() and not self._crop_active:
            focus = self.focusWidget()
            inside = focus is not None and panel.isAncestorOf(focus)
            target = panel.focus_target(focus if inside else None, bool(next_))
            if target is not None:
                panel.focus_control(target, bool(next_))
            else:
                self.canvas.setFocus()
            return True
        return super().focusNextPrevChild(next_)

    def _edit_request_close(self) -> None:
        """Paneli kapat (✕, Esc, E, alt çubuk düğmesi): değişiklik varsa sorar."""
        self._edit_guard(None)

    def _edit_blocks_canvas_use(self) -> bool:
        """Görüntüyü kopyala / yazdır / arka plan yap tuvaldeki pikseli kullanır; oturumda o, küçültülmüş (en çok
        PREVIEW_EDGE px) düzenleme önizlemesidir. True: oturum açık, eylem yapılmaz ve nedeni söylenir."""
        if not self._edit_on:
            return False
        self._flash(self.t("edit_close_first"))
        return True

    # ------------------------------------------------------------------ dışa aktar
    def _can_export(self) -> bool:
        path = self.current_file()
        return bool(path is not None and self._edit_supported(path) and path.is_file())

    def _export_blocked_by_edit(self) -> bool:
        """Kaydedilmemiş düzenleme varken dışa aktarma kapalıdır (dışa aktarılan, diskteki dosyadır)."""
        return bool(self._edit_on and (self._edit_dirty() or self._edit_saving))

    def export_current(self) -> None:
        path = self.current_file()
        if path is None or not self._can_export():
            return
        if self._export_blocked_by_edit():
            self._flash(self.t("export_edit_first"))
            return
        from app.ui.export_dialog import ExportDialog

        dlg = ExportDialog(self, path)
        dlg.exported.connect(self._on_exported)
        dlg.exec()
        if not sip.isdeleted(dlg):
            dlg.deleteLater()

    def _on_exported(self, result) -> None:
        from app.ui.export_dialog import format_size

        dest = Path(result.path)
        self._flash(
            self.t("export_done").format(dest.name, format_size(result.size_bytes, self.lang)),
            self.t("show"),
            lambda d=dest: reveal_in_explorer(d),
            msec=5000,
        )
