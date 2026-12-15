"""Masaüstü arka planı yapma (yalnızca Windows).

Gösterilen görüntü (döndürme uygulanmış hâliyle) uygulamanın veri klasörüne JPEG olarak yazılır ve Windows'a o dosya
bildirilir: HEIC, RAW, WebP, SVG gibi Windows'un arka plan olarak doğrudan açamadığı biçimler de çalışır; özgün dosya
taşınsa ya da silinse arka plan kaybolmaz. Saydam görüntü siyah zemine oturtulur.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QPainter

from app.core.paths import get_user_data_dir

SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
FOLDER = "wallpaper"
FILE_NAME = "arka-plan.jpg"
JPEG_QUALITY = 95


def supported(platform: str | None = None) -> bool:
    return (platform if platform is not None else sys.platform) == "win32"


def wallpaper_file() -> Path:
    return get_user_data_dir() / FOLDER / FILE_NAME


def save_wallpaper_image(image: QImage, dest: Path) -> Path:
    """`image`'ı `dest`'e JPEG olarak yazar (önce geçici dosya, sonra yer değiştirme: yarım dosya kalmaz)."""
    if image.isNull():
        raise ValueError("empty image")
    flat = image
    if image.hasAlphaChannel():
        flat = QImage(image.size(), QImage.Format.Format_RGB32)
        flat.fill(Qt.GlobalColor.black)
        painter = QPainter(flat)
        painter.drawImage(0, 0, image)
        painter.end()
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp" + dest.suffix)
    try:
        if not flat.save(str(tmp), "JPG", JPEG_QUALITY):
            raise OSError(f"could not write {tmp.name}")
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink()  # yarım geçici dosya kalmasın
        except OSError:
            pass
        raise
    return dest


def _system_set(path: str) -> bool:
    import ctypes

    return bool(
        ctypes.windll.user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, path, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    )


def set_wallpaper(image: QImage, dest: Path | None = None, setter=None) -> Path:
    """Görüntüyü yazıp masaüstü arka planı yapar; yazılan dosyanın yolunu döner. Başarısızlıkta OSError.

    `setter(yol) -> bool`: sisteme bildiren işlev (testler gerçek ayarı değiştirmesin diye değiştirilebilir)."""
    target = save_wallpaper_image(image, dest if dest is not None else wallpaper_file())
    if not (setter or _system_set)(str(target)):
        raise OSError("SystemParametersInfo(SPI_SETDESKWALLPAPER) failed")
    return target
