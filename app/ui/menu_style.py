"""Menü görünümü yardımcıları."""

from __future__ import annotations

from PyQt6.QtWidgets import QMenu


def compact_menu(menu: QMenu) -> None:
    """Uzun menüyü ve alt menülerini sıkı satırlarla çizdirir (theme.py: `QMenu[compact="true"]`).

    Özellik stil sayfası uygulandıktan sonra verildiği için yeniden cilalanır; yoksa satırlar eski boyda kalır.
    """
    stack = [menu]
    while stack:
        m = stack.pop()
        m.setProperty("compact", True)
        m.style().unpolish(m)
        m.style().polish(m)
        stack.extend(a.menu() for a in m.actions() if a.menu() is not None)
    from app.ui.motion import fade_menu

    fade_menu(menu)  # kısa belirme (animasyonlar kapalıysa anında)
