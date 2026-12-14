"""Kapatılan pencerenin bekleyen alt çubuk zamanlayıcısı süreci çökertmez (Aralık 2026, açık kopyada 0xC0000409).

Alt çubuk, düğmelerinin görünürlüğü değişince yeniden sığdırmayı 0 ms'lik bir zamanlayıcıyla ister. Zamanlayıcı
`relayout_requested.emit`'e bağlıyken: pencere kapatılıp deleteLater ile silinmeyi beklerken çöp toplayıcı Python
sarmalayıcılarını silebiliyor (C++ parçaları yaşıyor), bekleyen zamanlayıcı sonra silinmiş nesne üzerinden
yayınlıyordu. PyQt bunu "does not have a signal" AttributeError'ı ile qFatal'a çeviriyor (0xC0000409), bellek yeniden
kullanılmışsa erişim ihlali oluyordu. Hangi testten sonra çökeceği bellek düzenine bağlıydı (sentetik örnek fotoğrafla
`test_startup_overlap` 6/6 çöküyor, gerçek fotoğrafla geçiyordu); burada durum doğrudan kurulur.

Denetim ayrı, konsolsuz bir süreçte yapılır (çökme test sürecini düşürmesin): pencere sentetik örnek fotoğrafla açılır,
kapatılır, zamanlayıcı bekler hâle getirilir, sarmalayıcılar toplanır, sonra olaylar işlenir.
"""

from __future__ import annotations

import gc
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard, _synthetic)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
from _synthetic import sample_jpg  # noqa: E402

sys.path.insert(0, str(ROOT))

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHILD_ARG = "--closed-window-child"
READY = "collected=1 cpp_alive=1 pending=1"
_STATE = {"destroyed": False}


def _mark_destroyed(*_args) -> None:
    _STATE["destroyed"] = True


def _pump(cond, timeout: float = 8.0) -> bool:
    from PyQt6.QtCore import QCoreApplication

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    QCoreApplication.processEvents()
    return cond()


def _open_and_close(photo: pathlib.Path):
    """Fotoğraflı pencere: aç, göster, kapat (deleteLater bekliyor), yeniden sığdırmayı beklet. Sarmalayıcıya hiçbir
    Python başvurusu bırakılmaz; yalnızca zayıf başvuru ve zamanlayıcının C++ adresi döner."""
    from PyQt6 import sip

    from app.ui import main_window as mw

    win = mw.MainWindow(str(photo))
    win.show()
    if not _pump(lambda: not win.canvas.pixmap_item.pixmap().isNull()):
        raise AssertionError("fotoğraf yüklenmedi")
    _pump(lambda: False, 0.3)  # açılış zamanlayıcıları dursun
    win.destroyed.connect(_mark_destroyed)
    dock = win.bottom_dock
    win.close()
    win.deleteLater()
    # Kapalı pencerenin kodu hâlâ çalışabilir (ör. gecikmeli açılış işleri): görünürlük isteği yeniden sığdırmayı ister.
    dock.set_wanted(win.btn_strip, True)
    timer_ptr = sip.unwrapinstance(dock._relayout_timer)
    return weakref.ref(dock), timer_ptr


def _child() -> int:
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent, QSettings, QTimer
    from PyQt6.QtWidgets import QApplication

    ini = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, ini.name)
    app = QApplication.instance() or QApplication([])
    photo = pathlib.Path(folder.name) / "photo.jpg"
    shutil.copy(sample_jpg(), photo)

    ref, timer_ptr = _open_and_close(photo)
    gc.collect()
    collected = ref() is None
    alive = not _STATE["destroyed"]
    pending = alive and sip.wrapinstance(timer_ptr, QTimer).isActive()
    print(f"collected={int(collected)} cpp_alive={int(alive)} pending={int(pending)}", flush=True)
    _pump(lambda: False, 0.3)  # bekleyen zamanlayıcı burada çalışır
    print("survived", flush=True)

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    QCoreApplication.processEvents()
    del app
    ini.cleanup()
    folder.cleanup()
    return 0


class ClosedWindowDockTimerTest(unittest.TestCase):
    def test_pending_relayout_after_the_wrappers_are_collected_does_not_crash(self) -> None:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(pathlib.Path(__file__).resolve()), CHILD_ARG],
            cwd=str(ROOT / "tests"), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, creationflags=NO_WINDOW,
        )
        out = proc.stdout + proc.stderr
        if proc.returncode == 0 and READY not in out:
            self.skipTest("bu PyQt sürümünde sarmalayıcılar C++ parçalarından önce toplanmıyor: " + out[-500:])
        self.assertNotIn("does not have a signal", out, "zamanlayıcı silinmiş Python nesnesi üzerinden yayınladı")
        self.assertEqual(proc.returncode, 0, f"alt süreç çöktü: 0x{proc.returncode & 0xFFFFFFFF:08X}\n{out[-3000:]}")
        self.assertIn(READY, out, "durum kurulamadı")
        self.assertIn("survived", out)


if __name__ == "__main__":
    if CHILD_ARG in sys.argv:
        sys.exit(_child())
    unittest.main()
