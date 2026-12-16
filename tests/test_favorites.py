"""Favori deposu (app/core/favorites.py): yol normalleştirme, atomik yazma, bozuk dosya, iki pencerenin (süreç)
aynı anda ekleyip çıkarması (kayıp güncelleme yok), dış değişikliğin fark edilmesi, okunamayan dosyanın korunması,
taşıma / silme kayıtları. Qt yok; her şey geçici klasörde (gerçek %APPDATA%'ya dokunulmaz)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
sys.path.insert(0, str(ROOT))

from app.core import favorites as fav  # noqa: E402
from app.core.favorites import FavoritesStore, folder_key, name_key, path_key  # noqa: E402


class _Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.dir = pathlib.Path(self._tmp.name)
        self.file = self.dir / "cfg" / "favorites.json"
        self.photos = self.dir / "Fotoğraflar"
        self.photos.mkdir()

    def store(self) -> FavoritesStore:
        return FavoritesStore(self.file)

    def on_disk(self) -> dict:
        return json.loads(self.file.read_text(encoding="utf-8"))


class KeyTest(unittest.TestCase):
    def test_case_and_separator_variants_share_a_key(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows yolları")
        self.assertEqual(path_key(r"C:\Foto\A.JPG"), path_key("c:/foto/a.jpg"))
        self.assertEqual(path_key(r"C:\Foto\.\x\..\A.jpg"), path_key(r"C:\Foto\A.jpg"))

    def test_relative_paths_become_absolute(self) -> None:
        self.assertEqual(path_key("a.jpg"), os.path.normcase(os.path.join(os.getcwd(), "a.jpg")))

    def test_folder_key_matches_file_key_parent_incl_unc_and_drive_root(self) -> None:
        cases = [(r"C:\Foto", r"C:\Foto\a.jpg"), ("C:\\", r"C:\a.jpg")]
        if os.name == "nt":
            cases.append((r"\\Sunucu\Pay", r"\\sunucu\pay\a.jpg"))  # UNC kökü: split "\\sunucu\pay\" verir
            cases.append((r"\\Sunucu\Pay\Alt", r"\\sunucu\pay\alt\a.jpg"))
        for folder, file in cases:
            with self.subTest(folder=folder):
                self.assertEqual(folder_key(folder), os.path.split(path_key(file))[0])


class StoreBasicsTest(_Tmp):
    def test_missing_file_is_empty_and_queries_do_not_create_it(self) -> None:
        s = self.store()
        self.assertFalse(s.contains(self.photos / "a.jpg"))
        self.assertEqual(len(s), 0)
        self.assertEqual(s.names_in(self.photos), frozenset())
        self.assertFalse(self.file.exists(), "sorgu dosya oluşturmamalı")
        self.assertFalse(s.contains(None))

    def test_add_remove_and_variant_spellings(self) -> None:
        s = self.store()
        a = self.photos / "Deniz.JPG"
        self.assertTrue(s.set(a, True))
        self.assertTrue(s.contains(a))
        if os.name == "nt":
            self.assertTrue(s.contains(str(a).lower().replace("\\", "/")), "büyük/küçük harf ve / farkı aynı dosya")
            self.assertTrue(s.set(str(a).upper(), True))
            self.assertEqual(len(s), 1, "aynı dosya iki kez eklenmez")
        self.assertEqual(s.paths(), [str(a)], "özgün yazım saklanır")
        self.assertEqual(s.names_in(self.photos), frozenset({name_key("Deniz.JPG")}))
        self.assertEqual(s.names_in(self.dir), frozenset())
        self.assertTrue(s.set(a, False))
        self.assertFalse(s.contains(a))
        self.assertTrue(s.set(a, False), "zaten favori değil: yine başarılı")
        self.assertEqual(self.on_disk()["items"], {})

    def test_file_format_and_unicode(self) -> None:
        s = self.store()
        a = self.photos / "çiçek ğüşiöı.jpg"
        before = int(time.time())
        s.set(a, True)
        data = self.on_disk()
        self.assertEqual(data["version"], 1)
        (entry,) = data["items"].values()
        self.assertEqual(entry["path"], str(a))
        self.assertGreaterEqual(entry["added"], before)
        self.assertIn("çiçek", self.file.read_text(encoding="utf-8"), "UTF-8, kaçışsız")
        self.assertEqual(list(data["items"]), [path_key(a)])

    def test_no_op_changes_do_not_touch_the_file(self) -> None:
        s = self.store()
        a = self.photos / "a.jpg"
        s.set(a, True)
        sig = os.stat(self.file).st_mtime_ns
        with mock.patch.object(fav.FavoritesStore, "_write", side_effect=AssertionError("yazılmamalı")):
            self.assertTrue(s.set(a, True))
            self.assertEqual(s.remove_many([self.photos / "b.jpg"]), [])
            self.assertTrue(s.move([(self.photos / "b.jpg", self.photos / "c.jpg")]))
        self.assertEqual(os.stat(self.file).st_mtime_ns, sig)

    def test_write_is_atomic_temp_then_replace(self) -> None:
        s = self.store()
        s.set(self.photos / "a.jpg", True)
        calls = []
        real = os.replace

        def spy(src, dst):
            calls.append((pathlib.Path(src), pathlib.Path(dst)))
            self.assertTrue(pathlib.Path(src).name.startswith(".favorites."))
            self.assertEqual(pathlib.Path(src).parent, self.file.parent, "geçici dosya aynı klasörde (aynı birim)")
            self.assertEqual(len(json.loads(pathlib.Path(src).read_text(encoding="utf-8"))["items"]), 2)
            return real(src, dst)

        with mock.patch.object(fav.os, "replace", side_effect=spy):
            s.set(self.photos / "b.jpg", True)
        self.assertEqual([dst for _src, dst in calls], [self.file])
        self.assertEqual(sorted(p.name for p in self.file.parent.iterdir()), ["favorites.json", "favorites.json.lock"])

    def test_failed_write_keeps_old_file_and_reports_failure(self) -> None:
        s = self.store()
        s.set(self.photos / "a.jpg", True)
        old = self.file.read_bytes()
        with mock.patch.object(fav.os, "replace", side_effect=OSError("disk dolu")):
            self.assertFalse(s.set(self.photos / "b.jpg", True))
        self.assertEqual(self.file.read_bytes(), old)
        self.assertFalse(s.contains(self.photos / "b.jpg"), "başarısız ekleme bellekte de görünmez")
        self.assertTrue(s.contains(self.photos / "a.jpg"))
        leftovers = [p.name for p in self.file.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [], "geçici dosya silinir")

    def test_replace_retries_while_target_is_busy(self) -> None:
        s = self.store()
        real = os.replace
        fails = [PermissionError("paylaşım ihlali")] * 3

        def flaky(src, dst):
            if fails:
                raise fails.pop()
            return real(src, dst)

        with mock.patch.object(fav.os, "replace", side_effect=flaky), mock.patch.object(fav, "REPLACE_RETRY_DELAY", 0):
            self.assertTrue(s.set(self.photos / "a.jpg", True))
        self.assertTrue(FavoritesStore(self.file).contains(self.photos / "a.jpg"))


class CorruptAndUnreadableTest(_Tmp):
    def _write_raw(self, raw: bytes) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_bytes(raw)

    def test_corrupt_file_starts_empty_and_is_moved_aside(self) -> None:
        for raw in (b"{ yar\xc4\xb1m", b"\xff\xfe\x00garbage", b"[1, 2]", b'{"version": 1, "items": []}'):
            with self.subTest(raw=raw):
                for leftover in self.file.parent.glob("favorites.json*"):
                    leftover.unlink()
                self._write_raw(raw)
                s = self.store()
                self.assertFalse(s.contains(self.photos / "a.jpg"))
                self.assertEqual(len(s), 0)
                self.assertFalse(self.file.exists())
                self.assertEqual(self.file.with_name("favorites.json.bad").read_bytes(), raw, "bozuk dosya kenarda")
                self.assertTrue(s.set(self.photos / "a.jpg", True), "sonra normal çalışır")
                self.assertEqual(len(FavoritesStore(self.file)), 1)

    def test_corrupt_file_found_while_adding_is_quarantined(self) -> None:
        s = self.store()
        self.assertEqual(len(s), 0)
        self._write_raw(b"not json")
        self.assertTrue(s.set(self.photos / "a.jpg", True))
        self.assertEqual(self.file.with_name("favorites.json.bad").read_bytes(), b"not json")
        self.assertEqual([e["path"] for e in self.on_disk()["items"].values()], [str(self.photos / "a.jpg")])

    def test_bad_entries_are_skipped_good_ones_kept(self) -> None:
        good = str(self.photos / "iyi.jpg")
        self._write_raw(json.dumps({
            "version": 1,
            "items": {"x": {"path": good, "added": 5}, "y": "çöp", "z": {"path": ""}, "w": {"added": 1},
                      "v": {"path": str(self.photos / "b.jpg"), "added": "dün"}},
        }).encode("utf-8"))
        s = self.store()
        self.assertTrue(s.contains(good))
        self.assertTrue(s.contains(self.photos / "b.jpg"))
        self.assertEqual(len(s), 2)
        self.assertFalse(self.file.with_name("favorites.json.bad").exists())

    def test_utf8_bom_is_accepted(self) -> None:
        a = str(self.photos / "a.jpg")
        self._write_raw(b"\xef\xbb\xbf" + json.dumps({"version": 1, "items": {"k": {"path": a}}}).encode("utf-8"))
        self.assertTrue(self.store().contains(a))

    def test_unreadable_file_is_never_overwritten(self) -> None:
        s = self.store()
        s.set(self.photos / "a.jpg", True)
        old = self.file.read_bytes()
        other = self.store()
        real_open = open

        def locked_open(path, *args, **kwargs):
            if pathlib.Path(path) == self.file:
                raise PermissionError("kilitli")
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=locked_open), mock.patch.object(fav, "READ_RETRY_DELAY", 0):
            self.assertFalse(other.set(self.photos / "b.jpg", True), "okunamayan dosya: değişiklik başarısız")
            self.assertEqual(other.remove_many([self.photos / "a.jpg"]), [])
            self.assertFalse(other.contains(self.photos / "a.jpg"), "okunamadı: boş görünür ama dosya korunur")
        self.assertEqual(self.file.read_bytes(), old)
        self.assertTrue(other.refresh(), "okunabilir olunca yeniden okunur")
        self.assertTrue(other.contains(self.photos / "a.jpg"))


class ConcurrencyTest(_Tmp):
    def test_two_windows_interleaved_never_lose_updates(self) -> None:
        a, b = self.store(), self.store()
        self.assertEqual(len(a), 0)
        self.assertEqual(len(b), 0)  # ikisi de boş listeyi okudu
        a.set(self.photos / "1.jpg", True)
        b.set(self.photos / "2.jpg", True)  # b'nin belleği eski: yine de diskteki son hâle eklenir
        a.set(self.photos / "3.jpg", True)
        b.set(self.photos / "1.jpg", False)
        fresh = self.store()
        self.assertEqual(sorted(pathlib.Path(p).name for p in fresh.paths()), ["2.jpg", "3.jpg"])
        self.assertTrue(a.refresh())
        self.assertFalse(a.contains(self.photos / "1.jpg"))
        self.assertTrue(a.contains(self.photos / "2.jpg"))

    def test_threads_with_separate_stores(self) -> None:
        n_threads, per = 4, 25
        errors = []

        def work(t: int) -> None:
            s = self.store()
            try:
                for i in range(per):
                    if not s.set(self.photos / f"t{t}_{i}.jpg", True):
                        errors.append((t, i))
                for i in range(0, per, 5):
                    if not s.set(self.photos / f"t{t}_{i}.jpg", False):
                        errors.append((t, -i))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(t,)) for t in range(n_threads)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(60)
        self.assertEqual(errors, [])
        names = {pathlib.Path(p).name for p in self.store().paths()}
        expected = {f"t{t}_{i}.jpg" for t in range(n_threads) for i in range(per) if i % 5}
        self.assertEqual(names, expected)

    def test_separate_processes_never_lose_updates(self) -> None:
        script = (
            "import sys, pathlib\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from app.core.favorites import FavoritesStore\n"
            "s = FavoritesStore(sys.argv[2])\n"
            "folder = pathlib.Path(sys.argv[3])\n"
            "tag = sys.argv[4]\n"
            "ok = all(s.set(folder / f'{tag}_{i}.jpg', True) for i in range(20))\n"
            "ok = s.set(folder / f'{tag}_0.jpg', False) and ok\n"
            "sys.exit(0 if ok else 3)\n"
        )
        procs = [
            subprocess.Popen(
                [sys.executable, "-I", "-c", script, str(ROOT), str(self.file), str(self.photos), f"p{k}"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            for k in range(4)
        ]
        for proc in procs:
            _out, err = proc.communicate(timeout=120)
            self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))
        names = {pathlib.Path(p).name for p in self.store().paths()}
        self.assertEqual(names, {f"p{k}_{i}.jpg" for k in range(4) for i in range(1, 20)})

    def test_lock_timeout_still_saves(self) -> None:
        """Takılı bir süreç kilidi bırakmasa da yıldız çalışır (kısa beklemeden sonra kilitsiz)."""
        s = self.store()
        with fav._FileLock(s._lock_path()) as held, mock.patch.object(fav, "LOCK_TIMEOUT", 0.05):
            self.assertTrue(held.locked)
            t0 = time.monotonic()
            self.assertTrue(FavoritesStore(self.file).set(self.photos / "a.jpg", True))
            self.assertLess(time.monotonic() - t0, 1.5)
        self.assertTrue(self.store().contains(self.photos / "a.jpg"))


class ExternalChangeTest(_Tmp):
    def test_refresh_sees_other_window_and_is_cheap_when_unchanged(self) -> None:
        a, b = self.store(), self.store()
        self.assertFalse(a.contains(self.photos / "x.jpg"))
        b.set(self.photos / "x.jpg", True)
        self.assertFalse(a.contains(self.photos / "x.jpg"), "bellekteki liste refresh'e dek aynı")
        self.assertTrue(a.refresh())
        self.assertTrue(a.contains(self.photos / "x.jpg"))
        self.assertEqual(a.names_in(self.photos), frozenset({name_key("x.jpg")}), "klasör dizini de yenilenir")
        with mock.patch.object(fav.FavoritesStore, "_read", side_effect=AssertionError("değişmedi: okunmamalı")):
            self.assertFalse(a.refresh())
        b.set(self.photos / "x.jpg", False)
        self.assertTrue(a.refresh())
        self.assertEqual(a.names_in(self.photos), frozenset())

    def test_file_deleted_externally_empties_the_list(self) -> None:
        a = self.store()
        a.set(self.photos / "x.jpg", True)
        self.file.unlink()
        self.assertTrue(a.refresh())
        self.assertEqual(len(a), 0)


class FileOperationTest(_Tmp):
    def test_move_carries_entry_and_added_time(self) -> None:
        s = self.store()
        old, new = self.photos / "eski.jpg", self.photos / "Yeni.jpg"
        s.set(old, True)
        added = next(iter(self.on_disk()["items"].values()))["added"]
        self.assertTrue(s.move([(old, new), (self.photos / "baska.jpg", self.photos / "baska2.jpg")]))
        self.assertFalse(s.contains(old))
        self.assertTrue(s.contains(new))
        (entry,) = self.on_disk()["items"].values()
        self.assertEqual(entry, {"path": str(new), "added": added})

    def test_remove_many_returns_original_spellings(self) -> None:
        s = self.store()
        a, b, c = (self.photos / n for n in ("A.jpg", "b.jpg", "c.jpg"))
        s.set_many([a, b], True)
        removed = s.remove_many([str(a).lower() if os.name == "nt" else a, c])
        self.assertEqual(removed, [str(a)])
        self.assertTrue(s.contains(b))
        self.assertTrue(s.set_many(removed, True), "geri alma: özgün yazımla geri konur")
        self.assertEqual(sorted(s.paths()), sorted([str(a), str(b)]))

    def test_missing_files_are_not_pruned(self) -> None:
        s = self.store()
        gone = self.dir / "Çıkarılan disk" / "uzak.jpg"
        s.set(gone, True)
        self.assertFalse(gone.exists())
        fresh = self.store()
        self.assertTrue(fresh.contains(gone))
        fresh.set(self.photos / "a.jpg", True)
        self.assertTrue(self.store().contains(gone), "başka değişiklikte de kalır")

    def test_default_location_is_user_config_dir(self) -> None:
        with tempfile.TemporaryDirectory() as appdata, mock.patch.dict(
            os.environ, {"APPDATA": appdata, "XDG_CONFIG_HOME": appdata}
        ):

            self.assertEqual(fav.store_path(), pathlib.Path(appdata) / "Lumina" / "favorites.json")
            self.assertTrue(str(fav.store_path()).startswith(appdata))


if __name__ == "__main__":
    unittest.main()
