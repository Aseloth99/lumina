"""Lumina Ayarlar Penceresi (1.3 düzeni).

Sol kenar çubuğu tek renk çizgi simgeli sekmeler (Genel, Görünüm, Canlı Fotoğraf, Hakkında) ve altta sürüm. Her sayfa
bir sayfa başlığı ve gruplanmış satırlardan oluşur (Windows 11 Ayarlar düzeni): solda simge ya da onay kutusu, ortada
başlık ve kısa açıklama, sağda kontrol. Değişiklikler anında uygulanır (Kaydet yok). Pencere çerçevesi (özel üst çubuk,
12 px köşe, vurgu çizgisi) diğer pencerelerle aynı `ChromeDialog` tabanından gelir.
"""

from __future__ import annotations

import html
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QIcon
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.matcher import merge_live_photos_by_id
from app.core.registry import is_installed
from app.core.updater import _as_bool
from app.core.version import get_version
from app.resources import theme as theme_mod
from app.resources.locales import language_choices, t
from app.ui.chrome_dialog import ChromeDialog
from app.ui.icons import (
    language_flag_icon,
    play_icon,
    theme_dark_icon,
    theme_light_icon,
    theme_system_icon,
)
from app.ui.settings_icons import settings_icon
from app.ui.smooth_progress import SmoothProgressBar
from app.ui.update_check_ui import UpdateCheckAnimator
from app.ui.updates import UpdateService, get_update_service

if TYPE_CHECKING:
    from app.ui.main_window import MainWindow

# "Sistem Entegrasyonu" (varsayılan uygulama, 'Birlikte aç' kaydı) yalnızca Windows'ta sunulur.
SYSTEM_INTEGRATION = sys.platform == "win32"

ROW_ICON = 18      # satır simgesi = onay kutusu göstergesi (18 px): başlıklar aynı hizadan başlar
ROW_GAP = 10       # simge/gösterge ile başlık arası (onay kutusunun `spacing: 10px` değeri)
ROW_PAD_X = 14
ROW_PAD_Y = 11
CONTROL_WIDTH = 196  # sağdaki açılır kutuların genişliği (dil adları sığar)


