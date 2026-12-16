"""Favoriler — Lumina'nın kendi listesi; görüntü/video dosyalarına asla yazılmaz. Qt yok, test edilebilir.

Dosya: `<kullanıcı ayar klasörü>/favorites.json` (Windows'ta %APPDATA%\\Lumina, dolaşan profil). Biçim:

    {"version": 1, "items": {"<anahtar>": {"path": "<özgün yazım>", "added": <unix sn>}}}

Anahtar `os.path.normcase(os.path.abspath(yol))`: büyük/küçük harf ya da / \\ farkı aynı dosyayı iki kez eklemez; özgün
yazım gösterim için saklanır.

Her Lumina penceresi ayrı bir süreçtir; iki pencere aynı anda ekleyip çıkarabilir:
* Her değişiklik süreçler arası kısa bir kilit (`favorites.json.lock`) altında diskteki EN SON hâli yeniden okur, tek
  ekleme/çıkarmayı ona uygular ve geçici dosya + `os.replace` ile yazar: yarım yazılmış dosya okunmaz, öteki pencerenin
  eklediği kaybolmaz. Kilit alınamazsa (salt okunur klasör, takılmış süreç) en geç LOCK_TIMEOUT sonra kilitsiz sürülür:
  yıldız asla takılmaz.
* Okuyan taraf dosyanın imzasına (değişiklik zamanı, boyut, dosya kimliği) bakar: başka pencerenin yaptığı değişiklik
  `refresh()` ile (pencere etkinleşince, liste kurulurken) görülür; dosya değişmediyse yeniden okunmaz.
* Bozuk dosya: boş listeyle başlanır, bozuk dosya `favorites.json.bad` olarak kenara konur; uygulama asla çökmez.
  Okunamayan (kilitli, izinsiz) dosyanın üzerine yazılmaz: değişiklik başarısız sayılır, liste korunur.
* Dosyası bulunamayan kayıt silinmez (çevrim dışı sürücü, takılı olmayan disk): yalnızca Lumina'nın kendi silme işlemi
  kaydı kaldırır (bkz. `remove_many`).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

FILE_NAME = "favorites.json"
VERSION = 1
LOCK_TIMEOUT = 2.0  # sn: kilit bu kadar beklenir, sonra kilitsiz sürülür
READ_RETRIES = 6
READ_RETRY_DELAY = 0.02  # sn: dosya o an değiştiriliyorsa (Windows paylaşım ihlali) kısa bekleme
REPLACE_RETRIES = 12
REPLACE_RETRY_DELAY = 0.05  # sn; toplam ~0,6 sn (image_edit.replace_with_retry ile aynı ilke)

_UNREADABLE = object()  # stat başarısız (izin, ağ): imza hiçbir şeye eşit olmaz, bir sonraki bakışta yeniden denenir


def store_path() -> Path:
    """%APPDATA%\\Lumina\\favorites.json (Windows'ta dolaşan profil: kullanıcının tercihi gibi onunla gider)."""
    from app.core.paths import APP_ID, get_user_data_dir

    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_ID / FILE_NAME
    return get_user_data_dir() / FILE_NAME


def path_key(path: str | os.PathLike) -> str:
    """Karşılaştırma anahtarı: mutlak, büyük/küçük harf ve ayırıcı normalleştirilmiş yol."""
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def display_path(path: str | os.PathLike) -> str:
    """Saklanan özgün yazım: mutlak, ayırıcıları düzeltilmiş, büyük/küçük harfi korunmuş yol."""
    return os.path.abspath(os.fspath(path))


def folder_key(folder: str | os.PathLike) -> str:
    """Klasör anahtarı, dosya anahtarlarının `os.path.split` ile verdiği biçimde (UNC kökü `\\\\sunucu\\pay\\`)."""
    return os.path.split(path_key(os.path.join(os.fspath(folder), "_")))[0]


def name_key(name: str) -> str:
    """Dosya adının anahtardaki biçimi (klasör anahtarıyla birlikte `names_in` araması için)."""
    return os.path.normcase(name)


def _replace_with_retry(tmp: str, dst: Path) -> None:
    """`os.replace`; Windows'ta hedef o an başka bir süreçte okunmak üzere açıksa kısa aralıklarla yeniden dener."""
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                raise
            time.sleep(REPLACE_RETRY_DELAY)


# ------------------------------------------------------------------------------------------------ süreçler arası kilit
if os.name == "nt":
    import msvcrt

    def _try_lock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class _FileLock:
    """Kısa süreli, süreçler (ve aynı süreçteki ayrı tutamaçlar) arası özel kilit. İşletim sistemi kilidi tutamaçla
    birlikte bırakır: çöken pencere kilidi takılı bırakmaz. Alınamazsa `locked` False kalır ve iş kilitsiz sürer."""

    def __init__(self, path: Path, timeout: float | None = None) -> None:
        self._path = Path(path)
        self._timeout = LOCK_TIMEOUT if timeout is None else timeout
        self._fh = None
        self.locked = False

    def __enter__(self) -> _FileLock:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self._path, "a+b")  # noqa: SIM115 — __exit__ kapatır
        except OSError:
            self._fh = None
            return self
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                _try_lock(self._fh)
                self.locked = True
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    return self
                time.sleep(0.005)

    def __exit__(self, *_exc) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        if self.locked:
            try:
                _unlock(fh)
            except OSError:
                pass
            self.locked = False
        try:
            fh.close()
        except OSError:
            pass


