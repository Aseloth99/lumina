"""İşaretle kipi: sahnenin üstünü kaplayan çizim katmanı (`MarkupOverlay`) ve yüzen araç çubuğu (`MarkupToolbar`).

Katman fotoğrafı kendisi oturtur (araç çubuğunun altındaki alana, tuvalin "doldur" kipinden ve yakınlaştırmasından
bağımsız): görüntünün tamamı her zaman görünür. Şekiller görüntü pikseli koordinatlarında tutulur (`app.core.markup`);
widget <-> görüntü eşlemesi her çizimde o anki yerleşimden hesaplanır: pencere boyutu, ekran ölçeği (DPI), büyütme ve
tam ekran değişince çizimler görüntüye yapışık kalır.

Hız: ekrandaki önizleme iki katmandır. (1) Taban: görüntünün ekran (aygıt) pikseline küçültülmüş kopyası, yalnızca
yerleşim değişince yeniden ölçeklenir (çok büyük fotoğraf, açılışta bir kez en çok PREVIEW_EDGE px'e indirilir).
(2) Bileşik: taban + bitmiş şekiller; yeni şekil eklenince tümü değil YALNIZCA o şekil üstüne çizilir (geri al / temizle
/ yerleşim değişimi yeniden kurar). Fare hareketinde yalnızca süren çizgi çizilir ve yalnızca değişen dikdörtgen
yeniden boyanır.

Klavye: katman (ya da içindeki bir denetim) odaktayken her tuş işaretlemenindir: pencerenin kısayolları (gezinme, sil,
döndür, yakınlaştır…) çalışmaz. Yalnızca F11, Alt+F4 ve Ctrl+Q pencereye bırakılır. Araç çubuğu düğmeleri düzenleme
panelinin klavye kuralını izler (`edit_panel._PanelButton`: Tab ile odak, Boşluk / Enter çalıştırır, odak halkası).
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
)
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from app.core import markup
from app.resources import theme as theme_mod
from app.ui.chrome_widgets import polish as _polish
from app.ui.edit_panel import _PanelButton
from app.ui.icons import markup_tool_icon

PASS_KEYS = frozenset({"F11", "Ctrl+Q", "Alt+F4"})  # işaretlerken de pencerenin olan kısayollar
PREVIEW_EDGE = 4096  # ekrandaki tabanın kaynağı: uzun kenar en çok bu kadar (4K ekranı tam ekranda doldurur)
_MARGIN = 12  # katmanın kenarı ile fotoğraf / araç çubuğu arası
_BAR_TOP = 10  # pencere kipinde araç çubuğunun üst boşluğu
_BAR_TOP_FULLSCREEN = 62  # tam ekranda üstteki kapsüllerin (marka, dosya adı, pencere düğmeleri) altında
_BAR_GAP = 10  # araç çubuğu ile fotoğraf arası
_START_SLACK = 24  # fotoğrafın bu kadar dışında başlayan çizgi de kabul edilir (kenara kadar çizilebilsin)
_MIN_STEP = 1.0  # ekran px: kalem noktası en az bu kadar uzaklaşınca eklenir
_SIMPLIFY = 0.35  # ekran px: bırakınca sadeleştirme toleransı
_MIN_SHAPE = 3.0  # ekran px: bundan küçük ok / dikdörtgen / elips / bulanıklaştırma yok sayılır (yanlışlıkla tık)
_DOT_SIZES = (4.0, 7.0, 10.0, 14.0)  # boyut düğmelerindeki noktanın çapı


def _scaled(image: QImage, width: int, height: int) -> QImage:
    """Yumuşak küçültme; çok büyük oranlarda önce hızlı örneklemeyle hedefin iki katına iner (arayüz donmaz)."""
    if image.width() > width * 2 and image.height() > height * 2:
        image = image.scaled(width * 2, height * 2, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.FastTransformation)
    return image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


# ====================================================================================================== düğmeler
class _ToolButton(_PanelButton):
    """Simgeli araç çubuğu düğmesi (uygulamanın `role="icon"` düğmesi; seçiliyken `active="true"` vurgu zemini)."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.name = name
        self.setProperty("role", "icon")
        self.setProperty("active", "false")
        self.setIconSize(QSize(20, 20))
        self.setFixedSize(34, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAutoDefault(False)


class _SwatchButton(_PanelButton):
    """Renk örneği: dolu daire; seçiliyken çevresinde halka."""

    def __init__(self, key: str, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.color = color
        self.selected = False
        self._ink = QColor("#e0e0e0")
        self.setFixedSize(24, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAutoDefault(False)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0px; }")

    def set_ink(self, color: QColor) -> None:
        self._ink = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)  # odak halkası
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QRectF(self.rect()).center()
        radius = 7.5 if self.underMouse() and self.isEnabled() else 7.0
        if self.selected:
            p.setPen(QPen(self._ink, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, radius + 3.2, radius + 3.2)
        edge = QColor(self._ink)
        edge.setAlphaF(0.45)
        p.setPen(QPen(edge, 1.0))
        fill = QColor(self.color)
        if not self.isEnabled():
            fill.setAlphaF(0.4)
        p.setBrush(QBrush(fill))
        p.drawEllipse(center, radius, radius)
        p.end()


class _SizeButton(_ToolButton):
    """Kalınlık / yazı boyu: ortada büyüklüğü düzeye göre değişen nokta."""

    def __init__(self, level: int, parent: QWidget | None = None) -> None:
        super().__init__(f"size{level}", parent)
        self.level = level
        self._ink = QColor("#e0e0e0")
        self.setFixedSize(30, 30)

    def set_ink(self, color: QColor) -> None:
        self._ink = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = QColor(self._ink)
        if not self.isEnabled():
            ink.setAlphaF(0.4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(ink))
        r = _DOT_SIZES[self.level] / 2.0
        p.drawEllipse(QRectF(self.rect()).center(), r, r)
        p.end()


class _TextButton(_PanelButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "nav")
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAutoDefault(False)


# ====================================================================================================== araç çubuğu
class MarkupToolbar(QFrame):
    """Yüzen kapsül: araçlar | renkler | boyut | geri al, yinele, temizle, kopyala | İptal, Kaydet.
    Görünümü alt çubuğunki gibidir (tema, cam görünümü). Dar alanda iki satıra iner."""

    tool_chosen = pyqtSignal(str)
    color_chosen = pyqtSignal(str)
    size_chosen = pyqtSignal(int)
    undo_requested = pyqtSignal()
    redo_requested = pyqtSignal()
    clear_requested = pyqtSignal()
    copy_requested = pyqtSignal()
    cancel_requested = pyqtSignal()
    save_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markupBar")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._restyle_pending = False
        self._one_row: bool | None = None

        self.tool_buttons: dict[str, _ToolButton] = {}
        tools = self._group(2)
        for name in markup.TOOLS:
            btn = _ToolButton(name)
            btn.clicked.connect(lambda _c=False, n=name: self.tool_chosen.emit(n))
            tools.layout().addWidget(btn)
            self.tool_buttons[name] = btn
        self.swatches: list[_SwatchButton] = []
        colors = self._group(0)
        for key, color in markup.COLORS:
            sw = _SwatchButton(key, color)
            sw.clicked.connect(lambda _c=False, c=color: self.color_chosen.emit(c))
            colors.layout().addWidget(sw)
            self.swatches.append(sw)
        self.size_buttons: list[_SizeButton] = []
        sizes = self._group(2)
        for level in range(markup.WIDTH_LEVELS):
            btn = _SizeButton(level)
            btn.clicked.connect(lambda _c=False, lv=level: self.size_chosen.emit(lv))
            sizes.layout().addWidget(btn)
            self.size_buttons.append(btn)
        edit = self._group(2)
        self.btn_undo = _ToolButton("undo")
        self.btn_redo = _ToolButton("redo")
        self.btn_clear = _ToolButton("clear")
        self.btn_copy = _ToolButton("copy")
        for btn, sig in ((self.btn_undo, self.undo_requested), (self.btn_redo, self.redo_requested),
                         (self.btn_clear, self.clear_requested), (self.btn_copy, self.copy_requested)):
            btn.clicked.connect(sig)
            edit.layout().addWidget(btn)
        actions = self._group(8)
        self.btn_cancel = _TextButton()
        self.btn_cancel.clicked.connect(self.cancel_requested)
        self.btn_save = _TextButton()
        self.btn_save.setObjectName("markupSave")
        self.btn_save.setProperty("active", "true")  # birincil düğme: vurgu dolgusu
        self.btn_save.clicked.connect(self.save_requested)
        for btn in (self.btn_cancel, self.btn_save):
            btn.setMinimumWidth(72)
            actions.layout().addWidget(btn)
        self._groups = {"tools": tools, "colors": colors, "sizes": sizes, "edit": edit, "actions": actions}
        self._dividers = [self._divider() for _ in range(4)]

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 7, 10, 9)
        outer.setSpacing(6)
        self.rows = [QWidget(self), QWidget(self)]
        for row in self.rows:
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(8)
            lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            outer.addWidget(row)
        self._focus_order: list[QWidget] = [
            *self.tool_buttons.values(), *self.swatches, *self.size_buttons,
            self.btn_undo, self.btn_redo, self.btn_clear, self.btn_copy, self.btn_cancel, self.btn_save,
        ]
        for first, second in zip(self._focus_order, self._focus_order[1:]):
            QWidget.setTabOrder(first, second)
        self.set_one_row(True)
        self.restyle()

    # ------------------------------------------------------------------ kurulum
    def _group(self, spacing: int) -> QWidget:
        group = QWidget(self)
        lay = QHBoxLayout(group)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(spacing)
        return group

    def _divider(self) -> QFrame:
        line = QFrame(self)
        line.setObjectName("dockDivider")  # alt çubuktaki grup ayıracıyla aynı kural (theme.py)
        line.setFixedSize(1, 18)
        return line

    def set_one_row(self, one: bool) -> None:
        """Tek satır: araçlar | renkler | boyut | düzen | eylemler. İki satır: araçlar | düzen / renkler | boyut | eylemler."""
        one = bool(one)
        if one == self._one_row:
            return
        self._one_row = one
        g, d = self._groups, self._dividers
        for row in self.rows:
            lay = row.layout()
            while lay.count():
                lay.takeAt(0)
        if one:
            seqs = ([g["tools"], d[0], g["colors"], d[1], g["sizes"], d[2], g["edit"], d[3], g["actions"]], [])
        else:
            seqs = ([g["tools"], d[0], g["edit"]], [g["colors"], d[1], g["sizes"], d[2], g["actions"]])
        used = set()
        for row, seq in zip(self.rows, seqs):
            for widget in seq:
                row.layout().addWidget(widget)
                used.add(id(widget))
            row.setVisible(bool(seq))
        for divider in d:
            divider.setVisible(id(divider) in used)
        self.layout().invalidate()
        self.adjustSize()

    def is_one_row(self) -> bool:
        return bool(self._one_row)

    def one_row_width(self) -> int:
        """Tek satırın doğal genişliği (yerleşimden bağımsız hesaplanır)."""
        widths = [group.sizeHint().width() for group in self._groups.values()]
        margins = self.layout().contentsMargins()
        return sum(widths) + 4 * (1 + 2 * 8) + margins.left() + margins.right()

    # ------------------------------------------------------------------ durum
    def set_texts(self, texts: dict[str, str]) -> None:
        for name, btn in self.tool_buttons.items():
            btn.setToolTip(texts.get(f"tool_{name}", name))
            btn.setAccessibleName(texts.get(f"name_{name}", name))
        for sw in self.swatches:
            sw.setToolTip(texts.get(f"color_{sw.key}", sw.key))
            sw.setAccessibleName(texts.get(f"color_name_{sw.key}", sw.key))
        for btn in self.size_buttons:
            btn.setToolTip(texts.get(f"size_{btn.level}", ""))
            btn.setAccessibleName(texts.get(f"size_name_{btn.level}", ""))
        for btn, key in ((self.btn_undo, "undo"), (self.btn_redo, "redo"), (self.btn_clear, "clear"),
                         (self.btn_copy, "copy")):
            btn.setToolTip(texts.get(f"{key}_tip", key))
            btn.setAccessibleName(texts.get(key, key))
        self.btn_cancel.setText(texts.get("cancel", "Cancel"))
        self.btn_cancel.setToolTip(texts.get("cancel_tip", ""))
        self.btn_save.setText(texts.get("save", "Save"))
        self.btn_save.setToolTip(texts.get("save_tip", ""))
        self.setAccessibleName(texts.get("toolbar", ""))
        self.adjustSize()

    def set_selection(self, tool: str, color: str, level: int) -> None:
        for name, btn in self.tool_buttons.items():
            self._set_active(btn, name == tool)
        for sw in self.swatches:
            if sw.selected != (sw.color == color):
                sw.selected = sw.color == color
                sw.update()
        for btn in self.size_buttons:
            self._set_active(btn, btn.level == level)
        self._refresh_icons()

    @staticmethod
    def _set_active(btn: QWidget, on: bool) -> None:
        want = "true" if on else "false"
        if btn.property("active") != want:
            btn.setProperty("active", want)
            _polish(btn)

    def set_state(self, *, can_undo: bool, can_redo: bool, has_marks: bool, busy: bool) -> None:
        idle = not busy
        for widget in (*self.tool_buttons.values(), *self.swatches, *self.size_buttons, self.btn_cancel):
            widget.setEnabled(idle)
        self.btn_undo.setEnabled(idle and can_undo)
        self.btn_redo.setEnabled(idle and can_redo)
        self.btn_clear.setEnabled(idle and has_marks)
        self.btn_copy.setEnabled(idle)
        save_on = idle and has_marks
        self.btn_save.setEnabled(save_on)
        # Kapalı birincil düğme dolgulu görünmesin (düzenleme panelinin "Kopya Olarak Kaydet"i gibi)
        self._set_active(self.btn_save, save_on)

    # ------------------------------------------------------------------ klavye odağı
    def focus_order(self) -> list[QWidget]:
        return list(self._focus_order)

    def focus_target(self, current: QWidget | None, forward: bool = True) -> QWidget | None:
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

    # ------------------------------------------------------------------ görünüm
    def _inks(self) -> tuple[QColor, QColor, str]:
        from app.ui.glass import glass_active

        pal = theme_mod.active_palette()
        if glass_active(self):
            active = theme_mod.glass_tokens(theme_mod.active_theme(), theme_mod.active_accent())["active_ink"]
        else:
            active = pal["active_ink"]
        return QColor(pal["ink"]), QColor(active), pal["accent_text"]

    def _refresh_icons(self) -> None:
        ink, active, _ring = self._inks()
        for name, btn in self.tool_buttons.items():
            btn.setIcon(markup_tool_icon(name, active if btn.property("active") == "true" else ink))
        for btn in (self.btn_undo, self.btn_redo, self.btn_clear, self.btn_copy):
            btn.setIcon(markup_tool_icon(btn.name, ink))
        for btn in self.size_buttons:
            btn.set_ink(active if btn.property("active") == "true" else ink)
        for sw in self.swatches:
            sw.set_ink(ink)

    def restyle(self) -> None:
        """Tema / vurgu / cam görünümü değişti: simgeler, odak halkası ve kapsül yeniden boyanır."""
        self._restyle_pending = False
        _ink, _active, ring = self._inks()
        for widget in self._focus_order:
            widget.set_focus_ring(ring)
        self._refresh_icons()
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange) and not self._restyle_pending:
            self._restyle_pending = True
            QTimer.singleShot(0, self._deferred_restyle)

    def _deferred_restyle(self) -> None:
        try:
            self.restyle()
        except RuntimeError:  # silinmiş
            pass

    def _surface(self) -> tuple[QColor, QColor]:
        """Kapsülün dolgusu ve kenarı: alt çubukla aynı (cam kapalıyken)."""
        dock = getattr(self.window(), "bottom_dock", None)
        fill, border = getattr(dock, "_glass", None), getattr(dock, "_border", None)
        if isinstance(fill, QColor) and isinstance(border, QColor):
            return QColor(fill), QColor(border)
        if theme_mod.active_theme() == "dark":
            return QColor(14, 14, 14, 155), QColor(255, 255, 255, 50)
        return QColor(250, 250, 250, 185), QColor(200, 200, 200, 220)

    def paintEvent(self, event) -> None:  # noqa: N802
        from app.ui.glass import backdrop_for, capsule_path, paint_glass

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -2.5)
        radius = 18.0 if self._one_row else 16.0
        backdrop = backdrop_for(self)
        if backdrop is not None and backdrop.enabled:
            paint_glass(painter, self, capsule_path(card, radius), backdrop)
            painter.end()
            return
        fill, border = self._surface()
        light = fill.lightness() > 128
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(40, 40, 40, 34 if light else 50))
        painter.drawRoundedRect(card.translated(0, 1.6), radius, radius)
        grad = QLinearGradient(0, card.top(), 0, card.bottom())
        top = QColor(fill)
        top.setAlpha(min(255, fill.alpha() + 10))
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, fill)
        painter.setPen(QPen(border, 1.1))
        painter.setBrush(grad)
        painter.drawRoundedRect(card, radius, radius)
        painter.end()


