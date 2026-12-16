"""İşaretle kipi: ana pencereye katılan mixin (giriş noktaları, kayıt, panoya kopyalama, ayrılırken sorma).

Kip, düzenleme oturumundan ayrıdır ve her zaman diskteki ÖZGÜN dosyanın üstüne çizer: düzenleme paneli açıksa önce o
kapatılır (kaydedilmemiş ayar varsa her zamanki soru sorulur, `_edit_guard`). Kip açıkken tuval gizlenir, sahneyi
`MarkupOverlay` kaplar; alt çubuk kapalıdır (tam ekranda gizli), pencere kısayolları çalışmaz (F11, Alt+F4, Ctrl+Q
dışında). Gezinme, galeri, pencereyi kapatma gibi ayrılmalar `_edit_guard` üzerinden geçtiği için işaret varsa önce
sorulur: Kopya Olarak Kaydet / Kaydetme / İptal.

Kayıt düzenlemenin kopya kaydıyla aynı kuralları izler: ad `_edit_copy_dest` ("ad (düzenlenmiş).jpg"; salt okunur
klasörde Resimler), kaynak `image_edit.load_edit_source` (gerçek tam çözünürlüklü pikseller, EXIF yönü uygulanmış),
üst bilgi `finish_metadata`, atomik yazma, `EditWorker` ile arka planda; bitince "Göster" düğmeli bildirim. Görünüm
döndürmesi (R / L) görülen hâliyle kopyaya geçer.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QImage, QKeySequence, QTransform
from PyQt6.QtWidgets import QApplication

from app.core import markup
from app.core.edit_worker import EditWorker
from app.core.win_shell import reveal_in_explorer
from app.ui.message_box import MessageBox

_TOOL_TEXT_KEYS = {
    "pen": "markup_pen", "highlighter": "markup_highlighter", "arrow": "markup_arrow", "rect": "markup_rect",
    "ellipse": "markup_ellipse", "text": "markup_text", "blur": "markup_blur",
}


class MarkupSessionMixin:
    _markup_active = False
    _markup_overlay = None
    _markup_busy = False  # kayıt / panoya kopyalama sürüyor
    _markup_path: Path | None = None
    _markup_rotation = 0  # kip açılırken devralınan görünüm döndürmesi (saat yönünde derece)
    _markup_gen = 0
    _markup_sig = None  # kip açılırken dosyanın (boyut, mtime): değiştiyse işaretler yanlış yere düşer
    _markup_source_gone = False  # dosya işaretlerken dışarıdan silindi / taşındı (listede yerinde tutuluyor)

    @staticmethod
    def _markup_file_sig(path: Path | None):
        try:
            st = path.stat() if path is not None else None
        except OSError:
            return None
        return None if st is None else (st.st_size, st.st_mtime_ns)

    def _markup_source_changed(self) -> bool:
        """Dosya kip açıldıktan sonra değişti mi (başka pencere döndürmeyi kaydetti, başka program kırptı…)."""
        return self._markup_file_sig(self._markup_path) != self._markup_sig

    # ------------------------------------------------------------------ metinler
    def _markup_texts(self) -> dict[str, str]:
        t = self.t
        texts: dict[str, str] = {}
        for tool, key in _TOOL_TEXT_KEYS.items():
            texts[f"name_{tool}"] = t(key)
            texts[f"tool_{tool}"] = f"{t(key)} ({markup.TOOL_KEYS[tool]})"
        for index, (name, _color) in enumerate(markup.COLORS):
            texts[f"color_name_{name}"] = t(f"markup_color_{name}")
            texts[f"color_{name}"] = f"{t(f'markup_color_{name}')} ({index + 1})"
        for level in range(markup.WIDTH_LEVELS):
            label = t(f"markup_size_{level + 1}")
            texts[f"size_name_{level}"] = f"{t('markup_size')}: {label}"
            texts[f"size_{level}"] = f"{t('markup_size')}: {label} ([ ])"
        texts["undo"] = t("undo")
        texts["undo_tip"] = f"{t('undo')} (Ctrl+Z)"
        texts["redo"] = t("markup_redo")
        texts["redo_tip"] = f"{t('markup_redo')} (Ctrl+Y)"
        texts["clear"] = t("markup_clear")
        texts["clear_tip"] = t("markup_clear")
        texts["copy"] = t("markup_copy")
        texts["copy_tip"] = f"{t('markup_copy')} (Ctrl+C)"
        texts["cancel"] = t("markup_cancel")
        texts["cancel_tip"] = f"{t('markup_cancel')} (Esc)"
        texts["save"] = t("markup_save")
        texts["save_tip"] = f"{t('markup_save_tip')} (Ctrl+S)"
        texts["placeholder"] = t("markup_text_placeholder")
        texts["toolbar"] = t("markup_tools")
        return texts

    def _edit_texts(self) -> dict[str, str]:
        texts = super()._edit_texts()
        texts["markup"] = self.t("markup")
        texts["markup_tip"] = f"{self.t('markup_tip')} (P)"
        return texts

    def _retranslate_edit_panel(self) -> None:
        super()._retranslate_edit_panel()
        if self._markup_overlay is not None:
            self._markup_overlay.set_texts(self._markup_texts())

    def _build_edit_panel(self):
        panel = super()._build_edit_panel()
        panel.markup_requested.connect(self.start_markup)
        return panel

    # ------------------------------------------------------------------ uygunluk
    def _can_edit(self) -> bool:
        return not self._markup_active and super()._can_edit()

    def _can_crop(self) -> bool:
        return not self._markup_active and super()._can_crop()

    def _markup_offered(self) -> bool:
        """Menülerde İşaretle satırı gösterilir mi: düzenlenebilen durağan görüntü (video, GIF, .livp, SVG değil)."""
        return bool(not self._gallery_on and self._edit_supported(self.current_file()))

    def _can_markup(self) -> bool:
        """Menü satırı etkin mi: görüntü yüklü ve gösteriliyor (`_can_edit` koşulları). Canlı Fotoğraf oynuyorsa da
        etkindir (Düzenle gibi): `start_markup` önce oynatmayı durdurur."""
        playing = bool(self._playing or self._opening_play or self.player.is_paused)
        return bool(
            not self._markup_active
            and not getattr(self, "_rotation_saving", False)
            and (self._edit_on or playing or self._can_edit())
        )

    # ------------------------------------------------------------------ aç / kapat
    def start_markup(self) -> None:
        if self._markup_active or not self._markup_offered():
            return
        if getattr(self, "_rotation_saving", False):
            self._flash(self.t("edit_saving"))
            return
        if self._edit_on and not self._edit_guard(self.start_markup):
            return  # vazgeçildi ya da kopya kaydediliyor (kayıt bitince yeniden çağrılır)
        if self._playing or self._opening_play or self.player.is_paused:
            # Canlı Fotoğraf oynuyor / açılıyor / duraklatılmış: önce durur (Düzenle ile aynı), çizim fotoğrafın üstünde
            self._stop_playback()
        if self._crop_active:
            self._cancel_crop()
        if not self._can_edit():
            return
        self._stop_slideshow()
        if self._full_image_missing():  # hızlı kare gösteriliyorsa kip tam çözünürlükle açılsın
            return
        self._markup_begin()

    def _markup_begin(self) -> None:
        from app.ui.markup_overlay import MarkupOverlay

        path = self.current_file()
        base: QImage = self._shown_image[1]
        rotation = int(getattr(self.canvas, "_rotation", 0)) % 360
        if rotation:
            base = base.transformed(QTransform().rotate(rotation), Qt.TransformationMode.FastTransformation)
        self._markup_gen += 1
        self._markup_active = True
        self._markup_busy = False
        self._markup_path = path
        self._markup_rotation = rotation
        self._markup_sig = self._markup_file_sig(path)
        self._markup_source_gone = False
        # Katman sahnenin yığınına (QStackedWidget) konur, sahneye değil: video yüzeyi yerel bir pencere olduğu için yığın
        # da yerel penceredir ve sahnenin tamamını örter. Windows fareyi o yerel pencereye verir, Qt de olayı yalnızca
        # onun içindeki widget'lara dağıtır: sahnenin doğrudan çocuğu olan katman görünse de tık ona hiç ulaşmazdı
        # (1.3.0'da araç çubuğu ve çizim çalışmıyordu). Kırpma çerçevesi de aynı yığının içindedir (tuvalin çocuğu).
        overlay = MarkupOverlay(self.stage.stack, base, self._markup_texts())
        overlay.cancel_requested.connect(self._markup_request_close)
        overlay.save_requested.connect(self._markup_save)
        overlay.copy_requested.connect(self._markup_copy)
        self._markup_overlay = overlay
        self.canvas.hide()  # tuvalin hiçbir fare eylemi (sürükleme, yakınlaştırma, çift tık) işlemez
        self.bottom_dock.setEnabled(False)
        host = getattr(self, "_dock_host", None)
        if self.isFullScreen() and host is not None:
            host.hide()  # tam ekranda alt çubuk çizim alanının altını örtmesin
        overlay.show()
        overlay.raise_()
        overlay.setFocus(Qt.FocusReason.OtherFocusReason)

    def _markup_end(self) -> None:
        overlay, self._markup_overlay = self._markup_overlay, None
        if not self._markup_active and overlay is None:
            return
        self._markup_active = False
        self._markup_busy = False
        self._markup_gen += 1
        self._markup_path = None
        if overlay is not None:
            had_focus = overlay.isAncestorOf(self.focusWidget()) or self.focusWidget() is overlay
            overlay.hide()
            overlay.deleteLater()
        else:
            had_focus = False
        if self.stage.stack.currentWidget() is self.canvas:
            self.canvas.show()
        self.bottom_dock.setEnabled(True)
        if self.isFullScreen():
            self._show_fullscreen_chrome()
        if had_focus or self.focusWidget() is None:
            self.canvas.setFocus()
        if self._markup_source_gone:
            # dışarıdan silinen dosya işaretler korunsun diye listede tutuluyordu: şimdi yeniden listele, düşsün
            self._markup_source_gone = False
            self._dir_watch_timer.start(0)
        if getattr(self, "_edit_autoplay_held", False) and not self._edit_on:
            # İşaretlerken ertelenen Canlı Fotoğraf otomatik oynatması: kip kapanınca denenir (ertelenir: kapanış
            # gezinme / pencere kapanışı için olduysa o iş önce tamamlansın)
            self._edit_autoplay_held = False
            QTimer.singleShot(0, self._edit_retry_autoplay)

    def _markup_request_close(self) -> None:
        """İptal / Esc: işaret varsa sorar."""
        self._markup_guard(None)

    def _markup_ask_unsaved(self) -> str:
        """"save" | "discard" | "cancel" (düzenlemenin kutusuyla aynı düğmeler)."""
        box = MessageBox(self)
        box.setIcon(MessageBox.Icon.Question)
        box.setWindowTitle(self.t("edit_unsaved_title"))
        box.setText(self.t("markup_unsaved_text"))
        save = box.addButton(self.t("edit_save_copy"), MessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(self.t("edit_discard"), MessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(MessageBox.StandardButton.Cancel)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        if sip.isdeleted(box):
            return "cancel"
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is save:
            return "save"
        if clicked is discard:
            return "discard"
        return "cancel"

    def _markup_guard(self, proceed=None) -> bool:
        """Kipten ayrılmadan önce. True: ayrılınabilir (kip kapandı). False: kalınır (vazgeçildi ya da kopya
        kaydediliyor; kayıt bitince `proceed` çağrılır). İşaret yoksa sormadan kapatır."""
        if not self._markup_active:
            return True
        if self._markup_busy:
            self._flash(self.t("edit_saving"), msec=15_000)
            return False
        overlay = self._markup_overlay
        if overlay is None or not overlay.has_marks():
            self._markup_end()
            return True
        choice = self._markup_ask_unsaved()
        if not self._markup_active:
            return choice == "discard"
        if choice == "discard":
            self._markup_end()
            return True
        if choice == "save":
            self._markup_save(then=proceed)
        return False

    def _edit_guard(self, proceed=None) -> bool:
        if self._markup_active and not self._markup_guard(proceed):
            return False
        return super()._edit_guard(proceed)

    def _edit_keep_missing_source(self, files: list, old_idx: int) -> bool:
        """Klasör yeniden listelendi. İşaretlenen dosya listede yoksa (başka program sildi / taşıdı) ve işaret varsa kip
        SORMADAN KAPANMAZ (Düzenle ile aynı): dosya listede yerinde tutulur, durum bir kez bildirilir; dosya geri
        konursa kaydedilebilir. Kip kapanınca klasör yeniden listelenir ve kayıp dosya düşer."""
        path = self._markup_path
        overlay = self._markup_overlay
        if self._markup_active and path is not None and overlay is not None and (overlay.has_marks() or self._markup_busy):
            from app.core.image_loader import same_path_text

            if not any(same_path_text(str(item), str(path)) for item in files):
                files.insert(min(max(int(old_idx), 0), len(files)), path)
            gone = not path.is_file()
            if gone and not self._markup_source_gone:
                self._flash(self.t("edit_source_missing"), msec=6000)
            self._markup_source_gone = self._markup_source_gone or gone
            return gone
        return super()._edit_keep_missing_source(files, old_idx)

    def _edit_abort(self) -> None:
        """Başka bir dosya gösterilmek üzere: kip de sessizce kapanır."""
        if self._markup_active:
            self._markup_end()
        super()._edit_abort()

    def _edit_blocks_canvas_use(self) -> bool:
        if self._markup_active:
            self._flash(self.t("edit_close_first"))
            return True
        return super()._edit_blocks_canvas_use()

    def _export_blocked_by_edit(self) -> bool:
        overlay = self._markup_overlay
        if self._markup_active and (self._markup_busy or (overlay is not None and overlay.has_marks())):
            return True
        return super()._export_blocked_by_edit()

    # ------------------------------------------------------------------ kaydet / kopyala
    def _markup_save(self, then=None) -> bool:
        overlay = self._markup_overlay
        if not self._markup_active or overlay is None or self._markup_busy or not overlay.has_marks():
            return False
        from app.ui.edit_session import core_error_text

        path = self._markup_path
        if path is None or not path.is_file():
            MessageBox.warning(self, self.t("error"), self.t("edit_source_missing"))
            return False
        if self._markup_source_changed():
            MessageBox.warning(self, self.t("error"), self.t("markup_source_changed"))
            return False
        shapes = overlay.shapes()
        try:
            dest = self._edit_copy_dest(path, overlay.base_has_alpha())
        except Exception as exc:  # noqa: BLE001
            MessageBox.warning(self, self.t("error"), self.t("edit_fail").format(core_error_text(str(exc), self.lang)))
            return False
        self._markup_busy = True
        overlay.set_busy(True)
        self._flash(self.t("edit_saving"), msec=15_000)
        gen, model, rotation = self._markup_gen, overlay.model_size(), self._markup_rotation
        work = lambda: markup.save_marked(path, shapes, model, rotation, dest)  # noqa: E731
        worker = EditWorker(work, self._next_edit_token())
        worker.signals.done.connect(lambda _res, err, _tok, d=dest, g=gen, fn=then: self._on_markup_saved(err, d, g, fn))
        self.pool.start(worker)
        return True

    def _on_markup_saved(self, err: str, dest: Path, gen: int, then=None) -> None:
        from app.ui.edit_session import core_error_text

        live = self._markup_active and gen == self._markup_gen
        if live:
            self._markup_busy = False
            if self._markup_overlay is not None:
                self._markup_overlay.set_busy(False)
        if err:
            self._toast.hide()
            MessageBox.warning(self, self.t("error"), self.t("edit_fail").format(core_error_text(err, self.lang)))
            return
        if live:
            self._markup_end()
        self._flash(self.t("edit_saved").format(dest.name), self.t("show"), lambda d=dest: reveal_in_explorer(d), msec=5000)
        if then is not None and live:
            then()

    def _markup_copy(self) -> None:
        overlay = self._markup_overlay
        if not self._markup_active or overlay is None or self._markup_busy:
            return
        path = self._markup_path
        if path is None or not path.is_file():
            MessageBox.warning(self, self.t("error"), self.t("edit_source_missing"))
            return
        if self._markup_source_changed():
            MessageBox.warning(self, self.t("error"), self.t("markup_source_changed"))
            return
        shapes, model, rotation = overlay.shapes(), overlay.model_size(), self._markup_rotation
        self._markup_busy = True
        overlay.set_busy(True)
        gen = self._markup_gen
        worker = EditWorker(lambda: markup.clipboard_image(path, shapes, model, rotation), self._next_edit_token())
        worker.signals.done.connect(lambda res, err, _tok, g=gen: self._on_markup_copied(res, err, g))
        self.pool.start(worker)

    def _on_markup_copied(self, image, err: str, gen: int) -> None:
        from app.ui.edit_session import core_error_text

        if self._markup_active and gen == self._markup_gen:
            self._markup_busy = False
            if self._markup_overlay is not None:
                self._markup_overlay.set_busy(False)
        if err or not isinstance(image, QImage) or image.isNull():
            MessageBox.warning(
                self, self.t("error"), self.t("markup_copy_fail").format(core_error_text(err or "?", self.lang))
            )
            return
        QApplication.clipboard().setImage(image)
        self._flash(self.t("copied_image"), msec=1800)

    # ------------------------------------------------------------------ klavye
    _MARKUP_PASS = frozenset({"F11", "Ctrl+Q", "Alt+F4"})

    def _markup_blocks(self, key) -> bool:
        """Pencere kısayolu işaretlerken çalışmaz mı (F11, Alt+F4, Ctrl+Q dışında hiçbiri)."""
        if not self._markup_active:
            return False
        try:
            text = QKeySequence(key).toString()
        except TypeError:
            return True
        return text not in self._MARKUP_PASS

    def event(self, event) -> bool:  # noqa: A003
        # Odak katmanın dışındayken (ör. tıklanan bir pencere düğmesi) de tuş pencere kısayolunu tetiklemez; KeyPress
        # olarak gelir ve `keyPressEvent` -> `_markup_key` ile işaretlemenin tuşu olur (Ctrl+Z geri alır, Delete silmez).
        if (
            self._markup_active
            and event.type() == QEvent.Type.ShortcutOverride
            and QKeySequence(event.keyCombination()).toString() not in self._MARKUP_PASS
        ):
            event.accept()
            return True
        return super().event(event)

    def _markup_key(self, event) -> None:
        """Odak katmanda değilken pencereye düşen tuş: işaretlemenin tuşu olarak işlenir."""
        overlay = self._markup_overlay
        if overlay is not None:
            overlay.handle_key(event)
        event.accept()

    def focusNextPrevChild(self, next_: bool) -> bool:  # noqa: N802
        overlay = self._markup_overlay
        if self._markup_active and overlay is not None:
            overlay.focus_step(bool(next_))
            return True
        return super().focusNextPrevChild(next_)