# ------------------------------------------------------------------------------------------------ biçim
def _parse(raw: bytes) -> dict[str, dict] | None:
    """Dosya içeriği → {anahtar: kayıt}. Biçim tanınmıyorsa None (bozuk). Tek tek hatalı kayıtlar atlanır."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return None
    items: dict[str, dict] = {}
    for entry in data["items"].values():
        if not isinstance(entry, dict):
            continue
        text = entry.get("path")
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            key = path_key(text)
        except (OSError, ValueError):
            continue
        added = entry.get("added", 0)
        items[key] = {"path": text, "added": int(added) if isinstance(added, (int, float)) else 0}
    return items


def _signature(st: os.stat_result) -> tuple:
    return (st.st_mtime_ns, st.st_size, st.st_ino)


# ------------------------------------------------------------------------------------------------ depo
class FavoritesStore:
    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self._path = Path(path) if path is not None else store_path()
        self._items: dict[str, dict] = {}
        self._folders: dict[str, frozenset[str]] | None = None
        self._sig = None
        self._loaded = False

    # --- sorgular ---
    @property
    def path(self) -> Path:
        return self._path

    def contains(self, path: str | os.PathLike | None) -> bool:
        if path is None:
            return False
        self._ensure()
        try:
            return path_key(path) in self._items
        except (OSError, ValueError):
            return False

    def names_in(self, folder: str | os.PathLike) -> frozenset[str]:
        """`folder` klasörünün doğrudan içindeki favorilerin ad anahtarları (`name_key`). Büyük klasörde dosya başına
        yol çözmek yerine bir kez sorulur."""
        self._ensure()
        if self._folders is None:
            grouped: dict[str, set[str]] = {}
            for key in self._items:
                parent, name = os.path.split(key)
                grouped.setdefault(parent, set()).add(name)
            self._folders = {parent: frozenset(names) for parent, names in grouped.items()}
        try:
            return self._folders.get(folder_key(folder), frozenset())
        except (OSError, ValueError):
            return frozenset()

    def paths(self) -> list[str]:
        """Özgün yazımlarıyla bütün favoriler, eklenme sırasıyla (eskiden yeniye)."""
        self._ensure()
        return [entry["path"] for entry in sorted(self._items.values(), key=lambda e: e.get("added", 0))]

    def __len__(self) -> int:
        self._ensure()
        return len(self._items)

    # --- diskle eşitleme ---
    def refresh(self) -> bool:
        """Dosya değiştiyse (başka pencere, ilk bakış) yeniden oku. Dönüş: favori kümesi değişti mi."""
        sig = self._stat_signature()
        if self._loaded and sig is not _UNREADABLE and sig == self._sig:
            return False
        items, sig, corrupt = self._read()
        if items is None:  # okunamadı: eldeki liste korunur, sonraki bakışta yeniden denenir
            self._loaded = True
            return False
        if corrupt:
            self._quarantine(sig)
            sig = None
        return self._adopt(items, sig)

    # --- değişiklikler (her biri diskteki son hâle uygulanır) ---
    def set(self, path: str | os.PathLike, on: bool) -> bool:
        """`path`i favori yap / favoriden çıkar. Dönüş: istenen durum kaydedildi mi (zaten öyleyse de True)."""
        return self.set_many([path], on)

    def set_many(self, paths, on: bool) -> bool:
        wanted = [(path_key(p), display_path(p)) for p in paths if p is not None and str(p)]
        self.refresh()
        if all((key in self._items) == bool(on) for key, _text in wanted):
            return True  # diskteki son hâl zaten istenen gibi: kilit ve yazma yok

        def apply(items: dict) -> bool:
            changed = False
            now = int(time.time())
            for key, text in wanted:
                if on and key not in items:
                    items[key] = {"path": text, "added": now}
                    changed = True
                elif not on and key in items:
                    del items[key]
                    changed = True
            return changed

        return self._mutate(apply)

    def remove_many(self, paths) -> list[str]:
        """Lumina'nın sildiği dosyaların kayıtları. Dönüş: gerçekten favori olup çıkarılanların özgün yazımları (silme
        geri alınınca `set_many(..., True)` ile geri konur). Kaydedilemezse boş liste."""
        keys = {path_key(p) for p in paths if p is not None and str(p)}
        removed: list[str] = []
        self.refresh()
        if not keys.intersection(self._items):
            return []  # hiçbiri favori değil: kilit ve yazma yok

        def apply(items: dict) -> bool:
            for key in list(items):
                if key in keys:
                    removed.append(items.pop(key)["path"])
            return bool(removed)

        if not self._mutate(apply):
            return []
        return removed

    def move(self, pairs) -> bool:
        """Yeniden adlandırma / taşıma: [(eski, yeni)]; favori olan eskinin kaydı (eklenme zamanıyla) yeniye geçer."""
        moves = [(path_key(old), path_key(new), display_path(new)) for old, new in pairs]
        self.refresh()
        if not any(old_key in self._items for old_key, _new_key, _text in moves):
            return True  # taşınan dosyalar favori değil

        def apply(items: dict) -> bool:
            changed = False
            for old_key, new_key, text in moves:
                entry = items.pop(old_key, None)
                if entry is None:
                    continue
                items[new_key] = {"path": text, "added": entry.get("added", 0)}
                changed = True
            return changed

        return self._mutate(apply)

    # --- iç ---
    def _lock_path(self) -> Path:
        return self._path.with_name(self._path.name + ".lock")

    def _bad_path(self) -> Path:
        """`favorites.json.bad`; o ad doluysa zaman damgalı ad: önceki bozuk kopya (kurtarılabilir) ezilmesin."""
        bad = self._path.with_name(self._path.name + ".bad")
        if bad.exists():
            bad = self._path.with_name(f"{self._path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bad")
        return bad

    def _ensure(self) -> None:
        if not self._loaded:
            self.refresh()

    def _stat_signature(self):
        try:
            return _signature(os.stat(self._path))
        except FileNotFoundError:
            return None
        except OSError:
            return _UNREADABLE

    def _read(self) -> tuple[dict | None, object, bool]:
        """(kayıtlar | None = okunamadı, imza, bozuk mu). Dosya yoksa boş liste."""
        raw = b""
        st = None
        for attempt in range(READ_RETRIES):
            try:
                with open(self._path, "rb") as fh:
                    st = os.fstat(fh.fileno())
                    raw = fh.read()
                break
            except FileNotFoundError:
                return {}, None, False
            except PermissionError:  # o an değiştiriliyor (Windows) ya da izin yok
                if attempt == READ_RETRIES - 1:
                    return None, None, False
                time.sleep(READ_RETRY_DELAY)
            except OSError:
                return None, None, False
        sig = _signature(st) if st is not None else None
        items = _parse(raw)
        if items is None:
            return {}, sig, True
        return items, sig, False

    def _adopt(self, items: dict, sig) -> bool:
        changed = set(items) != set(self._items)
        self._items = items
        self._sig = sig
        self._folders = None
        self._loaded = True
        return changed

    def _quarantine(self, bad_sig) -> None:
        """Bozuk dosyayı `.bad` olarak kenara koy (kilit altında, dosya bu arada yenilenmediyse)."""
        with _FileLock(self._lock_path()):
            self._quarantine_locked(bad_sig)

    def _quarantine_locked(self, bad_sig) -> None:
        if self._stat_signature() != bad_sig:
            return  # bu arada başka pencere sağlam bir dosya yazdı: ona dokunma
        try:
            _replace_with_retry(str(self._path), self._bad_path())
        except OSError:
            pass

    def _mutate(self, apply) -> bool:
        """Kilit altında: diskteki son hâli oku, `apply(kayıtlar)` uygula, değiştiyse yaz. Dönüş: başarılı mı."""
        with _FileLock(self._lock_path()):
            items, sig, corrupt = self._read()
            if items is None:
                return False  # okunamayan dosyanın üzerine yazılırsa öteki pencerelerin favorileri silinebilirdi
            if corrupt:
                self._quarantine_locked(sig)
                sig = None
            work = dict(items)
            if not apply(work):
                self._adopt(items, sig)
                return True
            try:
                sig = self._write(work)
            except OSError:
                self._adopt(items, sig)
                return False
            self._adopt(work, sig)
            return True

    def _write(self, items: dict):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": VERSION, "items": {key: items[key] for key in sorted(items)}}
        fd, tmp = tempfile.mkstemp(dir=str(self._path.parent), prefix=".favorites.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
                fh.flush()
                os.fsync(fh.fileno())  # elektrik kesilirse yeni ad sıfırlarla dolu bir dosyayı göstermesin
            _replace_with_retry(tmp, self._path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return self._stat_signature()
