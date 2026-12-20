"""Görüntüdeki yazıyı Windows'un yerleşik OCR motoruyla (Windows.Media.Ocr, Windows 10+) tanıma.

Yalnızca ctypes + WinRT ABI kullanılır (combase.dll: RoInitialize / RoGetActivationFactory / HSTRING işlevleri ve
vtable çağrıları); winrt/winsdk/pywin32 gibi ek paket gerekmez. Modül her platformda içe aktarılabilir: Windows
dışında (ya da ctypes.WinDLL yoksa) `supported()` False, `available_languages()` [] döner. Pillow yalnızca tanıma
sırasında (piksel hazırlığı için) içe aktarılır; numpy kullanılmaz.

Akış: piksel verisi -> opak RGB (saydam alan beyaz zemine oturtulur; tek kanallı görüntü 8 bit gri kalır) -> gerekirse
ölçekleme -> CryptographicBuffer.CreateFromByteArray (IBuffer) -> SoftwareBitmap.CreateCopyFromBuffer (Bgra8 ya da
Gray8, alfa kipi Ignore) -> IOcrEngine.RecognizeAsync -> IAsyncInfo.get_Status yoklaması -> GetResults ->
satırlar/sözcükler. Sözcük dikdörtgenleri kaynak görüntünün piksel uzayına geri çevrilir.

Ölçekleme: uzun kenar motorun MaxImageDimension'ını (10000) ya da piksel sayısı MAX_PIXELS'i aşarsa alan ortalamasıyla
küçültme; uzun kenar 1000 px'den kısaysa 2x büyütme (7-16 px yazı, 5 yazı tipi: ortalama sözcük isabeti 0.54 -> 0.72).

Renkli görüntü motora renkli (Bgra8) verilir: motorun kendi gri dönüşümü bazı renk çiftlerinde Pillow'un parlaklık
(luma) dönüşümünün sildiği karşıtlığı korur (60 rastgele renk çiftinde ortalama sözcük isabeti 0.80'e 0.77; ör. hardal
üstüne açık yeşil yazı yalnızca renkliyken okunuyor). Motor bazı içerikleri hiç okumaz (ör. "1111" içeren satır,
yeşil üstüne kırmızı yazı): bu motorun sınırıdır.

İkinci okuma: motor bazı satırları hiç okumuyor (ör. koyu bir kartın üstünde iki satıra bölünmüş bir etiketin üst
satırı). İlk okuma EXTRA_PASS_SECONDS'tan kısa sürdüyse aynı görüntü bir kez de karşıtlığı gerilmiş gri tonla okunur ve
ilk okumanın boş bıraktığı yerlerdeki satırlar okuma sırasına eklenir; ilk okumanın satırları hiç değişmez (120
sentetik arayüz görüntüsünde sözcük isabeti 0.955 -> 0.964, yanlış sözcük oranı aynı; 44 gerçek ekran görüntüsünde
1815 satıra 29 ekleme, çoğu atlanmış gerçek etiket). Süre yaklaşık iki katına çıkar; büyük görüntüde atlanır.

Dikey çizgi: motor "Ad | site" gibi ayraçları büyük "I" okuyor. Satırın taban çizgisinin altına inen ve büyük harf
boyundan belirgin uzun tek "I" sözcüğü "|" yazılır. Büyük harf boyu yalnızca büyük harf, rakam ya da üst uzantılı küçük
harf içeren sözcüklerden ölçülür; böyle sözcük yoksa karar verilmez ("I can see": x yüksekliğindeki sözcüklerin yanında
gerçek "I" de uzun görünür) ve noktalama sözcükleri ("-", "•", "·") taban çizgisine katılmaz (12 yazı tipi x 3 boy x
açık/koyu: ayraçların üçte ikisi düzelir; "Part I - Overview", "• I love it", "I need more" gibi 1243 gerçek "I"nin
hiçbiri değişmez, en yakını eşiğin 0.04 altında).

İş parçacığı güvenliği: her tanıma çağrısı kendi RoInitialize(MTA) / RoUninitialize çiftini ve kendi COM nesnelerini
kullanır; iki iş parçacığı aynı anda tanıma yapabilir. Önbellekte yalnızca düz Python değerleri tutulur (COM işaretçisi
apartment'lar arasında paylaşılmaz). STA iş parçacığından (Qt ana iş parçacığı) çağrı da çalışır ama arayüzü bloklar.
"""

from __future__ import annotations

import ctypes
import math
import re
import sys
import threading
import time
from dataclasses import dataclass

__all__ = [
    "OcrError",
    "OcrLine",
    "OcrResult",
    "OcrWord",
    "available_languages",
    "pick_language",
    "recognize_bgra",
    "recognize_pil",
    "supported",
]


# --------------------------------------------------------------------------------------------------------------------
# Genel API türleri
# --------------------------------------------------------------------------------------------------------------------


class OcrError(Exception):
    """OCR hatası. `code`: unsupported | no_language | too_small | cancelled | timeout | failed."""

    CODES = frozenset({"unsupported", "no_language", "too_small", "cancelled", "timeout", "failed"})

    def __init__(self, code: str, message: str | None = None, hresult: int | None = None) -> None:
        if code not in self.CODES:
            code = "failed"
        super().__init__(message or code)
        self.code = code
        self.hresult = None if hresult is None else int(hresult) & 0xFFFFFFFF  # başarısız WinRT çağrısının HRESULT'u


@dataclass(frozen=True)
class OcrWord:
    text: str
    rect: tuple[float, float, float, float]  # x, y, w, h — KAYNAK görüntü pikselleri


@dataclass(frozen=True)
class OcrLine:
    text: str
    rect: tuple[float, float, float, float]  # sözcük dikdörtgenlerinin birleşimi
    words: tuple[OcrWord, ...]


@dataclass(frozen=True)
class OcrResult:
    text: str  # satırlar "\n" ile birleştirilmiş
    lines: tuple[OcrLine, ...]
    language: str  # motorun BCP-47 etiketi ("en-US", "tr"...)
    angle: float | None  # motorun bulduğu yazı eğimi (derece); bilinmiyorsa None


# --------------------------------------------------------------------------------------------------------------------
# Ayarlar
# --------------------------------------------------------------------------------------------------------------------

