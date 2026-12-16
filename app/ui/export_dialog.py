"""Dışa Aktar penceresi (1.2): biçim, boyut, kalite, boyut sınırı ve konum bilgisi seçenekleriyle kopya üretir.

Pencere yalnızca seçenekleri toplar; işi `app.core.export` yapar (Qt'siz çekirdek):

* Tahmin satırı ("≈ 1,8 MB · 2400 × 1600") `export.estimate` ile bellekte, arayüz iş parçacığının DIŞINDA hesaplanır.
  Seçenek değişince ~250 ms beklenir (sürgü sürüklenirken her adımda iş başlamasın); aynı anda tek iş çalışır, o
  sürerken yalnızca EN SON seçenekler bekletilir ve eski isteğin sonucu gösterilmez (istek numarası).
* "Dışa Aktar" hedefi kaydetme penceresiyle sorar (ad `export.default_export_path` ile önerilir), `export_image`
  `EditWorker` ile arka planda çalışır. Kaynak dosyanın üzerine ASLA yazılmaz.
* Boyut sınırı tutturulamıyorsa (`ExportResult.fits` False) dosya YAZILMAZ: çekirdek o durumda 1x1'e kadar küçülmüş bir
  sonuç döndürür; pencere bunu yazmak yerine "sınıra inilemiyor" der. Sınır açıkken yazmadan önce aynı seçeneklerle
  tahmin edilir (güncel tahmin varsa o kullanılır).
* Son klasör ve seçenekler ayar deposunda hatırlanır.
"""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QDoubleValidator, QIntValidator
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from app.core.edit_worker import EditWorker
from app.core.qt_safe import safe_emit
from app.core.settings_store import make_settings
from app.resources import theme as theme_mod
from app.resources.locales import t
from app.ui.chrome_dialog import ChromeDialog
from app.ui.edit_panel import AdjustSlider
from app.ui.message_box import _SHADOW, MessageBox

ESTIMATE_DELAY_MS = 250
FORMAT_ORDER = ("jpeg", "png", "webp", "avif")
FORMAT_NAMES = {"jpeg": "JPEG", "png": "PNG", "webp": "WebP", "avif": "AVIF"}
SIZE_MODES = ("original", "long_edge", "percent")
LOSSLESS = ("png",)
_THEMES = ("dark", "light")
_MB = 1024 * 1024
CACHE_PIXELS = 40_000_000  # bundan büyük kaynak bellekte tutulmaz (100 MP RGB = 300 MB)

# Ayar anahtarları (son seçenekler + son klasör)
KEY_FMT = "export_fmt"
KEY_SIZE_MODE = "export_size_mode"
KEY_LONG_EDGE = "export_long_edge"
KEY_PERCENT = "export_percent"
KEY_QUALITY = "export_quality"
KEY_LIMIT_ON = "export_limit_on"
KEY_LIMIT_MB = "export_limit_mb"
KEY_STRIP = "export_strip_location"
KEY_DIR = "export_dir"


def format_size(size_bytes: int, lang: str | None = None) -> str:
    """Dosya boyutu: "1,8 MB" (TR) / "1.8 MB" (EN); 1 MB altında "640 KB"."""
    size = max(0, int(size_bytes))
    if size < _MB:
        return f"{max(1, round(size / 1024))} KB"
    text = f"{size / _MB:.1f}"
    if (lang or "").lower().startswith("tr"):
        text = text.replace(".", ",")
    return f"{text} MB"


def _same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _as_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _as_int(value, default: int, lo: int, hi: int) -> int:
    try:
        number = int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError):
        return default
    return min(max(number, lo), hi)


def _as_float(value, default: float, lo: float, hi: float) -> float:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(max(number, lo), hi)


