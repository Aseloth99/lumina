"""Uygulama günlüğü: `%LOCALAPPDATA%\\Lumina\\logs\\Lumina.log` (çökme günlüğü `crash.log` ile aynı klasör).

Düzey ve biçim MediaCompressor'ınkiyle aynıdır (DEBUG; "2026-12-08 14:05:09 - INFO - ileti"), dosya adı da aynı kalıp
(`<Uygulama>.log`). Derlenmiş uygulamada konsol yoktur: eskiden `logging` çağrıları (güncelleme hizmetinin uyarıları) hiçbir
yere yazılmıyordu.

Açılış yolunu ağırlaştırmamak için:

* `logging.handlers` (soket/pickle içe aktarır) kullanılmaz: dosya 10 MB'ı geçince açılışta bir kez `<ad>.1`e taşınır
  (tek yedek; `crashlog.rotate_if_large` ile aynı yöntem);
* dosya ilk kayıt yazılana dek açılmaz (`delay=True`);
* `install_app_log()` ilk kare çizildikten sonra, arka plan hizmetleri kurulurken çağrılır (bkz. `app.main`).
"""

from __future__ import annotations

import logging
from pathlib import Path

LOG_NAME = "Lumina.log"
LOGGER_NAME = "app"  # uygulamanın tüm modülleri `logging.getLogger(__name__)` ile bunun altındadır (app.ui.updates…)
LOG_LEVEL = logging.DEBUG
LOG_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
MAX_LOG_BYTES = 10 * 1024 * 1024

_handler: logging.Handler | None = None


def app_log_path() -> Path:
    from app.core.crashlog import crash_log_path

    return crash_log_path().with_name(LOG_NAME)


def install_app_log(path: Path | None = None) -> Path | None:
    """Günlük dosyasını `app` günlükçüsüne bağlar (süreç başına bir kez). Kurulamazsa None: uygulama günlüksüz sürer."""
    global _handler
    try:
        target = Path(path) if path is not None else app_log_path()
        if _handler is not None:
            return target
        from app.core.crashlog import rotate_if_large

        rotate_if_large(target, MAX_LOG_BYTES)
        handler = logging.FileHandler(target, encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))
        logger = logging.getLogger(LOGGER_NAME)
        logger.setLevel(LOG_LEVEL)
        logger.addHandler(handler)
        logger.propagate = False
        _handler = handler
        return target
    except Exception:  # noqa: BLE001 — günlük asla açılışı bozmaz
        return None


def uninstall_app_log() -> None:
    """Testler için: bağlanan dosyayı bırakır."""
    global _handler
    handler, _handler = _handler, None
    if handler is None:
        return
    logger = logging.getLogger(LOGGER_NAME)
    logger.removeHandler(handler)
    logger.propagate = True
    try:
        handler.close()
    except Exception:  # noqa: BLE001
        pass