MIN_EDGE = 40  # kısa kenarı bundan küçük görüntü: OcrError("too_small")
UPSCALE_BELOW = 1000  # uzun kenarı bundan küçük görüntü motora 2x büyütülerek verilir (küçük yazıyı kaçırmasın)
UPSCALE_FACTOR = 2
# Motora en çok bu kadar piksel verilir (fazlası orantılı küçültülür). Motorun bellek/süre kullanımı içeriğe bağlı ve
# büyük görüntüde kontrolsüz büyüyebiliyor: 24 MP gürültü+yazı denemesinde 25-31 sn ve 7-9 GB tepe bellek; 12.5 MP'de
# 3-4 sn / ~1.5 GB. Gerçekçi 24 MP fotoğraflar 0.8-5.4 sn / 0.2-0.6 GB. 12.5 MP: 4K ekran görüntüsü (8.3 MP) ve 12 MP
# telefon fotoğrafı (4032x3024) olduğu gibi kalır. 0 = sınırsız (yalnızca MaxImageDimension).
MAX_PIXELS = 12_500_000
EXTRA_PASS_SECONDS = 1.5  # ilk okuma bundan uzun sürdüyse ikinci (karşıtlığı gerilmiş gri) okuma yapılmaz; 0 = hiç
# Dikey çizgi (_fix_bars): "I" taban çizgisinin en az BAR_BELOW büyük harf boyu altına iner ve en az BAR_HEIGHT büyük
# harf boyu uzunsa "|" olur. Gerçek "I"lerde boy oranı en çok 1.106 (motorun kutu titremesi dahil), ayraçlarda ortanca 1.19.
BAR_BELOW = 0.1
BAR_HEIGHT = 1.15
_ASCENDERS = frozenset("bdfhklt")  # üst uzantılı küçük harfler: büyük harf boyuna (ya da biraz üstüne) çıkar
_POLL_FIRST = 0.002  # IAsyncInfo.get_Status yoklama aralığı: 2 ms'den başlayıp 20 ms'ye kadar büyür
_POLL_MAX = 0.02
_CANCEL_GRACE = 3.0  # Cancel sonrası işlemin Started'dan çıkmasını en çok bu kadar bekle (sonra Close)


# --------------------------------------------------------------------------------------------------------------------
# WinRT ABI: sabitler, IID'ler, vtable yuvaları
# --------------------------------------------------------------------------------------------------------------------

_RO_INIT_MULTITHREADED = 1
_S_OK = 0x00000000
_S_FALSE = 0x00000001
_RPC_E_CHANGED_MODE = 0x80010106  # iş parçacığı zaten STA: RoUninitialize çağırma, devam et

# Windows.Foundation.AsyncStatus
_ASYNC_STARTED = 0
_ASYNC_COMPLETED = 1
_ASYNC_CANCELED = 2
_ASYNC_ERROR = 3

# Windows.Graphics.Imaging.BitmapPixelFormat
_PIXEL_GRAY8 = 62
_PIXEL_BGRA8 = 87

# Windows.Graphics.Imaging.BitmapAlphaMode (Premultiplied = 0, Straight = 1, Ignore = 2). Ignore: 4. bayt (Pillow'un
# BGRX paketinde 0) yok sayılır; alfa 0 + Premultiplied verilirse motor hiçbir şey bulmuyor (denendi).
_ALPHA_IGNORE = 2

# Etkinleştirilebilir (runtime) sınıf adları
_CLS_OCR_ENGINE = "Windows.Media.Ocr.OcrEngine"
_CLS_LANGUAGE = "Windows.Globalization.Language"
_CLS_CRYPTO_BUFFER = "Windows.Security.Cryptography.CryptographicBuffer"
_CLS_SOFTWARE_BITMAP = "Windows.Graphics.Imaging.SoftwareBitmap"

# Arayüz kimlikleri. Hepsi WinMetadata'dan (GuidAttribute) okunup bu makinede RoGetActivationFactory / QueryInterface
# ile doğrulandı. Parametreli arayüzler (IAsyncOperation<OcrResult>, IVectorView<T>, IReference<double>) için IID
# gerekmez: dönen işaretçiler doğrudan vtable'larından kullanılır.
_IID_IOcrEngineStatics = "5BFFA85A-3384-3540-9940-699120D428A8"
_IID_IOcrEngine = "5A14BC41-5B76-3140-B680-8825562683AC"
_IID_IOcrResult = "9BD235B2-175B-3D6A-92E2-388C206E2F63"
_IID_IOcrLine = "0043A16F-E31F-3A24-899C-D444BD088124"
_IID_IOcrWord = "3C2A477A-5CD9-3525-BA2A-23D1E0A68A1D"
_IID_ILanguageFactory = "9B0252AC-0C27-44F8-B792-9793FB66C63E"
_IID_ILanguage = "EA79A752-F7C2-4265-B1BD-C4DEC4E4F080"
_IID_ICryptographicBufferStatics = "320B7E22-3CB0-4CDF-8663-1D28910065EB"
_IID_ISoftwareBitmapStatics = "DF0385DB-672F-4A9D-806E-C2442F343E86"
_IID_ISoftwareBitmap = "689E0708-7EEF-483F-963F-DA938818E073"
_IID_IBuffer = "905A0FE0-BC53-11DF-8C49-001E4FC686DA"
_IID_IAsyncInfo = "00000036-0000-0000-C000-000000000046"


# vtable yuvaları. Her WinRT arayüzü IInspectable'dan türer: 0-2 IUnknown, 3-5 IInspectable, arayüzün kendi
# yöntemleri 6'dan başlar (metadata'daki sırayla).
class _IUnknown:
    QueryInterface = 0  # (REFIID riid, void** ppv)
    AddRef = 1  # () -> ULONG
    Release = 2  # () -> ULONG


class _IInspectable(_IUnknown):
    GetIids = 3
    GetRuntimeClassName = 4
    GetTrustLevel = 5


class _IOcrEngineStatics:  # Windows.Media.Ocr.OcrEngine statikleri
    get_MaxImageDimension = 6  # (UINT32* value)
    get_AvailableRecognizerLanguages = 7  # (IVectorView<Language>** value)
    IsLanguageSupported = 8  # (ILanguage* language, boolean* result)
    TryCreateFromLanguage = 9  # (ILanguage* language, IOcrEngine** result) — desteklenmiyorsa result = NULL
    TryCreateFromUserProfileLanguages = 10  # (IOcrEngine** result) — olmazsa NULL


class _IOcrEngine:
    RecognizeAsync = 6  # (ISoftwareBitmap* bitmap, IAsyncOperation<OcrResult>** result)
    get_RecognizerLanguage = 7  # (ILanguage** value)


class _IOcrResult:
    get_Lines = 6  # (IVectorView<OcrLine>** value)
    get_TextAngle = 7  # (IReference<double>** value) — NULL olabilir
    get_Text = 8  # (HSTRING* value)


class _IOcrLine:
    get_Words = 6  # (IVectorView<OcrWord>** value)
    get_Text = 7  # (HSTRING* value)


class _IOcrWord:
    get_BoundingRect = 6  # (Windows.Foundation.Rect* value) — 4 x float: X, Y, Width, Height
    get_Text = 7  # (HSTRING* value)


class _ILanguageFactory:
    CreateLanguage = 6  # (HSTRING languageTag, ILanguage** result)


class _ILanguage:
    get_LanguageTag = 6  # (HSTRING* value)
    get_DisplayName = 7
    get_NativeName = 8
    get_Script = 9


class _ICryptographicBufferStatics:
    CreateFromByteArray = 9  # (UINT32 valueSize, BYTE* value, IBuffer** buffer)


