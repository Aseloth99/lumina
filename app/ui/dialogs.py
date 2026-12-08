"""Özel mesaj kutusunu (`message_box`) Lumina'nın teması, simgesi ve diline bağlar (süreç başına bir kez yeterli)."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from app.resources import theme
from app.resources.locales import get_active_language
from app.ui import message_box, update_check_ui


def configure_dialogs() -> None:
    """Kutular her açılışta o anki temayı/vurguyu (`theme.active_palette`) ve kullanıcının seçtiği dili okur."""
    message_box.configure(
        palette_provider=theme.active_palette,
        app_icon_provider=lambda: QApplication.windowIcon(),
        lang_provider=get_active_language,
        combo_arrow_provider=theme.combo_arrow_qss,
    )
    update_check_ui.configure(
        accent_text_provider=lambda dark: theme.palette("dark" if dark else "light", theme.active_accent())["accent_text"]
    )
