"""Lumina komut satırı (betikler ve yapay zekâ ajanları için): ``Lumina.exe --cli <komut> [...]``.

Komutlar: ``info <dosya>`` (tür, boyut, ölçüler, süre, EXIF özeti, canlı fotoğraf eşi), ``formats`` (açılabilen
uzantılar), ``open <dosya>`` (dosyayı yeni bir Lumina penceresinde açar), ``help`` ve ``version``. Çıktı biçimi, çıkış
kodları ve stdout'un konsolsuz exe'de nasıl yazıldığı ``app/core/cli_io.py``'de.

``app/main.py`` (ve kaynaktan ``livePhotoViewer.py``) bunu her şeyden ÖNCE çağırır: Katılımsız kurulum, güncelleme
denemesi, QApplication, pencere, tepsi simgesi, güncelleme denetimi ve "Birlikte aç" kaydı yoktur;
ayarlara (kayıt defteri) hiç yazılmaz. ``info`` ve ``formats`` yalnızca okur. ``open`` bilerek pencere açar: Explorer'da
çift tıklamadaki gibi yeni bir Lumina süreci başlatır (Lumina her dosyayı kendi penceresinde açar; açık pencerelere
bağlanılacak bir kanal yoktur, açık Lumina'ya hiçbir şey gönderilmez).

Hızlı açılış başlatıcısı (``launcher/``, Rust) ``--cli`` ile stdout/stderr tanıtıcılarını bu sürece aynen geçirir, onu
bekler ve çıkış kodunu döndürür; terminalden çağrıda konsola bağlanır (bu süreç de oraya yazar). Çağıran başlatıcıyı
sonlandırırsa (zaman aşımı) komut ``cancelled`` ile biter (``_LauncherDeath``).

İş mantığı kopyalanmaz: uzantılar ``matcher``, EXIF ``exif.exif_values`` (ayrıntılar panelinin okuduğu değerler),
canlı fotoğraf ``protocols`` / ``matcher``, görüntü ``image_loader`` / ``svg_loader``, video ``video_io`` ile okunur.
``info`` görüntüleri çözmek için QtGui'yi (QImage) yükleyebilir; QtWidgets, Q(Gui)Application ve pencere hiç yoktur.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from app.core.cli_io import Command, CliError, CliUsageError, Option, run
from app.core.version import __version__

APP_ID = "Lumina"
PROGRAM = "Lumina.exe"

DESCRIPTION = (
    "Lumina is a photo and video viewer (Live Photos and Motion Photos, HEIC, RAW, SVG, video). This command line "
    "reads file details, lists the supported formats, reads the text in a photo (OCR) and exports a photo to "
    "another format or size without opening a window; 'open' shows a file in a new Lumina window."
)
NOTES = [
    "'info' only reads the file. Sizes are in bytes, times are ISO 8601 (local time; EXIF dates have no time zone), "
    "durations are in seconds. Fields that cannot be read are null.",
    "'info' kinds: image, video, live_photo_archive (.livp) or other (\"supported\": false). For images, \"live\" "
    "tells whether the photo is a Live Photo or Motion Photo: \"embedded\" (the video is inside the file) or "
    "\"sidecar\" (a video with the same name next to it, given in \"video\"). For videos, \"paired_photo\" is the "
    "still photo of a Live Photo pair, if there is one.",
    "'info' may report \"gps\" (the location stored in the photo's EXIF), like the details panel of the window.",
    "'info' reads only file headers and never decodes the picture. Width and height are as Lumina shows the file: "
    "the EXIF orientation (images, \"orientation\" 1-8) and the rotation (videos) are applied. When a file cannot "
    "be read, \"readable\" is false and \"problem\" says why: \"too_large\" (over Lumina's pixel limit; width and "
    "height are the declared size) or \"cannot_read\". An SVG without width, height or viewBox has no fixed size: "
    "width and height are null and \"aspect_ratio\" is given when it can be measured.",
    "'export' writes a new file and never changes the original: without --out the copy goes next to the photo under "
    "a free name; an existing --out file is replaced only with --overwrite. The EXIF data is kept (orientation is "
    "applied to the pixels; --strip-location removes the GPS position), the colour profile is kept, and nothing is "
    "enlarged. With --max-mb the quality is lowered first (not below 30) and then the dimensions; when even that "
    "cannot fit, the command fails with \"size_limit\" and writes nothing. It is the only command that writes a "
    "file besides --result.",
    "'ocr' uses the text recognition built into Windows 10 and later (no network). It needs an installed OCR "
    "language (Windows language packs usually include one); \"language\" says which one was used. Coordinates are "
    "pixels of the image as Lumina shows it. Very large photos are scaled down for recognition (the coordinates "
    "still refer to the full image).",
    "'open' starts a new Lumina window with the file (or folder), exactly as a double-click in File Explorer does, "
    "and returns at once with its process id. Lumina opens every file in its own window; nothing is sent to windows "
    "that are already open. It is the only command that opens a window.",
    "Relative paths are resolved against the current folder. In Git Bash a path such as /c/Photos/a.jpg is "
    "converted for you; Windows paths (C:\\Photos\\a.jpg) work everywhere.",
    "Output is JSON Lines in UTF-8 (non-ASCII characters are escaped). Windows PowerShell 5.1 reads the output of "
    "native programs with the console code page; the escaped output is safe either way.",
    "Lumina.exe is a windowed program: cmd.exe and PowerShell do not wait for it unless its output is piped or "
    "redirected. Use 'start /wait' in cmd.exe, or pipe the output (for example to ConvertFrom-Json), when you need "
    "the exit code.",
    "The first command after Lumina.exe is downloaded or updated unpacks the program once (several seconds; a "
    "progress line with \"stage\": \"unpacking\" is written first). Later commands start in about a second.",
]

COLOR_SPACES = {1: "sRGB", 2: "Adobe RGB", 65535: "uncalibrated"}  # EXIF ColorSpace


# --------------------------------------------------------------------------------------------- yardımcılar
def _iso(stamp: float) -> Optional[str]:
    try:
        return datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return None


def _given_path(ctx) -> Path:
    text = ctx.args[0]
    if not text.strip():
        raise CliUsageError("invalid_value", "The path is empty.")
    return Path(os.path.abspath(text))


def _existing(ctx, *, folder_ok: bool) -> Path:
    path = _given_path(ctx)
    try:
        is_dir = path.is_dir()
        exists = is_dir or path.is_file()
    except OSError:  # geçersiz ad (ör. "?" içeren yol)
        exists = is_dir = False
    if not exists:
        raise CliUsageError("path_not_found", f"File not found: {path}")
    if is_dir and not folder_ok:
        raise CliUsageError("invalid_value", f"'{ctx.command.name}' needs a file, not a folder: {path}")
    return path


def _kind(suffix: str) -> str:
    from app.core.matcher import IMAGE_EXTS, VIDEO_EXTS

    if suffix == ".livp":
        return "live_photo_archive"
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in VIDEO_EXTS:
        return "video"
    return "other"


def _number(value: Any, digits: int) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, digits) if number == number and abs(number) != float("inf") else None


def exif_json(values: dict[str, Any]) -> Optional[dict]:
    """``exif.exif_values`` (ayrıntılar panelinin okuduğu ham değerler) -> İngilizce anahtarlı JSON özeti."""
    from app.core.exif import parse_taken

    out: dict[str, Any] = {}
    for key in ("camera", "lens"):
        if values.get(key):
            out[key] = str(values[key])
    if values.get("taken"):
        parsed = parse_taken(str(values["taken"]))
        out["taken"] = parsed.isoformat() if parsed is not None else str(values["taken"]).strip()
    if "iso" in values:
        try:
            out["iso"] = int(values["iso"])
        except (TypeError, ValueError):
            out["iso"] = str(values["iso"])
    for key, name, digits in (("aperture", "f_number", 2), ("exposure", "exposure_seconds", 6),
                              ("focal", "focal_length_mm", 2)):
        number = _number(values.get(key), digits)
        if number is not None:
            out[name] = number
    if "flash" in values:
        out["flash_fired"] = bool(values["flash"] & 1)
    if "color_space" in values:
        out["color_space"] = COLOR_SPACES.get(values["color_space"], values["color_space"])
    if "gps" in values:
        lat, lon = values["gps"]
        out["gps"] = {"latitude": round(lat, 6), "longitude": round(lon, 6)}
    return out or None


def _live_of_image(path: Path) -> Optional[dict]:
    """Canlı / Hareketli Fotoğraf mı: görüntüleyicinin eşleştirmesi (``matcher.resolve_live_video``) gibi, ama hiçbir
    şey çıkarılmaz (geçici dosya yok): gömülü video ofseti ya da aynı adlı yan video."""
    from app.core.matcher import paired_sidecars
    from app.core.protocols import find_protocol_offset

    try:
        hit = find_protocol_offset(path)
    except OSError:
        hit = None
    if hit is not None:
        return {"source": "embedded", "format": hit[1]}
    try:
        sidecars = paired_sidecars(path)
    except OSError:
        sidecars = []
    if sidecars:
        return {"source": "sidecar", "video": str(sidecars[0])}
    return None


_SWAPPED_ORIENTATIONS = (5, 6, 7, 8)  # EXIF: 90° döndürülmüş (aynalı ya da değil): gösterilen genişlik = yükseklik
_LIBRAW_FLIP_ORIENTATION = {0: 1, 3: 3, 5: 8, 6: 6}  # rawpy sizes.flip -> EXIF yönü
_JXL_RATIOS = {1: (1, 1), 2: (12, 10), 3: (4, 3), 4: (3, 2), 5: (16, 9), 6: (5, 4), 7: (2, 1)}
_JXL_CONTAINER = b"\x00\x00\x00\x0cJXL \r\n\x87\n"
_HEADER_BYTES = 256 * 1024


class _BitReader:
    """JPEG XL kod akışı: bitler en düşük bitten başlayarak okunur."""

    def __init__(self, data: bytes) -> None:
        self.data, self.pos = data, 0

    def read(self, count: int) -> int:
        value = 0
        for i in range(count):
            value |= ((self.data[self.pos >> 3] >> (self.pos & 7)) & 1) << i  # kısa veri: IndexError
            self.pos += 1
        return value

    def u32_size(self) -> int:
        return self.read((9, 13, 18, 30)[self.read(2)]) + 1


def _jxl_codestream(head: bytes) -> Optional[bytes]:
    """Dosyanın başından JPEG XL kod akışının başı (çıplak ya da ISO BMFF kabındaki jxlc / ilk jxlp kutusu)."""
    if head.startswith(b"\xff\x0a"):
        return head
    if not head.startswith(_JXL_CONTAINER):
        return None
    pos = 0
    while pos + 8 <= len(head):
        size, kind = int.from_bytes(head[pos:pos + 4], "big"), head[pos + 4:pos + 8]
        body = pos + 8
        if size == 1:
            size, body = int.from_bytes(head[pos + 8:pos + 16], "big"), pos + 16
        if kind == b"jxlc":
            return head[body:]
        if kind == b"jxlp":
            return head[body + 4:]  # 4 baytlık sıra numarası
        if size == 0 or size < body - pos:
            return None
        pos += size
    return None


def jxl_header(head: bytes) -> Optional[tuple[int, int, int]]:
    """JPEG XL boyutu ve yönü (genişlik, yükseklik, EXIF yönü) kod akışının SizeHeader / ImageMetadata alanlarından:
    görüntü çözülmez. Okunamazsa None."""
    stream = _jxl_codestream(head)
    if stream is None or not stream.startswith(b"\xff\x0a"):
        return None
    bits = _BitReader(stream[2:])
    try:
        small = bits.read(1)
        height = (bits.read(5) + 1) * 8 if small else bits.u32_size()
        ratio = bits.read(3)
        if ratio:
            num, den = _JXL_RATIOS[ratio]
            width = height * num // den
        else:
            width = (bits.read(5) + 1) * 8 if small else bits.u32_size()
        orientation = 1
        if not bits.read(1) and bits.read(1):  # all_default yok, extra_fields var
            orientation = bits.read(3) + 1
    except IndexError:
        return None
    return width, height, orientation


def jxr_size(head: bytes) -> Optional[tuple[int, int]]:
    """JPEG XR (TIFF benzeri kap): ImageWidth (0xBC80) / ImageHeight (0xBC81) etiketleri; görüntü çözülmez."""
    if not head.startswith(b"II\xbc"):
        return None
    try:
        offset = int.from_bytes(head[4:8], "little")
        count = int.from_bytes(head[offset:offset + 2], "little")
        values = {}
        for i in range(count):
            entry = head[offset + 2 + 12 * i: offset + 14 + 12 * i]
            if len(entry) < 12:
                break
            tag, kind = int.from_bytes(entry[0:2], "little"), int.from_bytes(entry[2:4], "little")
            values[tag] = int.from_bytes(entry[8:10] if kind == 3 else entry[8:12], "little")
    except (ValueError, IndexError):
        return None
    width, height = values.get(0xBC80), values.get(0xBC81)
    return (width, height) if width and height else None


def _read_head(path: Path) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(_HEADER_BYTES)


def _raw_size(path: Path) -> Optional[tuple[int, int, int]]:
    """Kamera RAW'ı: LibRaw yalnızca üst bilgiyi okur (``sizes``; pikseller açılmaz). (genişlik, yükseklik, yön)."""
    import rawpy

    with rawpy.imread(str(path)) as raw:
        sizes = raw.sizes
        return int(sizes.width), int(sizes.height), _LIBRAW_FLIP_ORIENTATION.get(int(sizes.flip), 1)