class _ISoftwareBitmapStatics:
    Copy = 6
    Convert = 7
    ConvertWithAlpha = 8
    # (IBuffer* source, BitmapPixelFormat format, INT32 width, INT32 height, ISoftwareBitmap** value)
    CreateCopyFromBuffer = 9
    # (IBuffer* source, BitmapPixelFormat format, INT32 width, INT32 height, BitmapAlphaMode alpha, ISoftwareBitmap**)
    CreateCopyWithAlphaFromBuffer = 10


class _ISoftwareBitmap:  # yalnızca doğrulama/hata ayıklama için (testler okur)
    get_BitmapPixelFormat = 6  # (BitmapPixelFormat* value)
    get_BitmapAlphaMode = 7  # (BitmapAlphaMode* value)
    get_PixelWidth = 8  # (INT32* value)
    get_PixelHeight = 9  # (INT32* value)


class _IBuffer:  # Windows.Storage.Streams.IBuffer (yalnızca doğrulama/hata ayıklama için)
    get_Capacity = 6  # (UINT32* value)
    get_Length = 7  # (UINT32* value)
    put_Length = 8


class _IVectorView:  # Windows.Foundation.Collections.IVectorView<T>
    GetAt = 6  # (UINT32 index, T* item)
    get_Size = 7  # (UINT32* size)
    IndexOf = 8
    GetMany = 9


class _IAsyncOperation:  # Windows.Foundation.IAsyncOperation<T>
    put_Completed = 6
    get_Completed = 7
    GetResults = 8  # (T* results)


class _IAsyncInfo:  # Windows.Foundation.IAsyncInfo {00000036-0000-0000-C000-000000000046}
    get_Id = 6
    get_Status = 7  # (AsyncStatus* status)
    get_ErrorCode = 8  # (HRESULT* errorCode)
    Cancel = 9  # ()
    Close = 10  # ()


class _IReference:  # Windows.Foundation.IReference<T>
    get_Value = 6  # (T* value)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _Rect(ctypes.Structure):  # Windows.Foundation.Rect
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float), ("Width", ctypes.c_float), ("Height", ctypes.c_float)]


def _guid(text: str) -> _GUID:
    """"XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX" -> GUID yapısı."""
    digits = text.strip("{}").replace("-", "")
    return _GUID(
        int(digits[0:8], 16), int(digits[8:12], 16), int(digits[12:16], 16),
        (ctypes.c_ubyte * 8)(*bytes.fromhex(digits[16:32])),
    )


def _hex(hr: int) -> str:
    return f"0x{hr & 0xFFFFFFFF:08X}"


_P_VOID = ctypes.POINTER(ctypes.c_void_p)
_P_UINT32 = ctypes.POINTER(ctypes.c_uint32)


class _WinRT:
    """combase.dll işlevleri + vtable çağrı yardımcıları. Durum tutmaz (yalnızca ctypes prototipleri), iş parçacıkları
    arasında paylaşılabilir. Windows dışında / ctypes.WinDLL yoksa kurucu OSError yükseltir."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("not Windows")
        win_dll = getattr(ctypes, "WinDLL", None)
        win_functype = getattr(ctypes, "WINFUNCTYPE", None)
        if win_dll is None or win_functype is None:
            raise OSError("ctypes.WinDLL is not available")
        version = getattr(sys, "getwindowsversion", None)
        if version is None or version().major < 10:
            raise OSError("Windows 10 or newer is required")
        combase = win_dll("combase")
        self._functype = win_functype
        self._protos: dict[tuple, object] = {}
        self._protos_lock = threading.Lock()
        self._release_proto = win_functype(ctypes.c_ulong, ctypes.c_void_p)

        self.RoInitialize = combase.RoInitialize
        self.RoInitialize.argtypes = [ctypes.c_int]
        self.RoInitialize.restype = ctypes.c_long  # HRESULT: ctypes.HRESULT başarısızlıkta istisna atardı
        self.RoUninitialize = combase.RoUninitialize
        self.RoUninitialize.argtypes = []
        self.RoUninitialize.restype = None
        self.RoGetActivationFactory = combase.RoGetActivationFactory
        self.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID), _P_VOID]
        self.RoGetActivationFactory.restype = ctypes.c_long
        self.WindowsCreateString = combase.WindowsCreateString
        self.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, _P_VOID]
        self.WindowsCreateString.restype = ctypes.c_long
        self.WindowsDeleteString = combase.WindowsDeleteString
        self.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        self.WindowsDeleteString.restype = ctypes.c_long
        self.WindowsGetStringRawBuffer = combase.WindowsGetStringRawBuffer
        self.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, _P_UINT32]
        self.WindowsGetStringRawBuffer.restype = ctypes.c_void_p

    # --- apartment -------------------------------------------------------------------------------------------------

    def initialize(self) -> bool:
        """RoInitialize(MTA). True: bu çağrı sayacı artırdı, sonunda RoUninitialize gerekir. False: iş parçacığı zaten
        STA (RPC_E_CHANGED_MODE), dokunma. Başka hata: OcrError("failed")."""
        hr = self.RoInitialize(_RO_INIT_MULTITHREADED) & 0xFFFFFFFF
        if hr in (_S_OK, _S_FALSE):
            return True
        if hr == _RPC_E_CHANGED_MODE:
            return False
        raise OcrError("failed", f"RoInitialize failed: HRESULT {_hex(hr)}")

    # --- vtable ----------------------------------------------------------------------------------------------------

    def call(self, ptr: int, slot: int, argtypes: tuple, *args) -> int:
        """`ptr` arayüzünün `slot` numaralı yöntemini çağırır, HRESULT'u (işaretli int) döndürür."""
        proto = self._protos.get(argtypes)
        if proto is None:
            with self._protos_lock:
                proto = self._protos.get(argtypes)
                if proto is None:
                    proto = self._functype(ctypes.c_long, ctypes.c_void_p, *argtypes)
                    self._protos[argtypes] = proto
        vtable = ctypes.cast(ptr, ctypes.POINTER(_P_VOID))[0]
        return proto(vtable[slot])(ptr, *args)

    @staticmethod
    def check(hr: int, what: str) -> None:
        if hr < 0:  # FAILED(hr): c_long işaretli döner
            raise OcrError("failed", f"{what} failed: HRESULT {_hex(hr)}", hresult=hr)

    def release(self, ptr: int | None) -> None:
        if ptr:
            vtable = ctypes.cast(ptr, ctypes.POINTER(_P_VOID))[0]
            self._release_proto(vtable[_IUnknown.Release])(ptr)

    def out_ptr(
        self, ptr: int, slot: int, what: str, argtypes: tuple = (), *args, allow_null: bool = False
    ) -> int | None:
        """Son parametresi `void**` çıktı olan bir yöntemi çağırır, dönen arayüz işaretçisini (sahipliğiyle) verir."""
        out = ctypes.c_void_p()
        self.check(self.call(ptr, slot, argtypes + (_P_VOID,), *args, ctypes.byref(out)), what)
        if not out.value and not allow_null:
            raise OcrError("failed", f"{what} returned NULL")
        return out.value

    def query(self, ptr: int, iid: str, what: str) -> int:
        out = ctypes.c_void_p()
        guid = _guid(iid)
        hr = self.call(
            ptr, _IUnknown.QueryInterface, (ctypes.POINTER(_GUID), _P_VOID), ctypes.byref(guid), ctypes.byref(out)
        )
        self.check(hr, f"QueryInterface({what})")
        return out.value

    def factory(self, class_name: str, iid: str) -> int:
        """RoGetActivationFactory: sınıfın istenen statik/fabrika arayüzü (sahipliğiyle)."""
        name = self.hstring(class_name)
        try:
            out = ctypes.c_void_p()
            guid = _guid(iid)
            hr = self.RoGetActivationFactory(name, ctypes.byref(guid), ctypes.byref(out))
            self.check(hr, f"RoGetActivationFactory({class_name})")
            if not out.value:
                raise OcrError("failed", f"RoGetActivationFactory({class_name}) returned NULL")
            return out.value
        finally:
            self.delete_hstring(name)

    # --- HSTRING ---------------------------------------------------------------------------------------------------

    def hstring(self, text: str) -> int | None:
        """Yeni HSTRING (çağıran `delete_hstring` ile siler). Boş metin = NULL HSTRING."""
        units = len(text.encode("utf-16-le")) // 2
        out = ctypes.c_void_p()
        self.check(self.WindowsCreateString(text, units, ctypes.byref(out)), "WindowsCreateString")
        return out.value

    def delete_hstring(self, handle: int | None) -> None:
        if handle:
            self.WindowsDeleteString(handle)

    def take_hstring(self, handle: int | None) -> str:
        """HSTRING'i Python metnine çevirir ve siler."""
        if not handle:
            return ""
        try:
            length = ctypes.c_uint32()
            raw = self.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
            return ctypes.wstring_at(raw, length.value) if raw and length.value else ""
        finally:
            self.WindowsDeleteString(handle)

    def get_string(self, ptr: int, slot: int, what: str) -> str:
        out = ctypes.c_void_p()
        hr = self.call(ptr, slot, (_P_VOID,), ctypes.byref(out))
        if hr < 0:
            self.delete_hstring(out.value)
            self.check(hr, what)
        return self.take_hstring(out.value)

    # --- IVectorView<T> --------------------------------------------------------------------------------------------

    def vector_size(self, view: int, what: str) -> int:
        size = ctypes.c_uint32()
        self.check(self.call(view, _IVectorView.get_Size, (_P_UINT32,), ctypes.byref(size)), f"{what}.Size")
        return size.value

    def vector_at(self, view: int, index: int, what: str) -> int:
        return self.out_ptr(view, _IVectorView.GetAt, f"{what}.GetAt", (ctypes.c_uint32,), index)


