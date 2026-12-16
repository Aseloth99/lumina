"""Dışa aktarma: yeniden boyutlandırıp JPEG / PNG / WebP / AVIF olarak kaydetme, boyut sınırına sığdırma, konumu silme.

Widget yok, Qt yok. Kaynak dosyaya ASLA yazılmaz. Tahmin (`estimate`) ile kayıt (`export_image`) aynı kodlamadan
geçer: tahmin edilen bayt sayısı yazılan dosyanın boyutudur.

Üst bilgi: EXIF korunur (yön 1'e çekilir: pikseller zaten dik; küçük resim atılır), ICC profili korunur. XMP yazılmaz
(konumu yineleyebilir; paylaşım kopyasında gereği yok): TIFF ailesinde (TIFF, DNG, NEF…) XMP paketi EXIF'in İÇİNDE,
700 numaralı etikette durur; o da her zaman atılır.

`strip_location` konum taşıyabilen HER ŞEYİ siler (bkz. `_strip_location`): GPS dizini, IPTC ve Photoshop blokları,
üretici notu (MakerNote), DNG'nin özel verisi ve gömülü özgün RAW.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

FORMATS: dict[str, str] = {"jpeg": ".jpg", "png": ".png", "webp": ".webp", "avif": ".avif"}
MIN_QUALITY = 30  # boyut sınırına sığdırırken kalite bunun altına indirilmez; sonra boyut küçültülür
MIN_FIT_EDGE = 64  # sınıra sığdırmak için uzun kenar bunun altına küçültülmez: pul kadar bir çıktı "sığdı" sayılmaz
SAME_FILE_ERROR = "dışa aktarma özgün dosyanın üzerine yazamaz"
NO_AVIF_ERROR = "AVIF kodlayıcı bulunamadı"
LIMIT_ERROR = "fotoğraf bu boyut sınırına sığdırılamıyor"

_PIL_FORMAT = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF"}
_ALIASES = {"jpg": "jpeg", "jpe": "jpeg"}
_MAX_EDGE = {"jpeg": 65_535, "png": 1_000_000, "webp": 16_383, "avif": 65_535}  # biçimin taşıyabildiği en uzun kenar
_ORIENTATION_TAG = 0x0112
_GPS_IFD = 0x8825
_EXIF_IFD = 0x8769
_MAKER_NOTE = 0x927C
_THUMBNAIL_TAGS = (0x0201, 0x0202)
_XMP_TAG = 700             # TIFF ailesinde XMP paketi IFD0'da durur: dışa aktarma XMP yazmaz, bu da yazılmaz
# "Konumu sil" seçiliyken IFD0'dan atılanlar. GPS dizini dışında konum taşıyabilen, içi bizim için kapalı bloklar:
_LOCATION_TAGS = (
    33723,  # IPTC-NAA: şehir, ilçe, ülke, "sublocation" alanları
    34377,  # Photoshop IRB: içinde IPTC'nin bir kopyası (ve bazen XMP) bulunur
    37724,  # Photoshop ImageSourceData (katman verisi; üst bilgi blokları taşıyabilir)
    50740,  # DNGPrivateData: DNG'de üretici notunun kopyası
    50828,  # OriginalRawFileData: DNG'ye gömülü özgün RAW dosyası (kendi EXIF'i ve GPS'iyle birlikte)
)
_PIXEL_SIZE_TAGS = (0xA002, 0xA003)
_APP1_LIMIT = 65_000       # JPEG'de EXIF 64 KB'ı geçemez
_METADATA_SHARE = 0.10     # boyut sınırı varken EXIF bunun üstünde yer tutuyorsa önce üretici notu, sonra tümü atılır
_SHRINK_SAFETY = 0.95
_REFINE_STEPS = 4


@dataclass(frozen=True)
class ExportOptions:
    fmt: str = "jpeg"              # "jpeg" | "png" | "webp" | "avif"
    long_edge: int | None = None   # hedef uzun kenar (px); asla büyütmez; None = olduğu gibi
    percent: int | None = None     # 1..100 ölçek; long_edge None iken kullanılır
    quality: int = 85              # 1..100 (png'de yok sayılır)
    strip_location: bool = False   # konumu sil: GPS dizini + konum taşıyabilen diğer bloklar (bkz. _strip_location)
    max_bytes: int | None = None   # bu boyutun altına sığdır: önce kalite düşer (30'un altına inmez), sonra boyut küçülür


@dataclass(frozen=True)
class ExportResult:
    path: Path | None   # tahminde None
    width: int
    height: int
    size_bytes: int
    quality: int        # gerçekten kullanılan kalite
    fits: bool          # yalnızca max_bytes verilmiş ve tutturulamamışsa False


def _fmt(opts: ExportOptions) -> str:
    fmt = str(opts.fmt or "").strip().lower().lstrip(".")
    fmt = _ALIASES.get(fmt, fmt)
    if fmt not in FORMATS:
        raise ValueError(f"bilinmeyen dışa aktarma biçimi: {opts.fmt}")
    return fmt


def _quality(opts: ExportOptions) -> int:
    try:
        return min(max(int(opts.quality), 1), 100)
    except (TypeError, ValueError):
        return 85


def _scaled(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """En-boy oranını koruyarak uzun kenarı `long_edge` yap (en az 1x1)."""
    longest = max(width, height)
    if long_edge >= longest:
        return width, height
    long_edge = max(1, int(long_edge))
    short = max(1, int(round(min(width, height) * long_edge / longest)))
    return (long_edge, short) if width >= height else (short, long_edge)


def target_size(width: int, height: int, opts: ExportOptions) -> tuple[int, int]:
    """Seçeneklere göre çıktı boyutu (boyut sınırı aranmadan önce). `long_edge` asla büyütmez; yoksa `percent` (1..100).
    Biçimin taşıyamayacağı kadar büyük görüntü (WebP: 16383 px) sınıra küçültülür."""
    width, height = max(1, int(width)), max(1, int(height))
    longest = max(width, height)
    wanted = float(longest)
    if opts.long_edge is not None:
        wanted = min(wanted, max(1.0, float(opts.long_edge)))
    elif opts.percent is not None:
        wanted = longest * min(max(float(opts.percent), 1.0), 100.0) / 100.0
    wanted = min(wanted, float(_MAX_EDGE[_fmt(opts)]))
    return _scaled(width, height, max(1, int(round(wanted))))


def _same_file(a: Path, b: Path) -> bool:
    from app.core.image_edit import _same_file as same

    return same(Path(a), Path(b))


def default_export_path(source: Path, folder: Path, opts: ExportOptions) -> Path:
    """`folder` içinde henüz VAR OLMAYAN, kaynağın kendisi de olmayan yol: "ad.jpg", doluysa "ad 2.jpg"…"""
    source, folder = Path(source), Path(folder)
    suffix = FORMATS[_fmt(opts)]
    candidate = folder / f"{source.stem}{suffix}"
    n = 2
    while candidate.exists() or _same_file(candidate, source):
        candidate = folder / f"{source.stem} {n}{suffix}"
        n += 1
    return candidate


# --------------------------------------------------------------------------------------------------------- kodlama
_avif_handler = None  # ilk kullanımda seçilir: Pillow'un kendi AVIF yazıcısı, o kodlayamıyorsa pillow_avif eklentisi


def _avif_candidates():
    """AVIF kaydediciler, tercih sırasıyla. Pillow 11.3+ kendi yazıcısını getirir; eklenti eski / AVIF'siz derlemeler için."""
    try:
        from PIL import AvifImagePlugin as native

        yield native._save
    except Exception:  # noqa: BLE001
        pass
    try:
        from pillow_avif import AvifImagePlugin as plugin

        yield plugin._save
    except Exception:  # noqa: BLE001
        pass


