"""Test koruması (`tests/_guard.py`): testler kullanıcının gerçek kayıt defterine YAZAMAZ; her test dosyası korumayı yükler.

Bu dosyadaki denemeler de gerçekten yazmaz: koruma, yazma çağrısı Qt'ye/Windows'a ulaşmadan `AssertionError` yükseltir.
"""

from __future__ import annotations

import os
import pathlib
import re
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import QSettings  # noqa: E402

TESTS = pathlib.Path(__file__).resolve().parent


class GuardTest(unittest.TestCase):
    def test_both_guards_are_installed(self) -> None:
        self.assertTrue(_guard.QSETTINGS_GUARDED)
        self.assertEqual(_guard.WINREG_GUARDED, sys.platform == "win32")

    @unittest.skipUnless(sys.platform == "win32", "kayıt defteri yalnızca Windows'ta")
    def test_a_native_qsettings_write_fails_the_test(self) -> None:
        # Koruma bozulsa bile kullanıcının gerçek ayarlarına dokunulmasın diye sahte bir kuruluş adı
        native = QSettings(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, "LuminaGuardProbe", "Probe")
        before = len(_guard.violations)
        for call in (lambda: native.setValue("guard_probe", 1), lambda: native.remove("guard_probe"), native.clear):
            with self.assertRaises(AssertionError):
                call()
        self.assertEqual(len(_guard.violations), before + 3)
        self.assertIsNone(native.value("guard_probe", None), "hiçbir şey yazılmadı")
        del _guard.violations[before:]

    def test_sandboxed_ini_settings_work_as_usual(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            old_format = QSettings.defaultFormat()
            QSettings.setDefaultFormat(QSettings.Format.IniFormat)
            QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, tmp)
            try:
                from app.core.settings_store import make_settings

                settings = make_settings()
                settings.setValue("guard_probe", "tamam")
                settings.sync()
                self.assertEqual(make_settings().value("guard_probe"), "tamam")
                self.assertTrue(os.path.normcase(settings.fileName()).startswith(os.path.normcase(tmp.replace("\\", "/"))))
                settings.remove("guard_probe")
            finally:
                QSettings.setDefaultFormat(old_format)

    @unittest.skipUnless(sys.platform == "win32", "kayıt defteri yalnızca Windows'ta")
    def test_a_real_registry_write_through_winreg_fails_the_test(self) -> None:
        import winreg

        before = len(_guard.violations)
        calls = (
            # Yollar bilerek var olmayan sahte anahtarlar: koruma bozulsa da gerçek bir kayda dokunulmaz
            lambda: winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe\a"),
            lambda: winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe\b"),
            lambda: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe\c"),
            lambda: winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe", 0, winreg.KEY_SET_VALUE),
            lambda: winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe", 0, winreg.KEY_ALL_ACCESS),
            lambda: winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, r"Software\LuminaGuardProbe", 0, winreg.KEY_WRITE),
        )
        for call in calls:
            with self.assertRaises(AssertionError):
                call()
        self.assertEqual(len(_guard.violations), before + len(calls))
        del _guard.violations[before:]

    @unittest.skipUnless(sys.platform == "win32", "kayıt defteri yalnızca Windows'ta")
    def test_reading_and_the_fake_test_tree_stay_allowed(self) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software") as key:
            self.assertTrue(key)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software", 0, winreg.KEY_READ) as key:
            self.assertTrue(key)
        # Sahte ağaç (tests/test_registry.py kullanır) yazmaya açıktır; burada yalnızca var olmayan anahtarı SİLMEYİ deneriz:
        # koruma geçirir (AssertionError yok), Windows "bulunamadı" der; hiçbir şey yazılmaz.
        with self.assertRaises(OSError):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\{_guard.ALLOWED_REGISTRY_MARKER}guard_yok_{os.getpid()}")

    def test_every_test_file_loads_the_guard_and_real_fonts(self) -> None:
        files = sorted(TESTS.glob("test_*.py"))
        self.assertGreater(len(files), 70)
        for path in files:
            source = path.read_text(encoding="utf-8")
            self.assertRegex(source, r"(?m)^import _guard\b", f"{path.name}: `import _guard` yok")
            if re.search(r'(?m)^os\.environ\.setdefault\("QT_QPA_PLATFORM", "offscreen"\)', source):
                self.assertIn('os.environ.setdefault("QT_QPA_FONTDIR"', source, f"{path.name}: QT_QPA_FONTDIR yok")

    def test_no_test_asks_for_native_settings(self) -> None:
        for path in sorted(TESTS.glob("test_*.py")):
            if path.name == "test_guard.py":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotRegex(source, r"setDefaultFormat\(QSettings\.Format\.NativeFormat\)", path.name)


if __name__ == "__main__":
    unittest.main()
