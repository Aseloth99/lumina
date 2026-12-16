"""Favoriler: yıldız (F), "Yalnızca Favoriler" süzgeci ve boş favori sayfası (MainWindow'a katılan mixin).

Depo app/core/favorites.py'dedir (Lumina'nın kendi listesi; görüntü dosyasına yazılmaz). Burada yalnızca arayüz var:

* F, alt çubuktaki yıldız ve sağ tık menüleri gösterilen dosyayı (galeride seçili karoyu) favori yapar ya da çıkarır.
  Canlı Fotoğraf fotoğrafıyla sayılır (klasör listesinde zaten fotoğraf durur). Kırpma çerçevesi açıkken yok sayılır;
  düzenleme oturumunda tuval eylemleri gibi nedeni söylenir.
* "Yalnızca Favoriler" Sıralama'nın yanındadır (… menüsü, sağ tık, galeri menüsü, dosya adı kapsülü): ikisi de klasörün
  hangi dosyalarının hangi sırayla gezileceğini belirler. Açıkken `image_files` görünen listedir (gezinme, sayaç, şerit,
  galeri, slayt gösterisi onu kullanır); klasörün tam listesi `_folder_files`'tadır. Gösterilen dosya favori olmasa da
  (süzgeç açıldığında ya da yıldızı kaldırıldığında) kullanıcı ondan ayrılana dek listede kalır (`_fav_keep`):
  fotoğraf elinden alınmaz. Galeride karo, galeriden çıkılana dek yerinde kalır (ızgara seçimin altında kaymaz). Klasörde hiç favori yoksa boş favori sayfası "Tümünü Göster" düğmesiyle çıkar.
* Her pencere ayrı süreçtir: başka pencerenin değişikliği bu pencere etkinleşince görülür (`_fav_check_external`).
* Lumina'nın kendi dosya işlemleri (yeniden adlandır, geri dönüşüm kutusuna taşı, kalıcı sil, klasöre taşı ve bunların
  geri alınması) kaydı izler; dışarıda silinen dosyanın kaydı silinmez (çevrim dışı sürücü).
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtGui import QAction, QColor, QIcon, QKeySequence

from app.core import fileops
from app.core.favorites import FavoritesStore, name_key, path_key
from app.core.matcher import index_after_change
from app.resources import theme as theme_mod
from app.ui.chrome_widgets import EmptyState
from app.ui.icons import favorite_icon, menu_icon

SETTING_KEY = "favorites_only"


class FavoritesEmptyState(EmptyState):
    """Süzgeç açık ama klasörde favori yok: boş ekranla aynı düzen (süs, başlık, tek cümle, düğme)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("favoritesEmpty")
        self.btn_show_all = self.btn_file
        self.btn_folder.hide()

    def refresh_style(self) -> None:
        pal = theme_mod.active_palette()
        self.icon.setPixmap(favorite_icon(True, QColor(pal["accent_text"])).pixmap(44, 44))