def _ensure_avif() -> None:
    """AVIF kaydediciyi SABİTLE. Pillow ile pillow_avif aynı "AVIF" adına kaydolur ve son kaydolan kazanır; hangisinin
    son olduğu içe aktarma sırasına bağlıdır (image_loader eklentiyi yükler). İkisi farklı boyutta dosya üretir:
    sabitlenmezse tahmin ile kayıt arasında kodlayıcı değişebilir. Çalışan bir kodlayıcı yoksa ValueError."""
    global _avif_handler
    Image.init()
    if _avif_handler is None:
        probe = Image.new("RGB", (2, 2))
        for candidate in _avif_candidates():
            try:
                Image.register_save("AVIF", candidate)
                probe.save(io.BytesIO(), format="AVIF")
            except Exception:  # noqa: BLE001 — bu kaydedici kodlayamıyor (libavif kodlayıcısız derlenmiş): sıradaki
                continue
            _avif_handler = candidate
            break
        else:
            raise ValueError(NO_AVIF_ERROR)
    Image.register_save("AVIF", _avif_handler)


def _prepared(image: Image.Image, fmt: str) -> Image.Image:
    """Kodlanacak görüntü: RGB ya da RGBA kipinde, çağıranınkinden AYRI ve `info`su BOŞ bir kopya.

    Pillow'un yazıcıları `info`daki XMP / EXIF / ICC'yi kendiliğinden dosyaya taşır: boşaltılmazsa "konumu sil"
    seçiliyken kaynağın XMP'sindeki konum dışarı sızardı. Yazılacak üst bilgi yalnızca açıkça verilendir.
    Saydamlık alfa kanalında da renk anahtarında da (PNG tRNS: RGB / gri / paletli kipte) korunur: RGBA'ya çevrilir.
    JPEG saydamlık taşımaz: beyaz zemine oturtulur."""
    has_alpha = image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in image.info
    if not has_alpha:
        out = image.copy() if image.mode == "RGB" else image.convert("RGB")
    elif fmt != "jpeg":
        out = image.copy() if image.mode == "RGBA" else image.convert("RGBA")
    else:
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        out = Image.new("RGB", rgba.size, (255, 255, 255))
        out.paste(rgba, mask=rgba.getchannel("A"))
    out.info = {}
    return out