# --------------------------------------------------------------------------------------------------------------------
# Önbellek (yalnızca düz değerler)
# --------------------------------------------------------------------------------------------------------------------

_cache_lock = threading.Lock()
_api_obj: _WinRT | None = None
_probe: tuple[bool, int] | None = None  # (destekleniyor mu, MaxImageDimension)


def _reset_cache() -> None:
    """Testler için: platform/yükleme sonucunu unut."""
    global _api_obj, _probe
    with _cache_lock:
        _api_obj = None
        _probe = None


def _api() -> _WinRT:
    global _api_obj
    with _cache_lock:
        if _api_obj is None:
            _api_obj = _WinRT()
        return _api_obj


class _Apartment:
    """`with _Apartment(api):` — RoInitialize(MTA) ... RoUninitialize (yalnızca biz başlattıysak)."""

    def __init__(self, api: _WinRT) -> None:
        self._api = api
        self._owned = False

    def __enter__(self) -> _Apartment:
        self._owned = self._api.initialize()
        return self

    def __exit__(self, *exc) -> None:
        if self._owned:
            self._api.RoUninitialize()


_REGDB_E_CLASSNOTREG = 0x80040154  # sınıf kayıtlı değil: bu sistemde OCR motoru yok (kesin yanıt)


def _probe_engine() -> tuple[bool, int]:
    """(destekleniyor mu, MaxImageDimension). Yalnızca kesin yanıt önbelleğe alınır: başarı, Windows 10+ olmayan
    platform ya da "sınıf kayıtlı değil". Geçici bir hata (ör. RoInitialize o an başarısız) önbelleğe girmez; sonraki
    çağrı yeniden dener, yoksa uygulama açık kaldıkça OCR kapalı kalırdı."""
    global _probe
    with _cache_lock:
        if _probe is not None:
            return _probe
    result = (False, 0)
    definite = False
    try:
        api = _api()
        with _Apartment(api):
            statics = api.factory(_CLS_OCR_ENGINE, _IID_IOcrEngineStatics)
            try:
                value = ctypes.c_uint32()
                api.check(
                    api.call(statics, _IOcrEngineStatics.get_MaxImageDimension, (_P_UINT32,), ctypes.byref(value)),
                    "OcrEngine.MaxImageDimension",
                )
                result = (True, int(value.value) or 10000)
                definite = True
            finally:
                api.release(statics)
    except OSError:  # Windows değil / ctypes.WinDLL yok / Windows 10'dan eski (_WinRT kurucusu): kesin
        result = (False, 0)
        definite = True
    except OcrError as exc:
        result = (False, 0)
        definite = exc.hresult == _REGDB_E_CLASSNOTREG
    except Exception:  # noqa: BLE001 — supported() asla istisna atmaz
        result = (False, 0)
    if definite:
        with _cache_lock:
            _probe = result
    return result


def supported() -> bool:
    """Windows 10+ ve OCR motoru etkinleştirilebiliyor mu (önbellekli, istisna atmaz)."""
    return _probe_engine()[0]


# --------------------------------------------------------------------------------------------------------------------
# Diller
# --------------------------------------------------------------------------------------------------------------------


def _language_tag(api: _WinRT, language: int) -> str:
    return api.get_string(language, _ILanguage.get_LanguageTag, "Language.LanguageTag")


def _list_languages(api: _WinRT, statics: int) -> list[str]:
    view = api.out_ptr(
        statics, _IOcrEngineStatics.get_AvailableRecognizerLanguages, "OcrEngine.AvailableRecognizerLanguages"
    )
    try:
        tags = []
        for index in range(api.vector_size(view, "AvailableRecognizerLanguages")):
            language = api.vector_at(view, index, "AvailableRecognizerLanguages")
            try:
                tags.append(_language_tag(api, language))
            finally:
                api.release(language)
        return [tag for tag in tags if tag]
    finally:
        api.release(view)


def available_languages() -> list[str]:
    """Kurulu OCR dillerinin BCP-47 etiketleri (ör. ["en-US", "tr"]); destek yoksa []. İstisna atmaz."""
    if not supported():
        return []
    try:
        api = _api()
        with _Apartment(api):
            statics = api.factory(_CLS_OCR_ENGINE, _IID_IOcrEngineStatics)
            try:
                return _list_languages(api, statics)
            finally:
                api.release(statics)
    except Exception:  # noqa: BLE001
        return []


def _subtags(tag: str) -> list[str]:
    return [part for part in tag.strip().replace("_", "-").lower().split("-") if part]


