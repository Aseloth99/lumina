"""Test koruması: hiçbir test kullanıcının GERÇEK kayıt defterine yazamaz.

Lumina ayarlarını kayıt defterinde tutar (HKCU\\Software\\Lumina\\LuminaViewer) ve "Birlikte Aç" kaydını HKCU\\Software\\Classes
altına yazar. Bir test ayarları geçici INI'ye yönlendirmeyi unutursa kullanıcının gerçek ayarları (pencere konumu, renk,
dil…) bozulurdu. Her test dosyası bu modülü içe aktarır (`import _guard`); içe aktarılınca:

* `QSettings`'in yazan yöntemleri (setValue / remove / clear) sarılır: nesne Windows'ta yerel biçimdeyse (= kayıt defteri)
  `AssertionError` yükselir. Testler `QSettings.setDefaultFormat(IniFormat)` + `setPath(...)` ile geçici klasöre yazar.
* `winreg`'in yazan çağrıları (CreateKey*, DeleteKey*, yazma erişimli OpenKey*) sarılır: yol sahte test ağacında
  (`LuminaRegTest_`) değilse `AssertionError` yükselir. Okumalar serbesttir.

Ayrıca çevrim dışı (offscreen) Qt'ye gerçek yazı tipi klasörünü verir (yoksa her harf 12 px'lik kutu ölçülür).
"""

from __future__ import annotations

import os
import sys

if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ALLOWED_REGISTRY_MARKER = "LuminaRegTest_"  # tests/test_registry.py'nin sahte alt ağacı
violations: list[str] = []


def _fail(what: str) -> None:
    violations.append(what)
    raise AssertionError(f"Test gerçek kayıt defterine yazmaya çalıştı: {what} (ayarları geçici INI'ye yönlendirin)")


# ------------------------------------------------------------------------------------------------ QSettings
def _install_qsettings_guard() -> bool:
    try:
        from PyQt6.QtCore import QSettings
    except ImportError:
        return False
    if getattr(QSettings, "_lumina_guarded", False):
        return True

    def is_registry(settings) -> bool:
        return sys.platform == "win32" and settings.format() == QSettings.Format.NativeFormat

    def wrap(name: str) -> None:
        original = getattr(QSettings, name)

        def guarded(self, *args, **kwargs):
            if is_registry(self):
                _fail(f"QSettings.{name}({', '.join(repr(a) for a in args[:1])}) [{self.organizationName()}/{self.applicationName()}]")
            return original(self, *args, **kwargs)

        guarded.__name__ = name
        setattr(QSettings, name, guarded)

    for method in ("setValue", "remove", "clear"):
        wrap(method)
    QSettings._lumina_guarded = True
    return True


# ------------------------------------------------------------------------------------------------ winreg
_WRITE_ACCESS = 0x0002 | 0x0004 | 0x00010000 | 0x00040000 | 0x00080000  # SET_VALUE, CREATE_SUB_KEY, DELETE, WRITE_DAC, WRITE_OWNER


def _install_winreg_guard() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    if getattr(winreg, "_lumina_guarded", False):
        return True

    def vetted(key, sub_key) -> bool:
        """Yalnızca sahte test ağacı. Alt anahtar tutamacı (PyHKEY) üzerinden yapılan çağrı, o tutamaç yazma erişimiyle
        açılırken zaten denetlenmiştir."""
        if not isinstance(key, int):
            return True
        return ALLOWED_REGISTRY_MARKER in str(sub_key or "")

    def wrap_path(name: str) -> None:
        original = getattr(winreg, name, None)
        if original is None:
            return

        def guarded(key, sub_key, *args, **kwargs):
            if not vetted(key, sub_key):
                _fail(f"winreg.{name}({sub_key!r})")
            return original(key, sub_key, *args, **kwargs)

        guarded.__name__ = name
        setattr(winreg, name, guarded)

    def wrap_open(name: str) -> None:
        original = getattr(winreg, name)

        def guarded(key, sub_key, reserved=0, access=winreg.KEY_READ):
            if access & _WRITE_ACCESS and not vetted(key, sub_key):
                _fail(f"winreg.{name}({sub_key!r}, yazma erişimi)")
            return original(key, sub_key, reserved, access)

        guarded.__name__ = name
        setattr(winreg, name, guarded)

    for fn in ("CreateKey", "CreateKeyEx", "DeleteKey", "DeleteKeyEx"):
        wrap_path(fn)
    for fn in ("OpenKey", "OpenKeyEx"):
        wrap_open(fn)
    winreg._lumina_guarded = True
    return True


QSETTINGS_GUARDED = _install_qsettings_guard()
WINREG_GUARDED = _install_winreg_guard()