class MergeWorker(QObject):
    """Büyük klasörleri arka planda tarayan iş parçacığı."""

    progress = pyqtSignal(int, int, str)
    finished_signal = pyqtSignal(dict)
    finished = pyqtSignal()

    def __init__(self, folder: Path, parent=None) -> None:
        super().__init__(parent)
        self.folder = folder
        self._thread: threading.Thread | None = None
        self._running = False

    def isRunning(self) -> bool:  # noqa: N802
        return self._running

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            def on_progress(cur: int, tot: int, name: str) -> None:
                self.progress.emit(cur, tot, name)

            res = merge_live_photos_by_id(self.folder, progress_callback=on_progress)
            self.finished_signal.emit(res)
        finally:
            self._running = False
            self.finished.emit()

    def wait(self, timeout_ms: int = 0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            timeout_sec = (timeout_ms / 1000.0) if timeout_ms > 0 else None
            self._thread.join(timeout=timeout_sec)
            return not self._thread.is_alive()
        return True


# ------------------------------------------------------------------------------------------------ yapı taşları
class SettingRow(QWidget):
    """Bir ayar satırı: [simge] başlık + açıklama [kontrol]. `body` başlığın altına (aynı hizada) ek içerik alır."""

    def __init__(self, icon: str | None, title: str, desc: str = "", control: QWidget | None = None,
                 parent: QWidget | None = None, control_top: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("setting_row")
        self.icon_name = icon
        outer = QHBoxLayout(self)
        outer.setContentsMargins(ROW_PAD_X, ROW_PAD_Y, ROW_PAD_X, ROW_PAD_Y)
        outer.setSpacing(ROW_GAP)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(ROW_ICON, ROW_ICON)
        self.icon_label.setVisible(icon is not None)
        # simge başlığın ilk satırıyla hizalı (açıklama ya da ek içerik altında uzasa da)
        outer.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        self.lbl_title = QLabel(title, self)
        self.lbl_title.setObjectName("row_title")
        self.lbl_title.setWordWrap(True)
        texts.addWidget(self.lbl_title)
        self.lbl_sub: QLabel | None = None
        if desc:
            self.lbl_sub = QLabel(desc, self)
            self.lbl_sub.setObjectName("card_subtitle")
            self.lbl_sub.setWordWrap(True)
            texts.addWidget(self.lbl_sub)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(6)
        texts.addLayout(self.body)
        outer.addLayout(texts, 1)

        self.control = control
        if control is not None:
            control.setParent(self)
            outer.addWidget(control, 0, Qt.AlignmentFlag.AlignTop if control_top else Qt.AlignmentFlag.AlignVCenter)


class CheckRow(QWidget):
    """Onay kutusu satırı: kutunun kendi yazısı başlıktır (beş uygulamada aynı metinler); açıklama yazının hizasında."""

    def __init__(self, checkbox: QCheckBox, desc: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("setting_row")
        self.checkbox = checkbox
        lay = QVBoxLayout(self)
        lay.setContentsMargins(ROW_PAD_X, ROW_PAD_Y, ROW_PAD_X, ROW_PAD_Y)
        lay.setSpacing(2)
        checkbox.setParent(self)
        lay.addWidget(checkbox)
        self.lbl_sub: QLabel | None = None
        if desc:
            self.lbl_sub = QLabel(desc, self)
            self.lbl_sub.setObjectName("card_subtitle")
            self.lbl_sub.setWordWrap(True)
            self.lbl_sub.setContentsMargins(ROW_ICON + ROW_GAP, 0, 0, 0)
            lay.addWidget(self.lbl_sub)


class SettingGroup(QWidget):
    """İsteğe bağlı grup başlığı + satırları çizgiyle ayrılmış tek kart."""

    def __init__(self, caption: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.lbl_title: QLabel | None = None
        self.lbl_sub: QLabel | None = None
        if caption:
            self.lbl_title = QLabel(caption, self)
            self.lbl_title.setObjectName("group_caption")
            lay.addWidget(self.lbl_title)
        self.card = QFrame(self)
        self.card.setObjectName("setting_card")
        self._rows = QVBoxLayout(self.card)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(0)
        lay.addWidget(self.card)

    def add(self, row: QWidget) -> QWidget:
        if self._rows.count():
            line = QFrame(self.card)
            line.setObjectName("row_divider")
            line.setFixedHeight(1)
            self._rows.addWidget(line)
        row.setParent(self.card)
        self._rows.addWidget(row)
        return row


class SettingsDialog(ChromeDialog):
    """Lumina ayarlar penceresi: kenar çubuklu sekmeler, kaydırmasız sayfalar, anında uygulama."""

    PAGE_GENERAL, PAGE_APPEARANCE, PAGE_LIVE, PAGE_ABOUT = range(4)
    NAV = (("tab_general", "general"), ("tab_appearance", "appearance"), ("tab_live_photo", "live"), ("tab_about", "about"))

    def __init__(self, parent: MainWindow) -> None:
        super().__init__(parent)
        self.main_win: MainWindow = parent
        self._merge_worker: MergeWorker | None = None
        self._texts: list[tuple[QLabel, str]] = []        # (etiket, anahtar): dil değişince yeniden yazılır
        self._row_icons: list[SettingRow] = []

        self.setWindowTitle(self._t("settings_window_title"))
        # En dolu sayfa ("Genel": dil, oynatma, sistem) 36 px kutular ve 12 px ipuçlarıyla ~560 px ister; pencere beş
        # uygulamadaki gibi kaydırmasız kalır
        self.resize(700, 680)
        self.setMinimumSize(660, 680)

        self._build_ui()
        self._apply_style()

    def _t(self, key: str) -> str:
        return t(key, getattr(self.main_win, "lang", "tr"))

    def _label(self, key: str, parent: QWidget, name: str = "", wrap: bool = False) -> QLabel:
        lbl = QLabel(self._t(key), parent)
        if name:
            lbl.setObjectName(name)
        lbl.setWordWrap(wrap)
        self._texts.append((lbl, key))
        return lbl

    def _row(self, icon: str | None, title_key: str, desc_key: str = "", control: QWidget | None = None,
             control_top: bool = False) -> SettingRow:
        row = SettingRow(icon, self._t(title_key), self._t(desc_key) if desc_key else "", control, control_top=control_top)
        self._texts.append((row.lbl_title, title_key))
        if row.lbl_sub is not None:
            self._texts.append((row.lbl_sub, desc_key))
        if icon is not None:
            self._row_icons.append(row)
        return row

    def _check_row(self, checkbox: QCheckBox, desc_key: str = "") -> CheckRow:
        row = CheckRow(checkbox, self._t(desc_key) if desc_key else "")
        if row.lbl_sub is not None:
            self._texts.append((row.lbl_sub, desc_key))
        return row

    def _group(self, caption_key: str = "") -> SettingGroup:
        group = SettingGroup(self._t(caption_key) if caption_key else "")
        if group.lbl_title is not None:
            self._texts.append((group.lbl_title, caption_key))
        return group

    def _page(self, title_key: str | None) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setObjectName("page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(14)
        if title_key:
            # sayfa başlığı (beş uygulamada aynı): nötr 16 px (= 12 pt) / 700
            layout.addWidget(self._label(title_key, page, "section_header"))
        return page, layout

    def _checkbox(self, key: str, checked: bool, slot, tip_key: str = "") -> QCheckBox:
        box = QCheckBox(self._t(key))
        box.setObjectName("card_checkbox")
        if tip_key:
            box.setToolTip(self._t(tip_key))
        box.setChecked(bool(checked))
        box.toggled.connect(slot)
        return box

    # ------------------------------------------------------------------ iskelet
    def _build_ui(self) -> None:
        body_layout = QHBoxLayout(self.body_host)
        body_layout.setContentsMargins(12, 12, 12, 12)
        body_layout.setSpacing(14)

        sidebar = QFrame(self.body_host)
        sidebar.setObjectName("sidebar")
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(8, 8, 8, 10)
        sb_layout.setSpacing(4)

        self.nav_buttons: list[QPushButton] = []
        for idx, (key, _icon) in enumerate(self.NAV):
            btn = QPushButton(self._t(key), sidebar)
            btn.setObjectName("nav_btn")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setFixedHeight(38)
            btn.setIconSize(QSize(18, 18))
            btn.clicked.connect(lambda _=False, i=idx: self._switch_tab(i))
            sb_layout.addWidget(btn)
            self.nav_buttons.append(btn)
        sb_layout.addStretch()
        # Kenar çubuğunun dibinde sürüm (Windows 11 Ayarlar'daki gibi boş kalmasın; Hakkında'yı açmadan görünür)
        self.lbl_sidebar_version = QLabel(f"Lumina {get_version()}", sidebar)
        self.lbl_sidebar_version.setObjectName("hint_label")
        self.lbl_sidebar_version.setContentsMargins(10, 0, 0, 0)
        sb_layout.addWidget(self.lbl_sidebar_version)

        self.sidebar = sidebar
        self._fit_sidebar()
        body_layout.addWidget(sidebar)

        # Sağ içerik sayfaları — kaydırmasız doğrudan sayfalar
        self.stack = QStackedWidget(self.body_host)
        self.stack.setObjectName("stack")
        self.stack.addWidget(self._build_general_page())
        self.stack.addWidget(self._build_appearance_page())
        self.stack.addWidget(self._build_live_photo_page())
        self.stack.addWidget(self._build_about_page())
        body_layout.addWidget(self.stack, stretch=1)

        self.nav_buttons[0].setChecked(True)
        self.stack.setCurrentIndex(0)

    def _fit_sidebar(self) -> None:
        """Seçili sekme kalın yazılır; en uzun ad kalınken de sığsın (TR "Canlı Fotoğraf" 150 px'te kırpılıyordu)."""
        font = QFont(self.nav_buttons[0].font())
        font.setPixelSize(13)
        font.setBold(True)
        text = max(QFontMetrics(font).horizontalAdvance(b.text()) for b in self.nav_buttons)
        # 8 + 8 kenar boşluğu + 2 çerçeve, 3 vurgu çizgisi + 7 sol dolgu, 18 simge + 6 ara, 16 sağ dolgu, 8 nefes payı
        self.sidebar.setFixedWidth(max(168, text + 76))

    def _switch_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
        self._refresh_nav_icons()

    def _colors(self) -> dict:
        return theme_mod.palette(self.main_win._resolved_theme(), getattr(self.main_win, "accent", None))

    # ------------------------------------------------------------------ 1. Genel
    def _build_general_page(self) -> QWidget:
        page, layout = self._page("tab_general")

        # Dil
        self.combo_lang = QComboBox()
        self.combo_lang.setObjectName("card_control")
        self.combo_lang.setMinimumWidth(CONTROL_WIDTH)
        cur_lang = getattr(self.main_win, "lang_choice", self.main_win.lang)
        for code, name in language_choices(include_auto=True, lang=self.main_win.lang):
            self.combo_lang.addItem(language_flag_icon(code), name, code)
        idx = self.combo_lang.findData(cur_lang)
        if idx >= 0:
            self.combo_lang.setCurrentIndex(idx)
        self.combo_lang.currentIndexChanged.connect(self._on_language_changed)
        lang_group = self._group()
        self.card_lang = lang_group.add(self._row("globe", "language", "settings_lang_desc", self.combo_lang))
        layout.addWidget(lang_group)

        # Oynatma: iki kutu + videoda ok tuşlarının özeti (eski uzun açıklama metni yerine tuş kapakları)
        self.card_auto = self._group("playback_card")
        self.chk_autoplay = self._checkbox("autoplay", self.main_win._autoplay_enabled(), self.main_win._set_autoplay)
        self.card_auto.add(self._check_row(self.chk_autoplay, "settings_autoplay_desc"))
        self.chk_resume = self._checkbox("resume_setting", self.main_win._resume_enabled(),
                                         self.main_win._set_resume_enabled, "resume_setting_desc")
        self.card_auto.add(self._check_row(self.chk_resume, "resume_setting_desc"))
        keys_row = self._row("keyboard", "settings_keys_title")
        keys = QGridLayout()
        keys.setContentsMargins(0, 2, 0, 0)
        keys.setHorizontalSpacing(10)
        keys.setVerticalSpacing(6)
        for line, (caps, key) in enumerate(((("←", "→"), "settings_key_arrows"),
                                            (("Shift", "←", "→"), "settings_key_shift"),
                                            (("A", "D"), "settings_key_ad"))):
            cap_box = QHBoxLayout()
            cap_box.setSpacing(4)
            for cap in caps:
                lbl = QLabel(cap, keys_row)
                lbl.setObjectName("keycap")
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                lbl.setMinimumWidth(22)
                cap_box.addWidget(lbl)
            cap_box.addStretch()
            keys.addLayout(cap_box, line, 0, Qt.AlignmentFlag.AlignTop)
            keys.addWidget(self._label(key, keys_row, "card_subtitle", wrap=True), line, 1)
        keys.setColumnStretch(1, 1)
        keys_row.body.addLayout(keys)
        self.card_auto.add(keys_row)
        layout.addWidget(self.card_auto)

        # Sistem Entegrasyonu (yalnızca Windows)
        self.card_sys = None
        if SYSTEM_INTEGRATION:
            self.card_sys = self._group("sys_integration")
            self.btn_defaults = QPushButton(self._t("default_apps_open"))
            self.btn_defaults.setObjectName("action_btn_secondary")
            self.btn_defaults.setToolTip(self._t("default_apps"))
            self.btn_defaults.clicked.connect(self.main_win._open_default_apps)
            self.card_sys.add(self._row("apps", "default_app_row", "settings_default_apps_desc", self.btn_defaults))
            self.btn_shell = QPushButton()
            self.btn_shell.setObjectName("action_btn_secondary")
            self.btn_shell.clicked.connect(self._toggle_shell)
            self.card_sys.add(self._row("open_with", "shell_row", "settings_shell_desc", self.btn_shell))
            self._refresh_shell_button()
            layout.addWidget(self.card_sys)

        layout.addStretch()
        return page

    def _refresh_shell_button(self) -> None:
        if not hasattr(self, "btn_shell"):
            return
        installed = is_installed()
        self.btn_shell.setText(self._t("shell_remove" if installed else "shell_add"))
        self.btn_shell.setToolTip(self._t("shell_off" if installed else "shell_on"))
        self.btn_shell.setAccessibleName(self._t("shell_off" if installed else "shell_on"))

    def _toggle_shell(self) -> None:
        if is_installed():
            self.main_win._remove_shell()
        else:
            self.main_win._add_shell()
        self._refresh_shell_button()

    def _on_language_changed(self, index: int) -> None:
        code = self.combo_lang.itemData(index)
        if code:
            self.main_win.set_language(code)
            self._retranslate_ui()

    # ------------------------------------------------------------------ 2. Görünüm
    def _build_appearance_page(self) -> QWidget:
        page, layout = self._page("tab_appearance")

        # Tema: Sistem, Koyu, Açık (her uygulamada aynı sıra) + Cam Görünümü
        self.combo_theme = QComboBox()
        self.combo_theme.setObjectName("card_control")
        self.combo_theme.setMinimumWidth(CONTROL_WIDTH)
        self.combo_theme.addItem(theme_system_icon(), self._t("system"), "system")
        self.combo_theme.addItem(theme_dark_icon(), self._t("dark"), "dark")
        self.combo_theme.addItem(theme_light_icon(), self._t("light"), "light")
        t_idx = self.combo_theme.findData(self.main_win.theme)
        if t_idx >= 0:
            self.combo_theme.setCurrentIndex(t_idx)
        self.combo_theme.currentIndexChanged.connect(self._on_theme_changed)
        theme_group = self._group()
        self.card_theme = theme_group.add(self._row("theme", "theme", "settings_theme_desc", self.combo_theme))
        # Cam görünümü (varsayılan açık): yüzen yüzeyler arkalarındaki fotoğrafı buzlu cam gibi gösterir; kapalı = düz
        self.chk_glass = self._checkbox("glass_look", self.main_win.glass_look(), self._on_glass_toggled, "glass_look_desc")
        theme_group.add(self._check_row(self.chk_glass, "glass_look_desc"))
        layout.addWidget(theme_group)

        # Renk (vurgu): 10 renk, beş uygulamada aynı anahtarlar ve değerler; seçili rengin adı satırın sağında
        self.lbl_accent_name = QLabel()
        self.lbl_accent_name.setObjectName("hint_label")
        accent_group = self._group()
        self.card_accent = accent_group.add(self._row("accent", "accent", "accent_desc", self.lbl_accent_name, control_top=True))
        dots = QHBoxLayout()
        dots.setSpacing(8)
        dots.setContentsMargins(0, 6, 0, 2)
        self.accent_group = QButtonGroup(self)
        self.accent_group.setExclusive(True)
        self.accent_buttons: dict[str, QPushButton] = {}
        current = theme_mod.normalize_accent(getattr(self.main_win, "accent", None))
        for key in theme_mod.ACCENT_KEYS:
            btn = QPushButton(self.card_accent)
            btn.setCheckable(True)
            btn.setFixedSize(28, 28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setProperty("accent_key", key)
            btn.setChecked(key == current)
            self.accent_group.addButton(btn)
            self.accent_buttons[key] = btn
            btn.clicked.connect(lambda checked, k=key: self._on_accent_changed(k) if checked else None)
            dots.addWidget(btn)
        dots.addStretch()
        self.card_accent.body.addLayout(dots)
        self._refresh_accent_dots()
        layout.addWidget(accent_group)

        layout.addStretch()
        return page

    def _on_theme_changed(self, index: int) -> None:
        code = self.combo_theme.itemData(index)
        if code:
            self.main_win.set_theme(code)
            self._apply_style()

    def _on_glass_toggled(self, on: bool) -> None:
        self.main_win.set_glass_look(bool(on))
        self._apply_style()

    def _on_accent_changed(self, key: str) -> None:
        self.main_win.set_accent(key)
        self._refresh_accent_dots()
        self._apply_style()

    def _selected_accent(self) -> str:
        for key, btn in self.accent_buttons.items():
            if btn.isChecked():
                return key
        return theme_mod.DEFAULT_ACCENT

    def _refresh_accent_dots(self) -> None:
        """Seçili nokta metin renginde halkayla çevrilir (iki temada da görünür); adı satırın sağında yazılır."""
        pal = self._colors()
        selected = self._selected_accent()
        for key, btn in self.accent_buttons.items():
            color = theme_mod.ACCENTS[key]["accent"]
            ring = pal["text"] if key == selected else color
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {color}; border-radius: 14px; border: 2px solid {ring}; padding: 0px; "
                # Qt'de ölçü içerik kutusudur: 24 px + 2 px kenar x2 = 28 px'lik nokta (beş uygulamada aynı)
                "min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px; }"
            )
            name = theme_mod.accent_label(key, self.main_win.lang)
            if key == theme_mod.DEFAULT_ACCENT:
                name = f"{name} {self._t('accent_default')}"
            btn.setToolTip(name)
            btn.setAccessibleName(name)
        self.lbl_accent_name.setText(theme_mod.accent_label(selected, self.main_win.lang))

    # ------------------------------------------------------------------ 3. Canlı Fotoğraf
    def _build_live_photo_page(self) -> QWidget:
        page, layout = self._page("tab_live_photo")

        group = self._group()
        self.card_merge = group
        head = group.add(self._row("live", "merge_section_title", "merge_section_desc"))
        group.lbl_title, group.lbl_sub = head.lbl_title, head.lbl_sub

        folder_row = QWidget()
        folder_row.setObjectName("setting_row")
        folder_layout = QHBoxLayout(folder_row)
        folder_layout.setContentsMargins(ROW_PAD_X, ROW_PAD_Y, ROW_PAD_X, ROW_PAD_Y)
        folder_layout.setSpacing(8)
        self.lbl_folder = self._label("merge_target_folder", folder_row, "row_title")
        folder_layout.addWidget(self.lbl_folder)
        self.txt_folder = QLineEdit(folder_row)
        self.txt_folder.setObjectName("txt_folder")
        cur_folder = getattr(self.main_win, "_watched_folder", None)
        if cur_folder and Path(cur_folder).is_dir():
            self.txt_folder.setText(str(cur_folder))
        else:
            self.txt_folder.setText(str(Path.home() / "Pictures"))
        folder_layout.addWidget(self.txt_folder, stretch=1)
        self.btn_browse = QPushButton(self._t("merge_browse_folder"), folder_row)
        self.btn_browse.setObjectName("action_btn_secondary")
        self.btn_browse.clicked.connect(self._on_browse_folder)
        folder_layout.addWidget(self.btn_browse)
        group.add(folder_row)

        run_row = QWidget()
        run_row.setObjectName("setting_row")
        run_layout = QVBoxLayout(run_row)
        run_layout.setContentsMargins(ROW_PAD_X, ROW_PAD_Y, ROW_PAD_X, ROW_PAD_Y + 1)
        run_layout.setSpacing(10)
        action = QHBoxLayout()
        action.setSpacing(12)
        self.lbl_merge_note = self._label("merge_note", run_row, "hint_label", wrap=True)
        action.addWidget(self.lbl_merge_note, 1)
        self.btn_merge = QPushButton(self._t("merge_btn_start"), run_row)
        self.btn_merge.setObjectName("action_btn_primary")
        self.btn_merge.setFixedHeight(36)
        self.btn_merge.clicked.connect(self._on_start_merge)
        action.addWidget(self.btn_merge, 0, Qt.AlignmentFlag.AlignVCenter)
        run_layout.addLayout(action)

        self.progress_bar = SmoothProgressBar(run_row)
        self.progress_bar.setObjectName("merge_progress")
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        run_layout.addWidget(self.progress_bar)

        self.lbl_merge_status = QLabel(run_row)
        self.lbl_merge_status.setObjectName("merge_status")
        self.lbl_merge_status.setWordWrap(True)
        self.lbl_merge_status.hide()
        run_layout.addWidget(self.lbl_merge_status)
        group.add(run_row)

        layout.addWidget(group)
        layout.addStretch()
        return page

    def _on_browse_folder(self) -> None:
        initial = self.txt_folder.text() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, self._t("open_folder"), initial)
        if selected:
            self.txt_folder.setText(selected)

    def _on_start_merge(self) -> None:
        pal = self._colors()
        folder_str = self.txt_folder.text().strip()
        if not folder_str or not Path(folder_str).is_dir():
            err = theme_mod.message_colors(self.main_win._resolved_theme())["error"]
            self.lbl_merge_status.setText(f"<font color='{err}'>{self._t('merge_no_folder')}</font>")
            self.lbl_merge_status.show()
            return

        target_path = Path(folder_str)

        self.btn_merge.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.lbl_merge_status.setText(f"<font color='{pal['accent_text']}'>{self._t('merge_running')}</font>")
        self.lbl_merge_status.show()

        self._merge_worker = MergeWorker(target_path)
        self._merge_worker.progress.connect(self._on_merge_progress)
        self._merge_worker.finished_signal.connect(self._on_merge_finished)
        self._merge_worker.start()

    def _on_merge_progress(self, current: int, total: int, filename: str) -> None:
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
        muted = self._colors()["text_muted"]
        self.lbl_merge_status.setText(
            f"<font color='{muted}'>{self._t('merge_running')} ({current}/{total})<br><small>{html.escape(filename)}</small></font>"
        )

    def _on_merge_finished(self, res: dict) -> None:
        self.btn_merge.setEnabled(True)
        self.progress_bar.hide()
        pal = self._colors()

        if not res.get("success", False):
            # Dosya adları/hata metinleri rich-text'e girdiğinden kaçışlanır (<, & içerebilir).
            errs = "<br>".join(html.escape(str(e)) for e in res.get("errors", []))
            err = theme_mod.message_colors(self.main_win._resolved_theme())["error"]
            self.lbl_merge_status.setText(
                f"<font color='{err}'><b>{html.escape(self._t('merge_error_title'))}</b><br>{errs}</font>"
            )
            self.lbl_merge_status.show()
            return

        merged_count = res.get("merged_count", 0)
        total_scanned = res.get("total_scanned", 0)
        total_images = res.get("total_images", 0)
        total_videos = res.get("total_videos", 0)
        already_paired = res.get("already_paired", 0)

        color = pal["accent_text"] if merged_count > 0 else pal["text_muted"]
        summary = html.escape(
            self._t("merge_result_summary").format(
                total_scanned, total_images, total_videos, already_paired, merged_count
            )
        ).replace("\n", "<br>")
        msg = f"<font color='{color}'><b>✓ {html.escape(self._t('merge_result_title'))}</b></font><br>{summary}"
        pairs = res.get("merged_pairs", [])
        if merged_count > 0 and pairs:
            e = html.escape
            pairs_detail = "<br>".join(
                f"<small>• {e(str(p['image']))} ↔ {e(str(p['old_video']))} → <b>{e(str(p['new_video']))}</b></small>"
                for p in pairs[:5]
            )
            if len(pairs) > 5:
                pairs_detail += f"<br><small>{html.escape(self._t('merge_more_pairs').format(len(pairs) - 5))}</small>"
            msg += f"<br><br>{pairs_detail}"

        self.lbl_merge_status.setText(msg)
        self.lbl_merge_status.show()

        # Ana pencerenin izlediği klasörde birleştirme yapıldıysa listeyi yenile
        folder_str = self.txt_folder.text().strip()
        watched = getattr(self.main_win, "_watched_folder", None)
        try:
            same = bool(watched) and Path(folder_str).resolve() == Path(watched).resolve()
        except OSError:
            same = False
        if same:
            self.main_win._rescan_active_folder()

    # ------------------------------------------------------------------ 4. Hakkında
    def _build_about_page(self) -> QWidget:
        page, layout = self._page(None)

        # Kimlik kartı: simge, ad, sürüm, site bağlantısı
        hero = QFrame(page)
        hero.setObjectName("setting_card")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(16, 14, 16, 14)
        hero_layout.setSpacing(14)
        self.lbl_app_icon = QLabel(hero)
        self.lbl_app_icon.setFixedSize(48, 48)
        hero_layout.addWidget(self.lbl_app_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.lbl_app = QLabel("Lumina", hero)
        self.lbl_app.setObjectName("section_header")  # nötr 16 px (= 12 pt) / 700: beş uygulamada aynı sayfa başlığı
        names.addWidget(self.lbl_app)
        self.lbl_ver = QLabel(self._t("about_version_line").format(get_version()), hero)
        self.lbl_ver.setObjectName("about_version")
        self.lbl_ver.setWordWrap(True)
        names.addWidget(self.lbl_ver)
        from app.core.remote_notice import SITE_URL
        from app.ui.link_label import LinkLabel

        self.link_site = LinkLabel("macik.com.tr", SITE_URL, hero)
        names.addWidget(self.link_site, 0, Qt.AlignmentFlag.AlignLeft)
        hero_layout.addLayout(names, 1)
        layout.addWidget(hero)

        # Öne çıkanlar: her satırda vurgu renginde tik
        self.features = self._group("about_highlights")
        self.features._rows.setContentsMargins(0, 4, 0, 4)
        self._feature_rows: list[SettingRow] = []
        self._fill_features()
        layout.addWidget(self.features)

        # Güncellemeler: iki kutu her uygulamada aynı ("Otomatik Kontrol Et" + "Otomatik Kur"; kur, kontrol kapalıyken pasif)
        self.card_update = self._group("update_group")
        service = get_update_service()
        settings = self.main_win.settings
        self.chk_auto_check = self._checkbox("auto_update_check", _as_bool(settings.value("auto_update_check", True)),
                                             self._on_auto_check_toggled, "auto_update_install_tip")
        self.card_update.add(self._check_row(self.chk_auto_check))
        self.chk_auto_install = self._checkbox("auto_update_install", UpdateService.auto_install_setting(settings),
                                               lambda on: settings.setValue("auto_update_install", bool(on)),
                                               "auto_update_install_tip")
        self.chk_auto_install.setEnabled(self.chk_auto_check.isChecked())
        install_row = self._check_row(self.chk_auto_install, "auto_update_install_tip")
        self.lbl_update_hint = install_row.lbl_sub
        self.lbl_update_hint.setObjectName("hint_label")
        self.card_update.add(install_row)

        status_row = QWidget()
        status_row.setObjectName("setting_row")
        update_row = QHBoxLayout(status_row)
        update_row.setContentsMargins(ROW_PAD_X, ROW_PAD_Y, ROW_PAD_X, ROW_PAD_Y)
        update_row.setSpacing(12)
        self.btn_update = QPushButton(self._t("check_btn"), status_row)
        self.btn_update.setObjectName("action_btn_secondary")
        self.btn_update.setFixedHeight(36)
        self.btn_update.clicked.connect(self._on_check_updates_clicked)
        update_row.addWidget(self.btn_update)
        self.lbl_update_status = QLabel("", status_row)
        self.lbl_update_status.setWordWrap(True)
        update_row.addWidget(self.lbl_update_status, 1)
        # Yeni sürüm bekliyorsa durum satırının yerini "↑  Güncelle · vX" alır (FlexiKey/TransferTCP ile aynı): başlıktaki ↑
        # ile aynı güncelleme penceresini açar, tıklamak kendiliğinden kurmaz. Ayarlar açıkken teklif gelirse canlı görünür.
        self._shown_update_version = ""
        self._update_failed = False  # sessiz güncelleme bu sürümde başarısız: durum satırı + "Tekrar Dene"
        self._fail_line_shown = False
        self.btn_open_update = QPushButton(status_row)
        self.btn_open_update.setObjectName("action_btn_primary")
        self.btn_open_update.setFixedHeight(36)
        self.btn_open_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_update.clicked.connect(self._open_pending_update)
        self.btn_open_update.hide()
        update_row.addWidget(self.btn_open_update)
        update_row.addStretch()
        self.card_update.add(status_row)
        layout.addWidget(self.card_update)
        self.update_check = UpdateCheckAnimator(self.btn_update, self.lbl_update_status, self)

        if service is not None:
            service.manual_result.connect(self._on_manual_update_result)
            pending = getattr(service, "_pending", None)
            if pending:  # sessiz denetim zaten yeni sürüm bulmuş
                failure = getattr(service, "silent_failure", None)
                self._update_failed = bool(callable(failure) and failure() is not None)
                self.show_pending_update(str(pending.get("version", "")))

        layout.addStretch()
        return page

    def _feature_lines(self) -> list[str]:
        return [line.strip().lstrip("•").strip() for line in self._t("about_features").splitlines() if line.strip()]

    def _fill_features(self) -> None:
        """Öne çıkanlar satırlarını yazar (dil değişince de); satır sayısı dile göre değişirse eksik satır eklenir,
        fazlası gizlenir (satırlar arasında çizgi yok: tek liste)."""
        lines = self._feature_lines()
        while len(self._feature_rows) < len(lines):
            row = SettingRow("check", "")
            row.layout().setContentsMargins(ROW_PAD_X, 5, ROW_PAD_X, 5)
            row.lbl_title.setObjectName("feature_text")
            row.setParent(self.features.card)
            self.features._rows.addWidget(row)
            self._feature_rows.append(row)
        for i, row in enumerate(self._feature_rows):
            row.setVisible(i < len(lines))
            if i < len(lines):
                row.lbl_title.setText(lines[i])

    def _on_auto_check_toggled(self, on: bool) -> None:
        self.main_win.settings.setValue("auto_update_check", bool(on))
        self.chk_auto_install.setEnabled(bool(on))

    def _on_check_updates_clicked(self) -> None:
        if self.update_check.running:
            return
        service = get_update_service()
        self.update_check.start(self._t("checking_updates"))
        if service is None:
            self.update_check.finish("fail", self._t("update_status_failed"))
            return
        service.check_now("settings")

    def _on_manual_update_result(self, origin: str, kind: str, text: str) -> None:
        if origin != "settings":
            return
        if kind == "new":
            service = get_update_service()
            version = str((getattr(service, "_pending", None) or {}).get("version", "")) if service is not None else ""
            if version:  # durum metni yerine "↑  Güncelle · vX" düğmesi
                self.update_check.cancel()
                self.show_pending_update(version)
                return
        self.update_check.finish(kind, text)

    def show_pending_update(self, version: str) -> None:
        """Yeni sürüm varsa "↑  Güncelle · vX" düğmesi durum metninin yerini alır; yoksa durum metni geri gelir.
        Sessiz güncelleme başarısız olduysa durum satırı "✕  Güncelleme kurulamadı" der ve düğme "Tekrar Dene" olur."""
        version = str(version or "")
        self._shown_update_version = version
        failed = bool(version) and self._update_failed
        self.btn_open_update.setVisible(bool(version))
        self.lbl_update_status.setVisible(not version or failed)
        if failed:
            self.btn_open_update.setText(self._t("update_retry"))
            self.btn_open_update.setToolTip(self._t("update_failed_tip"))
            if not self.update_check.running:
                self.update_check.finish("fail", self._t("update_silent_failed"))
                self._fail_line_shown = True
        elif version:
            self.btn_open_update.setText("↑  " + self._t("update_pill").format(version))
            self.btn_open_update.setToolTip(self._t("update_pill_tip").format(version))
        if not failed and self._fail_line_shown:  # hata geçti: eski "kurulamadı" satırı kalmasın
            self._fail_line_shown = False
            self.lbl_update_status.setText("")
            self.lbl_update_status.setStyleSheet("")

    def mark_update_available(self, available: bool = True, version: str = "") -> None:
        """Güncelleme hizmeti (`_sync_windows`) açık pencerelere teklifi bildirir: Ayarlar açıkken gelirse düğme canlı belirir."""
        self.show_pending_update(version if available else "")

    def mark_update_failed(self, failed: bool = True) -> None:
        """Güncelleme hizmeti sessiz güncellemenin başarısız olduğunu (ya da hatanın geçtiğini) bildirir."""
        self._update_failed = bool(failed)
        self.show_pending_update(self._shown_update_version)

    def _open_pending_update(self) -> None:
        """Ayarlar kapanır ve başlıktaki ↑ ile aynı güncelleme penceresi açılır: Ayarlar kalıcı (modal) olduğundan
        üstünde açılan güncelleme penceresiyle ikisi birden açık kalmasın (FlexiKey ile aynı akış). Düğme "Tekrar Dene"
        ise pencere açılır açılmaz yeniden dener."""
        window = self.main_win
        retry = self._update_failed
        self.close()
        if window is not None:
            QTimer.singleShot(0, window._retry_failed_update if retry else window._open_pending_update)

    # ------------------------------------------------------------------ dil
    def _retranslate_ui(self) -> None:
        self.setWindowTitle(self._t("settings_window_title"))
        for btn, (key, _icon) in zip(self.nav_buttons, self.NAV):
            btn.setText(self._t(key))
        self._fit_sidebar()
        for label, key in self._texts:
            label.setText(self._t(key))

        self.combo_theme.blockSignals(True)
        self.combo_theme.setItemText(0, self._t("system"))
        self.combo_theme.setItemText(1, self._t("dark"))
        self.combo_theme.setItemText(2, self._t("light"))
        self.combo_theme.blockSignals(False)
        for box, key, tip in ((self.chk_glass, "glass_look", "glass_look_desc"),
                              (self.chk_autoplay, "autoplay", ""),
                              (self.chk_resume, "resume_setting", "resume_setting_desc"),
                              (self.chk_auto_check, "auto_update_check", "auto_update_install_tip"),
                              (self.chk_auto_install, "auto_update_install", "auto_update_install_tip")):
            box.setText(self._t(key))
            if tip:
                box.setToolTip(self._t(tip))
        self._refresh_accent_dots()

        if getattr(self, "card_sys", None) is not None:
            self.btn_defaults.setText(self._t("default_apps_open"))
            self.btn_defaults.setToolTip(self._t("default_apps"))
            self._refresh_shell_button()

        self.btn_browse.setText(self._t("merge_browse_folder"))
        self.btn_merge.setText(self._t("merge_btn_start"))
        self.lbl_ver.setText(self._t("about_version_line").format(get_version()))
        self._fill_features()
        self._apply_feature_icons()
        if not self.update_check.running:
            self.btn_update.setText(self._t("check_btn"))
            if not self._fail_line_shown:  # son denetimin sonucu eski dilde kalmasın (kalıcı hata satırı aşağıda yeniden yazılır)
                self.lbl_update_status.setText("")
                self.lbl_update_status.setStyleSheet("")
        if self._merge_worker is None or not self._merge_worker.isRunning():
            self.lbl_merge_status.hide()  # bitmiş eşleştirmenin özeti eski dilde kalmasın (sürüyorsa sıradaki adım yazar)
            self.lbl_merge_status.setText("")
        self.show_pending_update(self._shown_update_version)

    # ------------------------------------------------------------------ görünüm
    def _palette_refreshed(self) -> None:
        """ChromeDialog: tema/vurgu pencere açıkken değişti; gövde stilini ve renge bağlı simgeleri yenile."""
        self._apply_style()

    def _dpr(self) -> float:
        return max(1.0, float(self.devicePixelRatioF() or 1.0))

    def _set_icon(self, label: QLabel, icon: QIcon, size: int) -> None:
        label.setPixmap(icon.pixmap(QSize(size, size), self._dpr()))

    def _nav_colors(self) -> tuple[str, str]:
        """(seçili değil, seçili) sekme simgesi rengi: soluk yazı / seçili sekmenin vurgu tonlu yazısı (stille aynı)."""
        pal = self._colors()
        dark = pal["is_dark"]
        tint = theme_mod.mix(pal["surface"], pal["accent"], 0.16 if dark else 0.13)
        ink = theme_mod.readable(pal["accent_hi"] if dark else pal["accent2"], tint, 4.5)
        return pal["text_muted"], ink

    def _refresh_nav_icons(self) -> None:
        idle, active = self._nav_colors()
        for btn, (_key, icon) in zip(self.nav_buttons, self.NAV):
            btn.setIcon(settings_icon(icon, active if btn.isChecked() else idle))

    def _apply_feature_icons(self) -> None:
        accent = self._colors()["accent_text"]
        for row in self._feature_rows:
            self._set_icon(row.icon_label, settings_icon("check", accent), ROW_ICON)

    def _apply_style(self) -> None:
        pal = self._colors()
        self.body_host.setStyleSheet(theme_mod.dialog_stylesheet(self.main_win._resolved_theme(), getattr(self.main_win, "accent", None)))
        self._refresh_nav_icons()
        for row in self._row_icons:
            self._set_icon(row.icon_label, settings_icon(row.icon_name, pal["ink"]), ROW_ICON)
        self._apply_feature_icons()
        self.btn_browse.setIcon(settings_icon("folder", pal["ink"]))
        self.btn_merge.setIcon(play_icon(18, QColor(pal["on_fill"])))
        from app.resources.brand import ensure_app_icon

        size = self.lbl_app_icon.width()
        self.lbl_app_icon.setPixmap(QIcon(str(ensure_app_icon())).pixmap(QSize(size, size), self._dpr()))
        self.link_site.refresh_style()
        self._refresh_accent_dots()
        self._refresh_shell_button()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_style()  # ekranın ölçeği belli: simgeler bu DPR'de keskin çizilir
