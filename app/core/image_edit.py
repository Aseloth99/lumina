"""Temel düzenleme: kayıpsız JPEG döndürme (EXIF yönü), döndürüp kaydetme, kırpma, ayarları (düzenleme paneli) kaydetme,
benzersiz ad.

Widget yok. JPEG'de piksel verisine DOKUNULMAZ: yalnızca EXIF Orientation etiketi yazılır (kayıpsız).
"""

from __future__ import annotations

import dataclasses
import os
import re
import struct
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

if TYPE_CHECKING:  # numpy yalnızca kullanılınca (işlev içinde) yüklenir
    import numpy as np

    from app.core.adjust import Adjust

JPEG_EXTS = {".jpg", ".jpeg", ".jpe", ".jfif"}
# Piksel yeniden kodlamasıyla (kayıpsız biçimler) döndürülebilenler.
REENCODE_EXTS = {".png", ".bmp", ".tif", ".tiff", ".webp"}
ROTATABLE_EXTS = JPEG_EXTS | REENCODE_EXTS

_ORIENTATION_TAG = 0x0112


def _np():
    """numpy yalnızca yön hesabında gerekir; modül açılışta (ana pencereyle) içe aktarılırken yüklenmesin."""
    import numpy

    return numpy


# EXIF Orientation -> piksel dönüşümü (PIL.ImageOps.exif_transpose ile aynı anlam).
_APPLY = {
    1: lambda a: a,
    2: lambda a: _np().fliplr(a),
    3: lambda a: _np().rot90(a, 2),
    4: lambda a: _np().flipud(a),
    5: lambda a: a.T,
    6: lambda a: _np().rot90(a, -1),
    7: lambda a: _np().rot90(a.T, 2),
    8: lambda a: _np().rot90(a, 1),
}


