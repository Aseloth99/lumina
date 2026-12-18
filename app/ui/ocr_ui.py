"""Görüntüdeki yazıyı kopyalama ("Metni Kopyala", T): Windows'un yerleşik OCR motoru (app/core/ocr.py) ile.

Akış: tuvalde gösterilen görüntü (renk profili ve EXIF yönü uygulanmış hâli; görünümde döndürüldüyse döndürülmüş
olarak) arka planda tanınır; bulunan yazı panoya kopyalanır ve kısa bilgi kapsülünde "Göster" ile, düzeltip yeniden
kopyalanabilecek bir pencerede açılır. Tanıma sürerken başka dosyaya geçilirse sonuç atılır; pencere kapanırken süren
tanıma iptal edilir. Yazı tanıma dosyaya hiçbir şey yazmaz.
"""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QTransform
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from app.core import ocr
from app.core.matcher import VIDEO_EXTS
from app.resources import theme as theme_mod
from app.ui.chrome_dialog import ChromeDialog
from app.ui.message_box import current_palette

# Tanınan yazının kapsülde görünen kısa önizlemesi (karakter); tamamı "Göster" ile açılan pencerededir.
PREVIEW_CHARS = 48


class _OcrSignals(QObject):
    done = pyqtSignal(int, object)  # iş no, OcrResult
    failed = pyqtSignal(int, str)  # iş no, OcrError.code (ya da "failed")


class OcrJob(QRunnable):
    """Tanıma işi (iş parçacığında). Görüntü ARGB32_Premultiplied/RGB32 değilse ya da döndürülecekse burada çevrilir:
    büyük fotoğrafta bu dönüşümler GUI iş parçacığında onlarca ms sürerdi."""

    def __init__(self, job_id: int, image: QImage, rotation: int, cancel: threading.Event, signals: _OcrSignals,
                 ui_language: str | None = None) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.job_id = job_id
        self.image: QImage | None = image
        self.rotation = int(rotation) % 360
        self.cancel = cancel
        self.signals = signals
        self.ui_language = ui_language

    def _language(self) -> str | None:
        """Arayüz dili kurulu bir OCR diliyse o ("tr" -> "tr", "en" -> "en-US"); değilse None = kullanıcının Windows
        dilleri (motor kendisi düşer). İş parçacığında sorulur: dil listesi bir WinRT çağrısıdır."""
        if not self.ui_language:
            return None
        try:
            return ocr.pick_language([self.ui_language])
        except Exception:  # noqa: BLE001 — dil seçimi tanımayı engellemez
            return None

    def run(self) -> None:
        try:
            img = self.image
            # Motor B,G,R,A baytlarını önceden çarpılmış alfa sayar: düz ARGB32 de dönüştürülür.
            if img.format() not in (QImage.Format.Format_ARGB32_Premultiplied, QImage.Format.Format_RGB32):
                img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            if self.rotation:
                img = img.transformed(QTransform().rotate(self.rotation), Qt.TransformationMode.FastTransformation)
                if img.format() not in (QImage.Format.Format_ARGB32_Premultiplied, QImage.Format.Format_RGB32):
                    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            if self.cancel.is_set():
                raise ocr.OcrError("cancelled")
            bits = img.constBits()
            bits.setsize(img.sizeInBytes())
            data = bytes(bits)
            width, height, stride = img.width(), img.height(), img.bytesPerLine()
            del bits, img
            self.image = None  # piksellerin kopyası alındı: tuvalin görüntüsü (24 MP'de ~96 MB) tutulmaz
            result = ocr.recognize_bgra(
                data, width, height, stride=stride, language=self._language(), cancel=self.cancel,
            )
        except ocr.OcrError as exc:
            self._emit_failed(exc.code)
            return
        except Exception:  # noqa: BLE001 — iş parçacığındaki hata uygulamayı düşürmesin; kullanıcıya "okunamadı"
            self._emit_failed("failed")
            return
        try:
            self.signals.done.emit(self.job_id, result)
        except RuntimeError:  # pencere bu arada silindi
            pass

    def _emit_failed(self, code: str) -> None:
        try:
            self.signals.failed.emit(self.job_id, code)
        except RuntimeError:
            pass


