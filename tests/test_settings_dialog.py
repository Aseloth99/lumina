"""Ayarlar penceresi: oluşturulabilmeli (eski hata: QObject import'u yok → hiç açılmıyordu),
birleştirme sonucu kaçışlı/yerelleştirilmiş olmalı ve izlenen klasörde liste yenilenmeli."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":  # çevrim dışı Qt'de yazı tipi veritabanı yok: gerçek klasör verilmezse her harf 12 px kutu ölçülür
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import QSettings, QSize  # noqa: E402
from PyQt6.QtGui import QColor  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel  # noqa: E402

from app.resources.locales import t  # noqa: E402


class SettingsDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._settings_tmp = tempfile.TemporaryDirectory()
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls._settings_tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        from app.ui.main_window import MainWindow

        cls.win = MainWindow()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.deleteLater()
        cls._settings_tmp.cleanup()

    def _dialog(self):
        from app.ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.win)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_dialog_can_be_created_and_tabs_switch(self) -> None:
        dlg = self._dialog()
        self.assertEqual(dlg.stack.count(), 4)
        self.assertEqual([b.text() for b in dlg.nav_buttons],
                         [t(k, self.win.lang) for k in ("tab_general", "tab_appearance", "tab_live_photo", "tab_about")])
        for tab in range(dlg.stack.count()):
            dlg._switch_tab(tab)
            self.assertEqual(dlg.stack.currentIndex(), tab)
            self.assertEqual([b.isChecked() for b in dlg.nav_buttons], [i == tab for i in range(4)])

    # ---- 1.3 düzeni
    @staticmethod
    def _icon_colors(icon) -> set[str]:
        img = icon.pixmap(QSize(32, 32), 1.0).toImage()
        return {img.pixelColor(x, y).name() for x in range(img.width()) for y in range(img.height())
                if img.pixelColor(x, y).alpha() == 255}

    def test_sidebar_icons_are_single_colour_and_the_selected_one_takes_the_accent_ink(self) -> None:
        from app.resources import theme as theme_mod

        dlg = self._dialog()
        idle, active = dlg._nav_colors()
        self.assertNotEqual(QColor(idle).name(), QColor(active).name())
        for tab in range(4):
            dlg._switch_tab(tab)
            for i, btn in enumerate(dlg.nav_buttons):
                colors = self._icon_colors(btn.icon())
                self.assertEqual(colors, {QColor(active if i == tab else idle).name()}, (tab, i))
        pal = theme_mod.palette(self.win._resolved_theme(), self.win.accent)
        self.assertEqual(QColor(idle).name(), QColor(pal["text_muted"]).name())

    def test_every_row_has_its_icon_and_texts_follow_the_language(self) -> None:
        dlg = self._dialog()
        for row in dlg._row_icons:
            self.assertFalse(row.icon_label.pixmap().isNull(), row.lbl_title.text())
        try:
            self.win.set_language("en")
            dlg._retranslate_ui()
            for label, key in dlg._texts:
                self.assertEqual(label.text(), t(key, "en"), key)
            self.assertEqual(dlg.nav_buttons[1].text(), "Appearance")
            self.assertEqual(dlg.btn_merge.text(), "Start Matching")
            self.assertEqual(dlg.card_merge.lbl_title.text(), "Match Live Photos")
        finally:
            self.win.set_language("tr")
            dlg._retranslate_ui()
        self.assertEqual(dlg.card_sys.lbl_title.text() if dlg.card_sys else "Sistem Entegrasyonu", "Sistem Entegrasyonu")
        self.assertEqual(dlg.nav_buttons[1].text(), "Görünüm")

    def test_finished_results_do_not_stay_in_the_old_language(self) -> None:
        dlg = self._dialog()
        dlg.lbl_update_status.setText("✓ Lumina güncel")
        dlg.lbl_merge_status.setText("3 eşleşme bulundu")
        dlg.lbl_merge_status.show()
        try:
            self.win.set_language("en")
            dlg._retranslate_ui()
            self.assertEqual(dlg.lbl_update_status.text(), "", "eski dildeki denetim sonucu silinir")
            self.assertEqual(dlg.lbl_merge_status.text(), "")
            self.assertTrue(dlg.lbl_merge_status.isHidden())
        finally:
            self.win.set_language("tr")
            dlg._retranslate_ui()

    def test_highlights_are_rows_without_bullets(self) -> None:
        dlg = self._dialog()
        lines = [x for x in t("about_features", "tr").splitlines() if x.strip()]
        shown = [r.lbl_title.text() for r in dlg._feature_rows if not r.isHidden()]
        self.assertEqual(len(shown), len(lines))
        for text in shown:
            self.assertFalse(text.startswith("•"), text)
        for row in dlg._feature_rows:
            self.assertFalse(row.icon_label.pixmap().isNull())

    def test_shell_button_says_add_or_remove(self) -> None:
        from app.ui import settings_dialog

        if not settings_dialog.SYSTEM_INTEGRATION:
            self.skipTest("yalnızca Windows")
        with mock.patch.object(settings_dialog, "is_installed", return_value=False):
            dlg = self._dialog()
            self.assertEqual(dlg.btn_shell.text(), t("shell_add", "tr"))
            self.assertEqual(dlg.btn_shell.toolTip(), t("shell_on", "tr"))
        with mock.patch.object(settings_dialog, "is_installed", return_value=True):
            dlg._refresh_shell_button()
            self.assertEqual(dlg.btn_shell.text(), t("shell_remove", "tr"))
            self.assertEqual(dlg.btn_shell.accessibleName(), t("shell_off", "tr"))

    def test_arrow_key_summary_replaces_the_old_text_wall(self) -> None:
        dlg = self._dialog()
        caps = [lbl.text() for lbl in dlg.findChildren(QLabel) if lbl.objectName() == "keycap"]
        self.assertEqual(caps, ["←", "→", "Shift", "←", "→", "A", "D"])
        self.assertLess(len(t("settings_autoplay_desc", "tr")), 80, "kısa açıklama")

    def test_every_page_fits_without_scrolling_at_the_minimum_size(self) -> None:
        for lang in ("tr", "en"):
            self.win.set_language(lang)
            dlg = self._dialog()
            dlg.resize(dlg.minimumSize())
            dlg.show()
            self.addCleanup(dlg.close)
            for tab in range(dlg.stack.count()):
                dlg._switch_tab(tab)
                QApplication.processEvents()
                page = dlg.stack.widget(tab)
                lay = page.layout()
                width = dlg.stack.width()
                need = lay.totalHeightForWidth(width) if lay.hasHeightForWidth() else lay.totalMinimumSize().height()
                self.assertLessEqual(need, dlg.stack.height(), (lang, tab, need, dlg.stack.height()))
        self.win.set_language("tr")

    def test_merge_result_is_escaped_and_localized(self) -> None:
        dlg = self._dialog()
        res = {
            "success": True, "merged_count": 1, "total_scanned": 10, "total_images": 6,
            "total_videos": 4, "already_paired": 3,
            "merged_pairs": [{"image": "<b>x</b>.jpg", "old_video": "a&b.mov", "new_video": "<i>y</i>.mov"}],
        }
        dlg._on_merge_finished(res)
        text = dlg.lbl_merge_status.text()
        self.assertNotIn("<b>x</b>", text, "dosya adındaki HTML kaçışlanmalı")
        self.assertIn("&lt;b&gt;x&lt;/b&gt;.jpg", text)
        self.assertIn("a&amp;b.mov", text)

    def test_merge_error_is_escaped(self) -> None:
        dlg = self._dialog()
        dlg._on_merge_finished({"success": False, "errors": ["<script>alert(1)</script>"]})
        self.assertNotIn("<script>", dlg.lbl_merge_status.text())

    def test_rescan_runs_when_merged_folder_is_the_watched_one(self) -> None:
        dlg = self._dialog()
        with tempfile.TemporaryDirectory() as folder:
            self.win._watched_folder = folder
            dlg.txt_folder.setText(folder)
            with mock.patch.object(self.win, "_rescan_active_folder") as rescan:
                dlg._on_merge_finished({"success": True, "merged_count": 0})
                rescan.assert_called_once()
            other = tempfile.mkdtemp()
            self.addCleanup(lambda: __import__("shutil").rmtree(other, True))
            dlg.txt_folder.setText(other)
            with mock.patch.object(self.win, "_rescan_active_folder") as rescan:
                dlg._on_merge_finished({"success": True, "merged_count": 0})
                rescan.assert_not_called()
        self.win._watched_folder = None


if __name__ == "__main__":
    unittest.main()