class FavoritesMixin:
    favorites: FavoritesStore | None = None
    fav_empty: FavoritesEmptyState | None = None
    _fav_only = False
    _fav_keep: Path | None = None  # süzgeçte favori olmadığı hâlde (gösterildiği için) listede tutulan dosya
    _fav_undo = None  # (silmenin UndoBundle'ı, favori yolları): silme geri alınınca favori de geri gelir
    _fav_counter_style = None

    # ------------------------------------------------------------------ kurulum
    def _init_favorites(self) -> None:
        self.favorites = FavoritesStore()  # dosyaya ilk sorguda dokunulur (boş pencere okumaz)
        self._fav_only = self._setting_bool(SETTING_KEY, False)
        self._fav_keep = None
        self._fav_undo = None
        self._folder_files: list[Path] = []  # klasörün süzülmemiş listesi (süzgeç açıkken image_files'tan farklı)
        self._fav_icons: dict = {}
        self.fav_empty = FavoritesEmptyState()
        self.fav_empty.btn_show_all.clicked.connect(self._fav_show_all)
        self.stage.stack.addWidget(self.fav_empty)

    def _retranslate_favorites(self) -> None:
        if self.fav_empty is not None:
            self.fav_empty.title.setText(self.t("fav_none_here"))
            self.fav_empty.sub.setText(self.t("fav_none_sub"))
            self.fav_empty.btn_show_all.setText(self.t("fav_show_all"))
        self._fav_refresh_chrome()

    # ------------------------------------------------------------------ sorgular
    def is_favorite(self, path: Path | None) -> bool:
        return bool(self.favorites is not None and path is not None and self.favorites.contains(path))

    def _fav_flags(self, files) -> set[str]:
        """`files` içindeki favorilerin yolları (str). Klasör başına bir sorgu: binlerce dosyada da hızlı."""
        store = self.favorites
        if store is None or not files:
            return set()
        by_folder: dict = {}
        out: set[str] = set()
        for path in files:
            parent = path.parent
            names = by_folder.get(parent)
            if names is None:
                names = by_folder[parent] = store.names_in(parent)
            if names and name_key(path.name) in names:
                out.add(str(path))
        return out

    def _fav_view(self, files, keep: Path | None) -> list[Path]:
        flags = self._fav_flags(files)
        return [p for p in files if str(p) in flags or (keep is not None and p == keep)]

    def _fav_empty_wanted(self) -> bool:
        """Boş favori sayfası: süzgeç açık, klasör listelendi ve dosyası var ama görünecek favori yok."""
        return bool(self._fav_only and self._folder_ready and self._folder_files and not self.image_files)

    # ------------------------------------------------------------------ yıldız
    def toggle_favorite(self) -> None:
        """F / alt çubuktaki yıldız: ekranda görünen duruma göre (dolu → çıkar, boş → ekle)."""
        path = self.current_file()
        if path is None or self._crop_active:
            return
        self.set_current_favorite(not self.is_favorite(path))

    def set_current_favorite(self, on: bool) -> None:
        """Gösterilen (galeride seçili) dosyayı favori yap / çıkar. Menüler istenen durumu açıkça verir."""
        path = self.current_file()
        if path is None or self._crop_active or self._edit_blocks_canvas_use():
            return
        if not self.favorites.set(path, on):
            self._flash(self.t("fav_save_fail"))
            return
        if self._fav_only:
            # Süzgeçte yıldızı kaldırılan dosya ekranda kalır; ayrılınca listeden düşer (bkz. _fav_release_keep)
            self._fav_keep = None if on else path
        self._fav_sync_ui()
        self._flash(self.t("fav_added" if on else "fav_removed"), msec=1800)

    def _fav_icon(self, on: bool, color: QColor) -> QIcon:
        key = (on, color.name())
        icon = self._fav_icons.get(key)
        if icon is None:
            icon = self._fav_icons[key] = favorite_icon(on, color)
        return icon

    def _fav_accent(self) -> QColor:
        # accent_text: hem düz hem cam zeminde 4,5:1 okunan vurgu tonu (theme.GLASS_INKS)
        return QColor(theme_mod.palette(self._resolved_theme(), self.accent)["accent_text"])

    def _refresh_fav_button(self) -> None:
        btn = getattr(self, "btn_fav", None)
        if btn is None:
            return
        path = self.current_file()
        on = self.is_favorite(path)
        btn.setIcon(self._fav_icon(on, self._fav_accent() if on else self._toolbar_ink()))
        label = self.t("fav_remove" if on else "fav_add")
        btn.setToolTip(f"{label} (F)")
        btn.setAccessibleName(label)
        btn.setProperty("favorite", "true" if on else "false")
        btn.setEnabled(path is not None)

    def _fav_style_counter(self) -> None:
        """Süzgeç açıkken sayaç vurgu renginde ve ipucu "Yalnızca Favoriler": "1 / 3" klasörün tamamı sanılmasın."""
        lbl = getattr(self, "lbl_counter", None)
        if lbl is None:
            return
        tint = self._fav_accent().name() if self._fav_only else None
        state = (tint, self.lang)
        if state == self._fav_counter_style:
            return
        self._fav_counter_style = state
        lbl.setStyleSheet(f"QLabel#counter {{ color: {tint}; }}" if tint else "")
        lbl.setToolTip(self.t("favorites_only") if tint else "")

    def _fav_sync_details(self) -> None:
        details = getattr(self, "details", None)
        if details is None or not hasattr(details, "set_favorite"):
            return
        on = self.is_favorite(self.current_file())
        details.set_favorite(on, self._fav_icon(True, self._fav_accent()) if on else None, self.t("favorite"))

    def _fav_sync_gallery(self) -> None:
        gallery = getattr(self, "gallery", None)
        if gallery is not None and self._gallery_on:
            gallery.set_favorites(self._fav_flags(self.image_files))

    def _fav_refresh_chrome(self) -> None:
        """Tema / dil / dosya değişti: yıldız düğmesi, sayaç ve Ayrıntılar başlığı."""
        if self.favorites is None:
            return
        self._refresh_fav_button()
        self._fav_style_counter()
        self._fav_sync_details()

    def _fav_sync_ui(self) -> None:
        self._fav_refresh_chrome()
        self._fav_sync_gallery()

    # ------------------------------------------------------------------ menüler
    def _favorite_action(self, parent) -> QAction:
        """Sağ tık menüsü satırı: "Favorilere Ekle" / "Favorilerden Çıkar" (F). Düzenleme oturumunda kapalı (ipucunda
        nedeni)."""
        on = self.is_favorite(self.current_file())
        act = QAction(
            menu_icon("favorite" if on else "favorite_outline"), self.t("fav_remove" if on else "fav_add"), parent
        )
        act.setShortcut(QKeySequence("F"))
        act.triggered.connect(lambda _c=False, want=not on: self.set_current_favorite(want))
        if getattr(self, "_edit_on", False):
            act.setEnabled(False)
            act.setToolTip(self.t("edit_close_first"))
            parent.setToolTipsVisible(True)
        return act

    def _add_favorites_only_action(self, menu) -> QAction | None:
        """Sıralama'nın yanındaki işaretli satır: "Yalnızca Favoriler". Klasör açıkken (boş favori sayfasında da)."""
        if self.current_file() is None and not (self._fav_only and self._folder_files):
            return None
        act = QAction(menu_icon("favorites_only"), self.t("favorites_only"), menu)
        act.setCheckable(True)
        act.setChecked(self._fav_only)
        act.toggled.connect(self.set_favorites_only)
        menu.addAction(act)
        return act

    # ------------------------------------------------------------------ süzgeç
    def _fav_show_all(self) -> None:
        self.set_favorites_only(False)

    def set_favorites_only(self, on: bool) -> None:
        """"Yalnızca Favoriler": geçerli klasörde gezinme ve galeri yalnızca favorileri gösterir; seçim hatırlanır."""
        on = bool(on)
        if on == self._fav_only:
            return
        self.favorites.refresh()
        if on:
            # Süzgeç kapalıyken görünen liste klasörün tam listesidir (yeniden adlandırma/silme işlenmiş hâli)
            self._folder_files = list(self.image_files)
        self._fav_only = on
        self.settings.setValue(SETTING_KEY, on)
        self._fav_rebuild(keep=self.current_file())
        self._fav_refresh_chrome()
        if on and self._folder_ready:  # klasör henüz listelenmediyse liste gelince söylenir (_on_folder_listed)
            self._fav_announce()

    def _fav_announce(self) -> None:
        """Süzgeç açıldı ya da süzgeç açıkken bir klasör açıldı: kısa bilgi ve "Tümünü Göster"."""
        if not self._fav_only or not self.image_files:
            return  # boş favori sayfası durumu kendisi anlatır
        count = len(self._fav_flags(self.image_files))
        text = self.t("fav_filter_on").format(count) if count else self.t("fav_none_here")
        self._flash(text, self.t("fav_show_all"), self._fav_show_all, msec=5000)

    def _fav_listing(self, listed: list[Path], shown: Path | None, pick: str | None) -> list[Path]:
        """Klasör listelendi (`_on_folder_listed`): görünen liste. `shown`: gösterilen dosya, `pick`: listelenince
        seçilecek dosyanın adı (galeride geri alınan silme); süzgeçte favori olmasalar da listede kalırlar."""
        self._folder_files = listed
        self.favorites.refresh()  # başka pencerenin değişikliği (dosya değişmediyse yalnızca bir stat)
        if not self._fav_only:
            self._fav_keep = None
            return list(listed)
        keep = shown
        if pick is not None:
            keep = next((p for p in listed if p.name.lower() == pick), shown)
        view = self._fav_view(listed, keep)
        self._fav_keep = keep if keep is not None and keep in view and not self.is_favorite(keep) else None
        return view

    def _fav_rebuild(self, keep: Path | None, sync: bool = True) -> None:
        """Görünen listeyi klasörün tam listesinden yeniden kur (süzgeç açıldı/kapandı, favoriler başka pencerede
        değişti, süzgeçte tutulan dosyadan ayrılındı). `keep`: favori olmasa da listede kalacak dosya. Gösterilen dosya
        listede kalırsa yeniden yüklenmez (oynatma, düzenleme, yakınlaştırma sürer)."""
        if not self._folder_ready:
            return  # liste gelince _on_folder_listed uygular
        before = self.current_file()
        source = self._folder_files
        view = self._fav_view(source, keep) if self._fav_only else list(source)
        if keep is not None and keep not in view:
            # Klasör listesinde olmayan ama gösterilen dosya (ör. düzenlenirken dışarıda silinen): yerinde kalır
            view.insert(min(max(self.current_idx, 0), len(view)), keep)
        self._fav_keep = keep if self._fav_only and keep is not None and not self.is_favorite(keep) else None
        old_files, old_idx = self.image_files, self.current_idx
        self.image_files = view
        self.current_idx = index_after_change(old_files, old_idx, view)
        if not sync:
            return
        self._sync_chrome()
        self._sync_counter()
        after = self.current_file()
        if after is not None and after != before:
            self._show_browsed()  # boş favori sayfasından çıkıldı ya da gösterilen dosya listeden düştü
        self._fav_sync_ui()

    def _fav_release_keep(self, sync: bool = False) -> None:
        """Süzgeçte tutulan (favori olmayan) dosyadan ayrılındı: artık listeden düşer. `display_current`'tan çağrılır;
        galeride seçim gezinirken karo yerinde kalır (ızgara imlecin altında kaymaz), galeriden çıkınca düşer."""
        keep = self._fav_keep
        if keep is None:
            return
        current = self.current_file()
        if current is not None and current == keep:
            return
        self._fav_keep = None
        if self._fav_only and self._folder_ready and not self.is_favorite(keep):
            self._fav_rebuild(keep=current, sync=sync)

    def _fav_check_external(self) -> None:
        """Pencere etkinleşti: başka bir pencere (süreç) favorileri değiştirdiyse yıldızlar ve süzgeç güncellenir.
        Gösterilen dosya öteki pencerede favoriden çıkarılmış olsa da ekranda kalır."""
        store = self.favorites
        if store is None or not store.refresh():
            return
        if self._fav_only and self._folder_ready:
            self._fav_rebuild(keep=self.current_file())
        else:
            self._fav_sync_ui()

    # ------------------------------------------------------------------ Lumina'nın kendi dosya işlemleri
    def _fav_after_delete(self, paths, bundle=None) -> None:
        """Lumina sildi (geri dönüşüm kutusu ya da kalıcı): kayıtlar düşer. `bundle`: geri alınabilir silmenin yedeği;
        geri alınınca favoriler geri konur (bkz. _fav_after_undo)."""
        removed = self.favorites.remove_many(paths) if self.favorites is not None else []
        if bundle is not None:
            # Yalnızca geri alınabilir silme yedeği değiştirir: arada yapılan kalıcı silme (Shift+Del, yedeği yok)
            # önceki silmenin geri alınabilir favorilerini unutturmasın
            self._fav_undo = (bundle, removed) if removed else None
        if self._fav_keep is not None and any(self._fav_keep == p for p in paths):
            self._fav_keep = None

    def _fav_after_undo(self, bundle, restored) -> None:
        record, self._fav_undo = self._fav_undo, None
        if record is None or record[0] is not bundle or not restored:
            return
        keys = {path_key(p) for p in restored}
        back = [p for p in record[1] if path_key(p) in keys]
        if back and not self.favorites.set_many(back, True):
            self._flash(self.t("fav_save_fail"))

    def _fav_after_rename(self, old: Path, new: Path) -> None:
        if self.favorites is not None and not self.favorites.move([(old, new)]):
            self._flash(self.t("fav_save_fail"))
        self._folder_files = [new if p == old else p for p in self._folder_files]
        if self._fav_keep is not None and self._fav_keep == old:
            self._fav_keep = new

    def _fav_after_move(self, done) -> None:
        """Klasöre taşındı: [(kaynak, hedef)]; favori kaydı dosyayla gider."""
        if done and self.favorites is not None and not self.favorites.move(list(done)):
            self._flash(self.t("fav_save_fail"))

    def _undo_move(self, done) -> list[Path]:
        """Taşımayı geri al (bilgi kapsülündeki düğme): dosyalar ve favori kayıtları özgün yerlerine döner."""
        restored = fileops.undo_move(done)
        back = {path_key(p) for p in restored}
        pairs = [(dst, src) for src, dst in done if path_key(src) in back]
        if pairs and self.favorites is not None:
            self.favorites.move(pairs)
        return restored
