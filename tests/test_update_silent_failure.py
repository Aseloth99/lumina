"""Sessiz (arka plan) güncelleme başarısız olursa kullanıcı bunu SAKİN biçimde görür (eskiden yalnızca günlüğe yazılırdı):

* sürüm başına bir kez kısa bildirim: "Güncelleme kurulamadı" + "Tekrar Dene" düğmesi (açılır kutu yok);
* başlıktaki ↑ düğmesinin ipucu ve Ayarlar → Hakkında'daki durum satırı ("✕  Güncelleme kurulamadı" + "Tekrar Dene");
* ↑ tıklanınca güncelleme penceresi nedeni satır içi gösterir, birincil düğme "Tekrar Dene" olur;
* çıkışta kurulamayan güncelleme bir sonraki açılışta aynı biçimde bildirilir.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QCoreApplication, QEvent, QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from app.ui.message_box import MessageBox  # noqa: E402

SHA = hashlib.sha256(b"paket").hexdigest()
PENDING = {"version": "9.9.9", "url": "https://macik.com.tr/d.zip", "notes": "n", "mandatory": False, "size": 10,
           "checksum": SHA}


def pump(ms: int = 30) -> None:
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.003)
    QCoreApplication.processEvents()


class _FakeWindow(QWidget):
    """Hizmetin `_sync_windows`'unun bulduğu üst düzey pencere: ne bildirildiğini kaydeder."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple] = []

    def mark_update_available(self, available=True, version="") -> None:
        self.calls.append(("available", bool(available), str(version)))

    def mark_update_failed(self, failed=True) -> None:
        self.calls.append(("failed", bool(failed)))


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._tmp.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        cls._tmp.cleanup()

    def setUp(self) -> None:
        from app.core import update_installer as installer_module
        from app.core.settings_store import make_settings
        from app.resources import locales
        from app.ui import updates

        settings = make_settings()
        for key in ("last_update_check", "declined_update_version", "update_ready", updates.FAILED_KEY, updates.FAIL_TOLD_KEY):
            settings.remove(key)
        for patcher in (
            mock.patch.object(locales, "get_active_language", lambda lang=None: lang if lang in locales.LOCALES else "tr"),
            mock.patch.object(installer_module, "default_download_lock_path",
                              return_value=pathlib.Path(self._tmp.name) / f"Lumina.update.{time.monotonic_ns()}.lock"),
            mock.patch("app.ui.updates._is_packaged", return_value=True),
            mock.patch("app.ui.updates.supports_auto_install", return_value=True),
            # Hiçbir hata yolu açılır kutu göstermez
            mock.patch.object(MessageBox, "warning", side_effect=AssertionError("açılır kutu")),
            mock.patch.object(MessageBox, "critical", side_effect=AssertionError("açılır kutu")),
            mock.patch.object(MessageBox, "information", side_effect=AssertionError("açılır kutu")),
            mock.patch.object(MessageBox, "question", side_effect=AssertionError("açılır kutu")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _service(self, pending: bool = True):
        from app.core.settings_store import make_settings
        from app.ui.updates import UpdateService

        make_settings().setValue("auto_update_install", True)
        service = UpdateService()
        self.addCleanup(service.deleteLater)
        self.addCleanup(service._download_lock.release)
        service._begin_download = mock.Mock()
        service.installer = mock.Mock(last_fail_kind="download", last_verified=True, swapped=False)
        service.installer.package_message.side_effect = lambda exc: f"yazılamıyor: {exc.detail}"
        if pending:
            service._pending = dict(PENDING)
        self.told: list[tuple[str, str]] = []
        service.silent_failed.connect(lambda version, reason: self.told.append((version, reason)))
        return service

    @staticmethod
    def _silent_job(service, version: str = "9.9.9") -> None:
        service._job = {"version": version, "checksum": SHA, "silent": True}


class ServiceStateTest(_Base):
    def test_a_failed_silent_download_is_no_longer_swallowed(self) -> None:
        service = self._service()
        self._silent_job(service)
        self.assertIsNone(service.silent_failure())
        service._on_failed("ağ koptu")
        self.assertEqual(service.silent_failure(), ("9.9.9", "ağ koptu"))
        self.assertEqual(self.told, [("9.9.9", "ağ koptu")], "pencerelere bir kez bildirilir")

    def test_the_notification_is_shown_once_per_version_but_the_state_stays(self) -> None:
        # Lumina kısa açılıp kapanan bir görüntüleyici: aynı hata her açılışta yeniden bildirilmez.
        service = self._service()
        self._silent_job(service)
        service._on_failed("ağ koptu")
        self._silent_job(service)
        service._on_failed("ağ yine koptu")
        self.assertEqual(len(self.told), 1)
        self.assertEqual(service.silent_failure(), ("9.9.9", "ağ yine koptu"), "↑ düğmesi / Ayarlar en son nedeni gösterir")
        again = self._service()  # sonraki açılış (ayarlar aynı)
        self._silent_job(again)
        again._on_failed("ağ koptu")
        self.assertEqual(self.told, [], "aynı sürüm için ikinci kez bildirim yok")
        self.assertIsNotNone(again.silent_failure())
        newer = self._service()
        newer._pending = dict(PENDING, version="10.0.0")
        self._silent_job(newer, "10.0.0")
        newer._on_failed("ağ koptu")
        self.assertEqual(self.told, [("10.0.0", "ağ koptu")], "yeni sürümün hatası yeniden bildirilir")

    def test_a_cancelled_download_is_not_a_failure(self) -> None:
        service = self._service()
        self._silent_job(service)
        service._on_failed("cancelled")
        self.assertIsNone(service.silent_failure())
        self.assertEqual(self.told, [])

    def test_a_download_the_user_started_reports_in_its_dialog_not_as_a_silent_failure(self) -> None:
        service = self._service()
        service._job = {"version": "9.9.9", "checksum": SHA, "silent": False}
        service.dialog = mock.Mock()
        service._on_failed("ağ koptu")
        service.dialog.show_error.assert_called_once_with("ağ koptu")
        self.assertIsNone(service.silent_failure())
        self.assertEqual(self.told, [])

    def test_an_unwritable_folder_is_reported_too(self) -> None:
        from app.core import self_update as su

        service = self._service()
        service.installer.check_writable.side_effect = su.PackageError("yok", "not_writable", "C:/x")
        service._on_available("9.9.9", PENDING["url"], "n", False, 10, SHA)
        service._begin_download.assert_not_called()
        self.assertEqual(service.silent_failure(), ("9.9.9", "yazılamıyor: C:/x"))
        self.assertEqual(len(self.told), 1)

    def test_windows_are_told_about_the_failure_and_when_it_is_over(self) -> None:
        window = _FakeWindow()
        self.addCleanup(window.deleteLater)
        service = self._service()
        self._silent_job(service)
        service._on_failed("ağ koptu")
        self.assertEqual(window.calls[-2:], [("failed", True), ("available", True, "9.9.9")],
                         "önce durum, sonra düğme: düğme metni/ipucu hatayı bilir")
        window.calls.clear()
        self._silent_job(service)
        service._on_complete(os.path.join(self._tmp.name, "yok.pkg"))  # bu kez indirildi ve doğrulandı
        self.assertIsNone(service.silent_failure())
        self.assertIn(("failed", False), window.calls)

    def test_a_newer_version_forgets_the_old_failure(self) -> None:
        service = self._service()
        self._silent_job(service)
        service._on_failed("ağ koptu")
        service._job = None
        service._on_available("10.0.0", PENDING["url"], "n", False, 10, SHA)
        self.assertIsNone(service.silent_failure())
        service._begin_download.assert_called_once_with(silent=True)

    def test_trying_again_by_hand_clears_the_failure(self) -> None:
        service = self._service()
        self._silent_job(service)
        service._on_failed("ağ koptu")
        service._job = None
        service._start_download()
        self.assertIsNone(service.silent_failure(), "sonuç artık güncelleme penceresinde satır içi görünür")
        service._begin_download.assert_called_once_with(silent=False)

    def test_a_failure_without_a_pending_offer_is_not_shown(self) -> None:
        service = self._service(pending=False)
        service._silent_failure = ("9.9.9", "x")
        self.assertIsNone(service.silent_failure())


class ExitInstallFailureTest(_Base):
    def _ready(self, service):
        from app.core.update_installer import package_path
        from app.ui.updates import _Ready

        path = package_path(910000 + len(self._cleanups))
        with open(path, "wb") as handle:
            handle.write(b"PK\x03\x04x")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        service._ready = _Ready(path, "9.9.9", SHA, os.path.getsize(path), False)
        service.installer.recovery_point_exists.return_value = False
        return path

    def test_a_failed_install_on_exit_is_remembered_and_shown_at_the_next_start(self) -> None:
        from app.core.settings_store import make_settings
        from app.ui.updates import FAILED_KEY

        service = self._service()
        self._ready(service)
        service.installer.install_blocking.return_value = "Çalışan uygulama dosyası değiştirilemedi: kilitli"
        service.install_on_exit()
        saved = json.loads(str(make_settings().value(FAILED_KEY)))
        self.assertEqual(saved, {"version": "9.9.9", "reason": "Çalışan uygulama dosyası değiştirilemedi: kilitli"})
        self.assertEqual(self.told, [], "kapanırken gösterecek pencere yok")

        later = self._service(pending=False)  # sonraki açılış: aynı sürüm yeniden sunulur
        later._on_available("9.9.9", PENDING["url"], "n", False, 10, SHA)
        self.assertEqual(later.silent_failure(), ("9.9.9", "Çalışan uygulama dosyası değiştirilemedi: kilitli"))
        self.assertEqual(self.told, [("9.9.9", "Çalışan uygulama dosyası değiştirilemedi: kilitli")])
        self.assertFalse(make_settings().value(FAILED_KEY), "kayıt bir kez gösterilir")
        later._begin_download.assert_called_once_with(silent=True)  # arka planda yeniden dener

    def test_an_exit_failure_of_another_version_is_dropped(self) -> None:
        from app.core.settings_store import make_settings
        from app.ui.updates import FAILED_KEY

        make_settings().setValue(FAILED_KEY, json.dumps({"version": "9.9.8", "reason": "x"}))
        service = self._service(pending=False)
        service._on_available("9.9.9", PENDING["url"], "n", False, 10, SHA)
        self.assertIsNone(service.silent_failure())
        self.assertEqual(self.told, [])
        self.assertFalse(make_settings().value(FAILED_KEY))

    def test_a_broken_record_never_breaks_the_offer(self) -> None:
        from app.core.settings_store import make_settings
        from app.ui.updates import FAILED_KEY

        make_settings().setValue(FAILED_KEY, "{bozuk")
        service = self._service(pending=False)
        service._on_available("9.9.9", PENDING["url"], "n", False, 10, SHA)
        self.assertIsNone(service.silent_failure())
        self.assertEqual(service._pending_version(), "9.9.9")

    def test_a_successful_install_on_exit_records_nothing(self) -> None:
        from app.core.settings_store import make_settings
        from app.ui.updates import FAILED_KEY

        service = self._service()
        self._ready(service)
        service.installer.install_blocking.return_value = None
        service.install_on_exit()
        self.assertFalse(make_settings().value(FAILED_KEY))


class DialogPathTest(_Base):
    """↑ düğmesi nedeni gösteren pencereyi açar; "Tekrar Dene" (bildirim / Ayarlar) pencereyi açıp hemen yeniden dener."""

    def _failed_service(self):
        service = self._service()
        self._silent_job(service)
        service._on_failed("ağ koptu")
        service._job = None
        return service

    def test_the_update_window_opens_with_the_reason_and_a_try_again_button(self) -> None:
        service = self._failed_service()
        with mock.patch("app.ui.updates.UpdateDialog") as dialog_class:
            service.open_pending()
        dialog = dialog_class.return_value
        dialog.show_error.assert_called_once_with("ağ koptu")
        dialog.exec.assert_called_once()
        dialog.start_update.assert_not_called()

    def test_retry_opens_the_window_and_starts_right_away(self) -> None:
        service = self._failed_service()
        with mock.patch("app.ui.updates.UpdateDialog") as dialog_class, mock.patch("app.ui.updates.QTimer") as timer:
            service.retry_failed()
        dialog = dialog_class.return_value
        dialog.show_error.assert_not_called()
        timer.singleShot.assert_called_once_with(0, dialog.start_update)
        dialog.exec.assert_called_once()

    def test_without_a_failure_the_window_opens_as_usual(self) -> None:
        service = self._service()
        with mock.patch("app.ui.updates.UpdateDialog") as dialog_class, mock.patch("app.ui.updates.QTimer") as timer:
            service.open_pending()
            service.dialog = None
            service.retry_failed()
        dialog_class.return_value.show_error.assert_not_called()
        timer.singleShot.assert_not_called()

    def test_real_dialog_shows_the_error_inline_with_try_again_as_the_primary_button(self) -> None:
        from app.ui.update_dialog import UpdateDialog

        dialog = UpdateDialog("9.9.9", "notlar", False, None, size=1024, lang="tr")
        self.addCleanup(dialog.deleteLater)
        dialog.show_error("ağ koptu")
        self.assertEqual(dialog.state, "error")
        self.assertEqual(dialog.update_btn.text(), "Tekrar Dene")
        self.assertEqual(dialog.error_label.text(), "Güncelleme tamamlanamadı: ağ koptu")
        accepted: list[bool] = []
        dialog.update_accepted.connect(lambda: accepted.append(True))
        dialog.start_update()
        self.assertEqual((dialog.state, accepted), ("downloading", [True]))
        dialog.start_update()
        self.assertEqual(accepted, [True], "indirme sürerken ikinci kez başlamaz")
        dialog.is_downloading = False  # kapanırken iptal sinyali/onay beklenmesin


class WindowTest(_Base):
    """Ana pencere: kısa bildirim (toast) + ↑ düğmesinin ipucu. Ayarlar → Hakkında: durum satırı + "Tekrar Dene"."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._env = mock.patch.dict(os.environ, {"APPDATA": cls._tmp.name, "LOCALAPPDATA": cls._tmp.name})
        cls._env.start()
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.close()
        cls.win.deleteLater()
        cls._env.stop()
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.win.lang = "tr"
        self.win.mark_update_failed(False)
        self.win.mark_update_available(False)

    def test_the_toast_says_the_update_could_not_be_installed_and_offers_try_again(self) -> None:
        for lang, text, action in (("tr", "Güncelleme kurulamadı", "Tekrar Dene"),
                                   ("en", "The update could not be installed", "Try Again")):
            self.win.lang = lang
            with mock.patch.object(self.win, "_flash") as flash:
                self.win._on_silent_update_failed("9.9.9", "ağ koptu")
            args, kwargs = flash.call_args
            self.assertEqual(args[:2], (text, action))
            self.assertEqual(args[2], self.win._retry_failed_update)
            self.assertGreaterEqual(kwargs.get("msec", 0), 5000, "okunacak kadar kalır")

    def test_the_toast_action_asks_the_service_to_retry(self) -> None:
        service = mock.Mock()
        with mock.patch("app.ui.updates.get_update_service", return_value=service):
            self.win._retry_failed_update()
        service.retry_failed.assert_called_once_with()
        with mock.patch("app.ui.updates.get_update_service", return_value=None):
            self.win._retry_failed_update()  # hizmet yoksa sessizce hiçbir şey

    def test_a_failing_toast_never_breaks_the_window(self) -> None:
        with mock.patch.object(self.win, "_flash", side_effect=RuntimeError("sahne yok")):
            self.win._on_silent_update_failed("9.9.9", "x")

    def test_the_window_listens_to_the_service(self) -> None:
        from app.ui.updates import UpdateService

        service = UpdateService()
        self.addCleanup(service.deleteLater)
        self.addCleanup(service._download_lock.release)
        self.win._notice_bound = False
        with mock.patch("app.ui.updates.get_update_service", return_value=service), \
             mock.patch.object(type(self.win), "_on_silent_update_failed") as told:
            self.win._bind_notice()
            service.silent_failed.emit("9.9.9", "ağ koptu")
        told.assert_called_once_with("9.9.9", "ağ koptu")

    def test_the_title_bar_arrow_explains_the_failure_in_its_tooltip(self) -> None:
        win = self.win
        win.mark_update_available(True, "9.9.9")
        self.assertEqual(win.btn_update.toolTip(), "Yeni sürüm v9.9.9 hazır; ayrıntılar ve kurulum için tıklayın")
        win.mark_update_failed(True)
        self.assertEqual(win.btn_update.toolTip(), "Güncelleme kurulamadı; ayrıntılar ve yeniden denemek için tıklayın")
        win.lang = "en"
        win.retranslate_ui()
        self.assertEqual(win.btn_update.toolTip(), "The update could not be installed; click for details and to try again")
        win.lang = "tr"
        win.mark_update_failed(False)
        self.assertEqual(win.btn_update.toolTip(), "Yeni sürüm v9.9.9 hazır; ayrıntılar ve kurulum için tıklayın")
        self.assertFalse(win.btn_update.isHidden())

    def _settings_dialog(self, service):
        from app.ui.settings_dialog import SettingsDialog

        with mock.patch("app.ui.settings_dialog.get_update_service", return_value=service):
            dialog = SettingsDialog(self.win)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def _fake_service(self, failed: bool):
        service = mock.MagicMock()
        service._pending = dict(PENDING)
        service.silent_failure.return_value = ("9.9.9", "ağ koptu") if failed else None
        return service

    def test_settings_row_shows_the_failure_and_a_try_again_button(self) -> None:
        dialog = self._settings_dialog(self._fake_service(failed=True))
        self.assertFalse(dialog.btn_open_update.isHidden())
        self.assertEqual(dialog.btn_open_update.text(), "Tekrar Dene")
        self.assertFalse(dialog.lbl_update_status.isHidden())
        self.assertEqual(dialog.lbl_update_status.text(), "✕  Güncelleme kurulamadı")
        self.assertIn("color:", dialog.lbl_update_status.styleSheet(), "hata rengiyle")

    def test_settings_row_without_a_failure_is_the_usual_update_button(self) -> None:
        dialog = self._settings_dialog(self._fake_service(failed=False))
        self.assertEqual(dialog.btn_open_update.text(), "↑  Güncelle · v9.9.9")
        self.assertTrue(dialog.lbl_update_status.isHidden())

    def test_settings_row_follows_the_service_live(self) -> None:
        dialog = self._settings_dialog(self._fake_service(failed=False))
        dialog.mark_update_failed(True)
        dialog.mark_update_available(True, "9.9.9")
        self.assertEqual(dialog.btn_open_update.text(), "Tekrar Dene")
        self.assertEqual(dialog.lbl_update_status.text(), "✕  Güncelleme kurulamadı")
        dialog.mark_update_failed(False)  # yeniden deneme başladı / bu kez indirildi
        self.assertEqual(dialog.btn_open_update.text(), "↑  Güncelle · v9.9.9")
        self.assertTrue(dialog.lbl_update_status.isHidden())
        self.assertEqual(dialog.lbl_update_status.text(), "", "eski hata satırı kalmaz")
        self.win.lang = "en"
        dialog.mark_update_failed(True)
        dialog._retranslate_ui()
        self.assertEqual(dialog.btn_open_update.text(), "Try Again")
        self.assertEqual(dialog.lbl_update_status.text(), "✕  The update could not be installed")
        self.win.lang = "tr"

    def test_try_again_in_settings_closes_settings_and_retries(self) -> None:
        dialog = self._settings_dialog(self._fake_service(failed=True))
        with mock.patch.object(self.win, "_retry_failed_update") as retry, \
             mock.patch.object(self.win, "_open_pending_update") as plain:
            dialog.btn_open_update.click()
            pump(30)
        retry.assert_called_once()
        plain.assert_not_called()
        dialog = self._settings_dialog(self._fake_service(failed=False))
        with mock.patch.object(self.win, "_retry_failed_update") as retry, \
             mock.patch.object(self.win, "_open_pending_update") as plain:
            dialog.btn_open_update.click()
            pump(30)
        plain.assert_called_once()
        retry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