def _match_language(preferred: list[str], available: list[str]) -> str | None:
    """Tercih sırası önceliklidir. Her tercih için: önce birebir eşleşme (büyük/küçük harf duyarsız), sonra baştan en
    çok alt etiketi tutan kurulu dil (en az birincil alt etiket: "tr-TR" -> "tr", "en" -> "en-US", "zh-Hant-HK" ->
    "zh-Hant-TW" > "zh-Hans-CN"). Eşitlikte kurulu listedeki ilk dil."""
    parsed = [(tag, _subtags(tag)) for tag in available if tag]
    for pref in preferred or ():
        if not isinstance(pref, str):
            continue
        want = _subtags(pref)
        if not want:
            continue
        for tag, have in parsed:
            if have == want:
                return tag
        best, best_score = None, 0
        for tag, have in parsed:
            score = 0
            for a, b in zip(want, have):
                if a != b:
                    break
                score += 1
            if score > best_score:
                best, best_score = tag, score
        if best is not None:
            return best
    return None


def pick_language(preferred: list[str]) -> str | None:
    """Tercihlerle eşleşen ilk kurulu OCR dili (birebir, sonra birincil alt etiket); yoksa None."""
    return _match_language(list(preferred or ()), available_languages())


# --------------------------------------------------------------------------------------------------------------------
# Motor çağrısı (yalnızca COM)
# --------------------------------------------------------------------------------------------------------------------

_RawWord = tuple  # (text, x, y, w, h) — motorun (ölçeklenmiş) bitmap uzayında
_RawLine = tuple  # (text, [RawWord...])


def _create_language(api: _WinRT, factory: int, tag: str) -> int:
    handle = api.hstring(tag)
    try:
        return api.out_ptr(factory, _ILanguageFactory.CreateLanguage, f"Language({tag})", (ctypes.c_void_p,), handle)
    finally:
        api.delete_hstring(handle)


def _try_engine_for(api: _WinRT, statics: int, lang_factory: int, tag: str) -> int | None:
    """Bu dil için motor; olmazsa (geçersiz etiket, desteklenmeyen dil) None."""
    try:
        language = _create_language(api, lang_factory, tag)
    except OcrError:
        return None
    try:
        return api.out_ptr(
            statics, _IOcrEngineStatics.TryCreateFromLanguage, f"OcrEngine.TryCreateFromLanguage({tag})",
            (ctypes.c_void_p,), language, allow_null=True,
        )
    except OcrError:
        return None
    finally:
        api.release(language)


def _create_engine(api: _WinRT, statics: int, language: str | None) -> tuple[int, str]:
    """İstenen dil (yoksa eşleşen kurulu dil) -> kullanıcı profili dilleri -> ilk kurulu dil. (engine, etiket)."""
    available = _list_languages(api, statics)
    if not available:
        raise OcrError("no_language", "no OCR language is installed")
    lang_factory = api.factory(_CLS_LANGUAGE, _IID_ILanguageFactory)
    try:
        engine = None
        if language:
            tag = _match_language([language], available)
            if tag:
                engine = _try_engine_for(api, statics, lang_factory, tag)
        if not engine:
            engine = api.out_ptr(
                statics, _IOcrEngineStatics.TryCreateFromUserProfileLanguages,
                "OcrEngine.TryCreateFromUserProfileLanguages", allow_null=True,
            )
        if not engine:
            for tag in available:
                engine = _try_engine_for(api, statics, lang_factory, tag)
                if engine:
                    break
        if not engine:
            raise OcrError("no_language", "no OCR engine could be created for the installed languages")
    finally:
        api.release(lang_factory)
    try:
        recognizer = api.out_ptr(engine, _IOcrEngine.get_RecognizerLanguage, "OcrEngine.RecognizerLanguage")
        try:
            tag = _language_tag(api, recognizer)
        finally:
            api.release(recognizer)
    except BaseException:
        api.release(engine)
        raise
    return engine, tag


def _buffer_address(pixels) -> tuple[int, int, object]:
    """(adres, bayt sayısı, canlı tutulacak nesne). bytes ve yazılabilir tamponlar kopyalanmaz; salt okunur diğer
    tamponlar (ör. salt okunur memoryview) bir kez bytes'a kopyalanır."""
    if isinstance(pixels, bytes):
        holder = ctypes.c_char_p(pixels)  # bytes'ın kendi belleğini gösterir
        return ctypes.cast(holder, ctypes.c_void_p).value or 0, len(pixels), (holder, pixels)
    view = memoryview(pixels)
    if view.readonly or not view.c_contiguous:
        return _buffer_address(view.tobytes())
    array = (ctypes.c_char * view.nbytes).from_buffer(view.cast("B") if view.format != "B" else view)
    return ctypes.addressof(array), view.nbytes, (array, view)


def _create_bitmap(api: _WinRT, pixels, width: int, height: int, pixel_format: int) -> int:
    """Piksellerden SoftwareBitmap (alfa kipi Ignore). `pixels`: sıkı satırlı Gray8 / Bgra8 baytları (bytes ya da
    tampon)."""
    address, size, keepalive = _buffer_address(pixels)
    crypto = api.factory(_CLS_CRYPTO_BUFFER, _IID_ICryptographicBufferStatics)
    try:
        buffer = api.out_ptr(
            crypto, _ICryptographicBufferStatics.CreateFromByteArray, "CryptographicBuffer.CreateFromByteArray",
            (ctypes.c_uint32, ctypes.c_void_p), size, address,
        )
    finally:
        api.release(crypto)
        del keepalive
    try:
        bitmaps = api.factory(_CLS_SOFTWARE_BITMAP, _IID_ISoftwareBitmapStatics)
        try:
            return api.out_ptr(
                bitmaps, _ISoftwareBitmapStatics.CreateCopyWithAlphaFromBuffer, "SoftwareBitmap.CreateCopyFromBuffer",
                (ctypes.c_void_p, ctypes.c_int, ctypes.c_int32, ctypes.c_int32, ctypes.c_int),
                buffer, pixel_format, width, height, _ALPHA_IGNORE,
            )
        finally:
            api.release(bitmaps)
    finally:
        api.release(buffer)


def _async_status(api: _WinRT, info: int) -> int:
    status = ctypes.c_int()
    hr = api.call(info, _IAsyncInfo.get_Status, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(status))
    api.check(hr, "IAsyncInfo.Status")
    return status.value


def _cancel_and_close(api: _WinRT, info: int) -> None:
    """Cancel + işlemin bitmesini kısa süre bekle + Close. Hata yutulur (temizlik yolu)."""
    try:
        api.call(info, _IAsyncInfo.Cancel, ())
        end = time.monotonic() + _CANCEL_GRACE
        while _async_status(api, info) == _ASYNC_STARTED and time.monotonic() < end:
            time.sleep(_POLL_MAX)
        if _async_status(api, info) != _ASYNC_STARTED:
            api.call(info, _IAsyncInfo.Close, ())
    except Exception:  # noqa: BLE001
        pass