def cached_source_image(source: Path, cache: dict):
    """Kaynağın çözülmüş hâli (gösterim yönünde PIL görüntü), pencere açıkken BİR kez çözülür: her tahminde dosyayı
    yeniden çözmek sürgüyü ağırlaştırırdı. Çok büyük görüntü (> CACHE_PIXELS) bellekte tutulmaz; çözülemezse None
    (çekirdek kendi yükler). Yalnızca iş parçacığından çağrılır; tahmin işleri tek tek çalıştığı için yarış olmaz."""
    if cache.get("tried"):
        return cache.get("image")
    cache["tried"] = True
    try:
        from PIL import Image

        from app.core.image_edit import load_edit_source

        try:
            with Image.open(source) as probe:
                if probe.width * probe.height > CACHE_PIXELS:
                    return None
        except Exception:  # noqa: BLE001 — Pillow'un açamadığı biçim (RAW…): boyut çözünce öğrenilir
            pass
        image, meta = load_edit_source(Path(source))
        if image is None or image.width * image.height > CACHE_PIXELS:
            return None
        if meta.get("icc_profile"):
            image.info["icc_profile"] = meta["icc_profile"]  # çekirdek, verilen görüntünün profilini buradan okur
        else:
            image.info.pop("icc_profile", None)
        cache["image"] = image
    except Exception:  # noqa: BLE001
        cache["image"] = None
    return cache.get("image")


class _EstimateSignals(QObject):
    done = pyqtSignal(object)  # (istek, ExportResult | None, hata metni)


class _EstimateJob(QRunnable):
    def __init__(self, req: int, source: Path, opts, signals: _EstimateSignals, cache: dict) -> None:
        super().__init__()
        self.req, self.source, self.opts, self.signals, self.cache = req, source, opts, signals, cache
        self.setAutoDelete(True)

    def run(self) -> None:
        result, err = None, ""
        try:
            from app.core import export

            image = cached_source_image(self.source, self.cache)
            if image is not None:
                result = export.estimate(self.source, self.opts, image)
            else:
                result = export.estimate(self.source, self.opts)
        except Exception as exc:  # noqa: BLE001 — satırda "hesaplanamadı" gösterilir
            err = str(exc) or type(exc).__name__
        safe_emit(self.signals, "done", (self.req, result, err, self.opts))


