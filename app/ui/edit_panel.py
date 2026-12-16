"""Sağ düzenleme çekmecesi (1.2): ışık, renk, ayrıntı ve geometri ayarları.

Ayrıntılar paneliyle aynı yuvada, aynı görünümde (cam / düz zemin, kartlar, 12 px / 600 bölüm başlıkları, kapat
düğmesi) durur. Panel yalnızca GÖRÜNÜMDÜR: değerleri tutar ve sinyal yayar; önizleme, oturum ve kaydetme mantığı
`app/ui/edit_session.py` içindedir (ana pencereye katılan mixin).
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPalette, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.ui.icons import close_glyph_icon, rotate_icon

# (alan, bölüm, en az, en çok, adım ölçeği): kaydırıcı tam sayı tutar; değer = tam sayı * ölçek.
FIELDS: tuple[tuple[str, str, float, float, float], ...] = (
    ("exposure", "light", -100, 100, 1),
    ("contrast", "light", -100, 100, 1),
    ("highlights", "light", -100, 100, 1),
    ("shadows", "light", -100, 100, 1),
    ("saturation", "colour", -100, 100, 1),
    ("temperature", "colour", -100, 100, 1),
    ("sharpness", "detail", 0, 100, 1),
    ("straighten", "geometry", -15.0, 15.0, 0.1),
)
SECTIONS = ("light", "colour", "detail", "geometry")
MINUS = "−"  # gerçek eksi işareti: artı ile aynı genişlikte, değerler alt alta hizalı durur

_NAV_KEYS = frozenset(
    {
        Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
        Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End,
    }
)


def format_value(value: float, scale: float, lang: str | None = None) -> str:
    """İşaretli değer metni: "+12", "−3", "0"; açıda bir ondalık ve derece ("−3,5°" / "-3.5°" değil "−3.5°")."""
    if scale >= 1:
        n = int(round(value))
        if n == 0:
            return "0"
        return f"+{n}" if n > 0 else f"{MINUS}{abs(n)}"
    if abs(value) < scale / 2:
        return "0°"
    text = f"{abs(value):.1f}"
    if (lang or "").lower().startswith("tr"):
        text = text.replace(".", ",")
    return f"{'+' if value > 0 else MINUS}{text}°"


class AdjustSlider(QSlider):
    """Yatay ayar kaydırıcısı: kendi çizimi (ince ray, sıfırdan tutamağa vurgu dolgusu, dolu tutamaç).

    * Raya tıklamak tutamacı oraya getirir (QSlider sayfa adımı atlardı); sıfırın yakınında sıfıra yapışır.
    * Çift tık `reset_requested` yayar. Tekerlek değeri DEĞİŞTİRMEZ (panel kaydırılırken ayar bozulmasın).
    * Ok tuşları odaktayken değeri değiştirir: ana pencerenin ← / → kısayolları (gezinme) araya girmesin diye
      ShortcutOverride kabul edilir.
    """

    reset_requested = pyqtSignal()
    HANDLE_R = 7.0
    SNAP_PX = 3.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setFixedHeight(22)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._track = QColor("#a3a3a3")
        self._fill = QColor("#22d3ee")
        self._handle = QColor("#e8e8e8")

    def set_colors(self, track: str, fill: str, handle: str) -> None:
        self._track, self._fill, self._handle = QColor(track), QColor(fill), QColor(handle)
        self.update()

    def colors(self) -> tuple[str, str, str]:
        return self._track.name(), self._fill.name(), self._handle.name()

    # -- geometri
    def _span(self) -> tuple[float, float]:
        pad = self.HANDLE_R + 2.0
        return pad, max(pad + 1.0, self.width() - pad)

    def _x_for(self, value: int) -> float:
        lo, hi = self._span()
        rng = self.maximum() - self.minimum()
        if rng <= 0:
            return lo
        return lo + (value - self.minimum()) / rng * (hi - lo)

    def _value_at(self, x: float) -> int:
        lo, hi = self._span()
        if self.minimum() <= 0 <= self.maximum() and abs(x - self._x_for(0)) <= self.SNAP_PX:
            return 0
        ratio = (min(max(x, lo), hi) - lo) / (hi - lo)
        return int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))

    # -- fare / tuş
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.setSliderDown(True)
        self.setValue(self._value_at(event.position().x()))
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self.isSliderDown():
            self.setValue(self._value_at(event.position().x()))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.isSliderDown():
            self.setSliderDown(False)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(False)
            self.reset_requested.emit()
            event.accept()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()  # kaydırma alanı kaydırır

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in _NAV_KEYS and not (
            event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ):
            event.accept()
            return True
        return super().event(event)

    # -- çizim
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        lo, hi = self._span()
        cy = self.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(lo, cy - 1.5, hi - lo, 3.0), 1.5, 1.5)
        x = self._x_for(self.value())
        origin = self._x_for(0) if self.minimum() <= 0 <= self.maximum() else lo
        if abs(x - origin) > 0.5:
            p.setBrush(self._fill)
            p.drawRoundedRect(QRectF(min(x, origin), cy - 2.0, abs(x - origin), 4.0), 2.0, 2.0)
        if self.minimum() < 0 < self.maximum():
            # sıfır çentiği: iki yönlü ayarda başlangıç noktası görünür kalır
            p.setBrush(self._track)
            p.drawRoundedRect(QRectF(origin - 1.0, cy - 4.5, 2.0, 9.0), 1.0, 1.0)
        if self.hasFocus() and self.isEnabled():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(self._fill, 1.6))
            p.drawEllipse(QPointF(x, cy), self.HANDLE_R + 2.2, self.HANDLE_R + 2.2)
            p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._handle)
        p.drawEllipse(QPointF(x, cy), self.HANDLE_R, self.HANDLE_R)
        p.end()


class SliderRow(QWidget):
    """Tek ayar satırı: solda ad, sağda işaretli değer, altında kaydırıcı. Çift tık (ad, değer ya da kaydırıcı) o ayarı
    sıfırlar; sıfırdan farklı değer vurgu renginde ve kalın yazılır."""

    changed = pyqtSignal(str, float)  # alan, değer (kullanıcı değiştirdi ya da sıfırladı)

    def __init__(self, key: str, minimum: float, maximum: float, scale: float = 1.0, parent: QWidget | None = None):
        super().__init__(parent)
        self.key = key
        self.scale = float(scale)
        self.lang: str | None = None
        self._colors = {"label": "#e8e8e8", "value": "#a3a3a3", "value_active": "#22d3ee"}
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)  # sıkı satır: sekiz ayar + düğmeler varsayılan pencere yüksekliğine sığsın
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.label = QLabel()
        self.label.setObjectName("editRowLabel")
        top.addWidget(self.label, 1)
        self.value_label = QLabel("0")
        self.value_label.setObjectName("editRowValue")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value_label.setMinimumWidth(46)
        top.addWidget(self.value_label, 0)
        lay.addLayout(top)
        self.slider = AdjustSlider(self)
        self.slider.setRange(int(round(minimum / self.scale)), int(round(maximum / self.scale)))
        self.slider.setSingleStep(1)
        self.slider.setPageStep(10)
        self.slider.setValue(0)
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.reset_requested.connect(self.reset)
        lay.addWidget(self.slider)
        self._refresh()

    # -- değer
    def value(self) -> float:
        v = self.slider.value() * self.scale
        return round(v, 1) if self.scale < 1 else float(int(v))

    def set_value(self, value: float, notify: bool = False) -> None:
        """Değeri kur (sınıra sıkıştırılır). `notify=False`: `changed` yayılmaz (oturum kendi değerini yazıyor)."""
        target = int(round(float(value) / self.scale))
        target = max(self.slider.minimum(), min(self.slider.maximum(), target))
        if target == self.slider.value():
            self._refresh()
            return
        blocked = self.slider.blockSignals(not notify)
        try:
            self.slider.setValue(target)
        finally:
            self.slider.blockSignals(blocked)
        self._refresh()

    def reset(self) -> None:
        if self.slider.value() != 0 and self.slider.minimum() <= 0 <= self.slider.maximum():
            self.slider.setValue(0)

    def is_zero(self) -> bool:
        return self.slider.value() == 0

    def _on_slider(self, _value: int) -> None:
        self._refresh()
        self.changed.emit(self.key, self.value())

    # -- görünüm
    def set_text(self, text: str, tip: str = "") -> None:
        self.label.setText(text)
        self.slider.setAccessibleName(text)
        self.label.setToolTip(tip)
        self.slider.setToolTip(tip)

    def set_colors(self, label: str, value: str, value_active: str, track: str, handle: str) -> None:
        self._colors = {"label": label, "value": value, "value_active": value_active}
        self.slider.set_colors(track, value_active, handle)
        self.label.setStyleSheet(f"font-size: 12px; color: {label}; background: transparent; border: none;")
        self._refresh()

    def value_color(self) -> str:
        return self._colors["value" if self.is_zero() else "value_active"]

    def _refresh(self) -> None:
        self.value_label.setText(format_value(self.value(), self.scale, self.lang))
        weight = 500 if self.is_zero() else 700
        self.value_label.setStyleSheet(
            f"font-size: 12px; font-weight: {weight}; color: {self.value_color()}; background: transparent; border: none;"
        )

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


_ACTIVATE_KEYS = frozenset({Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter})


class _PanelButton(QPushButton):
    """Panel düğmesi: klavyeyle erişilir.

    KLAVYE KURALI (panel odaktayken):
    * Tab / Shift+Tab panelin denetimleri arasında sırayla gezer (`EditPanel.focus_target`); sıranın sonunda odak
      görüntüleyiciye (tuvale) döner. Fareyle tıklamak düğmeye odak VERMEZ (TabFocus): tıklayan kullanıcı için
      görüntüleyicinin tuşları olduğu gibi kalır.
    * Odaktaki DÜĞME yalnızca Boşluk ve Enter'ı tutar (düğmeyi çalıştırır; "Önce" basılı tutuldukça etkindir).
    * Odaktaki KAYDIRICI yalnızca ok, PgUp/PgDn ve Home/End tuşlarını tutar (değeri değiştirir).
    * Geri kalan her tuş pencerenindir: Esc (kırpmayı / paneli kapatır), E, O, R, L, Ctrl+S, Delete… ve düğme
      odaktayken ok tuşları (gezinme) her zamanki işini yapar.
    * Kırpma çerçevesi açıkken Enter HİÇBİR düğmeyi çalıştırmaz (`enter_yields`): odak nerede olursa olsun Enter
      kırpmayı uygular, Esc iptal eder; bir tuş iki iş yapmaz.
    Tutulan tuşlar için ShortcutOverride kabul edilir; yoksa pencere kısayolu (Boşluk: oynat, oklar: gezin) öne geçerdi.
    """

    enter_yields = False  # True: Enter bu düğmeyi çalıştırmaz, pencereye bırakılır (kırpma çerçevesi açıkken)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ring = QColor("#22d3ee")

    def set_focus_ring(self, color: str) -> None:
        self._ring = QColor(color)
        self.update()

    def _is_enter(self, event) -> bool:
        return event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._plain(event)

    @staticmethod
    def _plain(event) -> bool:
        return not (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in _ACTIVATE_KEYS and self._plain(event):
            if not (self.enter_yields and self._is_enter(event)):
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._is_enter(event):
            if self.enter_yields:
                event.ignore()  # kırpma çerçevesi açık: Enter kırpmayı uygular (pencere), düğme çalışmaz
                return
            if not event.isAutoRepeat():
                self._enter_pressed()
            event.accept()
            return
        if event.key() != Qt.Key.Key_Space:
            event.ignore()  # oklar dahil her şey pencereye (QAbstractButton okla odağı gezdirirdi)
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if self._is_enter(event):
            if self.enter_yields:
                event.ignore()
                return
            if not event.isAutoRepeat():
                self._enter_released()
            event.accept()
            return
        if event.key() != Qt.Key.Key_Space:
            event.ignore()
            return
        super().keyReleaseEvent(event)

    def _enter_pressed(self) -> None:
        self.click()

    def _enter_released(self) -> None:
        pass

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.hasFocus() and self.isEnabled():
            # Odak yalnızca Tab ile gelir: halka her zaman klavye odağını gösterir.
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(self._ring, 1.6))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0)
            p.end()

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()


class _HoldButton(_PanelButton):
    """Basılı tutulan düğme ("Önce"): basınca `held(True)`, bırakınca / imleç yakalaması ya da odak kaybolunca
    `held(False)`. Klavyede Boşluk ya da Enter basılı tutuldukça etkindir."""

    held = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._held = False
        self.pressed.connect(self._on_pressed)
        self.released.connect(self._on_released)

    def _enter_pressed(self) -> None:
        self.setDown(True)
        self._on_pressed()

    def _enter_released(self) -> None:
        self.setDown(False)
        self._on_released()

    def force_release(self) -> None:
        """Bırakma olayı gelmeyecekse (menü / kipli pencere araya girdi) düğmeyi bırakılmış say."""
        if self._held or self.isDown():
            self.setDown(False)
            self._on_released()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        if self._held:  # tuş basılıyken odak gitti: bırakma olayı gelmez
            self.setDown(False)
            self._on_released()
        super().focusOutEvent(event)

    def _on_pressed(self) -> None:
        if not self._held:
            self._held = True
            self.held.emit(True)

    def _on_released(self) -> None:
        if self._held:
            self._held = False
            self.held.emit(False)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._on_released()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self._on_released()


class EditPanel(QFrame):
    closed = pyqtSignal()
    value_changed = pyqtSignal(str, float)  # kaydırıcı: alan, değer
    auto_requested = pyqtSignal()
    before_held = pyqtSignal(bool)
    crop_requested = pyqtSignal()
    markup_requested = pyqtSignal()  # İşaretle: panel kapanır, işaretleme özgün dosyada açılır
    rotate_requested = pyqtSignal(int)  # saat yönünde derece (+90 / -90)
    save_copy_requested = pyqtSignal()
    overwrite_requested = pyqtSignal()
    reset_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("editPanel")
        self.setFixedWidth(320)  # Ayrıntılar paneliyle aynı yuva, aynı genişlik
        self.setAutoFillBackground(True)
        self._dark = True
        self._glass = False
        self._texts: dict[str, str] = {}
        self._lang: str | None = None
        self._overwrite_reason = ""
        self._state = {"can_save": False, "dirty": False, "overwrite_ok": True, "busy": False, "crop": False}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 10, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("detailsTitle")
        self.title.setStyleSheet("font-size: 16px; font-weight: 600;")
        header.addWidget(self.title, 1)
        # Otomatik | Önce (basılı tut): başlığın yanında, kartlara yer kalsın
        self.btn_auto = self._text_button()
        self.btn_auto.clicked.connect(self.auto_requested)
        header.addWidget(self.btn_auto, 0)
        self.btn_before = self._text_button(_HoldButton)
        self.btn_before.held.connect(self.before_held)
        header.addWidget(self.btn_before, 0)
        self.btn_close = _PanelButton()
        self.btn_close.setObjectName("detailsClose")  # Ayrıntılar'ın kapat düğmesiyle aynı kural (kırmızı üzerine gelme)
        self.btn_close.setProperty("role", "sys")
        self.btn_close.setFixedSize(30, 30)
        self.btn_close.setIconSize(QSize(14, 14))
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.closed)  # sinyalden sinyale (bağlı .emit çökertebilir)
        header.addWidget(self.btn_close, 0)
        layout.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("editScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # odak yalnızca denetimlerde durur
        self.body = QWidget()
        self.body.setObjectName("editBody")
        self.body.setAutoFillBackground(False)
        self.cards_layout = QVBoxLayout(self.body)
        self.cards_layout.setContentsMargins(0, 0, 6, 0)
        self.cards_layout.setSpacing(8)

        self.rows: dict[str, SliderRow] = {}
        self.cards: dict[str, QFrame] = {}
        self.section_titles: dict[str, QLabel] = {}
        self._seps: list[QFrame] = []
        for section in SECTIONS:
            card = QFrame()
            card.setObjectName("detailsCard")
            card_lay = QVBoxLayout(card)
            card_lay.setContentsMargins(12, 8, 12, 9)
            card_lay.setSpacing(4)
            sec_title = QLabel()
            sec_title.setObjectName("detailsSection")
            card_lay.addWidget(sec_title)
            sep = QFrame()
            sep.setObjectName("detailsSep")
            sep.setFixedHeight(1)
            card_lay.addWidget(sep)
            card_lay.addSpacing(2)
            self._seps.append(sep)
            for key, sec, lo, hi, scale in FIELDS:
                if sec != section:
                    continue
                row = SliderRow(key, lo, hi, scale, card)
                row.changed.connect(self.value_changed)
                self.rows[key] = row
                card_lay.addWidget(row)
            if section == "geometry":
                card_lay.addSpacing(4)
                geo = QHBoxLayout()
                geo.setContentsMargins(0, 0, 0, 0)
                geo.setSpacing(8)
                self.btn_crop = self._text_button()
                self.btn_crop.clicked.connect(self.crop_requested)
                geo.addWidget(self.btn_crop, 1)
                self.btn_markup = self._text_button()
                self.btn_markup.setObjectName("editMarkup")
                self.btn_markup.clicked.connect(self.markup_requested)
                geo.addWidget(self.btn_markup, 1)
                self.btn_rot_left = self._icon_button()
                self.btn_rot_left.clicked.connect(self._emit_rotate_left)
                geo.addWidget(self.btn_rot_left, 0)
                self.btn_rot_right = self._icon_button()
                self.btn_rot_right.clicked.connect(self._emit_rotate_right)
                geo.addWidget(self.btn_rot_right, 0)
                card_lay.addLayout(geo)
            self.cards[section] = card
            self.section_titles[section] = sec_title
            self.cards_layout.addWidget(card)
        self.cards_layout.addStretch()
        self.scroll.setWidget(self.body)
        layout.addWidget(self.scroll, 1)

        # Alt eylem satırları: kaydırılmaz, her zaman görünür.
        actions = QVBoxLayout()
        actions.setContentsMargins(0, 0, 6, 0)
        actions.setSpacing(8)
        self.btn_save_copy = self._text_button()
        self.btn_save_copy.setObjectName("editSaveCopy")
        self.btn_save_copy.clicked.connect(self.save_copy_requested)
        actions.addWidget(self.btn_save_copy)
        second = QHBoxLayout()
        second.setContentsMargins(0, 0, 0, 0)
        second.setSpacing(8)
        self.btn_overwrite = self._text_button()
        self.btn_overwrite.setObjectName("editOverwrite")
        self.btn_overwrite.clicked.connect(self.overwrite_requested)
        second.addWidget(self.btn_overwrite, 1)
        self.btn_reset = self._text_button()
        self.btn_reset.setObjectName("editReset")
        self.btn_reset.clicked.connect(self.reset_requested)
        second.addWidget(self.btn_reset, 1)
        actions.addLayout(second)
        layout.addLayout(actions)

        # Tab sırası: üstten alta, soldan sağa (bkz. `_PanelButton` klavye kuralı).
        self._focus_order: list[QWidget] = [
            self.btn_auto, self.btn_before, *(self.rows[key].slider for key, *_ in FIELDS),
            self.btn_crop, self.btn_markup, self.btn_rot_left, self.btn_rot_right,
            self.btn_save_copy, self.btn_overwrite, self.btn_reset, self.btn_close,
        ]
        for first, second in zip(self._focus_order, self._focus_order[1:]):
            QWidget.setTabOrder(first, second)

        self._apply_state()
        self.hide()

    def release_before(self) -> None:
        self.btn_before.force_release()

    # ------------------------------------------------------------------ klavye odağı
    def focus_order(self) -> list[QWidget]:
        return list(self._focus_order)

    def focus_target(self, current: QWidget | None, forward: bool = True) -> QWidget | None:
        """Tab (`forward`) / Shift+Tab için sıradaki kullanılabilir denetim. `current` panelde değilse ilk (ya da son)
        denetim; sıranın sonuna gelindiyse None (odak görüntüleyiciye döner)."""

        def usable(widget: QWidget) -> bool:
            return widget.isEnabled() and widget.isVisibleTo(self)

        order = self._focus_order
        if current in order:
            step = 1 if forward else -1
            index = order.index(current) + step
            while 0 <= index < len(order):
                if usable(order[index]):
                    return order[index]
                index += step
            return None
        return next((widget for widget in (order if forward else reversed(order)) if usable(widget)), None)

    def focus_control(self, widget: QWidget, forward: bool = True) -> None:
        widget.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
        if self.body.isAncestorOf(widget):
            self.scroll.ensureWidgetVisible(widget, 0, 24)  # kaydırılmış karttaki denetim görünür olsun

    # ------------------------------------------------------------------ kurulum yardımcıları
    @staticmethod
    def _text_button(cls=_PanelButton) -> QPushButton:
        """Metin düğmesi: uygulamanın araç düğmesi kuralı (12 px, 6 px köşe; cam görünümünde kabartma)."""
        btn = cls()
        btn.setProperty("role", "nav")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        btn.setAutoDefault(False)
        return btn

    @staticmethod
    def _icon_button() -> QPushButton:
        btn = _PanelButton()
        btn.setProperty("role", "icon")
        btn.setIconSize(QSize(20, 20))
        btn.setFixedSize(36, 30)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        btn.setAutoDefault(False)
        return btn

    def _emit_rotate_left(self) -> None:
        self.rotate_requested.emit(-90)

    def _emit_rotate_right(self) -> None:
        self.rotate_requested.emit(90)

    # ------------------------------------------------------------------ değerler
    def values(self) -> dict[str, float]:
        return {key: row.value() for key, row in self.rows.items()}

    def set_values(self, values: dict[str, float]) -> None:
        """Kaydırıcıları oturumun değerlerine getirir; `value_changed` yayılmaz."""
        for key, row in self.rows.items():
            if key in values:
                row.set_value(values[key])

    def set_ranges(self, ranges: dict[str, tuple[float, float]]) -> None:
        """Çekirdeğin sınırları (`adjust.RANGES`): kaydırıcı aralıkları onlara uyar."""
        for key, (lo, hi) in ranges.items():
            row = self.rows.get(key)
            if row is not None:
                row.slider.setRange(int(round(lo / row.scale)), int(round(hi / row.scale)))

    # ------------------------------------------------------------------ durum
    def set_state(self, *, can_save: bool | None = None, dirty: bool | None = None, overwrite_ok: bool | None = None,
                  overwrite_reason: str | None = None, busy: bool | None = None, crop: bool | None = None) -> None:
        for name, val in (("can_save", can_save), ("dirty", dirty), ("overwrite_ok", overwrite_ok), ("busy", busy),
                          ("crop", crop)):
            if val is not None:
                self._state[name] = bool(val)
        if overwrite_reason is not None:
            self._overwrite_reason = overwrite_reason
        self._apply_state()

    def state(self) -> dict[str, bool]:
        return dict(self._state)

    def _apply_state(self) -> None:
        s = self._state
        idle = not s["busy"]
        self._set_primary(idle and s["can_save"])
        self.btn_overwrite.setEnabled(idle and s["can_save"] and s["overwrite_ok"])
        self.btn_reset.setEnabled(idle and s["dirty"])
        self.btn_auto.setEnabled(idle)
        self.btn_before.setEnabled(idle)
        self.btn_crop.setEnabled(idle and not s["crop"])
        self.btn_markup.setEnabled(idle and not s["crop"])
        self.btn_rot_left.setEnabled(idle and not s["crop"])
        self.btn_rot_right.setEnabled(idle and not s["crop"])
        for row in self.rows.values():
            row.slider.setEnabled(idle)
        for widget in self._focus_order:
            if isinstance(widget, _PanelButton):
                widget.enter_yields = s["crop"]
        self._refresh_overwrite_tip()

    def _set_primary(self, enabled: bool) -> None:
        """Birincil düğme: etkinken vurgu dolgulu (`active`), devre dışıyken sıradan sönük düğme. `active` özelliği
        açık kalsaydı stil sayfasında dolgu kuralı `:disabled` kuralını ezer, düğme tıklanabilir görünürdü."""
        btn = self.btn_save_copy
        want = "true" if enabled else "false"
        changed = btn.property("active") != want
        btn.setEnabled(enabled)
        if changed:
            btn.setProperty("active", want)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()

    def _refresh_overwrite_tip(self) -> None:
        if not self._state["overwrite_ok"] and self._overwrite_reason:
            self.btn_overwrite.setToolTip(self._overwrite_reason)
        else:
            self.btn_overwrite.setToolTip(self._texts.get("overwrite_tip", ""))

    # ------------------------------------------------------------------ metinler
    def set_heading(self, text: str) -> None:
        self.title.setText(text)

    def set_texts(self, texts: dict[str, str], lang: str | None = None) -> None:
        """Ana pencere dil değişince verir: bölüm adları (`sec_*`), alan adları, düğmeler ve ipuçları."""
        self._texts = dict(texts)
        self._lang = lang
        g = self._texts.get
        for section, label in self.section_titles.items():
            label.setText(g(f"sec_{section}", section))
        reset_tip = g("row_reset_tip", "")
        for key, row in self.rows.items():
            row.lang = lang
            row.set_text(g(key, key), reset_tip)
            row._refresh()
        self.btn_auto.setText(g("auto", "Auto"))
        self.btn_auto.setToolTip(g("auto_tip", ""))
        self.btn_before.setText(g("before", "Before"))
        self.btn_before.setToolTip(g("before_tip", ""))
        self.btn_crop.setText(g("crop", "Crop"))
        self.btn_markup.setText(g("markup", "Markup"))
        self.btn_markup.setToolTip(g("markup_tip", ""))
        self.btn_rot_left.setToolTip(g("rot_left", ""))
        self.btn_rot_right.setToolTip(g("rot_right", ""))
        self.btn_rot_left.setAccessibleName(g("rot_left", ""))
        self.btn_rot_right.setAccessibleName(g("rot_right", ""))
        self.btn_save_copy.setText(g("save_copy", "Save a Copy"))
        self.btn_save_copy.setToolTip(g("save_copy_tip", ""))
        self.btn_overwrite.setText(g("overwrite", "Overwrite"))
        self.btn_reset.setText(g("reset", "Reset"))
        self.btn_reset.setToolTip(g("reset_tip", ""))
        self.btn_close.setToolTip(g("close", ""))
        self._refresh_overwrite_tip()

    # ------------------------------------------------------------------ görünüm (Ayrıntılar paneliyle aynı)
    def _colors(self) -> dict:
        from app.resources import theme

        return theme.palette("dark" if self._dark else "light", theme.active_accent())

    def color_roles(self) -> dict[str, str]:
        """Paneldeki yazı ve kaydırıcı renkleri (kontrast testleri de buradan okur). Hepsi paletin cam üstünde de
        4,5:1 denetlenmiş renkleridir (theme.GLASS_INKS)."""
        p = self._colors()
        return {
            "label": p["text"],
            "section": p["text"],
            "value": p["text_muted"],
            "value_active": p["accent_text"],
            "track": p["text_muted"],
            "fill": p["accent_text"],
            "handle": p["text"],
        }

    def panel_background(self) -> QColor:
        """Düz (cam kapalı) görünümde panelin zemini."""
        return QColor(32, 32, 32, 235) if self._dark else QColor(245, 245, 245, 240)

    def _card_colors(self) -> tuple[str, str]:
        if self._glass:
            from app.resources import theme

            tokens = theme.glass_tokens("dark" if self._dark else "light", theme.active_accent())
            return tokens["card"], tokens["card_edge"]
        dark = self._dark
        return (
            "rgba(255, 255, 255, 0.04)" if dark else "rgba(0, 0, 0, 0.03)",
            "rgba(255, 255, 255, 0.08)" if dark else "rgba(0, 0, 0, 0.07)",
        )

    def apply_chrome(self, dark: bool) -> None:
        self._dark = dark
        colors = self._colors()
        bg = self.panel_background()
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, bg)
        pal.setColor(QPalette.ColorRole.Base, bg)
        pal.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        pal.setColor(QPalette.ColorRole.WindowText, pal.color(QPalette.ColorRole.Text))
        self.setPalette(pal)
        # Görünüm alanına seçicisiz "background: transparent" VERİLMEZ: alt öğelere (karttaki düğmelere) de iner ve
        # onları düz gösterir. Saydamlık tema kuralından (QScrollArea#editScroll …) ve autoFill kapalı olmasından gelir.
        self.scroll.viewport().setAutoFillBackground(False)
        self.body.setAutoFillBackground(False)
        self._restyle()
        self.update()

    def set_glass_look(self, on: bool) -> None:
        self._glass = bool(on)
        self.setAutoFillBackground(not self._glass)
        self._restyle()
        self.update()

    def _restyle(self) -> None:
        bg, edge = self._card_colors()
        roles = self.color_roles()
        for card in self.cards.values():
            card.setStyleSheet(f"QFrame#detailsCard {{  background: {bg};  border: 1px solid {edge};  border-radius: 8px;}}")
        for sep in self._seps:
            sep.setStyleSheet(f"background: {edge}; border: none;")
        for label in self.section_titles.values():
            label.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {roles['section']}; background: transparent; border: none;"
            )
        for row in self.rows.values():
            row.set_colors(roles["label"], roles["value"], roles["value_active"], roles["track"], roles["handle"])
        for widget in self._focus_order:
            if isinstance(widget, _PanelButton):
                widget.set_focus_ring(roles["fill"])
        ink = QColor(self._colors()["ink"])
        self.btn_rot_left.setIcon(rotate_icon(False, ink))
        self.btn_rot_right.setIcon(rotate_icon(True, ink))

    def set_close_icon(self, color: QColor) -> None:
        self.btn_close.setIcon(close_glyph_icon(color))

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._glass:
            from app.ui.glass import backdrop_for, capsule_path, paint_glass

            backdrop = backdrop_for(self)
            if backdrop is not None and backdrop.enabled:
                painter = QPainter(self)
                rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
                paint_glass(painter, self, capsule_path(rect, 14.0), backdrop)
                painter.end()
        super().paintEvent(event)
