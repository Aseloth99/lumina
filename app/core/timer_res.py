"""Windows zamanlayıcı çözünürlüğü: pencere öndeyken 1 ms, arkadayken sistemin varsayılanı (~15,6 ms).

Varsayılan çözünürlükte iki şey takılıyordu (ölçüldü, Aralık 2026):
- Arka plan işçisi (fotoğraf çözme, cam katmanı, düzenleme önizlemesi) Python kilidini (GIL) tutarken arayüz iş
  parçacığı kilidi 5 ms yerine bir sistem tıkına (~15,6 ms) kadar bekliyordu: geçişlerde 16-20 ms'lik donmalar.
- Qt'nin 16 ms'lik animasyon zamanlayıcıları ~15,6/31,2 ms'ye yuvarlanıyordu: geçişler düzensiz kare hızında.

Yalnızca uygulama etkin (önde) iken açılır; arka plana geçince ya da kapanınca bırakılır (pil). Video oynatıcıları ve
tarayıcılar da aynısını yapar. Windows dışında hiçbir şey yapmaz.
"""

from __future__ import annotations

import sys

_fine = False


def set_fine(on: bool) -> bool:
    """1 ms çözünürlüğü iste (`on`) ya da bırak. Çağrılar dengelidir (iki kez istemek iki kez saymaz). Dönüş: şu anki
    durum."""
    global _fine
    on = bool(on)
    if sys.platform != "win32" or on == _fine:
        return _fine
    try:
        import ctypes

        winmm = ctypes.WinDLL("winmm")
        rc = (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
    except Exception:  # noqa: BLE001 — winmm yok / erişilemiyor: varsayılanla devam
        return _fine
    if rc == 0:  # TIMERR_NOERROR
        _fine = on
    return _fine


def is_fine() -> bool:
    return _fine


def on_application_state(state) -> None:
    """QGuiApplication.applicationStateChanged yuvası: etkin iken ince, değilse varsayılan."""
    from PyQt6.QtCore import Qt

    set_fine(state == Qt.ApplicationState.ApplicationActive)