class ExportDialog(ChromeDialog):
    exported = pyqtSignal(object)  # ExportResult (dosya yazıldı)

    def __init__(self, parent, source: Path, *, settings=None, pool: QThreadPool | None = None,
                 lang: str | None = None) -> None:
        super().__init__(parent)
        self.source = Path(source)
        self._lang = lang or getattr(parent, "lang", None)
        self._settings = settings if settings is not None else getattr(parent, "settings", None)
        if self._settings is None:
            self._settings = make_settings()
        self._pool = pool or getattr(parent, "pool", None) or QThreadPool.globalInstance()
        self._theme = "dark"
        self._req = 0  # en son tahmin isteği
        self._job_running = False
        self._pending = False
        self._busy = False  # dışa aktarma sürüyor
        self._closed = False
        self._export_token = 0
        self._last_estimate = None
        self._last_estimate_opts = None  # son tahminin ait olduğu seçenekler
        self._cache: dict = {}  # çözülmüş kaynak (tahmin işleri paylaşır)
        self._signals = _EstimateSignals(self)
        self._signals.done.connect(self._on_estimated)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(ESTIMATE_DELAY_MS)
        self._timer.timeout.connect(self._start_estimate)
        self.setWindowTitle(self._t("export_title"))
        self.setModal(True)
        self._setup_ui()
        self._load_settings()
        self._apply_style()
        self._sync_controls()
        self.setMinimumWidth(440)
        hint = self.sizeHint()  # ChromeDialog.resize "içerik boyutu" ister: gölge payı çıkarılır
        self.resize(max(hint.width() - 2 * _SHADOW, 440), hint.height() - 2 * _SHADOW)
        self._wire()
        self.request_estimate()

    def _t(self, key: str) -> str:
        return t(key, self._lang)

    def _error_text(self, err: str) -> str:
        """Çekirdeğin hata metni arayüz dilinde (ham Türkçe çekirdek metni İngilizce arayüzde gösterilmez)."""
        from app.ui.edit_session import core_error_text

        return core_error_text(err, self._lang)

    # ------------------------------------------------------------------ kurulum
    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(self.body_host)
        card.setObjectName("setting_card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)
        return card, lay

    def _title(self, text: str, parent) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("card_title")
        return label

    def _number_edit(self, parent, width: int) -> QLineEdit:
        edit = QLineEdit(parent)
        edit.setObjectName("txt_folder")  # ayarlar penceresindeki metin kutusuyla aynı görünüm (36 px)
        edit.setFixedWidth(width)
        edit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return edit

    def _setup_ui(self) -> None:
        from app.core import export

        root = QVBoxLayout(self.body_host)
        root.setContentsMargins(20, 16, 20, 18)
        root.setSpacing(10)

        # --- biçim + boyut
        card, lay = self._card()
        self.card_format = card
        self.lbl_format = self._title(self._t("export_format"), card)
        lay.addWidget(self.lbl_format)
        self.combo_format = QComboBox(card)
        self.combo_format.setObjectName("card_control")
        known = dict(export.FORMATS)
        for fmt in [f for f in FORMAT_ORDER if f in known] + [f for f in known if f not in FORMAT_ORDER]:
            self.combo_format.addItem(FORMAT_NAMES.get(fmt, fmt.upper()), fmt)
        lay.addWidget(self.combo_format)
        lay.addSpacing(4)
        self.lbl_size = self._title(self._t("export_size"), card)
        lay.addWidget(self.lbl_size)
        size_row = QHBoxLayout()
        size_row.setContentsMargins(0, 0, 0, 0)
        size_row.setSpacing(8)
        self.combo_size = QComboBox(card)
        self.combo_size.setObjectName("card_control")
        for mode in SIZE_MODES:
            self.combo_size.addItem(self._t(f"export_size_{mode}"), mode)
        size_row.addWidget(self.combo_size, 1)
        self.edit_size = self._number_edit(card, 92)
        self.edit_size.setAccessibleName(self._t("export_size"))
        size_row.addWidget(self.edit_size, 0)
        lay.addLayout(size_row)
        root.addWidget(card)

        # --- kalite + boyut sınırı
        card, lay = self._card()
        self.card_quality = card
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.lbl_quality = self._title(self._t("export_quality"), card)
        head.addWidget(self.lbl_quality)
        head.addStretch(1)
        self.lbl_quality_value = QLabel("85", card)
        self.lbl_quality_value.setObjectName("card_title")
        head.addWidget(self.lbl_quality_value)
        lay.addLayout(head)
        self.slider_quality = AdjustSlider(card)
        self.slider_quality.setRange(1, 100)
        self.slider_quality.setPageStep(5)
        self.slider_quality.setAccessibleName(self._t("export_quality"))
        lay.addWidget(self.slider_quality)
        self.lbl_quality_hint = QLabel(self._t("export_quality_png"), card)
        self.lbl_quality_hint.setObjectName("card_subtitle")
        self.lbl_quality_hint.setWordWrap(True)
        lay.addWidget(self.lbl_quality_hint)
        limit_row = QHBoxLayout()
        limit_row.setContentsMargins(0, 2, 0, 0)
        limit_row.setSpacing(8)
        self.chk_limit = QCheckBox(self._t("export_limit"), card)
        self.chk_limit.setObjectName("card_checkbox")
        self.chk_limit.setToolTip(self._t("export_limit_tip"))
        limit_row.addWidget(self.chk_limit)
        limit_row.addStretch(1)
        self.edit_limit = self._number_edit(card, 72)
        self.edit_limit.setAccessibleName(self._t("export_limit"))
        self.edit_limit.setToolTip(self._t("export_limit_tip"))
        limit_row.addWidget(self.edit_limit)
        self.lbl_limit_unit = QLabel("MB", card)
        limit_row.addWidget(self.lbl_limit_unit)
        lay.addLayout(limit_row)
        root.addWidget(card)

        # --- üst bilgi
        card, lay = self._card()
        self.card_meta = card
        self.chk_strip = QCheckBox(self._t("export_strip_location"), card)
        self.chk_strip.setObjectName("card_checkbox")
        lay.addWidget(self.chk_strip)
        root.addWidget(card)

        # --- tahmin + düğmeler
        self.lbl_estimate = QLabel(self._t("export_estimating"), self.body_host)
        self.lbl_estimate.setObjectName("exportEstimate")
        self.lbl_estimate.setWordWrap(True)
        self.lbl_estimate.setMinimumHeight(34)  # iki satıra çıkınca (sınır tutmuyor) pencere zıplamasın
        self.lbl_estimate.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(self.lbl_estimate)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.btn_cancel = QPushButton(self._t("export_cancel"), self.body_host)
        self.btn_cancel.setProperty("class", "secondary")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.setMinimumSize(96, 36)
        self.btn_cancel.setAutoDefault(False)
        buttons.addWidget(self.btn_cancel)
        self.btn_export = QPushButton(self._t("export_do"), self.body_host)
        self.btn_export.setProperty("class", "primary")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.setMinimumSize(120, 36)
        self.btn_export.setDefault(True)
        buttons.addWidget(self.btn_export)
        root.addLayout(buttons)

    def _wire(self) -> None:
        self.combo_format.currentIndexChanged.connect(self._on_option_changed)
        self.combo_size.currentIndexChanged.connect(self._on_size_mode_changed)
        self.edit_size.textEdited.connect(self._on_size_edited)
        self.edit_size.editingFinished.connect(self._normalize_edits)
        self.slider_quality.valueChanged.connect(self._on_option_changed)
        self.chk_limit.toggled.connect(self._on_option_changed)
        self.edit_limit.textEdited.connect(self._on_option_changed)
        self.edit_limit.editingFinished.connect(self._normalize_edits)
        self.chk_strip.toggled.connect(self._on_option_changed)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_export.clicked.connect(self._on_export_clicked)

    # ------------------------------------------------------------------ görünüm
    def _apply_style(self) -> None:
        resolve = getattr(self.parent(), "_resolved_theme", None)
        try:
            theme = resolve() if callable(resolve) else "dark"
        except Exception:  # noqa: BLE001
            theme = "dark"
        self._theme = theme if theme in _THEMES else "dark"
        accent = getattr(self.parent(), "accent", None)
        p = theme_mod.palette(self._theme, accent)
        extra = f"""
            QLabel#exportEstimate {{ color: {p['text']}; font-size: 13px; font-weight: 600; }}
            QLabel#exportEstimate[state="muted"] {{ color: {p['text_muted']}; font-weight: 500; }}
            QLabel#exportEstimate[state="warn"] {{ color: {theme_mod.message_colors(self._theme)['warn']}; }}
            QLineEdit#txt_folder:disabled {{ color: {p['text_muted']}; }}
        """
        self.body_host.setStyleSheet(theme_mod.dialog_stylesheet(self._theme, accent) + extra)
        self.slider_quality.set_colors(p["text_muted"], p["accent_text"], p["text"])

    def _palette_refreshed(self) -> None:
        """ChromeDialog: tema/vurgu pencere açıkken değişti."""
        self._apply_style()

    def _set_estimate(self, text: str, state: str = "") -> None:
        self.lbl_estimate.setText(text)
        if self.lbl_estimate.property("state") != state:
            self.lbl_estimate.setProperty("state", state)
            style = self.lbl_estimate.style()
            style.unpolish(self.lbl_estimate)
            style.polish(self.lbl_estimate)

    # ------------------------------------------------------------------ ayarlar
    def _load_settings(self) -> None:
        s = self._settings
        fmt = str(s.value(KEY_FMT, "jpeg") or "jpeg").lower()
        idx = self.combo_format.findData(fmt)
        self.combo_format.setCurrentIndex(idx if idx >= 0 else 0)
        mode = str(s.value(KEY_SIZE_MODE, "original") or "original")
        idx = self.combo_size.findData(mode)
        self.combo_size.setCurrentIndex(idx if idx >= 0 else 0)
        self._long_edge = _as_int(s.value(KEY_LONG_EDGE, 2048), 2048, 16, 65535)
        self._percent = _as_int(s.value(KEY_PERCENT, 50), 50, 1, 100)
        self.slider_quality.setValue(_as_int(s.value(KEY_QUALITY, 85), 85, 1, 100))
        self.chk_limit.setChecked(_as_bool(s.value(KEY_LIMIT_ON, False), False))
        self._limit_mb = _as_float(s.value(KEY_LIMIT_MB, 2.0), 2.0, 0.05, 500.0)
        self.chk_strip.setChecked(_as_bool(s.value(KEY_STRIP, False), False))
        self._show_size_value()
        self.edit_limit.setText(self._mb_text(self._limit_mb))

    def _save_settings(self, folder: Path | None = None) -> None:
        s = self._settings
        s.setValue(KEY_FMT, self.combo_format.currentData())
        s.setValue(KEY_SIZE_MODE, self.combo_size.currentData())
        s.setValue(KEY_LONG_EDGE, int(self._long_edge))
        s.setValue(KEY_PERCENT, int(self._percent))
        s.setValue(KEY_QUALITY, int(self.slider_quality.value()))
        s.setValue(KEY_LIMIT_ON, bool(self.chk_limit.isChecked()))
        s.setValue(KEY_LIMIT_MB, float(self._limit_mb))
        s.setValue(KEY_STRIP, bool(self.chk_strip.isChecked()))
        if folder is not None:
            s.setValue(KEY_DIR, str(folder))

    def _last_folder(self) -> Path:
        """Önerilen klasör: son dışa aktarılan klasör (hâlâ varsa), yoksa kaynağın klasörü."""
        raw = self._settings.value(KEY_DIR, "")
        if raw:
            folder = Path(str(raw))
            if folder.is_dir():
                return folder
        return self.source.parent

    # ------------------------------------------------------------------ seçenekler
    def _mb_text(self, value: float) -> str:
        text = f"{value:.2f}".rstrip("0").rstrip(".")
        return text.replace(".", ",") if (self._lang or "").lower().startswith("tr") else text

    def _size_mode(self) -> str:
        return str(self.combo_size.currentData() or "original")

    def _show_size_value(self) -> None:
        mode = self._size_mode()
        if mode == "long_edge":
            self.edit_size.setValidator(QIntValidator(1, 65535, self.edit_size))
            self.edit_size.setText(str(self._long_edge))
        elif mode == "percent":
            self.edit_size.setValidator(QIntValidator(1, 100, self.edit_size))
            self.edit_size.setText(str(self._percent))
        else:
            self.edit_size.setText("")

    def _read_edits(self) -> None:
        """Metin kutularındaki (yarım yazılmış olabilir) değerleri sınırlarına çekip saklar; boş kutu eskiyi korur."""
        mode = self._size_mode()
        text = self.edit_size.text().strip()
        if text and mode == "long_edge":
            self._long_edge = _as_int(text, self._long_edge, 16, 65535)
        elif text and mode == "percent":
            self._percent = _as_int(text, self._percent, 1, 100)
        text = self.edit_limit.text().strip()
        if text:
            self._limit_mb = _as_float(text, self._limit_mb, 0.05, 500.0)

    def _normalize_edits(self) -> None:
        self._read_edits()
        mode = self._size_mode()
        if mode == "long_edge":
            self.edit_size.setText(str(self._long_edge))
        elif mode == "percent":
            self.edit_size.setText(str(self._percent))
        self.edit_limit.setText(self._mb_text(self._limit_mb))

    def options(self):
        """Penceredeki seçimler -> `ExportOptions`."""
        from app.core import export

        self._read_edits()
        fmt = str(self.combo_format.currentData() or "jpeg")
        mode = self._size_mode()
        return export.ExportOptions(
            fmt=fmt,
            long_edge=int(self._long_edge) if mode == "long_edge" else None,
            percent=int(self._percent) if mode == "percent" else None,
            quality=int(self.slider_quality.value()),
            strip_location=bool(self.chk_strip.isChecked()),
            max_bytes=int(round(self._limit_mb * _MB)) if self.chk_limit.isChecked() else None,
        )

    def _sync_controls(self) -> None:
        busy = self._busy
        lossless = str(self.combo_format.currentData() or "") in LOSSLESS
        self.slider_quality.setEnabled(not lossless and not busy)
        self.lbl_quality_value.setText("—" if lossless else str(self.slider_quality.value()))
        self.lbl_quality_hint.setVisible(lossless)
        self.edit_size.setEnabled(self._size_mode() != "original" and not busy)
        self.edit_size.setVisible(self._size_mode() != "original")  # özgün boyutta sayı kutusu yok (boş kutu durmasın)
        self.edit_limit.setEnabled(self.chk_limit.isChecked() and not busy)
        for widget in (self.combo_format, self.combo_size, self.chk_limit, self.chk_strip, self.btn_cancel):
            widget.setEnabled(not busy)
        self.btn_export.setEnabled(not busy)

    def _on_size_mode_changed(self, _index: int = 0) -> None:
        self._show_size_value()
        self._on_option_changed()

    def _on_size_edited(self, _text: str = "") -> None:
        self._on_option_changed()

    def _on_option_changed(self, *_args) -> None:
        self._sync_controls()
        self.request_estimate()

    # ------------------------------------------------------------------ tahmin
    def request_estimate(self) -> None:
        """Seçenek değişti: ~250 ms sonra (yeni değişiklik gelmezse) tahmin başlar. Eski isteklerin sonucu atılır."""
        if self._closed or self._busy:
            return
        self._req += 1
        self._set_estimate(self._t("export_estimating"), "muted")
        self._timer.start()

    def _start_estimate(self) -> None:
        if self._closed or self._busy:
            return
        if self._job_running:
            self._pending = True  # süren iş bitince en son seçeneklerle bir kez daha
            return
        self._pending = False
        self._job_running = True
        self._pool.start(_EstimateJob(self._req, self.source, self.options(), self._signals, self._cache))

    def _on_estimated(self, payload) -> None:
        req, result, err, opts = payload
        self._job_running = False
        if self._closed:
            return
        if self._pending:
            self._start_estimate()
        if req != self._req or self._busy:
            return  # eski seçeneklerin sonucu
        if result is None:
            self._last_estimate = None
            self._last_estimate_opts = None
            self._set_estimate(self._t("export_estimate_fail"), "warn")
            self.lbl_estimate.setToolTip(self._error_text(err) if err else "")
            return
        self._last_estimate = result
        self._last_estimate_opts = opts
        self.lbl_estimate.setToolTip("")
        text = self._t("export_estimate" if result.fits else "export_estimate_over").format(
            size=format_size(result.size_bytes, self._lang), w=result.width, h=result.height,
        )
        self._set_estimate(text, "" if result.fits else "warn")

    # ------------------------------------------------------------------ dışa aktar
    def _ask_destination(self, opts) -> Path | None:
        from app.core import export

        suffix = export.FORMATS.get(opts.fmt, "." + opts.fmt)
        suggested = export.default_export_path(self.source, self._last_folder(), opts)
        name_filter = self._t("export_filter").format(FORMAT_NAMES.get(opts.fmt, opts.fmt.upper()), suffix)
        chosen, _ = QFileDialog.getSaveFileName(self, self._t("export_title"), str(suggested), name_filter)
        if not chosen:
            return None
        picked = Path(chosen)
        dest = picked
        if dest.suffix.lower() != suffix.lower():
            alike = {".jpg", ".jpeg"} if suffix.lower() in (".jpg", ".jpeg") else set()
            if dest.suffix.lower() not in alike:
                dest = dest.with_name(dest.name + suffix)  # uzantı biçimle uyuşsun (yazılmamış ya da farklıysa eklenir)
        if _same_file(dest, self.source):
            MessageBox.warning(self, self._t("error"), self._t("export_same_file"))  # kaynağa asla yazılmaz
            return None
        if dest != picked and os.path.lexists(dest):
            # Sistemin "üzerine yazılsın mı" sorusu YAZILAN ad içindi; uzantı eklenince ad değişti ve o adda başka bir
            # dosya var: kullanıcı onu değiştirmeyi kabul etmedi, uygulamanın kendi kutusuyla ayrıca sorulur.
            reply = MessageBox.question(
                self,
                self._t("export_title"),
                self._t("export_replace_confirm").format(dest.name),
                MessageBox.StandardButton.Yes | MessageBox.StandardButton.No,
                MessageBox.StandardButton.No,
            )
            if reply != MessageBox.StandardButton.Yes:
                return None
        return dest

    def _on_export_clicked(self) -> None:
        if self._busy or self._closed:
            return
        self._normalize_edits()
        opts = self.options()
        if self._known_unreachable(opts):
            MessageBox.warning(self, self._t("export_title"), self._t("export_limit_unreachable"))
            return
        dest = self._ask_destination(opts)
        if dest is None:
            return
        self._start_export(dest, opts)

    def _known_unreachable(self, opts) -> bool:
        """Bu seçenekler için güncel tahmin "sınıra inilemiyor" mu diyor?"""
        return bool(
            opts.max_bytes is not None
            and self._last_estimate is not None
            and self._last_estimate_opts == opts
            and not self._last_estimate.fits
        )

    def _start_export(self, dest: Path, opts) -> None:
        from app.core import export

        self._busy = True
        self._timer.stop()
        self._req += 1  # uçuştaki tahmin sonucu artık gösterilmez
        self._sync_controls()
        self._set_estimate(self._t("export_exporting"), "muted")
        self._export_token += 1
        source, image = self.source, self._cache.get("image")

        def work():
            # require_fit: boyut sınırı tutturulamıyorsa çekirdek HİÇBİR ŞEY yazmadan LIMIT_ERROR yükseltir; hedefteki
            # (varsa) eski dosyaya dokunulmaz, pencerenin silmesi gereken bir şey kalmaz.
            if image is not None:
                return export.export_image(source, dest, opts, image, require_fit=True)
            return export.export_image(source, dest, opts, require_fit=True)

        worker = EditWorker(work, self._export_token)
        worker.signals.done.connect(lambda res, err, tok, d=dest: self._on_export_done(res, err, tok, d))
        self._pool.start(worker)

    def _on_export_done(self, result, err: str, token: int, dest: Path) -> None:
        if self._closed or token != self._export_token:
            return
        self._busy = False
        self._sync_controls()
        if err or result is None:
            from app.core import export

            self.request_estimate()  # satır yeniden hesaplanır (sınıra inilemiyorsa bunu söyler)
            if (err or "").strip() == getattr(export, "LIMIT_ERROR", None):
                # Boyut sınırı tutturulamadı: hiçbir şey yazılmadı.
                MessageBox.warning(self, self._t("export_title"), self._t("export_limit_unreachable"))
            else:
                MessageBox.warning(self, self._t("error"), self._t("export_fail").format(self._error_text(err or "?")))
            return
        self._save_settings(Path(getattr(result, "path", None) or dest).parent)
        self.exported.emit(result)
        self.accept()

    # ------------------------------------------------------------------ kapanış
    def reject(self) -> None:
        if self._busy:
            return  # dosya yazılırken pencere kapanmaz (yarım dosya / sessiz sonuç olmasın)
        super().reject()

    def done(self, code: int) -> None:
        self._closed = True
        self._timer.stop()
        self._cache = {}  # çözülmüş görüntü bırakılır (süren iş kendi başvurusunu tutar)
        super().done(code)