def _pillow_header(path: Path, out: dict) -> Optional[tuple[int, int, Optional[int]]]:
    """Pillow ile yalnızca başlık: boyut, EXIF özeti ve yön. Açarken her şeyi çözen eklenti (JPEG XL) denenmez;
    PNG'de EXIF yalnızca başlıkta varsa okunur (yoksa Pillow onu bulmak için görüntüyü çözer)."""
    import warnings

    from PIL import Image

    from app.core import exif

    Image.init()
    formats = [name for name in Image.ID if name != "JXL"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        with Image.open(path, formats=formats) as img:
            width, height = img.size
            orientation = None
            if img.format != "PNG" or "exif" in img.info:
                try:
                    data = img.getexif()
                    out["exif"] = exif_json(exif.exif_values(data))
                    orientation = int(data[0x0112]) if 0x0112 in data else None
                except Exception:  # noqa: BLE001 - bozuk EXIF: ölçüler yine verilir
                    out["exif"] = None
    return width, height, orientation


def _declared_pillow_size(path: Path) -> Optional[tuple[int, int]]:
    """Pillow'un sınırını aşan dosyanın bildirdiği boyut (yalnızca başlık; sınır geçici olarak kaldırılır)."""
    from PIL import Image

    limit, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None
    try:
        with Image.open(path, formats=[name for name in Image.ID if name != "JXL"]) as img:
            return img.size
    except Exception:  # noqa: BLE001
        return None
    finally:
        Image.MAX_IMAGE_PIXELS = limit


def _svg_details(path: Path, out: dict) -> None:
    """SVG'nin kendi bildirdiği boyut (width/height/viewBox). Bildirmiyorsa boyut yoktur: QtSvg'ye düşülmez (metin
    içeren belgede QGuiApplication olmadan süreci düşürür); en-boy oranı resvg ile ölçülür."""
    from app.core import svg_loader, svg_region

    try:
        data = svg_loader._read(path)
    except OSError:
        if path.stat().st_size > svg_loader.MAX_FILE_BYTES:
            out["problem"] = "too_large"
        return
    try:
        text, size = svg_loader._document(data)
    except Exception:  # noqa: BLE001 - bozuk / çok büyük .svgz
        text, size = None, None
    if size is not None:
        width, height = svg_region.pixel_size(size)
        out.update(readable=True, width=width, height=height)
    elif text is not None and svg_region.find_root(text) is not None:
        out.update(readable=True, aspect_ratio=None)
        probe = svg_loader._probe_aspect(path, text)
        if probe and probe[1]:
            out["aspect_ratio"] = round(probe[0] / probe[1], 4)


def _image_details(path: Path, suffix: str) -> dict:
    """Ölçüler, EXIF özeti, yön ve canlı fotoğraf eşi. Yalnızca dosya başlıkları okunur, görüntü hiç çözülmez."""
    from PIL import Image

    from app.core.image_loader import JXR_EXTS, RAW_EXTS
    from app.core.svg_loader import SVG_EXTS

    out: dict[str, Any] = {"readable": False, "width": None, "height": None, "orientation": None, "exif": None,
                           "live": None, "problem": None}
    if suffix in SVG_EXTS:
        _svg_details(path, out)
    else:
        found: Optional[tuple] = None
        try:
            head = _read_head(path)
            if suffix in RAW_EXTS:
                found = _raw_size(path)
            elif suffix in JXR_EXTS:
                size = jxr_size(head)
                found = (*size, None) if size else None
            elif suffix == ".jxl" or _jxl_codestream(head) is not None:
                found = jxl_header(head)
            else:
                found = _pillow_header(path, out)
        except Image.DecompressionBombError:
            declared = _declared_pillow_size(path)
            out.update(problem="too_large", width=declared[0] if declared else None,
                       height=declared[1] if declared else None)
        except Exception:  # noqa: BLE001 - açılamayan / bozuk dosya: "readable": false
            found = None
        if found:
            width, height, orientation = found
            if orientation in _SWAPPED_ORIENTATIONS:
                width, height = height, width
            out.update(readable=True, width=int(width), height=int(height), orientation=orientation)
        out["live"] = _live_of_image(path)
    if not out["readable"] and out["problem"] is None:
        out["problem"] = "cannot_read"
    return out


def _video_details(path: Path) -> dict:
    from app.core.matcher import still_for_video

    out: dict[str, Any] = {"readable": False, "width": None, "height": None, "rotation": None, "fps": None,
                           "duration_seconds": None, "paired_photo": None, "problem": None}
    try:
        from app.core.video_io import _capture_duration_ms, load_cv2, open_capture

        cv2 = load_cv2()
        cap, rotation = open_capture(str(path)) if cv2 is not None else (None, 0)
    except Exception:  # noqa: BLE001 - çözücü yüklenemedi
        cap, rotation = None, 0
    if cap is not None:
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            if rotation in (90, 270):
                width, height = height, width
            fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
            duration_ms = _capture_duration_ms(cv2, cap)
            out.update(
                readable=width > 0 and height > 0,
                width=width or None,
                height=height or None,
                rotation=int(rotation),
                fps=_number(fps, 3) if fps > 0 else None,
                duration_seconds=round(duration_ms / 1000.0, 3) if duration_ms > 0 else None,
            )
        finally:
            cap.release()
    try:
        still = still_for_video(path)
    except OSError:
        still = None
    out["paired_photo"] = str(still) if still is not None else None
    if not out["readable"]:
        out["problem"] = "cannot_read"
    return out


# --------------------------------------------------------------------------------------------- komutlar
def _info(ctx) -> dict:
    path = _existing(ctx, folder_ok=False)
    suffix = path.suffix.lower()
    kind = _kind(suffix)
    try:
        stat = path.stat()
    except OSError as exc:
        raise CliError("unreadable", f"The file could not be read: {exc.strerror or exc}") from None
    ctx.progress(stage="reading", kind=kind)
    result: dict[str, Any] = {
        "path": str(path),
        "name": path.name,
        "extension": suffix,
        "kind": kind,
        "supported": kind != "other",
        "size_bytes": stat.st_size,
        "modified": _iso(stat.st_mtime),
        "created": _iso(getattr(stat, "st_birthtime", stat.st_ctime)),
    }
    if kind == "image":
        result.update(_image_details(path, suffix))
    elif kind == "video":
        result.update(_video_details(path))
    elif kind == "live_photo_archive":
        result["live"] = {"source": "archive"}
    return result


def _formats(ctx) -> dict:
    from app.core.matcher import IMAGE_EXTS, VIDEO_EXTS

    images = sorted(IMAGE_EXTS - {".livp"})
    videos = sorted(VIDEO_EXTS)
    return {
        "image": images,
        "video": videos,
        "live_photo_archive": [".livp"],
        "count": len(images) + len(videos) + 1,
        "live_photo": "Live Photos and Motion Photos: a photo with the video inside it (HEIC/JPEG), a .livp "
                      "archive, or a photo and a video with the same name in the same folder (IMG_1234.HEIC + "
                      "IMG_1234.MOV).",
    }


def launch_command(path: Path) -> tuple[list[str], str]:
    """Yeni pencerenin komutu (Explorer'daki "Birlikte aç" ile aynı dosya argümanı) ve çalışma klasörü. Derlenmiş
    sürümde bu sürecin kendi exe'si, başlatıcının yaptığı gibi (``LUMINA_LAUNCHER`` ortamda kalır): dönen süreç
    numarası pencerenin kendisidir, birazdan kapanan başlatıcınınki değil. Kaynaktan livePhotoViewer.py."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        return [str(exe), str(path)], str(exe.parent)
    root = Path(__file__).resolve().parents[1]
    python = Path(sys.executable)
    windowed = python.with_name("pythonw.exe")
    return [str(windowed if windowed.is_file() else python), str(root / "livePhotoViewer.py"), str(path)], str(root)


def launch_env() -> dict[str, str]:
    """Yeni pencerenin ortamı: bu sürecin PyInstaller değişkenleri taşınmaz (yeni süreç kendininkileri kurar).
    ``LUMINA_LAUNCHER`` kalır: pencere, başlatıcıdan açılmış gibi kullanıcının Lumina.exe'sini bilir."""
    env = dict(os.environ)
    for key in list(env):
        if key.upper().startswith(("_MEI", "_PYI")) or key.upper() in ("PYTHONHOME", "PYTHONPATH"):
            del env[key]
    return env


def spawn_window(argv: list[str], cwd: str) -> subprocess.Popen:
    """Pencereyi bu süreçten bağımsız başlatır: konsolsuz, ayrı süreç grubunda (terminaldeki Ctrl+C ona gitmez) ve
    mümkünse çağıranın iş nesnesinden (job) ayrılarak: çağıran bittiğinde pencere kapanmasın."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000) if os.name == "nt" else 0
    if os.name == "nt":
        try:  # yeni pencere öne gelebilsin (çağıran önde ise)
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        except (AttributeError, OSError):
            pass
    error: Optional[OSError] = None
    for extra in ((breakaway, 0) if breakaway else (0,)):
        try:
            return subprocess.Popen(argv, cwd=cwd, env=launch_env(), creationflags=flags | extra, close_fds=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:  # iş nesnesi ayrılmaya izin vermiyor (erişim engellendi): ayrılmadan dene
            error = exc
    raise CliError("launch_failed", f"Lumina could not be started: {error.strerror or error}")


def _open(ctx) -> dict:
    path = _existing(ctx, folder_ok=True)
    if path.is_file() and _kind(path.suffix.lower()) == "other":
        raise CliError("unsupported_type", f"Lumina cannot open this type of file: {path.name}",
                       {"path": str(path)})
    argv, cwd = launch_command(path)
    ctx.finishing()
    proc = spawn_window(argv, cwd)
    return {"path": str(path), "pid": proc.pid, "new_window": True}


# --------------------------------------------------------------------------------------------- dışa aktarma
def _int_between(low: int, high: int):
    def convert(text: str) -> int:
        try:
            value = int(text.strip())
        except ValueError:
            raise ValueError(f"expected a whole number from {low} to {high}") from None
        if not low <= value <= high:
            raise ValueError(f"expected a whole number from {low} to {high}")
        return value
    return convert


def _megabytes(text: str) -> float:
    try:
        value = float(text.strip().replace(",", "."))
    except ValueError:
        raise ValueError("expected a size in megabytes, e.g. 2 or 0.5") from None
    if not 0.0001 <= value <= 100_000:  # nan da buraya düşer
        raise ValueError("expected a size in megabytes, e.g. 2 or 0.5")
    return value


def _export_destination(ctx, source: Path, fmt: Optional[str]) -> tuple[Optional[Path], Path, str]:
    """(hedef dosya ya da None, hedef klasör, biçim). ``--out`` bir klasörse ad kendiliğinden seçilir; dosyaysa biçim
    uzantısından gelir (``--format`` ile çelişemez)."""
    from app.core.export import FORMATS

    given = ctx.opts["out"]
    if given is None:
        return None, source.parent, fmt or "jpeg"
    if not given.strip():
        raise CliUsageError("invalid_value", "--out is empty.")
    target = Path(os.path.abspath(given))
    try:
        is_dir = target.is_dir()
    except OSError:
        is_dir = False
    if is_dir:
        return None, target, fmt or "jpeg"
    if given.endswith(("/", "\\")):
        raise CliUsageError("path_not_found", f"Folder not found: {target}")
    by_suffix = {suffix: name for name, suffix in FORMATS.items()}
    by_suffix.update({".jpeg": "jpeg", ".jpe": "jpeg"})
    named = by_suffix.get(target.suffix.lower())
    if named is None:
        raise CliUsageError(
            "invalid_value", f"--out must be an existing folder or a file name ending in "
                             f"{', '.join(sorted(by_suffix))}: {target}",
        )
    if fmt is not None and fmt != named:
        raise CliUsageError("invalid_value", f"--format {fmt} does not match the file name {target.name}.")
    try:
        parent_ok = target.parent.is_dir()
    except OSError:
        parent_ok = False
    if not parent_ok:
        raise CliUsageError("path_not_found", f"Folder not found: {target.parent}")
    return target, target.parent, named


_SAME_FILE_TEXT = "The destination is the original file; export never overwrites the original."


def _auto_enhanced(source: Path):
    """(düzeltilmiş PIL görüntü, kullanılan ayarlar). Düzenle panelindeki "Otomatik" ile aynı hesap."""
    import numpy as np
    from PIL import Image

    from app.core import adjust
    from app.core.image_edit import load_edit_source

    image, meta = load_edit_source(source)
    pixels = np.asarray(image)
    suggestion = adjust.auto_adjust(pixels)
    out = Image.fromarray(adjust.apply(pixels, suggestion))
    if meta.get("icc_profile"):
        out.info["icc_profile"] = meta["icc_profile"]
    return out, {name: getattr(suggestion, name) for name in adjust.TONE_FIELDS if getattr(suggestion, name)}


def _export(ctx) -> dict:
    from app.core import export as ex
    from app.core.svg_loader import SVG_EXTS

    source = _existing(ctx, folder_ok=False)
    suffix = source.suffix.lower()
    if _kind(suffix) != "image" or suffix in SVG_EXTS:
        raise CliError("unsupported_type", f"Only photos can be exported: {source.name}", {"path": str(source)})
    o = ctx.opts
    if o["long_edge"] is not None and o["percent"] is not None:
        raise CliUsageError("invalid_value", "Give --long-edge or --percent, not both.")
    dest, folder, fmt = _export_destination(ctx, source, o["format"])
    limit_mb = o["max_mb"]
    opts = ex.ExportOptions(
        fmt=fmt, long_edge=o["long_edge"], percent=o["percent"], quality=o["quality"],
        strip_location=bool(o["strip_location"]),
        max_bytes=int(limit_mb * 1024 * 1024) if limit_mb is not None else None,
    )
    if dest is None:
        dest = ex.default_export_path(source, folder, opts)
    elif ex._same_file(dest, source):
        # Önce bu: "zaten var (--overwrite kullan)" demek yanıltırdı, --overwrite de özgün dosyayı değiştirmez.
        raise CliUsageError("invalid_value", _SAME_FILE_TEXT)
    elif dest.exists() and not o["overwrite"]:
        raise CliError("destination_exists", f"The destination already exists (use --overwrite): {dest}",
                       {"path": str(dest)})
    ctx.progress(stage="reading")
    enhanced: Optional[dict] = None
    try:
        image = None
        if o["auto_enhance"]:
            image, enhanced = _auto_enhanced(source)
        ctx.progress(stage="encoding", format=fmt)
        result = ex.export_image(source, dest, opts, image, require_fit=True)
    except ValueError as exc:
        text = str(exc)
        if text == ex.SAME_FILE_ERROR:
            raise CliUsageError("invalid_value", _SAME_FILE_TEXT) from None
        if text == ex.LIMIT_ERROR:
            raise CliError("size_limit", f"The photo cannot be made to fit in {limit_mb:g} MB as {fmt}; nothing "
                                         f"was written.", {"max_mb": limit_mb}) from None
        if text == ex.NO_AVIF_ERROR:
            raise CliError("encoder_missing", "This build cannot write AVIF.") from None
        raise CliError("export_failed", "The photo could not be exported.", {"path": str(source)}) from None
    except CliError:
        raise
    except MemoryError:
        raise CliError("export_failed", "The photo is too large to export.", {"path": str(source)}) from None
    except OSError as exc:
        raise CliError("export_failed", f"The photo could not be exported: {exc.strerror or type(exc).__name__}",
                       {"path": str(source)}) from None
    except Exception as exc:  # noqa: BLE001 - çözücü / kodlayıcı hatası: tür adı yeter, iç ayrıntı çıktıya girmez
        raise CliError("export_failed", f"The photo could not be exported ({type(exc).__name__}).",
                       {"path": str(source)}) from None
    ctx.finishing()
    return {
        "path": str(result.path),
        "source": str(source),
        "format": fmt,
        "width": result.width,
        "height": result.height,
        "size_bytes": result.size_bytes,
        "quality": None if fmt == "png" else result.quality,
        "location_removed": bool(o["strip_location"]),
        "auto_enhanced": enhanced,
    }


_OCR_ERRORS = {
    "unsupported": ("ocr_unavailable", "Text recognition (Windows OCR) is not available on this system."),
    "no_language": ("ocr_no_language", "No Windows OCR language is installed (add a language in the Language "
                                       "section of Windows Settings)."),
    "too_small": ("too_small", "The image is too small for text recognition (an edge under 40 pixels)."),
    "timeout": ("ocr_failed", "Text recognition took too long."),
    "cancelled": ("cancelled", "Text recognition was cancelled."),
}


def _round_rect(rect) -> dict:
    x, y, w, h = rect
    return {"x": round(x, 1), "y": round(y, 1), "width": round(w, 1), "height": round(h, 1)}


def _ocr(ctx) -> dict:
    from app.core import ocr
    from app.core.image_loader import load_pil

    source = _existing(ctx, folder_ok=False)
    if _kind(source.suffix.lower()) != "image":
        raise CliError("unsupported_type", f"Only photos can be read: {source.name}", {"path": str(source)})
    if not ocr.supported():
        code, text = _OCR_ERRORS["unsupported"]
        raise CliError(code, text)
    language = ctx.opts["lang"]
    ctx.progress(stage="reading")
    try:
        image = load_pil(source)
    except MemoryError:
        raise CliError("cannot_read", "The photo is too large to read.", {"path": str(source)}) from None
    except Exception as exc:  # noqa: BLE001 - çözücü hatası: tür adı yeter
        raise CliError("cannot_read", f"The photo could not be read ({type(exc).__name__}).",
                       {"path": str(source)}) from None
    ctx.progress(stage="recognizing")
    try:
        result = ocr.recognize_pil(image, language=language)
    except ocr.OcrError as exc:
        code, text = _OCR_ERRORS.get(exc.code, ("ocr_failed", "The text could not be recognised."))
        raise CliError(code, text, {"path": str(source)}) from None
    ctx.finishing()
    return {
        "path": str(source),
        "language": result.language,
        "languages": ocr.available_languages(),
        "width": image.width,
        "height": image.height,
        "text": result.text,
        "lines": [{"text": line.text, **_round_rect(line.rect)} for line in result.lines],
        "angle": None if result.angle is None else round(result.angle, 2) + 0.0,  # -0.0 -> 0.0
    }


def build_commands() -> list[Command]:
    p = f"{PROGRAM} --cli"
    return [
        Command(
            name="info",
            summary="Details of a photo or video: type, size, dimensions, duration, EXIF summary, Live Photo pair.",
            handler=_info,
            min_args=1,
            max_args=1,
            arguments="FILE",
            arguments_help="The photo or video to read.",
            result="path, name, extension, kind (image|video|live_photo_archive|other), supported, size_bytes, "
                   "modified, created; images: readable, width, height, orientation, exif {camera, lens, taken, iso, "
                   "f_number, exposure_seconds, focal_length_mm, flash_fired, color_space, gps {latitude, "
                   "longitude}} or null, live {source embedded|sidecar, format|video} or null, problem "
                   "(too_large|cannot_read or null), SVG without a size: aspect_ratio; videos: readable, width, "
                   "height, rotation, fps, duration_seconds, paired_photo, problem.",
            examples=[f'{p} info "C:\\Photos\\IMG_1234.HEIC"', f"{p} info clip.mp4 --out details.json"],
        ),
        Command(
            name="formats",
            summary="The file types Lumina opens (extensions).",
            handler=_formats,
            result="image, video, live_photo_archive (lists of extensions), count, live_photo.",
            examples=[f"{p} formats"],
        ),
        Command(
            name="open",
            summary="Show a file (or folder) in a new Lumina window. This command opens a window.",
            handler=_open,
            min_args=1,
            max_args=1,
            arguments="FILE",
            arguments_help="The photo, video or folder to show.",
            result="path, pid (the new Lumina window's process), new_window.",
            examples=[f'{p} open "C:\\Photos\\IMG_1234.HEIC"'],
        ),
        Command(
            name="export",
            summary="Save a copy of a photo in another format or size (JPEG, PNG, WebP, AVIF). Can fit a size limit, "
                    "remove the location and auto-enhance. The original is never changed.",
            handler=_export,
            min_args=1,
            max_args=1,
            arguments="FILE",
            arguments_help="The photo to export (any photo type from the formats command except SVG).",
            options=[
                Option("--out", "Destination: an existing folder (the name is chosen and never replaces a file) or a "
                                "file name ending in .jpg, .png, .webp or .avif. Default: the photo's own folder.",
                       "PATH"),
                Option("--format", "Output format. Default: from the --out file name, otherwise jpeg.", "FORMAT",
                       ("jpeg", "png", "webp", "avif")),
                Option("--long-edge", "Longest side in pixels (never enlarges).", "PIXELS",
                       convert=_int_between(1, 65535)),
                Option("--percent", "Size as a percentage of the original, 1-100.", "N", convert=_int_between(1, 100)),
                Option("--quality", "Quality 1-100 (ignored for png).", "N", default=85,
                       convert=_int_between(1, 100)),
                Option("--max-mb", "Fit the file under this size in megabytes: quality is lowered first (not below "
                                   "30), then the dimensions. Fails with size_limit, writing nothing, when it "
                                   "cannot fit.", "MB", convert=_megabytes),
                Option("--strip-location", "Remove the GPS position from the copy."),
                Option("--auto-enhance", "Apply the Edit panel's Auto correction (exposure, contrast, highlights, "
                                         "shadows) to the copy."),
                Option("--overwrite", "Replace the --out file if it exists (never the original)."),
            ],
            result="path, source, format, width, height, size_bytes, quality (null for png), location_removed, "
                   "auto_enhanced (the settings Auto chose, {} when none were needed, null without --auto-enhance).",
            examples=[f'{p} export photo.heic --out "C:\\Temp" --long-edge 2000',
                      f"{p} export photo.jpg --out small.webp --max-mb 0.5 --strip-location"],
        ),
        Command(
            name="ocr",
            summary="Read the text in a photo or screenshot with the Windows text recognition (OCR). Only reads the "
                    "file.",
            handler=_ocr,
            min_args=1,
            max_args=1,
            arguments="FILE",
            arguments_help="The photo to read (any photo type from the formats command).",
            options=[
                Option("--lang", "Recognition language as a tag such as tr or en-US. Default: the Windows user's "
                                 "languages. A language that is not installed falls back to the default.", "TAG"),
            ],
            result="path, language (the one used), languages (installed recognition languages), width, height (as "
                   "shown, EXIF orientation applied), text (lines joined with newlines, empty when no text was "
                   "found), lines [{text, x, y, width, height}] in image pixels, angle (detected text angle in "
                   "degrees or null).",
            examples=[f'{p} ocr "C:\\Pictures\\screenshot.png"', f"{p} ocr receipt.jpg --lang tr --out text.json"],
        ),
    ]


# --------------------------------------------------------------------------------------------- başlatıcı
class _LauncherDeath:
    """Hızlı açılış başlatıcısı (kullanıcının Lumina.exe'si, ``LUMINA_LAUNCHER``) bu süreci açıp bekler. Çağıran onu
    sonlandırırsa (ör. zaman aşımında) bu süreç kendiliğinden durmaz: başlatıcının bitişi Ctrl+C gibi işlenir (sonuç
    satırı ``cancelled``). Komut bir çözücünün içinde takılı kaldıysa ``GRACE`` saniye sonra süreç yine biter."""

    GRACE = 10.0

    def start(self) -> bool:
        launcher = os.environ.get("LUMINA_LAUNCHER")
        if os.name != "nt" or not getattr(sys, "frozen", False) or not launcher:
            return False
        return self.watch(launcher)

    def watch(self, launcher: str, parent: Optional[int] = None) -> bool:
        """``parent`` (varsayılan: üst süreç) gerçekten ``launcher`` exe'si ve bizden önce başlamışsa izler."""
        try:
            from app.core.cli_io import _Win32

            api = _Win32()
            parent = parent or api.parent_map().get(os.getpid())
            handle = api.open_process(parent) if parent else None
            if handle is None:
                return False
            image = api.image_path(handle)
            try:
                same = bool(image) and os.path.samefile(image, launcher)
            except OSError:
                same = False
            if not same or not api.started_before(parent, os.getpid()):
                api.k32.CloseHandle(handle)
                return False
        except Exception:  # noqa: BLE001 - izleme yalnızca bir güvence
            return False
        threading.Thread(target=self._wait, args=(api, handle), name="cli-launcher-watch", daemon=True).start()
        return True

    def _wait(self, api, handle) -> None:
        try:
            if api.k32.WaitForSingleObject(handle, 0xFFFFFFFF) != 0:
                return
        except Exception:  # noqa: BLE001
            return
        from app.core import cli_io

        if cli_io._Interrupts.accepting:
            import _thread

            _thread.interrupt_main()  # ana iş parçacığında KeyboardInterrupt -> "cancelled"
        time.sleep(self.GRACE)
        os._exit(1)  # çağıran gitti ve komut hâlâ bitmedi


def _log_internal_error(exc: BaseException) -> None:
    import logging

    from app.core.applog import install_app_log

    install_app_log()
    logging.getLogger("app.cli").error("Komut satiri beklenmeyen hata", exc_info=exc)


def main(argv: list[str], writer=None) -> int:
    """``--cli`` sonrasındaki argümanlar -> çıkış kodu (0 başarı, 1 iş hatası, 2 kullanım hatası)."""
    if writer is None:
        _LauncherDeath().start()
    return run(
        argv, app=APP_ID, version=__version__, program=PROGRAM, description=DESCRIPTION, commands=build_commands(),
        writer=writer, notes=NOTES, on_internal_error=_log_internal_error,
    )
