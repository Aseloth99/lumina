"""Küçük hareketler (1.1): düğme üzerine gelince dolgunun yumuşak belirmesi, menünün kısa bir geçişle açılması.

Stil sayfaları geçiş canlandıramaz: `:hover` zemini anında gelir/gider. `HoverFade` o zemini kendisi boyar (düğmenin
boyamasından hemen önce, simgenin altına) ve saydamlığını kısa bir animasyonla değiştirir; stil sayfası bu düğmelerde
`:hover` zeminini saydam bırakır (`QPushButton[fade="true"]:hover`, bkz. theme.py).

Windows'ta "Animasyonları göster" kapalıysa hiçbir şey canlandırılmaz (app/ui/fade.animations_enabled).
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QAbstractButton, QMenu

from app.ui.fade import animations_enabled

HOVER_IN_MS = 90  # üzerine gelince: çabuk (tepki gecikmiş gibi durmasın)
HOVER_OUT_MS = 170  # ayrılınca: biraz daha yavaş sönümlenir
MENU_FADE_MS = 110

# Kendi dolgusu olan durumlar: stil sayfası bu durumların `:hover` zeminini kendisi verir, HoverFade karışmaz.
_OWN_BACKGROUND_PROPS = ("active", "muted", "noaudio")


class HoverFade(QObject):
    """`button`'ın üzerine gelme dolgusunu canlandırır. `color_of()` o anki tema/cam görünümünün dolgu rengini verir
    (alfasıyla birlikte); basılıyken dolgu yarıya iner."""

    def __init__(self, button: QAbstractButton, color_of, radius: float = 6.0) -> None:
        super().__init__(button)
        self._button = button
        self._color_of = color_of
        self._radius = float(radius)
        self._level = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        button.setProperty("fade", "true")
        button.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        button.installEventFilter(self)

    def level(self) -> float:
        return self._level

    def _on_step(self, value) -> None:
        self._level = float(value)
        self._button.update()

    def _go(self, target: float) -> None:
        self._anim.stop()
        if not animations_enabled() or not self._button.isVisible():
            self._level = target
            self._button.update()
            return
        self._anim.setDuration(HOVER_IN_MS if target > self._level else HOVER_OUT_MS)
        self._anim.setStartValue(self._level)
        self._anim.setEndValue(target)
        self._anim.start()

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
            if self._button.isEnabled():
                self._go(1.0)
        elif kind in (QEvent.Type.Leave, QEvent.Type.HoverLeave, QEvent.Type.Hide):
            self._go(0.0)
        elif kind == QEvent.Type.EnabledChange:
            # Devre dışı kalınca söner. Yeniden etkinleşirken imleç zaten üstündeyse Enter olayı GELMEZ: dolgu
            # burada açılmazsa stil sayfası da zemini saydam bıraktığı için düğme tepkisiz görünür (ör. son
            # fotoğrafta sönen "sonraki" düğmesi, klavyeyle geri gidilince).
            self._go(1.0 if self._button.isEnabled() and self._button.underMouse() else 0.0)
        elif kind == QEvent.Type.Paint and self._level > 0.004:
            self._paint()
        return False

    def _paint(self) -> None:
        button = self._button
        if not button.isEnabled() or any(button.property(name) == "true" for name in _OWN_BACKGROUND_PROPS):
            return
        color = QColor(self._color_of())
        factor = self._level * (0.5 if button.isDown() else 1.0)
        color.setAlphaF(max(0.0, min(1.0, color.alphaF() * factor)))
        painter = QPainter(button)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(button.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius, self._radius)
        painter.end()


class _MenuFade(QObject):
    """Menü açılırken saydamlığı 0'dan 1'e çıkarır (bir kez kurulur, her açılışta çalışır)."""

    def __init__(self, menu: QMenu) -> None:
        super().__init__(menu)
        self._menu = menu
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(MENU_FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_step)
        menu.aboutToShow.connect(self._start)
        menu.aboutToHide.connect(self._finish)

    def _on_step(self, value) -> None:
        self._menu.setWindowOpacity(float(value))

    def _start(self) -> None:
        if not animations_enabled():
            return
        self._anim.stop()
        self._menu.setWindowOpacity(0.0)
        self._anim.start()

    def _finish(self) -> None:
        self._anim.stop()
        self._menu.setWindowOpacity(1.0)


def fade_menu(menu: QMenu) -> None:
    """`menu` ve alt menüleri kısa bir belirmeyle açılır. Aynı menüye ikinci kez kurulmaz."""
    stack = [menu]
    while stack:
        m = stack.pop()
        if m.findChild(_MenuFade, options=Qt.FindChildOption.FindDirectChildrenOnly) is None:
            _MenuFade(m)
        stack.extend(a.menu() for a in m.actions() if a.menu() is not None)