def _wait(api: _WinRT, operation: int, cancel: threading.Event | None, deadline: float | None) -> int:
    """IAsyncOperation<OcrResult>'ı yoklayarak bekler; OcrResult işaretçisini (sahipliğiyle) döndürür."""
    info = api.query(operation, _IID_IAsyncInfo, "IAsyncInfo")
    closed = False
    try:
        interval = _POLL_FIRST
        while True:
            if cancel is not None and cancel.is_set():
                _cancel_and_close(api, info)
                closed = True
                raise OcrError("cancelled", "OCR was cancelled")
            status = _async_status(api, info)
            if status == _ASYNC_COMPLETED:
                break
            if status == _ASYNC_ERROR:
                code = ctypes.c_long()
                api.call(info, _IAsyncInfo.get_ErrorCode, (ctypes.POINTER(ctypes.c_long),), ctypes.byref(code))
                raise OcrError("failed", f"OcrEngine.RecognizeAsync failed: HRESULT {_hex(code.value)}")
            if status == _ASYNC_CANCELED:
                raise OcrError("cancelled", "OCR was cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                _cancel_and_close(api, info)
                closed = True
                raise OcrError("timeout", "OCR timed out")
            if cancel is not None:
                cancel.wait(interval)
            else:
                time.sleep(interval)
            interval = min(_POLL_MAX, interval * 1.5)
        return api.out_ptr(operation, _IAsyncOperation.GetResults, "RecognizeAsync.GetResults")
    finally:
        if not closed:
            try:
                api.call(info, _IAsyncInfo.Close, ())
            except Exception:  # noqa: BLE001
                pass
        api.release(info)


def _read_words(api: _WinRT, line: int) -> list[_RawWord]:
    view = api.out_ptr(line, _IOcrLine.get_Words, "OcrLine.Words")
    try:
        words = []
        for index in range(api.vector_size(view, "OcrLine.Words")):
            word = api.vector_at(view, index, "OcrLine.Words")
            try:
                rect = _Rect()
                hr = api.call(word, _IOcrWord.get_BoundingRect, (ctypes.POINTER(_Rect),), ctypes.byref(rect))
                api.check(hr, "OcrWord.BoundingRect")
                text = api.get_string(word, _IOcrWord.get_Text, "OcrWord.Text")
                words.append((text, rect.X, rect.Y, rect.Width, rect.Height))
            finally:
                api.release(word)
        return words
    finally:
        api.release(view)


def _read_result(api: _WinRT, result: int) -> tuple[list[_RawLine], float | None]:
    angle = None
    reference = api.out_ptr(result, _IOcrResult.get_TextAngle, "OcrResult.TextAngle", allow_null=True)
    if reference:
        try:
            value = ctypes.c_double()
            hr = api.call(reference, _IReference.get_Value, (ctypes.POINTER(ctypes.c_double),), ctypes.byref(value))
            if hr >= 0:
                angle = float(value.value)
        finally:
            api.release(reference)
    view = api.out_ptr(result, _IOcrResult.get_Lines, "OcrResult.Lines")
    try:
        lines = []
        for index in range(api.vector_size(view, "OcrResult.Lines")):
            line = api.vector_at(view, index, "OcrResult.Lines")
            try:
                lines.append((api.get_string(line, _IOcrLine.get_Text, "OcrLine.Text"), _read_words(api, line)))
            finally:
                api.release(line)
        return lines, angle
    finally:
        api.release(view)


def _run_engine(
    pixels: bytes, width: int, height: int, pixel_format: int, language: str | None,
    cancel: threading.Event | None, deadline: float | None,
) -> tuple[list[_RawLine], str, float | None]:
    api = _api()
    with _Apartment(api):
        statics = api.factory(_CLS_OCR_ENGINE, _IID_IOcrEngineStatics)
        engine = bitmap = operation = result = None
        try:
            engine, tag = _create_engine(api, statics, language)
            bitmap = _create_bitmap(api, pixels, width, height, pixel_format)
            if cancel is not None and cancel.is_set():
                raise OcrError("cancelled", "OCR was cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise OcrError("timeout", "OCR timed out")
            operation = api.out_ptr(
                engine, _IOcrEngine.RecognizeAsync, "OcrEngine.RecognizeAsync", (ctypes.c_void_p,), bitmap
            )
            result = _wait(api, operation, cancel, deadline)
            lines, angle = _read_result(api, result)
            return lines, tag, angle
        finally:
            for ptr in (result, operation, bitmap, engine, statics):
                api.release(ptr)


# --------------------------------------------------------------------------------------------------------------------
# Piksel hazırlığı (Pillow, tembel içe aktarma)
# --------------------------------------------------------------------------------------------------------------------


def _pil():
    from PIL import Image, ImageChops

    return Image, ImageChops


def _target_size(width: int, height: int, max_dim: int) -> tuple[int, int]:
    """Motora verilecek (ölçeklenmiş) boyut. Küçültme: uzun kenar max_dim'i ya da piksel sayısı MAX_PIXELS'i aşarsa
    orantılı. Büyütme: uzun kenar UPSCALE_BELOW'dan küçükse UPSCALE_FACTOR kat."""
    long_edge = max(width, height)
    factor = 1.0
    if long_edge > max_dim:
        factor = max_dim / long_edge
    if MAX_PIXELS and width * height * factor * factor > MAX_PIXELS:
        factor = min(factor, math.sqrt(MAX_PIXELS / (width * height)))
    if factor < 1.0:
        return (max(1, min(max_dim, int(width * factor))), max(1, min(max_dim, int(height * factor))))
    up = UPSCALE_FACTOR
    if (
        long_edge < UPSCALE_BELOW
        and up > 1
        and long_edge * up <= max_dim
        and (not MAX_PIXELS or width * height * up * up <= MAX_PIXELS)
    ):
        return (width * up, height * up)
    return (width, height)


def _resize_pad(img, size: tuple[int, int]):
    """`img`'yi `size`'a getirir (küçültme BOX = alan ortalaması, büyütme LANCZOS). Kısa kenar MIN_EDGE'in altında
    kalırsa alt/sağ beyazla doldurulur (dikdörtgenler etkilenmez: dolgu kaynak görüntünün dışında kalır)."""
    Image, _ImageChops = _pil()
    work = img
    if size != img.size:
        shrinking = size[0] * size[1] < img.width * img.height
        work = img.resize(size, Image.Resampling.BOX if shrinking else Image.Resampling.LANCZOS)
    if work.width < MIN_EDGE or work.height < MIN_EDGE:
        white = 255 if work.mode == "L" else (255, 255, 255)
        padded = Image.new(work.mode, (max(work.width, MIN_EDGE), max(work.height, MIN_EDGE)), white)
        padded.paste(work, (0, 0))
        work = padded
    return work


def _white_under(rgb, alpha):
    """Önceden çarpılmış renk + (255 - A): beyaz zemine oturtma (kanal sırasından bağımsız)."""
    Image, ImageChops = _pil()
    inverse = ImageChops.invert(alpha)
    return ImageChops.add(rgb, Image.merge("RGB", (inverse, inverse, inverse)))


def _bgra_pixels(data, width: int, height: int, stride: int, max_dim: int):
    """BGRA tampon -> (motor pikselleri, biçim, bitmap_w, bitmap_h, ölçekli_w, ölçekli_h); bitmap = ölçekli + dolgu.

    Tampon Pillow'a "RGBA" olarak kopyasız eşlenir: kanallar B,G,R,A sırasında kalır (alfa her iki sırada da 4. bayt);
    küçültme/büyütme/beyaz zemin kanal sırasından bağımsızdır ve sonuç "RGBX" ile paketlenince yine B,G,R,X olur.
    Opak, ölçek gerektirmeyen ve satır dolgusuz tampon motora hiç kopyalanmadan verilir."""
    Image, _ImageChops = _pil()
    view = memoryview(data)
    if view.ndim != 1 or view.format not in ("B", "b", "c"):
        view = view.cast("B")
    need = stride * height
    if view.nbytes < stride * (height - 1) + width * 4:
        raise ValueError(f"pixel buffer too short: {view.nbytes} bytes for {width}x{height}, stride {stride}")
    if view.nbytes < need:  # son satırın dolgusu eksik: Pillow tam stride*height ister
        view = memoryview(view.tobytes() + bytes(need - view.nbytes))
    mapped = Image.frombuffer("RGBA", (width, height), view, "raw", "RGBA", stride, 1)
    opaque = mapped.getchannel("A").getextrema()[0] == 255
    size = _target_size(width, height, max_dim)
    if opaque and size == (width, height) and stride == width * 4:
        tight = width * height * 4
        if isinstance(data, bytes) and len(data) == tight:
            return data, _PIXEL_BGRA8, width, height, width, height
        return view[:tight], _PIXEL_BGRA8, width, height, width, height
    img = mapped.convert("RGB")  # (B, G, R) — bkz. yukarı
    if not opaque:
        img = _white_under(img, mapped.getchannel("A"))
    del mapped
    work = _resize_pad(img, size)
    del img
    return work.tobytes("raw", "RGBX"), _PIXEL_BGRA8, work.width, work.height, size[0], size[1]


def _prepare_pil(img):
    """Her PIL kipini motorun alacağı biçime çevirir: tek kanallı -> "L", diğerleri -> opak "RGB". Saydamlık beyaz
    zemine oturtulur; 16/32 bit tamsayı ve float görüntülerin aralığı 0-255'e gerilir. Verilen görüntü değiştirilmez."""
    Image, _ImageChops = _pil()
    img.load()
    mode = img.mode
    if mode in ("L", "RGB"):
        return img
    if mode == "1":
        return img.convert("L")
    if mode in ("I", "F") or mode.startswith("I;"):
        work = img if mode in ("I", "F") else img.convert("I")
        low, high = work.getextrema()
        if high > low:
            scale = 255.0 / (high - low)
            work = work.point(lambda v: (v - low) * scale)
        return work.convert("L")
    if mode in ("RGBA", "RGBa", "LA", "La", "PA") or "transparency" in img.info:
        try:
            rgba = img.convert("RGBA")
        except (ValueError, OSError):  # ör. "La": önce düz alfalı karşılığına
            rgba = img.convert(mode.upper()).convert("RGBA")
        if rgba.getchannel("A").getextrema()[0] < 255:
            rgba = Image.alpha_composite(Image.new("RGBA", rgba.size, (255, 255, 255, 255)), rgba)
        return rgba.convert("L" if mode in ("LA", "La") else "RGB")
    try:
        return img.convert("RGB")
    except (ValueError, OSError):
        return img.convert("RGBA").convert("RGB")


def _pil_pixels(img, max_dim: int):
    """PIL görüntüsü -> `_bgra_pixels` ile aynı demet. "L" Gray8, "RGB" Bgra8 olarak gider."""
    prepared = _prepare_pil(img)
    size = _target_size(prepared.width, prepared.height, max_dim)
    work = _resize_pad(prepared, size)
    del prepared
    if work.mode == "L":
        return work.tobytes(), _PIXEL_GRAY8, work.width, work.height, size[0], size[1]
    return work.tobytes("raw", "BGRX"), _PIXEL_BGRA8, work.width, work.height, size[0], size[1]


def _clamp_rect(x: float, y: float, w: float, h: float, width: int, height: int) -> tuple[float, float, float, float]:
    x0 = min(max(x, 0.0), float(width))
    y0 = min(max(y, 0.0), float(height))
    x1 = min(max(x + w, 0.0), float(width))
    y1 = min(max(y + h, 0.0), float(height))
    return (x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))


def _union(rects: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    if not rects:
        return (0.0, 0.0, 0.0, 0.0)
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    y1 = max(r[1] + r[3] for r in rects)
    return (x0, y0, x1 - x0, y1 - y0)


# --- İkinci okumanın birleştirilmesi ve dikey çizgi düzeltmesi (saf işlevler) ------------------------------------------


def _area(r: tuple[float, float, float, float]) -> float:
    return max(0.0, r[2]) * max(0.0, r[3])


def _same_place(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """İki dikdörtgen aynı yazıyı mı kaplıyor: kesişim, küçüğünün alanının %30'undan fazla."""
    smaller = min(_area(a), _area(b))
    if smaller <= 0:
        return False
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w > 0 and h > 0 and w * h / smaller > 0.3


_RUN = re.compile(r"[^\W_]{2,}|\d[.,:]\d")


def _worth_adding(text: str) -> bool:
    """İkinci okumadan gelen satır kırıntı değil mi: yan yana en az iki harf/rakam ya da "0.1" gibi bir sayı içerir
    (ör. "%0.ı" gibi bir simgeden okunmuş tek tek işaretler eklenmez)."""
    return bool(_RUN.search(text))


def _merge_lines(primary: list[OcrLine], extra: list[OcrLine]) -> list[OcrLine]:
    """`primary`'nin hiçbir satırını değiştirmeden, `extra`'nın ilk okumanın boş bıraktığı yerlerdeki satırlarını ekler.
    Eklenen satır kendi sütununda hemen altındaki satırın önüne (yoksa üstündekinin arkasına, o da yoksa sona) girer:
    motorun sütun sırası korunur ("Hızlı" + "Paylaşım" gibi iki satırlı bir etiket birlikte kalır)."""
    out = list(primary)
    added: list[OcrLine] = []
    for line in extra:
        if not _worth_adding(line.text) or any(_same_place(line.rect, other.rect) for other in primary + added):
            continue
        added.append(line)
    for line in added:
        x, y, w, _h = line.rect
        best = None
        for index, other in enumerate(out):
            overlap = min(x + w, other.rect[0] + other.rect[2]) - max(x, other.rect[0])
            if overlap <= 0.3 * min(w, other.rect[2]):
                continue
            dy = other.rect[1] - y
            key = (0 if dy > 0 else 1, abs(dy))
            if best is None or key < best[0]:
                best = (key, index if dy > 0 else index + 1)
        out.insert(best[1] if best else len(out), line)
    return out


def _fix_bars(line: OcrLine) -> OcrLine:
    """Motorun "I" okuduğu dikey ayraçları "|" yapar: tek başına "I" sözcüğü, harf/rakam içeren öbür sözcüklerin taban
    çizgisinin (alt kenarlarının en yukarısı) en az BAR_BELOW büyük harf boyu altına iner ve en az BAR_HEIGHT büyük harf
    boyu uzunsa. Büyük harf boyu: taban çizgisinden büyük harf, rakam ya da üst uzantılı küçük harf içeren sözcüklerin
    en üst kenarına; böyle sözcük yoksa dokunulmaz. En uzun sözcüğün %40'ından kısa sözcükler (yanlış okunmuş "~" gibi)
    hesaba katılmaz. Gerçek "I" (İngilizce zamir, Roma rakamı) büyük harf boyundadır."""
    words = line.words
    if len(words) < 2 or not any(word.text == "I" for word in words):
        return line
    tokens = line.text.split(" ")
    if len(tokens) != len(words):
        return line
    changed = False
    new_words = list(words)
    for i, word in enumerate(words):
        if word.text != "I":
            continue
        others = [
            o for j, o in enumerate(words)
            if j != i and o.text != "I" and o.rect[3] > 0 and any(ch.isalnum() for ch in o.text)
        ]
        if not others:
            continue
        tallest = max(o.rect[3] for o in others)
        others = [o for o in others if o.rect[3] >= 0.4 * tallest]  # kısa yanlış okumalar ("~" -> "N'") ölçü olmaz
        refs = [o for o in others if any(ch.isupper() or ch.isdigit() or ch in _ASCENDERS for ch in o.text)]
        if not refs:
            continue
        baseline = min(o.rect[1] + o.rect[3] for o in others)
        cap = baseline - min(o.rect[1] for o in refs)
        if cap <= 0:
            continue
        below = (word.rect[1] + word.rect[3] - baseline) / cap
        if below >= BAR_BELOW and word.rect[3] / cap >= BAR_HEIGHT:
            new_words[i] = OcrWord("|", word.rect)
            tokens[i] = "|"
            changed = True
    if not changed:
        return line
    return OcrLine(" ".join(tokens), line.rect, tuple(new_words))


def _contrast_gray(pixels, pixel_format: int, width: int, height: int) -> bytes:
    """Motora verilen (ölçekli) piksellerin karşıtlığı gerilmiş gri tonu (Gray8, aynı boyut): ikinci okuma için."""
    Image, _ImageChops = _pil()
    from PIL import ImageOps

    if pixel_format == _PIXEL_GRAY8:
        gray = Image.frombytes("L", (width, height), bytes(pixels))
    else:
        gray = Image.frombytes("RGB", (width, height), bytes(pixels), "raw", "BGRX").convert("L")
    return ImageOps.autocontrast(gray, cutoff=1).tobytes()


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise OcrError("cancelled", "OCR was cancelled")


def _recognize(width: int, height: int, prepare, language: str | None, cancel, timeout: float | None) -> OcrResult:
    """Ortak akış. `prepare(max_dim)` -> (piksel, biçim, bitmap_w, bitmap_h, ölçekli_w, ölçekli_h)."""
    deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    ok, max_dim = _probe_engine()
    if not ok:
        raise OcrError("unsupported", "Windows OCR is not available")
    if width < MIN_EDGE or height < MIN_EDGE:
        raise OcrError("too_small", f"image is too small for OCR: {width}x{height} (minimum edge {MIN_EDGE} px)")
    _check_cancel(cancel)
    pixels, pixel_format, bitmap_w, bitmap_h, scaled_w, scaled_h = prepare(max_dim)
    _check_cancel(cancel)
    started = time.monotonic()
    raw_lines, tag, angle = _run_engine(pixels, bitmap_w, bitmap_h, pixel_format, language, cancel, deadline)
    sx = width / scaled_w
    sy = height / scaled_h

    def to_lines(raw) -> list[OcrLine]:
        out = []
        for line_text, raw_words in raw:
            words = tuple(
                OcrWord(text, _clamp_rect(x * sx, y * sy, w * sx, h * sy, width, height))
                for text, x, y, w, h in raw_words
            )
            out.append(OcrLine(line_text, _union([word.rect for word in words]), words))
        return out

    lines = to_lines(raw_lines)
    if EXTRA_PASS_SECONDS and time.monotonic() - started <= EXTRA_PASS_SECONDS:
        _check_cancel(cancel)
        try:
            gray = _contrast_gray(pixels, pixel_format, bitmap_w, bitmap_h)
            del pixels
            extra, _tag, _angle = _run_engine(gray, bitmap_w, bitmap_h, _PIXEL_GRAY8, tag, cancel, deadline)
            lines = _merge_lines(lines, to_lines(extra))
        except Exception:
            # süre doldu, bellek yetmedi ya da ikinci okuma başarısız: ilk okuma geçerli. Yalnızca kullanıcı iptal ettiyse
            # iptal (motor kendi işlemini "iptal edildi" diye bitirse de ilk okuma kalır).
            _check_cancel(cancel)
    lines = [_fix_bars(line) for line in lines]
    return OcrResult("\n".join(line.text for line in lines), tuple(lines), tag, angle)


# --------------------------------------------------------------------------------------------------------------------
# Genel giriş noktaları
# --------------------------------------------------------------------------------------------------------------------


def recognize_bgra(
    data: bytes | memoryview,
    width: int,
    height: int,
    stride: int | None = None,
    language: str | None = None,
    cancel: threading.Event | None = None,
    timeout: float = 30.0,
) -> OcrResult:
    """B,G,R,A bayt sıralı piksellerde (QImage ARGB32[_Premultiplied] / RGB32 `constBits()`) yazı tanır.

    `stride`: satır başına bayt (varsayılan width*4; daha büyük olabilir). `language`: BCP-47 etiketi; None ya da kurulu
    olmayan bir dil kullanıcı profili dillerine, o da olmazsa ilk kurulu dile düşer ("tr-TR" gibi bölgeli etiket kurulu
    "tr"ye eşlenir). Dikdörtgenler kaynak piksellerdedir. Saydam pikseller beyaz zemine oturtulur.
    Hatalar: OcrError (code: unsupported / no_language / too_small / cancelled / timeout / failed). stride < width*4 ya
    da kısa tampon ValueError'dır (programlama hatası)."""
    width, height = int(width), int(height)
    stride = width * 4 if stride is None else int(stride)
    if stride < width * 4 and width >= MIN_EDGE and height >= MIN_EDGE:
        raise ValueError(f"stride {stride} is smaller than width*4 ({width * 4})")
    return _recognize(
        width, height, lambda max_dim: _bgra_pixels(data, width, height, stride, max_dim), language, cancel, timeout
    )


def recognize_pil(
    img, language: str | None = None, cancel: threading.Event | None = None, timeout: float = 30.0
) -> OcrResult:
    """PIL görüntüsünde (her kip) yazı tanır; ayrıntılar için `recognize_bgra`. Verilen görüntü değiştirilmez."""
    width, height = img.size
    return _recognize(width, height, lambda max_dim: _pil_pixels(img, max_dim), language, cancel, timeout)
