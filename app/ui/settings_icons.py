"""Ayarlar penceresinin tek renkli çizgi simgeleri (1.3).

Kenar çubuğu sekmeleri ve ayar satırları Windows 11 Ayarlar'daki gibi tek renk çizgi simge kullanır: renk çağırandan
gelir (sekmede soluk yazı rengi, seçili sekmede vurgu, satırda yazı rengi). Hepsi 32'lik ızgarada çizilir ve
`_hidpi_icon` ile 32/48 px kopyalanır (%100/%150 ölçekte keskin).
"""

from __future__ import annotations

from math import cos, pi, sin

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPolygonF

from app.ui.icons import _hidpi_icon, _pen

_W = 2.0  # çizgi kalınlığı (32'lik ızgarada; 18 px'te ~1,1 px)


def _gear(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 4.2, 4.2)
    path = QPainterPath()
    teeth = 8
    for i in range(teeth * 2):
        a0 = (i * 180.0 / teeth - 90.0 / teeth * 0.55) * pi / 180.0
        a1 = (i * 180.0 / teeth + 90.0 / teeth * 0.55) * pi / 180.0
        r = 11.2 if i % 2 == 0 else 8.6
        pts = (QPointF(16 + r * cos(a0), 16 + r * sin(a0)), QPointF(16 + r * cos(a1), 16 + r * sin(a1)))
        if i == 0:
            path.moveTo(pts[0])
        else:
            path.lineTo(pts[0])
        path.lineTo(pts[1])
    path.closeSubpath()
    p.drawPath(path)