# ====================================================================================================== metin kutusu
class _TextEditor(QLineEdit):
    """Satır içi metin: Enter (ya da başka yere tıklamak) yerleştirir, Esc bu metinden vazgeçer."""

    committed = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("markupText")
        self.setFrame(False)
        self.setCursor(Qt.CursorShape.IBeamCursor)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.committed.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        # Pencere değiştirmek (Alt+Tab) ya da açılan menü yazmayı bitirmez; başka bir yere geçmek bitirir.
        if event.reason() not in (Qt.FocusReason.ActiveWindowFocusReason, Qt.FocusReason.PopupFocusReason):
            self.committed.emit()


# ====================================================================================================== katman
class MarkupOverlay(QWidget):
    cancel_requested = pyqtSignal()
    save_requested = pyqtSignal()
    copy_requested = pyqtSignal()
    changed = pyqtSignal()

    def __init__(self, host: QWidget, base: QImage, texts: dict[str, str] | None = None) -> None:
        super().__init__(host)
        self.setObjectName("markupOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # tıklama odağı almaz: metin kutusu açıkken tık onu bitirir
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAutoFillBackground(False)
        base = QImage(base)
        base.setDevicePixelRatio(1.0)
        self._base = base
        self._model = (max(1, base.width()), max(1, base.height()))
        long_edge = max(self._model)
        if long_edge > PREVIEW_EDGE:
            k = PREVIEW_EDGE / long_edge
            self._source = _scaled(base, max(1, round(base.width() * k)), max(1, round(base.height() * k)))
        else:
            self._source = base
        self._tool = "pen"
        self._color = markup.DEFAULT_COLOR
        self._level = markup.DEFAULT_WIDTH
        self._shapes: list[markup.Shape] = []
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._drag: dict | None = None
        self._busy = False
        self._texts: dict[str, str] = dict(texts or {})
        self._editor: _TextEditor | None = None
        self._editor_anchor: tuple[float, float] | None = None
        self._base_key = None
        self._base_img: QImage | None = None
        self._comp: QImage | None = None
        self.render_count = 0  # testler: bileşik kaç kez baştan kuruldu

        self.toolbar = MarkupToolbar(self)
        bar = self.toolbar
        bar.tool_chosen.connect(self.set_tool)
        bar.color_chosen.connect(self.set_color)
        bar.size_chosen.connect(self.set_level)
        bar.undo_requested.connect(self.undo)
        bar.redo_requested.connect(self.redo)
        bar.clear_requested.connect(self.clear)
        bar.copy_requested.connect(self._request_copy)
        bar.cancel_requested.connect(self.cancel_requested)
        bar.save_requested.connect(self._request_save)
        bar.set_texts(self._texts)
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self._sync()
        self._layout()

    # ------------------------------------------------------------------ dışarıya
    def model_size(self) -> tuple[int, int]:
        return self._model

    def base_has_alpha(self) -> bool:
        return bool(self._base.hasAlphaChannel())

    def tool(self) -> str:
        return self._tool

    def color(self) -> str:
        return self._color

    def level(self) -> int:
        return self._level

    def has_marks(self) -> bool:
        """Kaydedilecek bir şey var mı (yazılmakta olan metin dahil)."""
        return bool(self._shapes) or bool(self._editor is not None and self._editor.text().strip())

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def shapes(self) -> list[markup.Shape]:
        """Bitmiş şekiller; yazılmakta olan metin önce yerleştirilir (kaydet / kopyala onu da içerir)."""
        self.commit_text()
        return list(self._shapes)

    def editor(self) -> QLineEdit | None:
        return self._editor

    def is_busy(self) -> bool:
        return self._busy

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if self._busy:
            self._drag = None
        self._sync()
        self.update()

    def set_texts(self, texts: dict[str, str]) -> None:
        self._texts = dict(texts)
        self.toolbar.set_texts(self._texts)
        if self._editor is not None:
            self._editor.setPlaceholderText(self._texts.get("placeholder", ""))
            self._place_editor()
        self._layout()

    # ------------------------------------------------------------------ seçimler
    def set_tool(self, tool: str) -> None:
        if tool not in markup.TOOLS:
            return
        if tool != "text":
            self.commit_text()
        self._tool = tool
        self._drag = None
        self._sync()
        self.update()

    def set_color(self, color: str) -> None:
        self._color = str(color)
        if self._editor is not None:
            self._style_editor()
        self._sync()

    def set_level(self, level: int) -> None:
        self._level = min(max(int(level), 0), markup.WIDTH_LEVELS - 1)
        if self._editor is not None:
            self._place_editor()
        self._sync()

    def _width(self, tool: str) -> float:
        return markup.stroke_width(self._model, self._level, tool)

    def _sync(self) -> None:
        bar = self.toolbar
        bar.set_selection(self._tool, self._color, self._level)
        bar.set_state(can_undo=self.can_undo(), can_redo=self.can_redo(), has_marks=self.has_marks(), busy=self._busy)
        self.changed.emit()

    # ------------------------------------------------------------------ geçmiş
    def _commit(self, shape: markup.Shape) -> None:
        self._shapes.append(shape)
        self._undo.append(("add", shape))
        self._redo.clear()
        if self._comp is not None:
            markup.paint_shapes(self._comp, [shape], self._model)  # yalnızca yeni şekil: bileşik baştan kurulmaz
        self._sync()
        self.update()

    def undo(self) -> None:
        if self._busy:
            return
        self.commit_text()
        if not self._undo:
            return
        op = self._undo.pop()
        if op[0] == "add":
            self._shapes.pop()
        else:  # "clear"
            self._shapes = list(op[1])
        self._redo.append(op)
        self._comp = None
        self._sync()
        self.update()

    def redo(self) -> None:
        if self._busy:
            return
        self.commit_text()
        if not self._redo:
            return
        op = self._redo.pop()
        if op[0] == "add":
            self._shapes.append(op[1])
            if self._comp is not None:
                markup.paint_shapes(self._comp, [op[1]], self._model)
        else:
            self._shapes = []
            self._comp = None
        self._undo.append(op)
        self._sync()
        self.update()

    def clear(self) -> None:
        """Tümünü temizle: geri alınabilir."""
        if self._busy:
            return
        self._close_editor()
        if not self._shapes:
            return
        self._undo.append(("clear", tuple(self._shapes)))
        self._redo.clear()
        self._shapes = []
        self._comp = None
        self._sync()
        self.update()

    def _request_save(self) -> None:
        if not self._busy:
            self.save_requested.emit()

    def _request_copy(self) -> None:
        if not self._busy:
            self.copy_requested.emit()

    # ------------------------------------------------------------------ yerleşim ve eşleme
    def _bar_top(self) -> int:
        win = self.window()
        return _BAR_TOP_FULLSCREEN if win is not None and win.isFullScreen() else _BAR_TOP

    def _layout(self) -> None:
        bar = self.toolbar
        avail = max(0, self.width() - 2 * _MARGIN)
        bar.set_one_row(avail >= bar.one_row_width())
        bar.adjustSize()
        hint = bar.sizeHint()
        width = min(hint.width(), max(avail, 0)) if avail > 0 else hint.width()
        bar.setGeometry((self.width() - width) // 2, self._bar_top(), width, hint.height())
        bar.raise_()
        self._place_editor()
        self.update()

    def image_rect(self) -> QRectF:
        """Fotoğrafın katmandaki yeri (widget koordinatları; aygıt pikseline oturtulmuş)."""
        top = self.toolbar.geometry().bottom() + 1 + _BAR_GAP
        area = QRectF(_MARGIN, top, self.width() - 2 * _MARGIN, self.height() - top - _MARGIN)
        if area.width() < 4 or area.height() < 4:
            return QRectF()
        mw, mh = self._model
        scale = min(area.width() / mw, area.height() / mh)
        dpr = max(1.0, float(self.devicePixelRatioF()))
        dw, dh = max(1, round(mw * scale * dpr)), max(1, round(mh * scale * dpr))
        x = round((area.x() + (area.width() - dw / dpr) / 2.0) * dpr) / dpr
        y = round((area.y() + (area.height() - dh / dpr) / 2.0) * dpr) / dpr
        return QRectF(x, y, dw / dpr, dh / dpr)

    def view_scale(self) -> float:
        """Ekran pikseli / görüntü pikseli."""
        rect = self.image_rect()
        return rect.width() / self._model[0] if not rect.isEmpty() else 1.0

    def to_model(self, pos: QPointF) -> tuple[float, float]:
        rect = self.image_rect()
        s = self.view_scale()
        return ((pos.x() - rect.x()) / s, (pos.y() - rect.y()) / s)

    def to_widget(self, point: tuple[float, float]) -> QPointF:
        rect = self.image_rect()
        s = self.view_scale()
        return QPointF(rect.x() + point[0] * s, rect.y() + point[1] * s)

    def _clamp(self, point: tuple[float, float]) -> tuple[float, float]:
        return (min(max(point[0], 0.0), float(self._model[0])), min(max(point[1], 0.0), float(self._model[1])))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == getattr(QEvent.Type, "DevicePixelRatioChange", None):  # başka ölçekli ekrana geçiş
            self._layout()

    # ------------------------------------------------------------------ boyama
    def _composite(self, rect: QRectF) -> QImage:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (max(1, round(rect.width() * dpr)), max(1, round(rect.height() * dpr)))
        if key != self._base_key or self._base_img is None:
            self._base_img = _scaled(self._source, *key).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            self._base_img.setDevicePixelRatio(1.0)
            self._base_key = key
            self._comp = None
        if self._comp is None:
            self._comp = markup.render(self._base_img, self._shapes, self._model)
            self.render_count += 1
        return self._comp

    def composite_image(self) -> QImage:
        """Ekrandaki önizlemenin bileşiği (testler / tanı)."""
        rect = self.image_rect()
        return QImage() if rect.isEmpty() else QImage(self._composite(rect))

    def paintEvent(self, event) -> None:  # noqa: N802
        rect = self.image_rect()
        if rect.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        comp = self._composite(rect)
        painter.drawImage(rect, comp, QRectF(comp.rect()))
        drag = self._drag
        if drag is not None:
            painter.save()
            painter.setClipRect(rect)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(rect.topLeft())
            s = self.view_scale()
            painter.scale(s, s)
            kind = drag["kind"]
            if kind == "blur":
                r = markup.Shape("blur", self._color, 0.0, (drag["points"][0], drag["points"][-1])).rect()
                painter.setBrush(QColor(255, 255, 255, 40))
                pen = QPen(QColor(0, 0, 0, 170), 1.0)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawRect(r)
                pen = QPen(QColor(255, 255, 255, 230), 1.0, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(r)
            else:
                markup.draw_shape(painter, markup.Shape(kind, self._color, drag["width"], tuple(drag["points"])))
            painter.restore()
        if self._editor is not None:
            frame = QRectF(self._editor.geometry()).adjusted(-3.5, -2.5, 3.5, 2.5)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 150), 1.0))
            painter.drawRoundedRect(frame, 3.0, 3.0)
            painter.setPen(QPen(QColor(theme_mod.active_palette()["accent_text"]), 1.0, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(frame, 3.0, 3.0)
        painter.end()

    def _update_model_rect(self, bounds: QRectF) -> None:
        """Görüntü koordinatlarındaki alanı yeniden boya (fare hareketinde yalnızca değişen yer)."""
        rect = self.image_rect()
        s = self.view_scale()
        area = QRectF(rect.x() + bounds.x() * s, rect.y() + bounds.y() * s, bounds.width() * s, bounds.height() * s)
        self.update(area.adjusted(-3, -3, 3, 3).toAlignedRect())

    # ------------------------------------------------------------------ fare
    def mousePressEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if self._busy or event.button() != Qt.MouseButton.LeftButton:
            return
        if self._editor is not None:  # başka yere tıklamak metni yerleştirir (yeni bir şey başlatmaz)
            self.commit_text()
            return
        pos = event.position()
        rect = self.image_rect()
        if rect.isEmpty() or not rect.adjusted(-_START_SLACK, -_START_SLACK, _START_SLACK, _START_SLACK).contains(pos):
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = self.to_model(pos)
        if self._tool == "text":
            if rect.contains(pos):
                self._open_editor(point)
            return
        if self._tool == "blur":
            point = self._clamp(point)
        self._drag = {"kind": self._tool, "points": [point], "width": self._width(self._tool), "origin": point}
        if self._tool in ("pen", "highlighter"):
            self._update_model_rect(self._drag_bounds())
        else:
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if self._tool == "text" or self._editor is not None:
            return  # çift tık metin kutusunu açıp hemen kapatmasın
        self.mousePressEvent(event)

    def _drag_bounds(self) -> QRectF:
        drag = self._drag
        return markup.Shape(drag["kind"], self._color, drag["width"], tuple(drag["points"])).bounds()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        event.accept()
        drag = self._drag
        if drag is None:
            return
        point = self.to_model(event.position())
        kind = drag["kind"]
        if kind in ("pen", "highlighter"):
            last = drag["points"][-1]
            s = self.view_scale()
            if math.hypot(point[0] - last[0], point[1] - last[1]) * s < _MIN_STEP:
                return
            drag["points"].append(point)
            pad = drag["width"] * 0.75 + 2.0
            seg = QRectF(QPointF(min(last[0], point[0]), min(last[1], point[1])),
                         QPointF(max(last[0], point[0]), max(last[1], point[1])))
            self._update_model_rect(seg.adjusted(-pad, -pad, pad, pad))
            return
        if kind == "blur":
            point = self._clamp(point)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            point = markup.snap_point(drag["origin"], point, kind)
            if kind == "blur":
                point = self._clamp(point)
        old = self._drag_bounds()
        drag["points"] = [drag["origin"], point]
        self._update_model_rect(old.united(self._drag_bounds()))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        event.accept()
        if event.button() != Qt.MouseButton.LeftButton or self._drag is None:
            return
        drag, self._drag = self._drag, None
        shape = self._finish(drag)
        if shape is None:
            self.update()
            return
        self._commit(shape)

    def _finish(self, drag: dict) -> markup.Shape | None:
        kind, points, width = drag["kind"], drag["points"], drag["width"]
        s = self.view_scale()
        if kind in ("pen", "highlighter"):
            points = markup.simplify(points, _SIMPLIFY / s)
            return markup.Shape(kind, self._color, width, tuple(points))
        p0, p1 = points[0], points[-1]
        dx, dy = abs(p1[0] - p0[0]) * s, abs(p1[1] - p0[1]) * s
        if kind == "arrow":
            return markup.Shape(kind, self._color, width, (p0, p1)) if math.hypot(dx, dy) >= _MIN_SHAPE else None
        if kind in ("rect", "ellipse"):
            return markup.Shape(kind, self._color, width, (p0, p1)) if max(dx, dy) >= _MIN_SHAPE else None
        if kind == "blur":
            if dx < _MIN_SHAPE or dy < _MIN_SHAPE:
                return None
            return markup.Shape("blur", self._color, 0.0, (p0, p1))
        return None

    def cancel_drag(self) -> None:
        if self._drag is not None:
            self._drag = None
            self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.accept()  # yakınlaştırma yok: fotoğraf her zaman bütün görünür

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        event.accept()  # sağ tık menüsü yok (dosyaya uygulanan eylemler işaretlerken kapalı)

    # ------------------------------------------------------------------ metin
    def _text_size(self) -> int:
        return markup.text_size(self._model, self._level)

    def _open_editor(self, anchor: tuple[float, float]) -> None:
        editor = _TextEditor(self)
        editor.committed.connect(self.commit_text)
        editor.cancelled.connect(self.cancel_text)
        editor.textChanged.connect(self._on_editor_text)
        editor.setPlaceholderText(self._texts.get("placeholder", ""))
        self._editor = editor
        self._editor_anchor = anchor
        self._style_editor()
        self._place_editor()
        editor.show()
        editor.setFocus(Qt.FocusReason.OtherFocusReason)
        self._sync()
        self.update()

    def _style_editor(self) -> None:
        editor = self._editor
        if editor is None:
            return
        pal = theme_mod.active_palette()
        editor.setStyleSheet(
            f"QLineEdit#markupText {{ background: transparent; border: none; padding: 0px; margin: 0px; "
            f"color: {self._color}; selection-background-color: {pal['accent_text']}; selection-color: #ffffff; }}"
        )
        palette = editor.palette()
        hint = QColor(self._color)
        hint.setAlphaF(0.55)
        palette.setColor(QPalette.ColorRole.PlaceholderText, hint)
        editor.setPalette(palette)

    def _place_editor(self) -> None:
        """Metin kutusu, yazının sol üst köşesi görüntüdeki yerine gelecek biçimde konur; yazı boyu görüntüyle ölçeklenir
        (kutudaki yazı yerleşince aynı yerde, aynı boyda kalır)."""
        editor, anchor = self._editor, self._editor_anchor
        if editor is None or anchor is None:
            return
        px = max(1, round(self._text_size() * self.view_scale()))
        font = markup.text_font(px)
        if editor.font() != font:
            editor.setFont(font)
        metrics = QFontMetrics(font)
        shown = editor.text() or editor.placeholderText()
        width = metrics.horizontalAdvance(shown) + metrics.averageCharWidth() * 2 + 6
        pos = self.to_widget(anchor)
        # QLineEdit yazıyı içeride soldan 2, üstten 1 px içeride çizer (çerçevesiz, dolgusuz kutu)
        editor.setGeometry(QRect(round(pos.x()) - 2, round(pos.y()) - 1, max(24, width), metrics.height() + 2))
        self.update()

    def _on_editor_text(self, _text: str) -> None:
        self._place_editor()
        self._sync()

    def commit_text(self) -> None:
        """Yazılmakta olan metni yerleştirir (boşsa yalnızca kutuyu kapatır)."""
        editor, anchor = self._editor, self._editor_anchor
        if editor is None:
            return
        text = editor.text()
        self._close_editor()
        if text.strip() and anchor is not None:
            self._commit(markup.text_shape(text, anchor, self._text_size(), self._color))

    def cancel_text(self) -> None:
        self._close_editor()

    def _close_editor(self) -> None:
        editor, self._editor, self._editor_anchor = self._editor, None, None
        if editor is None:
            return
        win = self.window()
        had_focus = editor.hasFocus() or (win is not None and win.focusWidget() is editor)
        try:
            editor.committed.disconnect(self.commit_text)
            editor.cancelled.disconnect(self.cancel_text)
            editor.textChanged.disconnect(self._on_editor_text)
        except TypeError:
            pass
        editor.hide()
        editor.deleteLater()
        if had_focus:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._sync()
        self.update()

    # ------------------------------------------------------------------ klavye
    def event(self, event) -> bool:  # noqa: A003
        if event.type() == QEvent.Type.ShortcutOverride:
            if QKeySequence(event.keyCombination()).toString() not in PASS_KEYS:
                event.accept()  # pencere kısayolu yerine tuş bu katmana (ya da odaktaki denetimine) gelir
                return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        self.handle_key(event)
        event.accept()

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        event.accept()

    def handle_key(self, event) -> None:
        """İşaretleme tuşları (katman ya da pencere odaktayken). Tanınmayan tuşlar yutulur."""
        key = event.key()
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if key == Qt.Key.Key_Escape:
            if self._editor is not None:
                self.cancel_text()
            elif self._drag is not None:
                self.cancel_drag()
            else:
                self.cancel_requested.emit()
            return
        if self._busy or event.isAutoRepeat() and key not in (Qt.Key.Key_Z, Qt.Key.Key_Y):
            return
        # Köşeli ayraç Türkçe klavyede AltGr ile yazılır (Ctrl+Alt): değiştiriciye bakılmaz. + / - de boyutu değiştirir.
        if key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.set_level(self._level - 1)
            return
        if key in (Qt.Key.Key_BracketRight, Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.set_level(self._level + 1)
            return
        if ctrl and not alt:
            if key == Qt.Key.Key_Z:
                self.redo() if shift else self.undo()
            elif key == Qt.Key.Key_Y:
                self.redo()
            elif key == Qt.Key.Key_C and not shift:
                self._request_copy()
            elif key == Qt.Key.Key_S and not shift:
                self.commit_text()
                self._request_save()
            return
        if mods:
            return
        for tool, letter in markup.TOOL_KEYS.items():
            if key == getattr(Qt.Key, f"Key_{letter}"):
                self.set_tool(tool)
                return
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_8:
            self.set_color(markup.COLORS[int(key) - int(Qt.Key.Key_1)][1])

    def focus_step(self, forward: bool) -> None:
        """Tab / Shift+Tab: katman -> araç çubuğu denetimleri (soldan sağa) -> katman. Yazılan metin önce yerleşir."""
        if self._editor is not None:
            self.commit_text()
            self.setFocus(Qt.FocusReason.TabFocusReason)
            return
        bar = self.toolbar
        win = self.window()
        focus = win.focusWidget() if win is not None else QApplication.focusWidget()
        inside = focus is not None and bar.isAncestorOf(focus)
        target = bar.focus_target(focus if inside else None, forward)
        if target is not None:
            target.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
        else:
            self.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