def _exif_object(exif) -> Image.Exif | None:
    """Verilen EXIF'in (Image.Exif ya da bayt) bağımsız kopyası; boşsa / okunamıyorsa None."""
    if exif is None:
        return None
    try:
        data = exif.tobytes() if isinstance(exif, Image.Exif) else bytes(exif)
        if isinstance(exif, Image.Exif) and not len(exif):
            return None
        copy = Image.Exif()
        copy.load(data)
        return copy if len(copy) else None
    except Exception:  # noqa: BLE001 — bozuk EXIF taşınmaz, görüntü yine dışa aktarılır
        return None


def _drop_gps(exif: Image.Exif) -> None:
    """GPS dizinini sil. Pillow, okunmuş alt dizini ayrıca önbellekte tutar ve yazarken geri ekler: o da silinir."""
    exif.pop(_GPS_IFD, None)
    getattr(exif, "_ifds", {}).pop(_GPS_IFD, None)


def _strip_location(exif: Image.Exif) -> None:
    """EXIF'ten konum taşıyabilen her şeyi sil. Karar, blok blok:

    * GPS dizini (0x8825): konumun kendisi.
    * IFD0'daki 33723 (IPTC), 34377 (Photoshop IRB), 37724, 50740 (DNGPrivateData), 50828 (gömülü özgün RAW): içleri
      ayrıştırılmaz; şehir / ülke adı ya da GPS'in bir kopyasını taşıyabildikleri için bütün olarak atılırlar.
      700 (XMP: exif:GPSLatitude…) zaten her dışa aktarmada atılır.
    * Üretici notu (MakerNote, Exif dizininde 0x927C): biçimi üreticiye özeldir ve okunamaz; bazı makineler (Panasonic
      "gezi" kipi, Nikon / Pentax konum kayıtları) şehir, ülke ve yer adını buraya yazar. Gizlilik seçeneğinde
      "bilmiyorum" yetmez: atılır. Karşılığında paylaşım kopyasında üreticiye özel ayrıntılar (mercek kimliği…) gider.
    * Interop dizini (0xA005): yalnızca "R98" / sürüm bilgisi taşır; konum yok, korunur.
    * IFD1 (küçük resim): Pillow yazmaz; ofsetleri zaten atılır.
    * Exif dizininin ölçümlü alanları (tarih, pozlama, mercek) konum taşımaz; korunur."""
    _drop_gps(exif)
    for tag in _LOCATION_TAGS:
        exif.pop(tag, None)
    if _EXIF_IFD in exif:
        exif.get_ifd(_EXIF_IFD).pop(_MAKER_NOTE, None)