def _palette(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    # damla biçimli palet: sağ altta başparmak oyuğu
    path.moveTo(16, 5.5)
    path.cubicTo(23.5, 5.5, 27, 10.5, 26.5, 15.5)
    path.cubicTo(26.2, 19.0, 22.8, 19.6, 20.6, 19.2)
    path.cubicTo(18.4, 18.8, 17.2, 20.6, 18.2, 22.6)
    path.cubicTo(19.4, 25.0, 17.8, 26.6, 15.4, 26.5)
    path.cubicTo(9.6, 26.2, 5.5, 21.6, 5.5, 16.0)
    path.cubicTo(5.5, 10.2, 10.2, 5.5, 16, 5.5)
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    for x, y in ((11.0, 13.2), (15.6, 10.2), (20.6, 11.6), (10.6, 19.0)):
        p.drawEllipse(QPointF(x, y), 1.75, 1.75)


def _live(p: QPainter, c: QColor) -> None:
    """Canlı Fotoğraf işareti: dolu merkez, iç halka, noktalı dış halka."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    p.drawEllipse(QPointF(16, 16), 2.8, 2.8)
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 6.6, 6.6)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    for i in range(16):
        a = i * 2 * pi / 16
        p.drawEllipse(QPointF(16 + 11.0 * cos(a), 16 + 11.0 * sin(a)), 1.05, 1.05)


def _info(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 10.5, 10.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    p.drawEllipse(QPointF(16, 10.8), 1.5, 1.5)
    p.setPen(_pen(c, _W))
    p.drawLine(QPointF(16, 14.8), QPointF(16, 21.6))


def _globe(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 10.5, 10.5)
    p.drawEllipse(QPointF(16, 16), 4.6, 10.5)
    p.drawLine(QPointF(5.5, 16), QPointF(26.5, 16))
    p.drawLine(QPointF(7.4, 10.6), QPointF(24.6, 10.6))
    p.drawLine(QPointF(7.4, 21.4), QPointF(24.6, 21.4))


def _theme(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 10, 10)
    half = QPainterPath()
    half.moveTo(16, 6)
    half.arcTo(QRectF(6, 6, 20, 20), 90, 180)
    half.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    p.drawPath(half)


def _glass(p: QPainter, c: QColor) -> None:
    """Cam görünümü: arkadaki çerçevenin üstünde yarı saydam, buğulu bir pano."""
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(5, 5, 14, 14), 3, 3)
    tint = QColor(c)
    tint.setAlphaF(0.28)
    p.setBrush(QBrush(tint))
    p.drawRoundedRect(QRectF(11.5, 11.5, 15.5, 15.5), 3.4, 3.4)
    p.setPen(_pen(c, 1.5))
    p.drawLine(QPointF(15.5, 17.5), QPointF(20.5, 17.5))
    p.drawLine(QPointF(15.5, 21.5), QPointF(23, 21.5))


def _autoplay(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(16, 16), 10.5, 10.5)
    p.setPen(_pen(c, 1.4))
    p.setBrush(QBrush(c))
    p.drawPolygon(QPolygonF([QPointF(13.4, 11.4), QPointF(21.0, 16.0), QPointF(13.4, 20.6)]))


def _keyboard(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4, 9, 24, 15), 3, 3)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    for row, y in enumerate((13.0, 16.6)):
        for i in range(5 - row):
            p.drawRoundedRect(QRectF(7.6 + i * 3.6 + row * 1.8, y - 0.9, 1.9, 1.9), 0.5, 0.5)
    p.drawRoundedRect(QRectF(11, 19.6, 10, 1.9), 0.9, 0.9)


def _apps(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for x, y in ((6, 6), (17.5, 6), (6, 17.5), (17.5, 17.5)):
        p.drawRoundedRect(QRectF(x, y, 8.5, 8.5), 2, 2)


def _open_with(p: QPainter, c: QColor) -> None:
    """'Birlikte Aç': dosya sayfası + üstünde sağa çıkan ok."""
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    page = QPainterPath()
    page.moveTo(17, 5.5)
    page.lineTo(9, 5.5)
    page.quadTo(6.5, 5.5, 6.5, 8)
    page.lineTo(6.5, 24)
    page.quadTo(6.5, 26.5, 9, 26.5)
    page.lineTo(21, 26.5)
    page.quadTo(23.5, 26.5, 23.5, 24)
    page.lineTo(23.5, 20)
    p.drawPath(page)
    p.drawLine(QPointF(14, 18), QPointF(26, 6))
    p.drawLine(QPointF(19, 6), QPointF(26, 6))
    p.drawLine(QPointF(26, 6), QPointF(26, 13))


def _folder(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(5, 10)
    path.quadTo(5, 7.5, 7.5, 7.5)
    path.lineTo(12.5, 7.5)
    path.lineTo(15, 10)
    path.lineTo(24.5, 10)
    path.quadTo(27, 10, 27, 12.5)
    path.lineTo(27, 22.5)
    path.quadTo(27, 25, 24.5, 25)
    path.lineTo(7.5, 25)
    path.quadTo(5, 25, 5, 22.5)
    path.closeSubpath()
    p.drawPath(path)


def _update(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _W))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(6, 6, 20, 20), 30 * 16, 300 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(c))
    p.drawPolygon(QPolygonF([QPointF(27.4, 5.6), QPointF(27.4, 13.0), QPointF(20.2, 11.0)]))


def _check(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 2.6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(8, 16.5), QPointF(13.5, 22), QPointF(24.5, 10.5)]))


_DRAWERS = {
    "general": _gear,
    "appearance": _palette,
    "live": _live,
    "about": _info,
    "globe": _globe,
    "theme": _theme,
    "glass": _glass,
    "accent": _palette,
    "autoplay": _autoplay,
    "keyboard": _keyboard,
    "apps": _apps,
    "open_with": _open_with,
    "folder": _folder,
    "update": _update,
    "check": _check,
}
NAMES = frozenset(_DRAWERS)
_CACHE: dict[tuple[str, str], QIcon] = {}


def settings_icon(name: str, color: str | QColor) -> QIcon:
    """`name` simgesi `color` renginde (önbellekli; QApplication kurulduktan sonra çağrılmalı)."""
    col = QColor(color)
    key = (name, col.name(QColor.NameFormat.HexArgb))
    icon = _CACHE.get(key)
    if icon is None:
        draw = _DRAWERS[name]
        icon = _hidpi_icon(lambda p: draw(p, col))
        _CACHE[key] = icon
    return icon
