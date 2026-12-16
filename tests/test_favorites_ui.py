"""Favoriler arayüzü (app/ui/favorites_ui.py): F ve alt çubuktaki yıldız (simge, ipucu), sağ tık / galeri menüleri,
galeri rozeti, "Yalnızca Favoriler" süzgeci (gezinme, galeri, gösterilen dosyanın tutulması, boş favori sayfası,
hatırlanması), Lumina'nın kendi dosya işlemleriyle (yeniden adlandır, geri dönüşüm, kalıcı sil, geri al, klasöre taşı)
eşitleme, başka pencerenin değişikliği ve kırpma / düzenleme sırasında F'nin yok sayılması.

Ayarlar geçici INI'ye, favori dosyası geçici %APPDATA%'ya yazılır; görseller sentetiktir.
"""

from __future__ import annotations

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

from PIL import Image  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QModelIndex, QRect, QSettings, QSize, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QStyleOptionViewItem  # noqa: E402


def _remove(path) -> None:
    """Taklit geri dönüşüm: Lumina'nın kendi okuyucusu dosyayı o an açık tutuyorsa kısa bekler (gerçek kabuk da bekler)."""
    from app.core.fileops import unlink_with_retry

    unlink_with_retry(pathlib.Path(path))


def _wait(pred, timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return pred()


def _pump(n: int = 5) -> None:
    for _ in range(n):
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _write_jpeg(path: pathlib.Path, color=(90, 140, 200)) -> None:
    Image.new("RGB", (320, 240), color).save(path, "JPEG", quality=90)


class _Env(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._ini = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._ini.name)
        cls._data = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls._env = mock.patch.dict(os.environ, {"LOCALAPPDATA": cls._data.name, "XDG_DATA_HOME": cls._data.name})
        cls._env.start()
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._env.stop()
        cls._data.cleanup()
        cls._ini.cleanup()


class _WindowCase(_Env):
    COUNT = 6

    def setUp(self) -> None:
        from app.core import image_loader
        from app.core.settings_store import make_settings
        from app.ui.main_window import MainWindow

        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        base = pathlib.Path(self._tmp.name)
        self.appdata = base / "roaming"
        self.appdata.mkdir()
        env = mock.patch.dict(os.environ, {"APPDATA": str(self.appdata), "XDG_CONFIG_HOME": str(self.appdata)})
        env.start()
        self.addCleanup(env.stop)
        self.dir = base / "Klasör"
        self.dir.mkdir()
        for i in range(self.COUNT):
            _write_jpeg(self.dir / f"img_{i:03d}.jpg", ((i * 53) % 256, (i * 97 + 40) % 256, 120))
        settings = make_settings()
        settings.remove("favorites_only")
        settings.sync()
        image_loader.clear_image_cache()
        self.win = MainWindow()
        self.win.sort_by = "name_asc"
        self.win.resize(1100, 700)
        self.win.show()
        self.win.activateWindow()
        self.addCleanup(self._close)

    def _close(self) -> None:
        w = self.win
        if w._crop_active and w._crop_overlay is not None:
            w._crop_overlay.finished.emit(None)
        w.close()
        w.deleteLater()
        # processEvents ertelenmiş silmeleri işlemez: kapanan pencereler birikip sonraki testleri yavaşlatıyordu
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()

    def file(self, i: int) -> pathlib.Path:
        return self.dir / f"img_{i:03d}.jpg"

    def _favor(self, *indices: int) -> None:
        self.assertTrue(self.win.favorites.set_many([self.file(i) for i in indices], True))

    def _open(self, index: int = 0, count: int | None = None) -> None:
        w = self.win
        w.load_path(self.file(index))
        want = self.COUNT if count is None else count
        self.assertTrue(_wait(lambda: w._folder_ready and len(w.image_files) == want))
        self.assertTrue(_wait(lambda: not w.canvas.pixmap_item.pixmap().isNull()))

    def _key(self, key, mods=Qt.KeyboardModifier.NoModifier, widget=None) -> None:
        QTest.keyClick(widget or self.win, key, mods)
        _pump(3)

    def names(self) -> list[str]:
        return [p.name for p in self.win.image_files]

    def store_names(self) -> list[str]:
        from app.core.favorites import FavoritesStore

        return sorted(pathlib.Path(p).name for p in FavoritesStore(self.win.favorites.path).paths())

    def capture_menu(self, show) -> list:
        from app.ui import main_window as mw

        captured = []

        class Spy(mw.QMenu):
            def exec(self, *_a, **_k):  # noqa: A003 — QMenu.exec
                captured.append(self)

        with mock.patch.object(mw, "QMenu", Spy):
            show()
        return captured

    @staticmethod
    def find_action(menu, text):
        for act in menu.actions():
            if act.text() == text:
                return act
            if act.menu() is not None:
                hit = _WindowCase.find_action(act.menu(), text)
                if hit is not None:
                    return hit
        return None


class ToggleTest(_WindowCase):
    def test_store_lives_in_user_config_dir(self) -> None:
        self.assertEqual(self.win.favorites.path, self.appdata / "Lumina" / "favorites.json")

    def test_f_toggles_and_updates_star_tooltip_and_toast(self) -> None:
        w = self.win
        self._open(2)
        btn = w.btn_fav
        self.assertTrue(btn.isEnabled())
        self.assertEqual(btn.toolTip(), f"{w.t('fav_add')} (F)")
        self.assertEqual(btn.property("favorite"), "false")
        off_img = btn.icon().pixmap(QSize(20, 20)).toImage()

        self._key(Qt.Key.Key_F)
        self.assertTrue(w.favorites.contains(self.file(2)))
        self.assertEqual(self.store_names(), ["img_002.jpg"])
        self.assertEqual(btn.toolTip(), f"{w.t('fav_remove')} (F)")
        self.assertEqual(btn.property("favorite"), "true")
        self.assertTrue(w._toast.is_visible())
        self.assertEqual(w._toast.text(), w.t("fav_added"))
        on_img = btn.icon().pixmap(QSize(20, 20)).toImage()
        self.assertNotEqual(on_img, off_img, "dolu yıldız farklı çizilir")
        self.assertGreater(self._accent_pixels(on_img), self._accent_pixels(off_img) + 10, "dolu ve vurgu renginde")

        self._key(Qt.Key.Key_F)
        self.assertFalse(w.favorites.contains(self.file(2)))
        self.assertEqual(self.store_names(), [])
        self.assertEqual(btn.toolTip(), f"{w.t('fav_add')} (F)")
        self.assertEqual(w._toast.text(), w.t("fav_removed"))

    def _accent_pixels(self, img: QImage) -> int:
        from app.resources import theme as theme_mod

        accent = QColor(theme_mod.palette(self.win._resolved_theme(), self.win.accent)["accent_text"])
        hits = 0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() > 200 and abs(c.red() - accent.red()) + abs(c.green() - accent.green()) + abs(
                        c.blue() - accent.blue()) < 60:
                    hits += 1
        return hits

    def test_dock_button_click_and_navigation_follow_state(self) -> None:
        w = self.win
        self._open(0)
        w.btn_fav.click()
        self.assertTrue(w.favorites.contains(self.file(0)))
        w.next_image()
        self.assertEqual(w.current_file().name, "img_001.jpg")
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_add')} (F)", "başka dosyada yıldız boş")
        w.prev_image()
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_remove')} (F)")

    def test_f11_still_toggles_fullscreen(self) -> None:
        w = self.win
        self._open(0)
        self._key(Qt.Key.Key_F11)
        self.assertTrue(_wait(w.isFullScreen))
        self.assertEqual(self.store_names(), [], "F11 favori yapmaz")
        self._key(Qt.Key.Key_F11)
        self.assertTrue(_wait(lambda: not w.isFullScreen()))

    def test_disabled_without_a_file(self) -> None:
        w = self.win
        self.assertFalse(w.btn_fav.isEnabled())
        self._key(Qt.Key.Key_F)
        w.toggle_favorite()
        self.assertFalse(w.favorites.path.exists())

    def test_f_ignored_while_cropping_and_editing(self) -> None:
        w = self.win
        self._open(1)
        w._start_crop()
        self.assertTrue(w._crop_active)
        self._key(Qt.Key.Key_F)
        w.toggle_favorite()
        self.assertEqual(self.store_names(), [], "kırpma çerçevesi açıkken yok sayılır")
        w._crop_overlay.finished.emit(None)
        self.assertTrue(_wait(lambda: not w._crop_active))

        w.toggle_edit()
        self.assertTrue(w._edit_on)
        self._key(Qt.Key.Key_F)
        self.assertEqual(self.store_names(), [], "düzenleme oturumunda yapılmaz")
        self.assertEqual(w._toast.text(), w.t("edit_close_first"), "nedeni söylenir")
        menu = self.capture_menu(lambda: w.show_photo_menu(w.mapToGlobal(w.rect().center())))[0]
        act = self.find_action(menu, w.t("fav_add"))
        self.assertIsNotNone(act)
        self.assertFalse(act.isEnabled())
        self.assertEqual(act.toolTip(), w.t("edit_close_first"))
        w.toggle_edit()
        self.assertTrue(_wait(lambda: not w._edit_on))
        self._key(Qt.Key.Key_F)
        self.assertEqual(self.store_names(), ["img_001.jpg"])

    def test_save_failure_is_reported_and_state_unchanged(self) -> None:
        w = self.win
        self._open(0)
        with mock.patch.object(type(w.favorites), "_write", side_effect=OSError("salt okunur")):
            self._key(Qt.Key.Key_F)
        self.assertEqual(w._toast.text(), w.t("fav_save_fail"))
        self.assertFalse(w.favorites.contains(self.file(0)))
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_add')} (F)")

    def test_photo_menu_entry_adds_and_removes(self) -> None:
        w = self.win
        self._open(3)
        show = lambda: w.show_photo_menu(w.mapToGlobal(w.rect().center()))  # noqa: E731
        menu = self.capture_menu(show)[0]
        add = self.find_action(menu, w.t("fav_add"))
        self.assertIsNotNone(add)
        self.assertFalse(add.icon().isNull())
        self.assertEqual(add.shortcut().toString(), "F")
        add.trigger()
        self.assertEqual(self.store_names(), ["img_003.jpg"])
        menu = self.capture_menu(show)[0]
        self.assertIsNone(self.find_action(menu, w.t("fav_add")))
        remove = self.find_action(menu, w.t("fav_remove"))
        self.assertIsNotNone(remove)
        remove.trigger()
        self.assertEqual(self.store_names(), [])

    def test_details_panel_shows_star(self) -> None:
        w = self.win
        self._open(0)
        w.toggle_details()
        self.assertTrue(_wait(lambda: w.details.isVisible()))
        self.assertFalse(w.details.fav_mark.isVisibleTo(w.details))
        self._key(Qt.Key.Key_F)
        self.assertTrue(w.details.fav_mark.isVisibleTo(w.details))
        self.assertEqual(w.details.fav_mark.toolTip(), w.t("favorite"))
        w.next_image()
        self.assertFalse(w.details.fav_mark.isVisibleTo(w.details))

    def test_external_change_is_seen_on_activation(self) -> None:
        from app.core.favorites import FavoritesStore

        w = self.win
        self._open(0)
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_add')} (F)")
        FavoritesStore(w.favorites.path).set(self.file(0), True)  # başka pencere (süreç)
        w._fav_check_external()
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_remove')} (F)")
        FavoritesStore(w.favorites.path).set(self.file(0), False)
        with mock.patch.object(w, "isActiveWindow", return_value=True):
            w.changeEvent(QEvent(QEvent.Type.ActivationChange))  # pencere etkinleşti: bir sonraki turda bakılır
        self.assertTrue(_wait(lambda: w.btn_fav.toolTip() == f"{w.t('fav_add')} (F)"))


class GalleryTest(_WindowCase):
    def test_gallery_badge_menu_and_f_apply_to_selection(self) -> None:
        w = self.win
        self._open(0)
        w.favorites.set(self.file(4), True)
        w.open_gallery()
        model = w.gallery.gallery_model()
        self.assertTrue(model.is_favorite(4))
        self.assertFalse(model.is_favorite(0))

        w.gallery.select_row(2)
        w._on_gallery_current(2)
        self._key(Qt.Key.Key_F, widget=w.gallery)
        self.assertEqual(self.store_names(), ["img_002.jpg", "img_004.jpg"])
        self.assertTrue(model.is_favorite(2), "rozet hemen görünür")
        self.assertTrue(w._gallery_on)

        menus = self.capture_menu(lambda: w._show_gallery_menu(2, w.gallery.rect().center()))
        remove = self.find_action(menus[0], w.t("fav_remove"))
        self.assertIsNotNone(remove)
        self.assertIsNotNone(self.find_action(menus[0], w.t("favorites_only")))
        remove.trigger()
        self.assertEqual(self.store_names(), ["img_004.jpg"])
        self.assertFalse(model.is_favorite(2))

    def test_badge_is_drawn_top_right_only_on_favorites(self) -> None:
        w = self.win
        self._open(0)
        w.favorites.set(self.file(1), True)
        w.open_gallery()
        view = w.gallery
        delegate = view.itemDelegate()
        model = view.gallery_model()
        side = 160

        def render(row: int) -> QImage:
            img = QImage(side, side, QImage.Format.Format_ARGB32)
            img.fill(QColor(255, 255, 255))
            p = QPainter(img)
            opt = QStyleOptionViewItem()
            opt.rect = QRect(0, 0, side, side)
            opt.widget = view
            delegate.paint(p, opt, model.index(row, 0, QModelIndex()))
            p.end()
            return img

        plain, fav = render(0), render(1)
        star = QColor(delegate._star)

        def star_pixels(img: QImage, rect: QRect) -> int:
            n = 0
            for y in range(rect.top(), rect.bottom()):
                for x in range(rect.left(), rect.right()):
                    c = img.pixelColor(x, y)
                    if abs(c.red() - star.red()) + abs(c.green() - star.green()) + abs(c.blue() - star.blue()) < 50:
                        n += 1
            return n

        top_right = QRect(side - 40, 0, 40, 40)
        self.assertGreater(star_pixels(fav, top_right), 15, "favori karoda sağ üstte yıldız")
        self.assertLess(star_pixels(plain, top_right), 5, "favori olmayan karoda rozet yok")


class FilterTest(_WindowCase):
    def test_filter_limits_navigation_counter_and_persists(self) -> None:
        w = self.win
        self._favor(1, 4)
        self._open(1)
        w.set_favorites_only(True)
        self.assertEqual(self.names(), ["img_001.jpg", "img_004.jpg"])
        self.assertEqual(w.lbl_counter.text(), "1  /  2")
        self.assertEqual(w.lbl_counter.toolTip(), w.t("favorites_only"))
        self.assertTrue(w._toast.is_visible())
        self.assertEqual(w._toast.text(), w.t("fav_filter_on").format(2))
        self.assertTrue(w.settings.value("favorites_only") in (True, "true"))
        w.next_image()
        self.assertEqual(w.current_file().name, "img_004.jpg")
        w.next_image()
        self.assertEqual(w.current_file().name, "img_004.jpg", "son favoride durur")
        w.first_image()
        self.assertEqual(w.current_file().name, "img_001.jpg")

        w.set_favorites_only(False)
        self.assertEqual(len(w.image_files), self.COUNT)
        self.assertEqual(w.current_file().name, "img_001.jpg")
        self.assertEqual(w.lbl_counter.text(), f"2  /  {self.COUNT}")
        self.assertEqual(w.lbl_counter.toolTip(), "")
        self.assertFalse(w.settings.value("favorites_only") in (True, "true"))

    def test_filter_is_remembered_for_the_next_folder_open(self) -> None:
        w = self.win
        self._favor(2, 3)
        w.settings.setValue("favorites_only", True)
        from app.ui.main_window import MainWindow

        second = MainWindow()

        def close_second() -> None:
            second.close()
            second.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(close_second)
        self.assertTrue(second._fav_only)
        second.sort_by = "name_asc"
        second.load_path(self.dir)  # klasör açıldı: gösterilen dosya yok, yalnızca favoriler
        self.assertTrue(_wait(lambda: second._folder_ready and second.current_file() is not None))
        self.assertEqual([p.name for p in second.image_files], ["img_002.jpg", "img_003.jpg"])
        self.assertEqual(second.current_file().name, "img_002.jpg")

    def test_current_non_favorite_stays_until_user_leaves(self) -> None:
        w = self.win
        self._favor(0, 5)
        self._open(2)
        w.set_favorites_only(True)
        self.assertEqual(self.names(), ["img_000.jpg", "img_002.jpg", "img_005.jpg"], "gösterilen dosya kalır")
        self.assertEqual(w.current_file().name, "img_002.jpg")
        w.next_image()
        self.assertEqual(w.current_file().name, "img_005.jpg")
        self.assertEqual(self.names(), ["img_000.jpg", "img_005.jpg"], "ayrılınca düşer")
        w.prev_image()
        self.assertEqual(w.current_file().name, "img_000.jpg")

        # Yıldızı kaldırılan dosya ekranda kalır, ayrılınca düşer
        self._key(Qt.Key.Key_F)
        self.assertEqual(self.store_names(), ["img_005.jpg"])
        self.assertEqual(w.current_file().name, "img_000.jpg")
        self.assertEqual(self.names(), ["img_000.jpg", "img_005.jpg"])
        self._key(Qt.Key.Key_F)  # fikrini değiştirdi: yeniden favori
        self.assertEqual(self.store_names(), ["img_000.jpg", "img_005.jpg"])
        self._key(Qt.Key.Key_F)
        w.next_image()
        self.assertEqual(w.current_file().name, "img_005.jpg")
        self.assertEqual(self.names(), ["img_005.jpg"])
        self.assertEqual(w.lbl_counter.text(), "1  /  1")

    def test_unfavoriting_last_favorite_keeps_it_then_empty_page_after_delete(self) -> None:
        w = self.win
        self._favor(3)
        self._open(3)
        w.set_favorites_only(True)
        self.assertEqual(self.names(), ["img_003.jpg"])
        self._key(Qt.Key.Key_F)
        self.assertEqual(self.names(), ["img_003.jpg"], "hâlâ gösteriliyor")
        self.assertIs(w.stage.stack.currentWidget(), w.canvas)
        with mock.patch("app.core.win_shell.send_to_recycle", side_effect=_remove):
            w.delete_current()
        self.assertEqual(w.image_files, [])
        self.assertIs(w.stage.stack.currentWidget(), w.fav_empty, "klasörde dosya var ama favori yok")
        w.fav_empty.btn_show_all.click()
        self.assertTrue(_wait(lambda: w.current_file() is not None))
        self.assertEqual(len(w.image_files), self.COUNT - 1)
        self.assertIs(w.stage.stack.currentWidget(), w.canvas)

    def test_empty_folder_page_and_show_all(self) -> None:
        w = self.win
        w.settings.setValue("favorites_only", True)
        w._fav_only = True
        w.load_path(self.dir)
        self.assertTrue(_wait(lambda: w._folder_ready))
        _pump(5)
        self.assertEqual(w.image_files, [])
        self.assertEqual(len(w._folder_files), self.COUNT)
        self.assertIs(w.stage.stack.currentWidget(), w.fav_empty)
        self.assertEqual(w.fav_empty.title.text(), w.t("fav_none_here"))
        self.assertEqual(w.fav_empty.btn_show_all.text(), w.t("fav_show_all"))
        self.assertFalse(w.fav_empty.btn_folder.isVisibleTo(w.fav_empty))
        self.assertFalse(w.btn_fav.isEnabled())
        menus = self.capture_menu(w.show_settings_menu)
        only = self.find_action(menus[0], w.t("favorites_only"))
        self.assertIsNotNone(only, "boş favori sayfasında süzgeç menüden kapatılabilir")
        self.assertTrue(only.isChecked())

        w.fav_empty.btn_show_all.click()
        self.assertFalse(w._fav_only)
        self.assertTrue(_wait(lambda: not w.canvas.pixmap_item.pixmap().isNull()))
        self.assertEqual(len(w.image_files), self.COUNT)
        self.assertEqual(w.current_file().name, "img_000.jpg")
        self.assertIs(w.stage.stack.currentWidget(), w.canvas)

    def test_opening_a_non_favorite_file_with_filter_on_keeps_it(self) -> None:
        w = self.win
        self._favor(4)
        w.settings.setValue("favorites_only", True)
        w._fav_only = True
        self._open(1, count=2)
        self.assertEqual(self.names(), ["img_001.jpg", "img_004.jpg"])
        self.assertEqual(w._toast.text(), w.t("fav_filter_on").format(1))
        w._toast._on_action()  # Tümünü Göster
        self.assertFalse(w._fav_only)
        self.assertEqual(len(w.image_files), self.COUNT)
        self.assertEqual(w.current_file().name, "img_001.jpg")

    def test_filter_in_gallery_keeps_tile_until_leaving_gallery(self) -> None:
        w = self.win
        self._favor(1, 3)
        self._open(0)
        w.open_gallery()
        w.set_favorites_only(True)
        self.assertTrue(w._gallery_on)
        model = w.gallery.gallery_model()
        self.assertEqual(model.rowCount(), 3, "seçili dosya + iki favori")
        self.assertEqual(w.gallery.current_row(), 0)
        self.assertEqual([model.is_favorite(r) for r in range(3)], [False, True, True])
        w.gallery.select_row(1)
        w._on_gallery_current(1)
        _pump(5)
        self.assertEqual(model.rowCount(), 3, "galeride seçim gezinirken ızgara kaymaz")
        menus = self.capture_menu(lambda: w._show_gallery_menu(2, w.gallery.rect().center()))
        self.assertEqual(w.current_file().name, "img_003.jpg")
        self.assertIsNotNone(self.find_action(menus[0], w.t("fav_remove")))
        self.assertEqual(model.rowCount(), 3)
        w.close_gallery()
        self.assertFalse(w._gallery_on)
        self.assertEqual(self.names(), ["img_001.jpg", "img_003.jpg"], "galeriden çıkınca tutulan dosya düşer")
        self.assertEqual(w.current_file().name, "img_003.jpg")
        self.assertEqual(w.lbl_counter.text(), "2  /  2")

    def test_menus_offer_the_filter_next_to_sorting(self) -> None:
        w = self.win
        self._open(0)
        for show in (
            w.show_settings_menu,
            lambda: w.show_photo_menu(w.mapToGlobal(w.rect().center())),
        ):
            menu = self.capture_menu(show)[0]
            texts = [a.text() for a in menu.actions()]
            idx = texts.index(w.t("favorites_only"))
            self.assertEqual(texts[idx - 1], w.t("sort"), "Sıralama'nın hemen ardından")
            act = menu.actions()[idx]
            self.assertTrue(act.isCheckable())
            self.assertFalse(act.isChecked())
            self.assertFalse(act.icon().isNull())
        act.trigger()
        self.assertTrue(w._fav_only)

    def test_external_change_rebuilds_filtered_list(self) -> None:
        from app.core.favorites import FavoritesStore

        w = self.win
        self._favor(0)
        self._open(0)
        w.set_favorites_only(True)
        self.assertEqual(self.names(), ["img_000.jpg"])
        FavoritesStore(w.favorites.path).set(self.file(5), True)
        w._fav_check_external()
        self.assertEqual(self.names(), ["img_000.jpg", "img_005.jpg"])
        FavoritesStore(w.favorites.path).set(self.file(0), False)
        w._fav_check_external()
        self.assertEqual(self.names(), ["img_000.jpg", "img_005.jpg"], "gösterilen dosya öteki pencerede çıkarılsa da kalır")
        w.next_image()
        self.assertEqual(self.names(), ["img_005.jpg"])

    def test_folder_watcher_relisting_keeps_filter(self) -> None:
        w = self.win
        self._favor(2)
        self._open(2)
        w.set_favorites_only(True)
        _write_jpeg(self.dir / "img_002b.jpg")
        w.favorites.set(self.dir / "img_002b.jpg", True)
        w._on_directory_changed(str(self.dir))
        self.assertTrue(_wait(lambda: len(w._folder_files) == self.COUNT + 1))
        self.assertEqual(self.names(), ["img_002.jpg", "img_002b.jpg"])
        self.assertEqual(w.current_file().name, "img_002.jpg")


class FileOpsTest(_WindowCase):
    def test_rename_moves_the_entry(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        self._open(1)
        self._key(Qt.Key.Key_F)
        with mock.patch.object(mw.InputDialog, "getText", return_value=("yeni ad", True)):
            w.rename_current()
        self.assertTrue((self.dir / "yeni ad.jpg").exists())
        self.assertEqual(self.store_names(), ["yeni ad.jpg"])
        self.assertEqual(w.btn_fav.toolTip(), f"{w.t('fav_remove')} (F)")

    def test_rename_in_filtered_view_keeps_folder_list_in_sync(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        self._favor(1)
        self._open(1)
        w.set_favorites_only(True)
        with mock.patch.object(mw.InputDialog, "getText", return_value=("b", True)):
            w.rename_current()
        self.assertEqual(self.names(), ["b.jpg"])
        w.set_favorites_only(False)
        self.assertIn("b.jpg", [p.name for p in w.image_files])
        self.assertNotIn("img_001.jpg", [p.name for p in w.image_files])
        self.assertEqual(w.current_file().name, "b.jpg")

    def test_recycle_delete_removes_entry_and_undo_restores_it(self) -> None:
        w = self.win
        self._favor(2, 4)
        self._open(2)
        with mock.patch("app.core.win_shell.send_to_recycle", side_effect=_remove):
            self._key(Qt.Key.Key_Delete)
        self.assertFalse(self.file(2).exists())
        self.assertEqual(self.store_names(), ["img_004.jpg"])
        w.undo_delete()
        self.assertTrue(self.file(2).exists())
        self.assertEqual(self.store_names(), ["img_002.jpg", "img_004.jpg"])

    def test_undo_after_new_delete_does_not_resurrect_older_entry(self) -> None:
        w = self.win
        self._favor(1)
        self._open(1)
        with mock.patch("app.core.win_shell.send_to_recycle", side_effect=_remove):
            w.delete_current()  # favori: kayıt düşer
            self.assertTrue(_wait(lambda: w.current_file() is not None))
            w.load_path(self.file(3))
            self.assertTrue(_wait(lambda: w._folder_ready and w.current_file().name == "img_003.jpg"))
            w.delete_current()  # favori olmayan ikinci silme: geri alma onu geri getirir
        w.undo_delete()
        self.assertTrue(self.file(3).exists())
        self.assertEqual(self.store_names(), [], "önceki silmenin favorisi geri gelmez")

    def test_permanent_delete_between_keeps_the_recycle_undo_favourite(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        self._favor(1)
        self._open(1)
        with mock.patch("app.core.win_shell.send_to_recycle", side_effect=_remove):
            w.delete_current()  # favori A geri dönüşüme: geri alınabilir
        w.load_path(self.file(3))
        self.assertTrue(_wait(lambda: w._folder_ready and w.current_file().name == "img_003.jpg"))
        with mock.patch.object(mw.MessageBox, "question", return_value=mw.MessageBox.StandardButton.Yes):
            w.permanently_delete_current()  # B kalıcı: geri alma yedeği yok, A'nınki kalır
        self.assertIsNotNone(w._undo)
        w.undo_delete()
        self.assertTrue(self.file(1).exists())
        self.assertEqual(self.store_names(), ["img_001.jpg"], "geri gelen dosya yıldızıyla gelir")

    def test_delete_in_filtered_view(self) -> None:
        w = self.win
        self._favor(1, 3, 5)
        self._open(1)
        w.set_favorites_only(True)
        with mock.patch("app.core.win_shell.send_to_recycle", side_effect=_remove):
            w.delete_current()
        self.assertEqual(self.names(), ["img_003.jpg", "img_005.jpg"])
        self.assertEqual(w.current_file().name, "img_003.jpg")
        self.assertNotIn("img_001.jpg", [p.name for p in w._folder_files])
        w.set_favorites_only(False)
        self.assertEqual(len(w.image_files), self.COUNT - 1)

    def test_permanent_delete_removes_entry(self) -> None:
        from app.ui import main_window as mw

        w = self.win
        self._favor(0, 1)
        self._open(0)
        with mock.patch.object(mw.MessageBox, "question", return_value=mw.MessageBox.StandardButton.Yes):
            w.permanently_delete_current()
        self.assertFalse(self.file(0).exists())
        self.assertEqual(self.store_names(), ["img_001.jpg"])

    def test_external_delete_does_not_prune(self) -> None:
        w = self.win
        self._favor(5)
        self._open(0)
        os.remove(self.file(5))
        w._on_directory_changed(str(self.dir))
        self.assertTrue(_wait(lambda: len(w.image_files) == self.COUNT - 1))
        self.assertEqual(self.store_names(), ["img_005.jpg"], "dışarıda silinen dosyanın kaydı kalır")

    def test_move_to_folder_carries_entry_and_undo_brings_it_back(self) -> None:
        w = self.win
        self._favor(2)
        self._open(2)
        dest = pathlib.Path(self._tmp.name) / "hedef"
        dest.mkdir()
        with mock.patch("app.ui.media_actions.QFileDialog.getExistingDirectory", return_value=str(dest)):
            w._move_to_folder()
        self.assertTrue((dest / "img_002.jpg").exists())
        from app.core.favorites import FavoritesStore

        paths = FavoritesStore(w.favorites.path).paths()
        self.assertEqual([pathlib.Path(p).parent for p in paths], [dest])
        w._toast._on_action()  # Geri al
        self.assertTrue(self.file(2).exists())
        paths = FavoritesStore(w.favorites.path).paths()
        self.assertEqual([pathlib.Path(p) for p in paths], [self.file(2)])


class LocaleTest(unittest.TestCase):
    def test_keys_exist_in_both_languages_with_title_case_labels(self) -> None:
        from app.resources.locales import LOCALES as TRANSLATIONS

        keys = ["fav_add", "fav_remove", "favorite", "favorites_only", "fav_added", "fav_removed", "fav_save_fail",
                "fav_filter_on", "fav_none_here", "fav_none_sub", "fav_show_all"]
        for lang in ("tr", "en"):
            for key in keys:
                self.assertTrue(TRANSLATIONS[lang].get(key), f"{lang}:{key}")
            for key in ("fav_add", "fav_remove", "favorites_only", "fav_show_all"):
                small = {"from", "to", "in", "of", "and", "the"}
                words = [w for w in TRANSLATIONS[lang][key].split() if w.isalpha() and w.lower() not in small]
                self.assertTrue(all(w[0].isupper() for w in words), f"{lang}:{key} Title Case")
            self.assertIn("{}", TRANSLATIONS[lang]["fav_filter_on"])
        self.assertEqual(TRANSLATIONS["tr"]["fav_add"], "Favorilere Ekle")
        self.assertEqual(TRANSLATIONS["en"]["favorites_only"], "Favorites Only")


if __name__ == "__main__":
    unittest.main()