class OcrTextDialog(ChromeDialog):
    """Tanınan yazı: düzeltilebilir metin kutusu, Kopyala (seçim varsa seçimi, yoksa tümünü) ve Kapat."""

    def __init__(self, parent, text: str, t) -> None:
        super().__init__(parent)
        self._t = t
        self.setWindowTitle(t("ocr_title"))
        root = QVBoxLayout(self.body_host)
        root.setContentsMargins(18, 14, 18, 16)
        root.setSpacing(10)
        self.lbl_hint = QLabel(t("ocr_hint"), self.body_host)
        self.lbl_hint.setObjectName("ocrHint")
        self.lbl_hint.setWordWrap(True)
        root.addWidget(self.lbl_hint)
        self.text = QPlainTextEdit(self.body_host)
        self.text.setObjectName("ocrText")
        self.text.setPlainText(text)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.text.setMinimumSize(460, 200)
        root.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.btn_close = QPushButton(t("ocr_close"), self.body_host)
        self.btn_close.setProperty("class", "secondary")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setMinimumSize(96, 36)
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.accept)
        buttons.addWidget(self.btn_close)
        self.btn_copy = QPushButton(t("ocr_copy"), self.body_host)
        self.btn_copy.setProperty("class", "primary")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.setMinimumSize(120, 36)
        self.btn_copy.setDefault(True)
        self.btn_copy.clicked.connect(self.copy_text)
        buttons.addWidget(self.btn_copy)
        root.addLayout(buttons)
        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.setInterval(1500)
        self._copied_timer.timeout.connect(self._reset_copy_label)
        self._style_text()
        self.resize(580, 420)

    def _style_text(self) -> None:
        # Düğmeler ve etiketler Dışa Aktar penceresindeki gibi uygulamanın temasından (birincil = vurgu rengi).
        parent = self.parent()
        try:
            resolve = getattr(parent, "_resolved_theme", None)
            theme = resolve() if callable(resolve) else "dark"
        except Exception:  # noqa: BLE001
            theme = "dark"
        theme = theme if theme in ("dark", "light") else "dark"
        self.body_host.setStyleSheet(theme_mod.dialog_stylesheet(theme, getattr(parent, "accent", None)))
        p = current_palette()
        self.text.setStyleSheet(
            f"QPlainTextEdit#ocrText {{ background-color: {p['sunken']}; color: {p['text']};"
            f" border: 1px solid {p['edge']}; border-radius: 8px; padding: 6px 8px; font-size: 10pt;"
            f" selection-background-color: {p['accent']}; selection-color: {p['on_accent_hi']}; }}"
            f" QPlainTextEdit#ocrText:focus {{ border: 1px solid {p['accent']}; }}"
        )
        self.lbl_hint.setStyleSheet(f"QLabel#ocrHint {{ color: {p['muted']}; font-size: 9pt; }}")

    def _palette_refreshed(self) -> None:
        super()._palette_refreshed()
        self._style_text()

    def selected_or_all(self) -> str:
        cursor = self.text.textCursor()
        chosen = cursor.selectedText().replace(" ", "\n") if cursor.hasSelection() else ""
        return chosen or self.text.toPlainText()

    def copy_text(self) -> None:
        text = self.selected_or_all()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.btn_copy.setText(self._t("ocr_copied_button"))
        self._copied_timer.start()

    def _reset_copy_label(self) -> None:
        self.btn_copy.setText(self._t("ocr_copy"))


def preview_text(text: str, limit: int = PREVIEW_CHARS) -> str:
    """Kapsül için tek satırlık kısa önizleme: satırlar birleştirilir, uzunsa "…" ile kesilir."""
    flat = " ".join(part.strip() for part in text.splitlines() if part.strip())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