def _exif_variants(exif, strip_location: bool) -> list[Image.Exif | None]:
    """Yazılabilecek EXIF sürümleri, eksiksizden yalına: tümü, üretici notu (MakerNote) atılmış, hiç.

    Hepsinde yön 1 (pikseller dik), küçük resim ofsetleri ve XMP etiketi (700) atılmış; `strip_location` ise konum
    taşıyabilen her şey silinmiş (`_strip_location`)."""
    base = _exif_object(exif)
    if base is None:
        return [None]
    try:
        for tag in (*_THUMBNAIL_TAGS, _XMP_TAG):
            base.pop(tag, None)
        base[_ORIENTATION_TAG] = 1
        if strip_location:
            _strip_location(base)
        base.tobytes()
    except Exception:  # noqa: BLE001
        return [None]
    variants: list[Image.Exif | None] = [base]
    try:
        if _EXIF_IFD in base and _MAKER_NOTE in base.get_ifd(_EXIF_IFD):
            lean = Image.Exif()
            lean.load(base.tobytes())
            del lean.get_ifd(_EXIF_IFD)[_MAKER_NOTE]
            lean.tobytes()
            variants.append(lean)
    except Exception:  # noqa: BLE001
        pass
    variants.append(None)
    return variants


def _exif_bytes(exif: Image.Exif | None, width: int, height: int) -> bytes | None:
    if exif is None:
        return None
    if _EXIF_IFD in exif:
        sub = exif.get_ifd(_EXIF_IFD)
        for tag, value in zip(_PIXEL_SIZE_TAGS, (width, height)):
            if tag in sub:
                sub[tag] = value
    return exif.tobytes()


def _pick_exif(variants: list[Image.Exif | None], fmt: str, max_bytes: int | None) -> Image.Exif | None:
    """Sığan en eksiksiz EXIF. JPEG'de 64 KB sınırı; boyut sınırı varken EXIF sınırın onda birini geçmesin (50 KB'lık
    bir hedefte 30 KB'lık üretici notu görüntüye yer bırakmazdı)."""
    for exif in variants:
        if exif is None:
            return None
        size = len(exif.tobytes())
        if fmt == "jpeg" and size > _APP1_LIMIT:
            continue
        if max_bytes is not None and size > max_bytes * _METADATA_SHARE:
            continue
        return exif
    return None


def _encode_once(img: Image.Image, fmt: str, quality: int, exif: bytes | None, icc: bytes | None) -> bytes:
    kwargs: dict = {}
    if exif:
        kwargs["exif"] = exif
    if icc:
        kwargs["icc_profile"] = icc
    if fmt == "jpeg":
        # _save_pil ile aynı karar: renk alt örneklemesi yok (4:4:4), optimize Huffman tabloları.
        kwargs.update(quality=quality, optimize=True, subsampling=0)
    elif fmt == "webp":
        kwargs.update(quality=quality, method=4)
    elif fmt == "avif":
        _ensure_avif()
        kwargs.update(quality=quality, speed=6)
    buffer = io.BytesIO()
    img.save(buffer, format=_PIL_FORMAT[fmt], **kwargs)
    return buffer.getvalue()


