"""Uygulama günlüğü: LOCALAPPDATA/Lumina/logs/Lumina.log; düzey ve biçim MediaCompressor ile aynı; açılışı ağırlaştırmaz."""

from __future__ import annotations

import logging
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core import applog  # noqa: E402


class AppLogTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(applog.uninstall_app_log)
        applog.uninstall_app_log()
        self.path = pathlib.Path(self._tmp.name) / "logs" / "Lumina.log"
        self.path.parent.mkdir()

    def _lines(self) -> list[str]:
        applog.uninstall_app_log()  # dosyayı kapat
        return self.path.read_text(encoding="utf-8").splitlines()

    def test_the_file_lives_next_to_the_crash_log_under_local_appdata(self) -> None:
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": self._tmp.name}), mock.patch.object(sys, "platform", "win32"):
            path = applog.app_log_path()
        self.assertEqual(path, pathlib.Path(self._tmp.name) / "Lumina" / "logs" / "Lumina.log")

    def test_level_and_format_are_the_same_as_mediacompressor(self) -> None:
        # MediaCompressor src/utils/logger.py: DEBUG, "%(asctime)s - %(levelname)s - %(message)s", "%Y-%m-%d %H:%M:%S"
        self.assertEqual(applog.LOG_LEVEL, logging.DEBUG)
        self.assertEqual(applog.LOG_FORMAT, "%(asctime)s - %(levelname)s - %(message)s")
        self.assertEqual(applog.LOG_DATEFMT, "%Y-%m-%d %H:%M:%S")
        self.assertEqual(applog.LOG_NAME, "Lumina.log")
        self.assertEqual(applog.MAX_LOG_BYTES, 10 * 1024 * 1024)

    def test_module_loggers_of_the_app_write_to_the_file(self) -> None:
        self.assertEqual(applog.install_app_log(self.path), self.path)
        self.assertFalse(self.path.exists(), "ilk kayda dek dosya açılmaz")
        logging.getLogger("app.ui.updates").warning("Sessiz güncelleme indirilemedi: %s", "ağ koptu")
        logging.getLogger("app.core.updater").debug("ayrıntı")
        logging.getLogger("baska.kutuphane").warning("uygulamanın değil")
        lines = self._lines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} - WARNING - Sessiz güncelleme indirilemedi: ağ koptu$")
        self.assertRegex(lines[1], r" - DEBUG - ayrıntı$")

    def test_installing_twice_adds_one_handler(self) -> None:
        applog.install_app_log(self.path)
        applog.install_app_log(self.path)
        logging.getLogger("app.x").info("bir kez")
        self.assertEqual(len(self._lines()), 1)

    def test_a_large_log_is_moved_aside_once_at_startup(self) -> None:
        self.path.write_bytes(b"x" * 64)
        with mock.patch.object(applog, "MAX_LOG_BYTES", 32):
            applog.install_app_log(self.path)
        self.assertEqual(self.path.with_name("Lumina.log.1").read_bytes(), b"x" * 64)
        logging.getLogger("app.x").info("yeni dosya")
        self.assertEqual(len(self._lines()), 1)

    def test_a_log_that_cannot_be_set_up_never_raises(self) -> None:
        with mock.patch.object(applog, "app_log_path", side_effect=OSError("disk")):
            self.assertIsNone(applog.install_app_log())

    def test_the_startup_path_does_not_pull_in_logging_handlers(self) -> None:
        source = (pathlib.Path(applog.__file__)).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"^\s*(import logging\.handlers|from logging\.handlers import)", "soket/pickle içe aktarır")
        self.assertNotIn("RotatingFileHandler(", source)

    def test_background_services_install_the_log_first(self) -> None:
        from app import main as app_main

        order: list[str] = []
        with mock.patch.object(applog, "install_app_log", side_effect=lambda *a: order.append("log")), \
             mock.patch("app.ui.updates.attach_updates", side_effect=lambda app: order.append("updates") or (_ for _ in ()).throw(RuntimeError("dur"))):
            app_main._attach_background_services(object())
        self.assertEqual(order, ["log", "updates"])
        with mock.patch.object(applog, "install_app_log", side_effect=RuntimeError("günlük yok")), \
             mock.patch("app.ui.updates.attach_updates", side_effect=RuntimeError("dur")):
            app_main._attach_background_services(object())  # günlük kurulamazsa da sürer


if __name__ == "__main__":
    unittest.main()