class OcrMixin:
    """MainWindow'a "Metni Kopyala" (T). Durum: `_ocr_job_id` (son başlatılan iş), `_ocr_busy`, `_ocr_cancel_event`,
    `_ocr_path` (işin dosyası), `_ocr_dialog`."""

    _ocr_job_id = 0
    _ocr_busy = False
    _ocr_cancel_event: threading.Event | None = None
    _ocr_path: Path | None = None
    _ocr_canvas_key: int | None = None  # işin başladığı andaki tuval görüntüsü (QPixmap.cacheKey)
    _ocr_dialog: OcrTextDialog | None = None
    _ocr_signals: _OcrSignals | None = None

    def _ocr_offered(self) -> bool:
        """Menüde görünür mü: bu Windows'ta OCR var ve gösterilen bir fotoğraf (video değil) tuvalde duruyor."""
        path = self.current_file()
        if path is None or path.suffix.lower() in VIDEO_EXTS or self._gallery_on:
            return False
        if self.stage.stack.currentWidget() is not self.canvas or self.canvas.pixmap_item.pixmap().isNull():
            return False
        if not self._canvas_shows(path):
            return False
        return ocr.supported()

    def copy_text_from_image(self) -> None:
        path = self.current_file()
        if path is None or path.suffix.lower() in VIDEO_EXTS or self._gallery_on:
            return
        if self._ocr_busy and self._ocr_path == path:
            return  # aynı dosyada zaten tanınıyor
        if self._edit_blocks_canvas_use():
            return
        if self.stage.stack.currentWidget() is not self.canvas or not self._canvas_shows(path):
            return  # video / Canlı Fotoğraf oynuyor ya da fotoğraf henüz yüklenmedi
        if not ocr.supported():
            self._flash(self.t("ocr_unavailable"))
            return
        if self._full_image_missing():
            return
        pix = self.canvas.pixmap_item.pixmap()
        if pix.isNull():
            return
        self._ocr_cancel()
        if self._ocr_signals is None:
            self._ocr_signals = _OcrSignals(self)
            self._ocr_signals.done.connect(self._on_ocr_done)
            self._ocr_signals.failed.connect(self._on_ocr_failed)
        self._ocr_job_id += 1
        self._ocr_busy = True
        self._ocr_path = path
        self._ocr_cancel_event = threading.Event()
        self._ocr_canvas_key = pix.cacheKey()
        rotation = int(getattr(self.canvas, "_rotation", 0) or 0)
        job = OcrJob(self._ocr_job_id, pix.toImage(), rotation, self._ocr_cancel_event, self._ocr_signals,
                     getattr(self, "lang", None))
        self._flash(self.t("ocr_busy"), msec=30_000)
        self.pool.start(job)

    def _ocr_cancel(self) -> None:
        """Süren tanımayı bırak (sonucu da atılır, "okunuyor" kapsülü kalkar): yeni tanıma, başka dosyaya geçiş
        (display_current), düzenleme oturumunun bitmesi, pencere kapanışı."""
        if self._ocr_cancel_event is not None:
            self._ocr_cancel_event.set()
            self._ocr_hide_busy()
        self._ocr_cancel_event = None
        self._ocr_busy = False

    def _ocr_result_current(self, job_id: int) -> bool:
        if job_id != self._ocr_job_id or not self._ocr_busy:
            return False
        self._ocr_busy = False
        self._ocr_cancel_event = None
        # Tanıma sürerken başka dosyaya geçildiyse ya da tuvaldeki görüntü değiştiyse (aynı dosya yeniden çizildi,
        # düzenleme önizlemesi) sonuç gösterilen görüntünün değil: sessizce atılır.
        if (
            self._ocr_path is not None
            and self.current_file() == self._ocr_path
            and self.canvas.pixmap_item.pixmap().cacheKey() == self._ocr_canvas_key
        ):
            return True
        self._ocr_hide_busy()
        return False

    def _ocr_hide_busy(self) -> None:
        """"Yazı okunuyor…" kapsülü hâlâ görünüyorsa kaldır (başka bir bilgi gösteriliyorsa ona dokunma)."""
        toast = getattr(self, "_toast", None)
        if toast is not None and toast.is_visible() and toast.text() == self.t("ocr_busy"):
            toast.hide()

    def _on_ocr_done(self, job_id: int, result) -> None:
        if not self._ocr_result_current(job_id):
            return
        text = (getattr(result, "text", "") or "").strip()
        if not text:
            self._flash(self.t("ocr_none"), msec=2600)
            return
        QApplication.clipboard().setText(text)
        lines = len([line for line in text.splitlines() if line.strip()])
        key = "ocr_copied_one" if lines == 1 else "ocr_copied"
        message = self.t(key).format(n=lines, text=preview_text(text))
        self._flash(message, self.t("ocr_show"), lambda t=text: self._show_ocr_text(t), msec=6000)

    def _on_ocr_failed(self, job_id: int, code: str) -> None:
        if not self._ocr_result_current(job_id):
            return
        if code == "cancelled":
            self._ocr_hide_busy()
            return
        key = {
            "unsupported": "ocr_unavailable",
            "no_language": "ocr_no_language",
            "too_small": "ocr_too_small",
        }.get(code, "ocr_failed")
        self._flash(self.t(key), msec=3600)

    def _show_ocr_text(self, text: str) -> None:
        old = self._ocr_dialog
        if old is not None:
            old.close()
            old.deleteLater()
        dialog = OcrTextDialog(self, text, self.t)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.finished.connect(self._on_ocr_dialog_finished)
        self._ocr_dialog = dialog
        dialog.open()

    def _on_ocr_dialog_finished(self, *_args) -> None:
        self._ocr_dialog = None