def encode(image: Image.Image, opts: ExportOptions, exif=None, icc: bytes | None = None) -> tuple[bytes, int, int, int]:
    """Gösterim yönündeki PIL görüntüyü kodlar: (veri, genişlik, yükseklik, kullanılan kalite).

    Yeniden boyutlandırır (Lanczos) ve `max_bytes` verilmişse sığdırır: önce kalite düşürülür (`MIN_QUALITY` = 30'un
    altına inmez; sığan EN YÜKSEK kalite aranır), kalite 30'da da sığmıyorsa boyut küçültülür (sığan en büyük boyut
    aranır). PNG'de kalite yoktur: doğrudan boyut küçültülür. Uzun kenar `MIN_FIT_EDGE` altına indirilmez; orada da
    sığmıyorsa en küçük sonuç döner (çağıran
    `len(veri) > max_bytes` ile anlar; `ExportResult.fits` False olur).

    `exif`: Image.Exif ya da bayt (kaynağınki); yön 1 yapılır, `strip_location` ise konum silinir. `icc`: RGB ICC profili."""
    fmt = _fmt(opts)
    quality = _quality(opts)
    limit = opts.max_bytes if opts.max_bytes is not None and opts.max_bytes > 0 else None
    img = _prepared(image, fmt)
    if icc is not None and (len(icc) < 20 or icc[16:20] != b"RGB "):
        icc = None  # gri / CMYK profili RGB piksellere eklenemez
    chosen = _pick_exif(_exif_variants(exif, opts.strip_location), fmt, limit)
    full_w, full_h = img.size
    resized: dict[tuple[int, int], Image.Image] = {}

    def run(width: int, height: int, q: int) -> bytes:
        if (width, height) not in resized:
            resized.clear()  # yalnızca son boyut bellekte kalsın
            resized[(width, height)] = (
                img if (width, height) == img.size
                else img.resize((width, height), Image.Resampling.LANCZOS, reducing_gap=3.0)
            )
        return _encode_once(resized[(width, height)], fmt, q, _exif_bytes(chosen, width, height), icc)

    width, height = target_size(full_w, full_h, opts)
    data = run(width, height, quality)
    if limit is None or len(data) <= limit:
        return data, width, height, quality

    if fmt != "png" and quality > MIN_QUALITY:
        floor = run(width, height, MIN_QUALITY)
        if len(floor) <= limit:
            best_q, best = MIN_QUALITY, floor
            low, high = MIN_QUALITY + 1, quality - 1
            while low <= high:  # sığan en yüksek kalite
                middle = (low + high) // 2
                attempt = run(width, height, middle)
                if len(attempt) <= limit:
                    best_q, best, low = middle, attempt, middle + 1
                else:
                    high = middle - 1
            return best, width, height, best_q
        quality, data = MIN_QUALITY, floor

    # Kalite yetmedi: boyutu küçült. Bayt sayısı, sabit üst bilgi (EXIF + ICC) dışında, kabaca piksel sayısıyla orantılıdır.
    overhead = len(_exif_bytes(chosen, width, height) or b"") + len(icc or b"")
    fail_edge = max(width, height)       # sığmadığı bilinen en küçük uzun kenar
    best: tuple[bytes, int, int] | None = None
    edge = fail_edge
    floor_edge = min(fail_edge, MIN_FIT_EDGE)  # istenen boyut zaten daha küçükse o boyutun altına inilmez
    while best is None and edge > floor_edge:
        room = max(limit - overhead, limit * 0.05)
        ratio = math.sqrt(room / max(len(data) - overhead, room)) * _SHRINK_SAFETY
        edge = max(floor_edge, min(int(edge * ratio), edge - 1))
        w, h = _scaled(full_w, full_h, edge)
        data = run(w, h, quality)
        if len(data) <= limit:
            best = (data, w, h)
        else:
            fail_edge = edge
    if best is None:
        return data, *(_scaled(full_w, full_h, edge)), quality  # en küçük izinli boyutta da sığmadı
    for _ in range(_REFINE_STEPS):  # sığan ile sığmayan arasında: daha büyük sığan boyut var mı?
        fit_edge = max(best[1], best[2])
        if fail_edge - fit_edge <= max(1, fail_edge // 50):
            break
        middle = (fit_edge + fail_edge) // 2
        w, h = _scaled(full_w, full_h, middle)
        attempt = run(w, h, quality)
        if len(attempt) <= limit:
            best = (attempt, w, h)
        else:
            fail_edge = middle
    return best[0], best[1], best[2], quality


# --------------------------------------------------------------------------------------------------------- dosya
def _material(source: Path, image: Image.Image | None) -> tuple[Image.Image, object, bytes | None]:
    """(görüntü, EXIF, ICC). `image` verilmişse (gösterim yönünde; örn. düzenlenmiş önizleme) pikseller ve ICC ondan,
    EXIF kaynaktan; verilmemişse hepsi kaynaktan (`image_edit.load_edit_source`)."""
    from app.core.image_edit import load_edit_source

    if image is None:
        loaded, meta = load_edit_source(Path(source))
        return loaded, meta.get("exif"), meta.get("icc_profile")
    _none, meta = load_edit_source(Path(source), pixels=False)
    return image, meta.get("exif"), image.info.get("icc_profile")


def _result(path: Path | None, encoded: tuple[bytes, int, int, int], opts: ExportOptions) -> ExportResult:
    data, width, height, quality = encoded
    limit = opts.max_bytes if opts.max_bytes is not None and opts.max_bytes > 0 else None
    return ExportResult(path, width, height, len(data), quality, limit is None or len(data) <= limit)


def estimate(source: Path, opts: ExportOptions, image: Image.Image | None = None) -> ExportResult:
    """Bellekte kodlar, hiçbir şey yazmaz: `export_image` aynı seçeneklerle tam bu boyutta dosya yazar.

    `image`: gösterim yönünde, hazır (örn. düzenlenmiş) PIL görüntü; verilirse kaynak yeniden çözülmez, yalnızca
    EXIF'i okunur. Sürgü her oynadığında çağrılacaksa arka plan iş parçacığında çağırın (AVIF kodlaması yavaştır)."""
    img, exif, icc = _material(source, image)
    return _result(None, encode(img, opts, exif, icc), opts)


def export_image(source: Path, dest: Path, opts: ExportOptions, image: Image.Image | None = None, *,
                 require_fit: bool = False) -> ExportResult:
    """`dest`e yazar (atomik). `dest` kaynağın kendisiyse ValueError: kaynak dosyaya asla dokunulmaz.

    `require_fit`: boyut sınırı tutturulamıyorsa hiçbir şey yazılmaz, ValueError(LIMIT_ERROR) yükselir (yoksa sınırı
    aşan, en küçük hâline inmiş bir dosya yazılırdı; çağıran `fits` alanına bakmak zorunda kalırdı). Denetim yazmadan
    ÖNCE yapılır: geride ne 1x1'lik bir dosya ne de geçici dosya kalır; `dest` zaten varsa ona dokunulmaz.

    EXIF korunur (yön 1), ICC korunur; `opts.strip_location` konumu siler."""
    from app.core.image_edit import _atomic_write

    source, dest = Path(source), Path(dest)
    if _same_file(source, dest):
        raise ValueError(SAME_FILE_ERROR)
    img, exif, icc = _material(source, image)
    encoded = encode(img, opts, exif, icc)
    result = _result(dest, encoded, opts)
    if require_fit and not result.fits:
        raise ValueError(LIMIT_ERROR)
    _atomic_write(dest, encoded[0])
    return result
