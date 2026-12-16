"""Apple ContentIdentifier (GUID) okuyucu.

HEIC: EXIF/XMP veya `apple_desktop:ContentIdentifier`
MOV:  QuickTime `com.apple.quicktime.content.identifier`

Dosyanın tamamı RAM'e alınmaz; baş + son pencereler okunur.
"""

from __future__ import annotations

import re
from pathlib import Path

UUID_RE = re.compile(
    rb"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
)
# Aynı kalıp, tireden başlayarak: `re` baştaki sabit karakteri (tire) hızlı tarar. 4 MB'lık blokta UUID_RE.search
# ~38 ms sürüyor ve Python kilidini (GIL) bırakmıyordu: her gezinmede arayüz ~40 ms donuyordu (Aralık 2026 ölçümü).
_DASHED_RE = re.compile(rb"-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_HEX8_RE = re.compile(rb"[0-9A-Fa-f]{8}")


def first_uuid(blob: bytes) -> bytes | None:
    """`UUID_RE.search(blob)` ile aynı sonuç (ilk eşleşme), büyük blokta ~25 kat hızlı."""
    pos = 8
    while True:
        match = _DASHED_RE.search(blob, pos)
        if match is None:
            return None
        start = match.start()
        if _HEX8_RE.fullmatch(blob, start - 8, start):
            return blob[start - 8 : match.end()]
        pos = start + 1

# Apple meta anahtarları — rastgele GUID'lerden ayırt etmek için
_ANCHORS = (
    b"ContentIdentifier",
    b"content.identifier",
    b"apple_desktop",
    b"com.apple.quicktime.content.identifier",
)

_HEAD = 2 * 1024 * 1024
_TAIL = 2 * 1024 * 1024


def _read_head_tail(path: Path, head: int = _HEAD, tail: int = _TAIL) -> bytes:
    size = path.stat().st_size
    if size <= head + tail:
        return path.read_bytes()
    with path.open("rb") as fh:
        prefix = fh.read(head)
        fh.seek(size - tail)
        suffix = fh.read(tail)
    return prefix + suffix


def _uuid_near_anchor(blob: bytes) -> str | None:
    for anchor in _ANCHORS:
        start = 0
        while True:
            idx = blob.find(anchor, start)
            if idx < 0:
                break
            window = blob[max(0, idx - 32) : idx + 160]
            match = UUID_RE.search(window)
            if match:
                return match.group().decode("ascii").lower()
            start = idx + len(anchor)
    return None


def extract_content_identifier(path: Path) -> str | None:
    """Dosyadan Apple ContentIdentifier GUID döndürür (küçük harf)."""
    try:
        blob = _read_head_tail(path)
    except OSError:
        return None
    anchored = _uuid_near_anchor(blob)
    if anchored:
        return anchored
    found = first_uuid(blob)
    return found.decode("ascii").lower() if found else None
