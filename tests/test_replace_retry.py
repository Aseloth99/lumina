"""Düzenlenen dosyanın yerine yazılması (app/core/image_edit.replace_with_retry).

Hata (yeniden üretildi; 40 koşuda 1): "Döndürmeyi Kaydet" ara sıra "Döndürme kaydedilemedi" diyordu. Windows, o an
başka bir okuyucunun (Lumina'nın kendi klasör taraması / küçük resim / EXIF okuması, antivirüs) açık tuttuğu dosyanın
yerine yazmayı reddeder; okuma milisaniyeler sürer. Yerine yazma kısa aralıklarla yeniden denenir.

Çalıştırma (proje kökünden):  python -m unittest tests.test_replace_retry -v
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from app.core import image_edit  # noqa: E402

_REAL_SLEEP = time.sleep  # setUp `time.sleep`'i susturur (image_edit.time, time modülünün kendisidir)


class ReplaceWithRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)
        patcher = mock.patch.object(image_edit.time, "sleep", lambda _s: None)  # testler beklemesin
        patcher.start()
        self.addCleanup(patcher.stop)

    def _flaky_replace(self, failures: int, error: type[BaseException] = PermissionError):
        real = os.replace
        calls = {"n": 0}

        def fake(src, dst):
            calls["n"] += 1
            if calls["n"] <= failures:
                raise error(13, "kilitli")
            return real(src, dst)

        return fake, calls

    def test_succeeds_once_the_reader_lets_go(self) -> None:
        dst = self.dir / "foto.jpg"
        dst.write_bytes(b"eski")
        fake, calls = self._flaky_replace(3)
        with mock.patch.object(image_edit.os, "replace", fake):
            image_edit._atomic_write(dst, b"yeni")
        self.assertEqual(dst.read_bytes(), b"yeni")
        self.assertEqual(calls["n"], 4, "üç reddin ardından dördüncü deneme")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["foto.jpg"], "geçici dosya kalmaz")

    def test_gives_up_after_the_last_retry_and_cleans_up(self) -> None:
        dst = self.dir / "foto.jpg"
        dst.write_bytes(b"eski")
        fake, calls = self._flaky_replace(10_000)
        with mock.patch.object(image_edit.os, "replace", fake):
            with self.assertRaises(PermissionError):
                image_edit._atomic_write(dst, b"yeni")
        self.assertEqual(calls["n"], image_edit.REPLACE_RETRIES)
        self.assertEqual(dst.read_bytes(), b"eski", "özgün dosya bozulmaz")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["foto.jpg"], "geçici dosya kalmaz")

    def test_other_errors_are_not_retried(self) -> None:
        dst = self.dir / "foto.jpg"
        fake, calls = self._flaky_replace(10_000, error=FileNotFoundError)
        with mock.patch.object(image_edit.os, "replace", fake):
            with self.assertRaises(FileNotFoundError):
                image_edit.replace_with_retry(self.dir / "yok.tmp", dst)
        self.assertEqual(calls["n"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows dosya kilidi")
    def test_real_lock_on_windows_is_waited_out(self) -> None:
        """Gerçek kilit: hedef paylaşımsız açıkken yerine yazma reddedilir; okuyucu bırakınca yazma tamamlanır."""
        import threading

        dst = self.dir / "foto.jpg"
        dst.write_bytes(b"eski")
        holder = open(dst, "rb")  # noqa: SIM115 — bilerek açık tutulur (Python: silme paylaşımı yok)
        self.addCleanup(holder.close)
        releaser = threading.Timer(0.25, holder.close)
        releaser.start()
        self.addCleanup(releaser.join)
        with mock.patch.object(image_edit.time, "sleep", _REAL_SLEEP):
            image_edit._atomic_write(dst, b"yeni")
        self.assertEqual(dst.read_bytes(), b"yeni")


if __name__ == "__main__":
    unittest.main()