def _rot_cw(a: np.ndarray, degrees: int) -> np.ndarray:
    return _np().rot90(a, -((degrees // 90) % 4))


def combine_orientation(current: int, extra_cw_degrees: int) -> int:
    """Görüntü şu an `current` yönüyle gösteriliyor; üstüne saat yönünde `extra_cw_degrees` dönüş
    uygulanınca yazılması gereken yeni EXIF yönü (1..8)."""
    np = _np()
    current = current if current in _APPLY else 1
    base = np.arange(6).reshape(2, 3)
    target = _rot_cw(_APPLY[current](base), int(extra_cw_degrees) % 360)
    for value, fn in _APPLY.items():
        out = fn(base)
        if out.shape == target.shape and np.array_equal(out, target):
            return value
    return 1


# Yeniden kodlama yalnızca tek kareli, kanal başına 8 bit görüntülerde: aksi halde animasyon / sayfalar ilk kareye,
# 16 bit PNG/TIFF 8 bite iner ve özgün dosyanın üzerine yazılırdı.
_REENCODE_MODES = frozenset({"1", "L", "LA", "P", "PA", "RGB", "RGBA", "CMYK"})
UNSAFE_REENCODE = "animasyonlu, çok sayfalı ya da 8 bitten derin görüntü: döndürme kaydedilmedi (özgün dosya korundu)"


def _reencode_is_safe(im: Image.Image) -> bool:
    """Açılmış (henüz yüklenmemiş) görüntü kayıpsız yeniden kodlanabilir mi?"""
    if getattr(im, "n_frames", 1) > 1 or im.mode not in _REENCODE_MODES:
        return False
    for tile in im.tile:  # 16 bit RGB PNG/TIFF de "RGB" kipinde açılır; derinlik ham kipte görünür (RGB;16B)
        args = tile[3] if len(tile) > 3 else None
        raw = args[0] if isinstance(args, tuple) and args else args
        if isinstance(raw, str) and ("16" in raw or "32" in raw):
            return False
    return True


def can_rotate_save(path: Path) -> bool:
    """Döndürme dosyaya kaydedilebilir mi? JPEG: yalnızca EXIF yönü yazılır (her zaman güvenli). Diğerleri:
    dosya açılıp yeniden kodlamanın kayıpsız olacağı denetlenir."""
    ext = path.suffix.lower()
    if ext in JPEG_EXTS:
        return True
    if ext not in REENCODE_EXTS:
        return False
    try:
        with Image.open(path) as im:
            return _reencode_is_safe(im)
    except Exception:  # noqa: BLE001 — açılamayan dosya için seçenek sunulmaz
        return False


# --------------------------------------------------------------------------- JPEG (kayıpsız)

def _read_orientation_and_patch_offset(app1: bytes) -> tuple[int, int | None]:
    """APP1 Exif gövdesinden (b'Exif\\0\\0' sonrası TIFF) yön değeri ve değerin dosya içi ofseti.

    Dönüş: (yön, TIFF başlığına göre 2 baytlık değerin ofseti) — etiket yoksa (1, None).
    """
    tiff = app1
    if len(tiff) < 8:
        return 1, None
    endian = "<" if tiff[:2] == b"II" else ">" if tiff[:2] == b"MM" else None
    if endian is None:
        return 1, None
    ifd0 = struct.unpack(endian + "I", tiff[4:8])[0]
    if ifd0 + 2 > len(tiff):
        return 1, None
    count = struct.unpack(endian + "H", tiff[ifd0:ifd0 + 2])[0]
    for i in range(count):
        entry = ifd0 + 2 + i * 12
        if entry + 12 > len(tiff):
            break
        tag, typ, cnt = struct.unpack(endian + "HHI", tiff[entry:entry + 8])
        if tag == _ORIENTATION_TAG and typ == 3 and cnt == 1:
            value = struct.unpack(endian + "H", tiff[entry + 8:entry + 10])[0]
            return (value if 1 <= value <= 8 else 1), entry + 8
    return 1, None


def _segments(data: bytes):
    """(işaret, başlangıç, bitiş) — SOS'a kadar JPEG üst bilgi segmentleri."""
    pos = 2
    n = len(data)
    while pos + 4 <= n and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA or marker == 0xD9:  # SOS / EOI
            return
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        yield marker, pos, pos + 2 + length
        pos += 2 + length


def jpeg_orientation(path: Path) -> int:
    """Dosyadaki EXIF yönü (yoksa 1). Büyük dosyayı okumaz: yalnızca üst bilgi penceresi."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(256 * 1024)
    except OSError:
        return 1
    if head[:2] != b"\xff\xd8":
        return 1
    for marker, start, end in _segments(head):
        if marker == 0xE1 and head[start + 4:start + 10] == b"Exif\x00\x00":
            return _read_orientation_and_patch_offset(head[start + 10:end])[0]
    return 1


def _exif_with_orientation(orientation: int) -> bytes:
    exif = Image.Exif()
    exif[_ORIENTATION_TAG] = int(orientation)
    return exif.tobytes()  # b'Exif\0\0' + TIFF


def write_jpeg_orientation(src: Path, dst: Path, orientation: int) -> None:
    """Piksel verisini yeniden kodlamadan EXIF yönünü `orientation` yap. `dst == src` olabilir (atomik)."""
    if not 1 <= orientation <= 8:
        raise ValueError("geçersiz EXIF yönü")
    data = Path(src).read_bytes()
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPEG değil")

    out: bytes | None = None
    for marker, start, end in _segments(data):
        if marker == 0xE1 and data[start + 4:start + 10] == b"Exif\x00\x00":
            tiff = data[start + 10:end]
            _value, off = _read_orientation_and_patch_offset(tiff)
            if off is not None:
                endian = "<" if tiff[:2] == b"II" else ">"
                patched = bytearray(data)
                struct.pack_into(endian + "H", patched, start + 10 + off, orientation)
                out = bytes(patched)
            break
    if out is None:
        # Etiket yok: yalnızca Orientation içeren yeni APP1'i SOI/JFIF'ten sonra ekle (diğer EXIF korunur
        # çünkü mevcut APP1 yoksa kaybedilecek bir şey yok; varsa aşağıda birleştirilir).
        existing = None
        for marker, start, end in _segments(data):
            if marker == 0xE1 and data[start + 4:start + 10] == b"Exif\x00\x00":
                existing = (start, end)
                break
        if existing is not None:
            exif = Image.Exif()
            exif.load(data[existing[0] + 4:existing[1]])
            exif[_ORIENTATION_TAG] = int(orientation)
            body = exif.tobytes()
            seg = b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
            out = data[:existing[0]] + seg + data[existing[1]:]
        else:
            body = _exif_with_orientation(orientation)
            seg = b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
            insert_at = 2
            for marker, start, end in _segments(data):
                if marker == 0xE0:  # JFIF'ten sonra
                    insert_at = end
                break
            out = data[:insert_at] + seg + data[insert_at:]
    _atomic_write(Path(dst), out)


REPLACE_RETRIES = 12
REPLACE_RETRY_DELAY = 0.08  # sn; toplam ~1 sn


def replace_with_retry(tmp: str | os.PathLike, dst: str | os.PathLike) -> None:
    """`os.replace`, Windows'ta hedef o an başka bir okuyucu tarafından açıksa kısa aralıklarla yeniden dener.

    Windows, açık bir dosyanın yerine yazmayı reddeder (PermissionError). Lumina aynı dosyayı kendisi de okur (klasör
    taraması çekim tarihini, film şeridi küçük resmi, Ayrıntılar EXIF'i okurken); antivirüs ve dizin oluşturucu da
    okur. Okuma milisaniyeler sürer: tek denemede "Döndürme kaydedilemedi" demek yerine beklenir. Arka plan iş
    parçacığında çağrılır (EditWorker): beklemek arayüzü dondurmaz."""
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                raise
            time.sleep(REPLACE_RETRY_DELAY)


def _atomic_write(dst: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        replace_with_retry(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- yeniden kodlama

# TIFF düzen etiketleri (boyut, şerit ofsetleri, sıkıştırma…): yeni dosyada yazıcı belirler, kaynaktan taşınmaz.
_LAYOUT_TAGS = frozenset(
    {254, 255, 256, 257, 258, 259, 262, 266, 273, 277, 278, 279, 284, 317, 320, 322, 323, 324, 325, 338, 339, 530, 532}
)
_XMP_TAG = 700
_SUB_IFD_TAGS = (0x8769, 0x8825, 0xA005)  # Exif / GPS / Interop alt dizinleri
_EDIT_ONLY_KEYS = ("source_gray", "gray_icc_profile")  # `load_edit_source` üst bilgisinde, dosyaya yazılmayan anahtarlar
_WEBP_LOSSY_QUALITY = 95


def _kept_metadata(source: Image.Image, frame: Image.Image) -> dict:
    """Yeniden kodlamada korunacak üst bilgi: EXIF (çekim tarihi, GPS…), ICC profili ve XMP. Kaynak açıkken çağrılır.

    EXIF kaynaktan okunur (TIFF'te dosya etiketlerinde durur); yön etiketi atılır, pikseller artık dik. ICC/XMP
    döndürülmüş kareden alınır (Pillow XMP'deki yönü de sıfırlar)."""
    exif = source.getexif()
    for tag in [_ORIENTATION_TAG, *(k for k in exif if k in _LAYOUT_TAGS)]:
        exif.pop(tag, None)
    for ifd in _SUB_IFD_TAGS:  # alt dizinler dosya kapanmadan okunsun (kayıtta dosyadan okunamazdı)
        if ifd in exif:
            exif.get_ifd(ifd)
    meta: dict = {"exif": exif} if len(exif) else {}
    for key in ("icc_profile", "xmp"):
        if frame.info.get(key):
            meta[key] = frame.info[key]
    return meta


def _save_pil(img: Image.Image, dest: Path, exif: Image.Exif | None = None, meta: dict | None = None) -> None:
    """Uzantıya göre kaydet (JPEG yüksek kalite; PNG/WebP/TIFF/BMP kayıpsız). Atomik.

    `meta`: yazılacak exif / icc_profile / xmp (bkz. `_kept_metadata`). JPEG'de `exif` verilmişse o kullanılır.
    Düzenleme kaydında (`load_edit_source`) ayrıca: `dpi` (çözünürlük), `jpeg_segments` (JPEG'e aynen eklenecek
    Photoshop / IPTC ve yorum segmentleri), `png_chunks` (PNG'ye aynen yazılacak metin ve renk yığınları),
    `webp_lossy` (kaynak kayıplı WebP: kayıpsıza çevrilip dosya büyütülmez, yüksek kalitede kayıplı yazılır).
    Gri ("L") görüntü JPEG'e gri yazılır (gri ICC profili RGB'ye eklenemezdi)."""
    ext = dest.suffix.lower()
    meta = dict(meta or {})
    dpi = meta.pop("dpi", None)
    jpeg_segments = meta.pop("jpeg_segments", None)
    png_chunks = meta.pop("png_chunks", None)
    webp_lossy = bool(meta.pop("webp_lossy", False))
    for key in _EDIT_ONLY_KEYS:  # yalnızca `adjust_and_save`in okuduğu anahtarlar: yazıcıya gitmez
        meta.pop(key, None)
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent), suffix=dest.suffix)
    os.close(fd)
    try:
        if ext in JPEG_EXTS:
            rgb = img if img.mode in ("RGB", "L") else img.convert("RGB")
            kwargs: dict = {"quality": 95, "optimize": True, "subsampling": 0}
            if exif is None:
                exif = meta.get("exif")
            if exif is not None:
                kwargs["exif"] = exif
            for key in ("icc_profile", "xmp"):
                if meta.get(key):
                    kwargs[key] = meta[key]
            if dpi:
                kwargs["dpi"] = dpi  # JFIF yoğunluğu
            if jpeg_segments:
                kwargs["extra"] = jpeg_segments
            rgb.save(tmp, format="JPEG", **kwargs)
        elif ext == ".webp":
            if webp_lossy:  # kayıplı kaynak kayıplı kalır (JPEG gibi yüksek kalite; saydamlık düzlemi yine kayıpsız)
                img.save(tmp, format="WEBP", lossless=False, quality=_WEBP_LOSSY_QUALITY, alpha_quality=100, method=4, **meta)
            else:
                img.save(tmp, format="WEBP", lossless=True, quality=100, method=4, **meta)
        elif ext in (".tif", ".tiff"):
            xmp = meta.pop("xmp", None)
            if xmp:  # TIFF yazıcısı `xmp` almaz: XMP kendi etiketinde (700)
                meta.setdefault("exif", Image.Exif())[_XMP_TAG] = xmp
            if dpi and 282 not in meta.get("exif", {}):  # TIFF kaynağında çözünürlük zaten etiketlerde (282 / 283 / 296)
                meta["dpi"] = dpi
            # Pillow'un libtiff (LZW) yazıcısı Exif/GPS alt dizinlerini yazamaz: varsa sıkıştırmasız (yine kayıpsız).
            sub_ifds = any(k in meta.get("exif", {}) for k in _SUB_IFD_TAGS)
            img.save(tmp, format="TIFF", compression="raw" if sub_ifds else "tiff_lzw", **meta)
        elif ext == ".bmp":
            (img.convert("RGB") if img.mode == "RGBA" else img).save(tmp, format="BMP", **({"dpi": dpi} if dpi else {}))
        else:
            xmp = meta.pop("xmp", None)
            if xmp or png_chunks:
                from PIL import PngImagePlugin

                info = PngImagePlugin.PngInfo()
                for cid, data in png_chunks or ():  # metin (tEXt / zTXt / iTXt) ve renk bildirimi (gAMA / cHRM / sRGB)
                    info.add(cid, data)
                if xmp:  # PNG yazıcısı `xmp` almaz: XMP, iTXt "XML:com.adobe.xmp" yığınında durur
                    info.add_itxt("XML:com.adobe.xmp", xmp)
                meta["pnginfo"] = info
            if dpi:
                meta["dpi"] = dpi  # pHYs
            img.save(tmp, format="PNG", optimize=True, **meta)
        replace_with_retry(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def rotate_and_save(path: Path, extra_cw_degrees: int) -> Path:
    """Görünen döndürmeyi dosyaya kalıcı yaz (aynı dosya). JPEG kayıpsız; diğerleri kayıpsız yeniden kodlama."""
    path = Path(path)
    deg = int(extra_cw_degrees) % 360
    if deg == 0:
        return path
    ext = path.suffix.lower()
    if ext in JPEG_EXTS:
        current = jpeg_orientation(path)
        write_jpeg_orientation(path, path, combine_orientation(current, deg))
        return path
    if ext in REENCODE_EXTS:
        from PIL import ImageOps

        with Image.open(path) as im:
            if not _reencode_is_safe(im):  # özgün dosyanın üzerine kayıplı bir kopya yazılmasın
                raise ValueError(UNSAFE_REENCODE)
            im.load()
            frame = ImageOps.exif_transpose(im)  # dosyanın kendisinden: TIFF'te yön etiketi kopyada kaybolurdu
            frame = frame.rotate(-deg, expand=True)  # PIL: pozitif = saat yönünün tersi
            meta = _kept_metadata(im, frame)
        _save_pil(frame, path, meta=meta)
        return path
    raise ValueError(f"{ext} için döndürmeyi kaydetme desteklenmiyor")


# --------------------------------------------------------------------------- kırpma

def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    candidate = folder / f"{stem}{suffix}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem} {n}{suffix}"
        n += 1
    return candidate


def crop_box(width: int, height: int, frac: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    """(sol, üst, sağ, alt) oranlarından piksel kutusu; sınırlara sıkıştırılır, en az 1x1."""
    l, t, r, b = frac
    left = min(max(int(round(l * width)), 0), width - 1)
    top = min(max(int(round(t * height)), 0), height - 1)
    right = min(max(int(round(r * width)), left + 1), width)
    bottom = min(max(int(round(b * height)), top + 1), height)
    return left, top, right, bottom


def crop_and_save(
    source: Path,
    frac: tuple[float, float, float, float],
    view_rotation_cw: int,
    dest: Path,
    image: Image.Image | None = None,
) -> Path:
    """Görünen (döndürülmüş) görüntüyü `frac` oranlarıyla kırpıp `dest`e kaydet.

    `image`: yüklü, gösterim yönünde PIL görüntü (verilmezse `load_pil` ile okunur).
    JPEG'de EXIF korunur (yön 1'e çekilir, küçük resim atılır).
    """
    from app.core.image_loader import load_pil

    img = image if image is not None else load_pil(Path(source))
    deg = int(view_rotation_cw) % 360
    if deg:
        img = img.rotate(-deg, expand=True)
    box = crop_box(img.width, img.height, frac)
    cropped = img.crop(box)

    exif = None
    if dest.suffix.lower() in JPEG_EXTS and Path(source).suffix.lower() in JPEG_EXTS:
        try:
            with Image.open(source) as src:
                exif = src.getexif()
            exif[_ORIENTATION_TAG] = 1
            exif.pop(0x0201, None)  # küçük resim ofsetleri artık geçersiz
            exif.pop(0x0202, None)
        except Exception:  # noqa: BLE001 — EXIF taşınamazsa görüntü yine kaydedilir
            exif = None
    _save_pil(cropped, dest, exif)
    return dest


def output_suffix(source: Path, has_alpha: bool) -> str:
    """Kırpılmış kopya için uzantı: yazılabilir biçimlerde aynısı; diğerlerinde (HEIC, RAW, JXL…) JPEG,
    saydamlık varsa PNG."""
    ext = Path(source).suffix.lower()
    if ext in ROTATABLE_EXTS:
        return ext
    return ".png" if has_alpha else ".jpg"


# --------------------------------------------------------------------------- ayarlar (düzenleme paneli)

EDIT_SUFFIX = {"tr": "düzenlenmiş", "en": "edited"}  # kopya adı: "foto (düzenlenmiş).jpg" — "Kırp" ile aynı kalıp
# Metin locales.py'de İngilizce karşılığının ANAHTARIDIR (translate_error): harfi harfine aynı kalmalı. Taşınamayan ek
# veri (EOI'den sonraki artık, tanınmayan segment / yığın) içeren dosyada da bu hata verilir.
UNSAFE_EDIT_OVERWRITE = (
    "bu dosyanın üzerine yazılamaz (hareketli fotoğraf, çok kareli ya da 8 bitten derin görüntü): kopya olarak kaydedin"
)
_PIXEL_SIZE_TAGS = (0xA002, 0xA003)  # Exif alt dizini: PixelXDimension / PixelYDimension
_THUMBNAIL_TAGS = (0x0201, 0x0202)
# Yeniden kodlanınca karşılığı kalmayan XMP: gömülü video (Motion Photo) ve HDR kazanç haritası dizinleri.
_XMP_CONTAINER_MARKERS = (b"MotionPhoto", b"MicroVideo", b"Container:Directory", b"hdrgm:")
_XMP_ORIENTATION = (
    rb'tiff:Orientation="[0-9]"',
    rb"<tiff:Orientation>[0-9]</tiff:Orientation>",
)


def _same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _edit_label() -> str:
    """Kopya adındaki ek, arayüz dilinde ("düzenlenmiş" / "edited")."""
    try:
        from app.resources import locales

        lang = locales.get_active_language()
        return locales.LOCALES.get(lang, {}).get("edit_suffix") or EDIT_SUFFIX.get(lang) or EDIT_SUFFIX["en"]
    except Exception:  # noqa: BLE001 — dil öğrenilemezse ad yine üretilir
        return EDIT_SUFFIX["tr"]


def edited_copy_path(source: Path, has_alpha: bool, label: str | None = None) -> Path:
    """Düzenlenmiş kopya için, kaynağın yanında henüz VAR OLMAYAN dosya yolu: "ad (düzenlenmiş).jpg", doluysa
    "ad (düzenlenmiş) 2.jpg"… Uzantı `output_suffix` ile seçilir (HEIC/RAW -> .jpg, saydamlık varsa .png).

    Saydamlığı taşıyamayan biçimde (BMP: alfa maskeli 32 bit dosya) saydamlık varsa kopya PNG olur; çağıran
    `has_alpha`ı False verse bile dosyanın kendisine bakılır (saydamlık sessizce düzleştirilmez).

    `label` verilmezse ek arayüz dilinden alınır ("Kırp"ın `crop_suffix` kalıbı)."""
    source = Path(source)
    stem = f"{source.stem} ({label or _edit_label()})"
    suffix = output_suffix(source, has_alpha)
    if suffix == ".bmp" and (has_alpha or _file_has_transparency(source)):
        suffix = ".png"
    return unique_path(source.parent, stem, suffix)


def _has_transparency(im: Image.Image) -> bool:
    """Görüntüde saydamlık bilgisi var mı? Alfa kanalı ya da renk anahtarı (PNG tRNS: RGB / gri / paletli kipte de olur)."""
    return im.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in im.info


def _file_has_transparency(path: Path) -> bool:
    try:
        with Image.open(path) as im:
            return _has_transparency(im)
    except Exception:  # noqa: BLE001 — açılamayan / henüz olmayan dosya
        return False


# ---- dosyanın içinde başka ne var? (üzerine yazma denetimi ve aynen taşınan bloklar)
_JPEG_NEXT_MARKER = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]")  # tarama verisinin içinden sonraki gerçek işarete
# Yeniden kodlayıcının kendi yazdığı segmentler: tablolar (DQT, DHT, DAC), çerçeveler (SOFn), tarama (SOS), DRI, DNL.
_JPEG_CODING_MARKERS = frozenset({0xDB, 0xDA, 0xDD, 0xDC, *range(0xC0, 0xD0)})
_JPEG_XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
_PHOTOSHOP_HEADER = b"Photoshop 3.0\x00"
_PHOTOSHOP_THUMBNAILS = (0x0409, 0x040C)  # Photoshop bloğundaki küçük resim: düzenlemeden sonra eski görüntüyü gösterirdi
_SEGMENT_ROOM = 65_533  # bir JPEG segmentinin gövdesi (uzunluk alanı 2 bayt)
_JPEG_EXIF_ROOM = _SEGMENT_ROOM  # EXIF ("Exif\0\0" başlığı dahil) tek APP1'e sığmalı: Pillow'un yazıcısının sınırı
_JPEG_XMP_ROOM = _SEGMENT_ROOM - len(_JPEG_XMP_HEADER)  # XMP paketi, başlığıyla birlikte tek APP1'e sığmalı
# Üzerine yazmada sıkıştırması korunamayan TIFF'ler dışarıda kalır: yalnızca kayıpsız sıkıştırmalar (yeniden LZW / ham
# yazılır, hiçbir şey kaybolmaz). JPEG / WebP / JPEG 2000 sıkıştırmalı TIFF kayıpsız yazılınca kat kat büyürdü.
_TIFF_LOSSLESS = frozenset({
    None, "raw", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "packbits", "tiff_ccitt", "group3", "group4",
    "zstd", "lzma",
})
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_COPIED = frozenset({b"tEXt", b"zTXt", b"iTXt", b"gAMA", b"cHRM", b"sRGB"})  # aynen (ham) taşınan yığınlar
# Bildiğimiz diğer yığınlar. Pikseller / saydamlık / palet yeniden yazılır; iCCP, eXIf ve pHYs üst bilgiyle taşınır;
# tIME (değişiklik zamanı), sBIT, bKGD, hIST, sPLT ve Apple'ın iDOT'u görüntüleme ipucudur, yeniden kodlamada anlamı kalmaz.
_PNG_KNOWN = _PNG_COPIED | frozenset({
    b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"iCCP", b"eXIf", b"pHYs", b"tIME", b"sBIT", b"bKGD", b"hIST", b"sPLT",
    b"iDOT",
})
_PNG_REWRITTEN_TEXT = (b"XML:com.adobe.xmp\x00", b"Raw profile type exif\x00")  # XMP ve EXIF kendi yolundan yazılır
_WEBP_KNOWN = frozenset({b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ICCP", b"EXIF", b"XMP ", b"ANIM", b"ANMF"})


def _jpeg_layout(data: bytes) -> tuple[list[tuple[int, bytes]], bytes] | None:
    """JPEG'in bütün segmentleri [(işaret, gövde)] ve EOI'den SONRA kalan baytlar. Yarım / bozuk dosyada None.

    Tarama (SOS) verisinin içi atlanır: orada 0xFF ya doldurma (FF 00) ya da yeniden başlatma (FF D0..D7) işaretidir."""
    if data[:2] != b"\xff\xd8":
        return None
    segments: list[tuple[int, bytes]] = []
    pos, size = 2, len(data)
    while pos + 2 <= size and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xFF:  # dolgu baytı
            pos += 1
            continue
        if marker == 0xD9:  # EOI
            return segments, data[pos + 2:]
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:  # gövdesiz işaretler
            pos += 2
            continue
        if pos + 4 > size:
            return None
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if length < 2 or pos + 2 + length > size:
            return None
        segments.append((marker, data[pos + 4:pos + 2 + length]))
        pos += 2 + length
        if marker == 0xDA:
            found = _JPEG_NEXT_MARKER.search(data, pos)
            if found is None:
                return None
            pos = found.start()
    return None


def _jpeg_fully_carried(path: Path) -> bool:
    """JPEG'de yeniden kodlanınca kaybolacak, bizim taşımadığımız bir şey YOK mu?

    Taşınan / yeniden üretilen: JFIF (çözünürlük), EXIF, XMP, ICC, Photoshop / IPTC (APP13), Adobe (APP14), yorum (COM)
    ve kodlama tabloları. Bunların dışındaki her APPn (genişletilmiş XMP, MPF, FlashPix, JUMBF / C2PA, üreticiye özel
    bloklar) ve EOI'den sonraki her artık (gömülü video, derinlik haritası, Samsung'un SEF kuyruğu…) taşınamaz: False."""
    layout = _jpeg_layout(Path(path).read_bytes())
    if layout is None:
        return False
    segments, trailer = layout
    if trailer.strip(b"\x00"):
        return False
    for marker, body in segments:
        if marker in _JPEG_CODING_MARKERS or marker == 0xFE:  # kodlama tabloları (DHT = 0xC4 dahil) ve yorum
            continue
        if marker == 0xE0 and body[:5] in (b"JFIF\x00", b"JFXX\x00"):
            continue
        if marker == 0xE1 and (body.startswith(b"Exif\x00\x00") or body.startswith(_JPEG_XMP_HEADER)):
            continue
        if marker == 0xE2 and body.startswith(b"ICC_PROFILE\x00"):
            continue
        if marker == 0xED and body.startswith(_PHOTOSHOP_HEADER):
            continue
        if marker == 0xEE and body.startswith(b"Adobe"):
            continue
        return False
    return True


def _photoshop_without_thumbnail(blocks: bytes) -> bytes:
    """Photoshop kaynak blokları ("8BIM" + kimlik + ad + uzunluk + veri) içinden küçük resmi çıkar; gerisi (IPTC başlık,
    telif, anahtar sözcükler, çözünürlük…) aynen kalır. Yapı tanınmıyorsa kalan kısım olduğu gibi taşınır."""
    kept = bytearray()
    pos, size = 0, len(blocks)
    while pos + 12 <= size and blocks[pos:pos + 4] == b"8BIM":
        name = 1 + blocks[pos + 6]
        length_at = pos + 6 + name + (name & 1)
        if length_at + 4 > size:
            break
        length = struct.unpack(">I", blocks[length_at:length_at + 4])[0]
        end = length_at + 4 + length + (length & 1)
        if end > size + 1:
            break
        if struct.unpack(">H", blocks[pos + 4:pos + 6])[0] not in _PHOTOSHOP_THUMBNAILS:
            kept += blocks[pos:end]
        pos = end
    return bytes(kept + blocks[pos:])


def _jpeg_extra_segments(applist) -> bytes:
    """Yeniden kodlanan JPEG'e AYNEN eklenecek segmentler (Pillow'un `extra` parametresi): Photoshop / IPTC bloğu
    (APP13: başlık, telif, anahtar sözcükler) ve bütün yorumlar (COM). `applist`: Pillow'un JPEG açarken tuttuğu liste."""
    out = bytearray()
    photoshop = [body[len(_PHOTOSHOP_HEADER):] for name, body in applist
                 if name == "APP13" and body.startswith(_PHOTOSHOP_HEADER)]
    if photoshop:
        blocks = _photoshop_without_thumbnail(b"".join(photoshop))  # 64 KB'ı aşan blok segmentlere bölünmüş gelir
        room = _SEGMENT_ROOM - len(_PHOTOSHOP_HEADER)
        for start in range(0, len(blocks), room):
            body = _PHOTOSHOP_HEADER + blocks[start:start + room]
            out += b"\xff\xed" + struct.pack(">H", len(body) + 2) + body
    for name, body in applist:
        if name == "COM" and len(body) <= _SEGMENT_ROOM:
            out += b"\xff\xfe" + struct.pack(">H", len(body) + 2) + body
    return bytes(out)


def _png_layout(path: Path) -> tuple[list[tuple[bytes, bytes]], set[bytes], bool] | None:
    """PNG'nin yığınları: (aynen taşınacaklar [(ad, veri)], görülen bütün adlar, IEND'den sonra artık var mı).
    Yalnızca yığın başlıkları ve taşınacak küçük yığınlar okunur (piksel verisi atlanır). Bozuk dosyada None.

    Kare olmayan piksel bildiren pHYs (birim "metre" değil) taşınamaz: adlar kümesine "pHYs?" olarak girer."""
    copied: list[tuple[bytes, bytes]] = []
    seen: set[bytes] = set()
    with open(path, "rb") as fh:
        if fh.read(8) != _PNG_SIGNATURE:
            return None
        while True:
            head = fh.read(8)
            if len(head) < 8:
                return None
            length, cid = struct.unpack(">I4s", head)
            seen.add(cid)
            if cid in _PNG_COPIED or cid == b"pHYs":
                data = fh.read(length)
                if len(data) != length:
                    return None
                fh.seek(4, os.SEEK_CUR)
                if cid == b"pHYs":
                    if data[8:9] != b"\x01":
                        seen.add(b"pHYs?")
                elif not data.startswith(_PNG_REWRITTEN_TEXT):
                    copied.append((cid, data))
            else:
                fh.seek(length + 4, os.SEEK_CUR)
            if cid == b"IEND":
                return copied, seen, bool(fh.read().strip(b"\x00"))


def _webp_fully_carried(path: Path) -> bool:
    """WebP'de bildiğimiz yığınlardan (görüntü, saydamlık, ICC, EXIF, XMP) başkası ve RIFF'in sonundan öte artık yok mu?"""
    with open(path, "rb") as fh:
        head = fh.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return False
        end = 8 + struct.unpack("<I", head[4:8])[0]
        pos = 12
        while pos < end:
            fh.seek(pos)
            chunk = fh.read(8)
            if len(chunk) < 8 or chunk[:4] not in _WEBP_KNOWN:
                return False
            length = struct.unpack("<I", chunk[4:])[0]
            pos += 8 + length + (length & 1)
        if pos != end + (end & 1) and pos != end:
            return False
        fh.seek(pos)
        return not fh.read().strip(b"\x00")


def _webp_is_lossy(path: Path) -> bool:
    """WebP'nin görüntü yığını kayıplı mı ("VP8 "; kayıpsızda "VP8L")?"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
                return False
            end = 8 + struct.unpack("<I", head[4:8])[0]
            pos = 12
            while pos < end:
                fh.seek(pos)
                chunk = fh.read(8)
                if len(chunk) < 8:
                    return False
                if chunk[:4] in (b"VP8 ", b"VP8L"):
                    return chunk[:4] == b"VP8 "
                length = struct.unpack("<I", chunk[4:])[0]
                pos += 8 + length + (length & 1)
    except OSError:
        pass
    return False


def _exif_types_known(read) -> bool:
    """Ham EXIF'te (TIFF yapısı) Pillow'un OKUYAMADIĞI türde bir etiket yok mu? `read(ofset, boyut)` bayt döndürür.

    Pillow tanımadığı türdeki etiketi (örn. Exif 3.0'ın UTF-8 türü, 129) sessizce atlar: yeniden yazılan EXIF'te o
    etiket olmaz. Ana dizin ile Exif / GPS / Interop alt dizinlerine bakılır (küçük resim dizini zaten taşınmaz).
    Yapı okunamıyorsa False (kuşkuda üzerine yazılmaz)."""
    from PIL import TiffImagePlugin

    known = set(TiffImagePlugin.ImageFileDirectory_v2._load_dispatch)
    head = read(0, 8)
    if len(head) < 8 or head[:2] not in (b"II", b"MM"):
        return False
    endian = "<" if head[:2] == b"II" else ">"
    if struct.unpack(endian + "H", head[2:4])[0] != 42:
        return False
    pending, seen = [struct.unpack(endian + "I", head[4:8])[0]], set()
    while pending:
        offset = pending.pop()
        if offset in seen:
            continue
        seen.add(offset)
        count = read(offset, 2)
        if len(count) < 2:
            return False
        entries = read(offset + 2, 12 * struct.unpack(endian + "H", count)[0])
        if len(entries) % 12 or len(entries) < 12 * struct.unpack(endian + "H", count)[0]:
            return False
        for at in range(0, len(entries), 12):
            tag, kind, _number = struct.unpack(endian + "HHI", entries[at:at + 8])
            if kind not in known:
                return False
            if tag in _SUB_IFD_TAGS and kind in (4, 13):
                pending.append(struct.unpack(endian + "I", entries[at + 8:at + 12])[0])
    return True


def _source_exif_is_readable(path: Path, im: Image.Image) -> bool:
    """Kaynağın EXIF'i (varsa) Pillow'un eksiksiz okuyabildiği türlerden mi oluşuyor? Kaynak açıkken çağrılır."""
    if im.format == "TIFF":  # etiketler dosyanın kendi dizinindedir
        with open(path, "rb") as fh:
            def read(offset: int, size: int) -> bytes:
                fh.seek(offset)
                return fh.read(size)

            return _exif_types_known(read)
    raw = im.info.get("exif")
    if not raw and im.format == "PNG":
        raw = _png_exif(path)  # eXIf yığını piksel verisinden sonraysa Pillow onu ancak görüntüyü çözünce görür
    if not raw:
        return True
    raw = bytes(raw)
    if raw.startswith(b"Exif\x00\x00"):
        raw = raw[6:]
    return _exif_types_known(lambda offset, size: raw[offset:offset + size])


def _png_exif(path: Path) -> bytes | None:
    """PNG'nin eXIf yığını (yoksa None); yalnızca yığın başlıkları gezilir."""
    with open(path, "rb") as fh:
        if fh.read(8) != _PNG_SIGNATURE:
            return None
        while True:
            head = fh.read(8)
            if len(head) < 8:
                return None
            length, cid = struct.unpack(">I4s", head)
            if cid == b"eXIf":
                return fh.read(length)
            if cid == b"IEND":
                return None
            fh.seek(length + 4, os.SEEK_CUR)


def _jpeg_metadata_fits(path: Path) -> bool:
    """JPEG'in EXIF'i ve XMP'si yeniden yazılınca da tek APP1'e sığıyor mu? Sığmayanı `finish_metadata` atar (görüntü
    yine kaydedilir): kopyada kabul edilir, üzerine yazmada veri kaybıdır."""
    _none, meta = load_edit_source(path, pixels=False)
    done = finish_metadata(meta, 1, 1, ".jpg")
    exif = meta.get("exif")
    if exif is not None and len(exif) and "exif" not in done:
        return False
    return not meta.get("xmp") or bool(done.get("xmp"))


def _carried_extras(source: Path, im: Image.Image) -> dict:
    """EXIF / ICC / XMP dışında, yeniden kodlamada elle taşınması gereken üst bilgi (`_save_pil` yazar): çözünürlük
    (`dpi`), JPEG'in Photoshop / IPTC bloğu ve yorumları (`jpeg_segments`), PNG'nin metin yığınları ve renk bildirimleri
    (`png_chunks`), kaynağın kayıplı WebP olduğu (`webp_lossy`). Kaynak açıkken çağrılır; okunamayan parça atlanır
    (görüntü yine kaydedilir)."""
    extras: dict = {}
    try:
        dpi = im.info.get("dpi")
        if dpi is not None and len(dpi) == 2 and all(float(v) > 0 for v in dpi):
            extras["dpi"] = (float(dpi[0]), float(dpi[1]))
    except Exception:  # noqa: BLE001
        pass
    try:
        if im.format in ("JPEG", "MPO"):
            segments = _jpeg_extra_segments(getattr(im, "applist", None) or [])
            if segments:
                extras["jpeg_segments"] = segments
        elif im.format == "PNG":
            layout = _png_layout(source)
            if layout is not None and layout[0]:
                extras["png_chunks"] = layout[0]
        elif im.format == "WEBP" and _webp_is_lossy(source):
            extras["webp_lossy"] = True
    except Exception:  # noqa: BLE001
        pass
    return extras


def can_overwrite_edit(path: Path) -> bool:
    """Düzenleme özgün dosyanın ÜZERİNE yazılabilir mi? Yalnızca yeniden kodlamanın düzenlemenin kendisinden başka bir
    şey kaybettirmediği yerde True:

    * JPEG: tek kareli, RGB ya da gri (yüksek kalitede yeniden kodlanır). Gömülü videolu (Motion Photo), çok kareli
      (MPO, HDR kazanç haritalı) ya da CMYK JPEG'de False: video / ikinci kare / renk uzayı kaybolurdu. EXIF'i ya da
      XMP'si yeniden yazılınca tek segmente (64 KB) sığmayan JPEG'de de False (sığmayan atılırdı).
    * PNG / WebP / TIFF / BMP: `can_rotate_save` ile aynı koşul (tek kare, kanal başına 8 bit), CMYK hariç. Kayıplı
      WebP yüksek kalitede kayıplı kalır. Saydamlıklı BMP'de False (yazıcı saydamlığı taşıyamaz: kopya PNG olur),
      kayıplı sıkıştırmalı (JPEG…) TIFF'te False (sıkıştırması korunamaz, dosya kat kat büyürdü).
    * EXIF'inde Pillow'un okuyamadığı türde etiket (örn. Exif 3.0 UTF-8) varsa False: etiket kaybolurdu.
    * Ayara bağlı tek durum burada bilinemez: gri ICC profilli görüntü sıcaklıkla renklendirilirse profil taşınamaz;
      `adjust_and_save` üzerine yazmayı o an ValueError ile reddeder (diğer ayarlarda gri ve profilli kalır).
    * Dosyada TAŞIYAMADIĞIMIZ veri varsa False: JPEG'de EOI'den sonraki artık ve tanınmayan APPn segmentleri
      (`_jpeg_fully_carried`), PNG'de tanınmayan yığın / IEND'den sonraki artık, WebP'de tanınmayan yığın / artık.
      Taşınanlar: EXIF, ICC, XMP, çözünürlük, JPEG yorumu ve Photoshop / IPTC bloğu, PNG metin yığınları.
    * Diğer biçimler (HEIC, RAW, JXL…) yazılamaz: False."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in ROTATABLE_EXTS:
        return False
    try:
        with Image.open(path) as im:
            if getattr(im, "n_frames", 1) > 1:
                return False
            if ext in JPEG_EXTS:
                if im.format != "JPEG" or im.mode not in ("L", "RGB"):
                    return False
            elif im.mode == "CMYK" or not _reencode_is_safe(im):
                return False
            xmp = im.info.get("xmp") or b""
            if isinstance(xmp, bytes) and any(marker in xmp for marker in _XMP_CONTAINER_MARKERS):
                return False
            kind = im.format
            if kind == "BMP" and _has_transparency(im):
                return False
            if kind == "TIFF" and im.info.get("compression") not in _TIFF_LOSSLESS:
                return False
            if not _source_exif_is_readable(path, im):
                return False
        if kind == "JPEG":
            if not _jpeg_fully_carried(path) or not _jpeg_metadata_fits(path):
                return False
        elif kind == "PNG":
            layout = _png_layout(path)
            if layout is None or layout[2] or not layout[1] <= _PNG_KNOWN:
                return False
        elif kind == "WEBP" and not _webp_fully_carried(path):
            return False
    except Exception:  # noqa: BLE001 — açılamayan dosyanın üzerine yazılmaz
        return False
    if ext in JPEG_EXTS:
        from app.core.motion_parser import find_embedded_video_offset

        if find_embedded_video_offset(path) is not None:
            return False
    return True


def _clean_xmp(xmp) -> bytes | None:
    """Taşınabilir XMP: yön bilgisi silinmiş (pikseller artık dik); gömülü video / kazanç haritası dizini varsa None."""
    if not isinstance(xmp, (bytes, bytearray)) or not xmp:
        return None
    xmp = bytes(xmp)
    if any(marker in xmp for marker in _XMP_CONTAINER_MARKERS):
        return None
    import re

    for pattern in _XMP_ORIENTATION:
        xmp = re.sub(pattern, b"", xmp)
    return xmp


def load_edit_source(source: Path, *, pixels: bool = True) -> tuple[Image.Image | None, dict]:
    """Düzenleme / dışa aktarma için kaynak: gösterim yönünde (EXIF yönü uygulanmış) RGB ya da RGBA görüntü ve korunacak
    üst bilgi (`exif`, `icc_profile`, `xmp`; yazılabilir biçimlerde ayrıca `dpi`, `jpeg_segments`, `png_chunks`,
    `webp_lossy`: bkz. `_carried_extras`; olmayan anahtar yoktur).

    Saydamlık hiçbir kipte kaybolmaz: alfa kanalı da renk anahtarı da (PNG tRNS; RGB / gri / paletli) RGBA'ya çevrilir.
    Gri ("L") kaynakta `source_gray` True'dur ve varsa gri ICC profili `gray_icc_profile`dadır (`icc_profile`da DEĞİL:
    RGB piksellere eklenemez); `adjust_and_save` sonuç gri kaldıysa dosyayı gri ve profiliyle yazar.

    Pillow'un doğrudan yazabildiğimiz biçimlerinde (JPEG, PNG, WebP, TIFF, BMP) pikseller KENDİ renk uzayında kalır ve
    ICC profili korunur: Display P3 bir fotoğraf sRGB'ye sıkıştırılmaz. Diğerlerinde (HEIC, RAW, JXL, AVIF…) `load_pil`
    kullanılır; o pikselleri sRGB'ye çevirir, profil de ona göre gelir. EXIF her durumda kaynaktan okunur (yön etiketi
    ve düzen etiketleri hariç).

    `pixels=False`: görüntü çözülmez (None döner), yalnızca EXIF / XMP okunur; ICC profili pikselleri sağlayanın işidir."""
    from PIL import ImageOps

    source = Path(source)
    img: Image.Image | None = None
    meta: dict = {}
    writable = source.suffix.lower() in ROTATABLE_EXTS
    if not writable:
        try:  # HEIF / AVIF / JXL açıcıları image_loader içe aktarılınca kaydolur: yoksa Pillow dosyayı (ve EXIF'ini) açamaz
            import app.core.image_loader  # noqa: F401
        except Exception:  # noqa: BLE001
            pass
    try:
        with Image.open(source) as im:
            native = writable and im.mode in _REENCODE_MODES and im.mode != "CMYK"
            if native and pixels:
                im.load()
                frame = ImageOps.exif_transpose(im)
                meta = _kept_metadata(im, frame)
                img = frame
            else:
                meta = _kept_metadata(im, im)
                meta.pop("icc_profile", None)  # pikseller başka yerden (load_pil / çağıran) gelecek: profil de oradan
            if writable:
                meta.update(_carried_extras(source, im))
    except Exception:  # noqa: BLE001 — Pillow açamıyorsa (RAW, JXR, SVG…) üst bilgi yok, pikseller load_pil'den
        img, meta = None, {}
    xmp = _clean_xmp(meta.pop("xmp", None))
    if xmp:
        meta["xmp"] = xmp
    if not pixels:
        return None, meta
    if img is None:
        from app.core.image_loader import load_pil

        img = load_pil(source)
        if img.info.get("icc_profile"):
            meta["icc_profile"] = img.info["icc_profile"]
    icc = meta.get("icc_profile")
    if _has_transparency(img):  # alfa kanalı ya da renk anahtarı (tRNS): ikisi de RGBA'da alfa olur
        gray = img.mode in ("LA", "La", "1", "L")
        img = img if img.mode == "RGBA" else img.convert("RGBA")
    else:
        gray = img.mode in ("1", "L")
        if img.mode == "L" and writable:
            meta["source_gray"] = True
            if icc and len(icc) >= 20 and icc[16:20] == b"GRAY":
                meta["gray_icc_profile"] = icc
        img = img if img.mode == "RGB" else img.convert("RGB")
    if icc and (gray or len(icc) < 20 or icc[16:20] != b"RGB "):
        meta.pop("icc_profile")  # gri / CMYK profili RGB piksellere eklenemez
    return img, meta


def finish_metadata(meta: dict, width: int, height: int, ext: str) -> dict:
    """`ext` uzantılı hedefe kaydedilecek üst bilgi (kopya): EXIF'te yön 1, küçük resim ofsetleri atılmış, piksel boyutu
    güncel. Yazılamayan (bozuk ya da JPEG'in 64 KB'lık segment sınırını aşan) EXIF / XMP atılır: görüntü yine kaydedilir;
    böyle bir JPEG'in üzerine yazılmaz (`can_overwrite_edit`), kayıp yalnızca kopyada olur."""
    jpeg = ext in JPEG_EXTS
    out = dict(meta)
    exif = out.pop("exif", None)
    if exif is not None and len(exif):
        try:
            copy = Image.Exif()  # bağımsız kopya: çağıranın EXIF nesnesi değişmez, alt dizinler bellekte
            copy.load(exif.tobytes())
            for tag in _THUMBNAIL_TAGS:
                copy.pop(tag, None)
            copy[_ORIENTATION_TAG] = 1
            if 0x8769 in copy:
                sub = copy.get_ifd(0x8769)
                for tag, value in zip(_PIXEL_SIZE_TAGS, (int(width), int(height))):
                    if tag in sub:
                        sub[tag] = value
            if not jpeg or len(copy.tobytes()) <= _JPEG_EXIF_ROOM:
                out["exif"] = copy
        except Exception:  # noqa: BLE001 — EXIF baytlara çevrilemiyor: atılır; TIFF yazıcısı etiketleri kendi yazar
            if ext in (".tif", ".tiff"):
                out["exif"] = exif
    if jpeg and len(out.get("xmp") or b"") > _JPEG_XMP_ROOM:
        out.pop("xmp")
    return out


def adjust_and_save(source: Path, adj: Adjust, dest: Path) -> Path:
    """`source`u gösterim yönünde (EXIF yönü uygulanmış) yükler, `adj`ı tam çözünürlükte (fast=False) uygular ve
    `dest`e yazar. `dest == source` üzerine yazmadır (`can_overwrite_edit` değilse ValueError).

    EXIF korunur (yön 1, küçük resim ofsetleri atılır: `crop_and_save` gibi), ICC profili ve XMP korunur; çözünürlük
    (DPI), JPEG yorumu ve Photoshop / IPTC bloğu (başlık, telif), PNG metin yığınları da taşınır: kopyada da üzerine
    yazmada da. Yazma atomiktir.

    Gri kaynak, sonuç da griyse (sıcaklık 0) gri ve gri ICC profiliyle yazılır. Gri profilli dosya renklendirilmişse
    (sıcaklık) profil taşınamaz: kopya profilsiz RGB olur, üzerine yazma ValueError verir (özgün dosya korunur).
    Saydamlık, taşıyabilen hedefte (PNG, WebP, TIFF) korunur; JPEG / BMP hedefte beyaz zemine oturtulur (böyle bir
    kaynak için `edited_copy_path` zaten PNG verir, `can_overwrite_edit` False döner).
    Önizlemeyle aynı işlev (`adjust.apply`) kullanılır: görülen neyse kaydedilen odur."""
    from app.core import adjust as adjust_core

    source, dest = Path(source), Path(dest)
    ext = dest.suffix.lower()
    if _same_file(source, dest):
        if not can_overwrite_edit(source):
            raise ValueError(UNSAFE_EDIT_OVERWRITE)
        if adj.is_identity():
            return dest  # değişiklik yok: JPEG'i boşuna yeniden kodlayıp kalite kaybettirme
    if ext not in ROTATABLE_EXTS:
        raise ValueError(f"{ext} biçiminde kaydetme desteklenmiyor")
    img, meta = load_edit_source(source)
    gray = bool(meta.pop("source_gray", False))
    gray_icc = meta.pop("gray_icc_profile", None)
    if gray and ext != ".webp" and adj.clamped().temperature == 0:  # WebP'de gri kip yok: orada RGB yazılır
        # Gri kaynak, renk katmayan ayarlar: sonuç gridir. Doygunluk gride etkisizdir; sıfırlanınca üç kanal bit bit
        # aynı çıkar (renk matrisi hiç çalışmaz, yuvarlama farkı olmaz).
        adj = dataclasses.replace(adj.clamped(), saturation=0)
    else:
        gray = False
    out = adjust_core.apply(_np().asarray(img), adj, fast=False)
    del img
    if gray and out.shape[2] == 3 and _np().array_equal(out[..., 0], out[..., 1]) and _np().array_equal(out[..., 1], out[..., 2]):
        result = Image.fromarray(_np().ascontiguousarray(out[..., 0]))  # gri kalır: tek kanal, gri profiliyle
        if gray_icc:
            meta["icc_profile"] = gray_icc
    else:
        if gray_icc and _same_file(source, dest):
            # Gri profilli dosya renklendirildi (sıcaklık): profil RGB'ye eklenemez, üzerine yazılırsa kaybolurdu.
            raise ValueError(UNSAFE_EDIT_OVERWRITE)
        result = Image.fromarray(out)
    del out
    if result.mode == "RGBA" and (ext in JPEG_EXTS or ext == ".bmp"):  # saydamlık taşıyamayan hedef: beyaz zemin
        flat = Image.new("RGB", result.size, (255, 255, 255))
        flat.paste(result, mask=result.getchannel("A"))
        result = flat
    _save_pil(result, dest, meta=finish_metadata(meta, result.width, result.height, ext))
    return dest
