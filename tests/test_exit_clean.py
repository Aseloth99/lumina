"""Gerçek giriş noktası (`python -m app.main`) pencere kapanarak çıkarken çökmez.

`test_first_open` içe aktarılanları ölçen betiğini temizlik yapmadan (`os._exit`) bitirir: pencereyi kapatmadan çıkan
o betik yorumlayıcı kapanışında ara sıra erişim ihlaliyle ölüyordu. Asıl önemli olan gerçek çıkış yoludur; burada o
denetlenir (kum havuzu: ayarlar geçici INI'de, güncelleme/sayaç/"Birlikte aç" yok; pencere kendisi kapanır).

Çalıştırma (proje kökünden):  python -m unittest tests.test_exit_clean -v
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/ (_guard)
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
RUNS = 3


class RealExitTest(unittest.TestCase):
    def test_app_exits_with_code_zero(self) -> None:
        for attempt in range(RUNS):
            with tempfile.TemporaryDirectory() as tmp:
                env = dict(
                    os.environ, QT_QPA_PLATFORM="offscreen", APPDATA=tmp, LOCALAPPDATA=tmp,
                    LUMINA_SANDBOX=tmp, LUMINA_QUIT_MS="700",
                )
                if os.name == "nt":
                    env.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
                out = subprocess.run(
                    [sys.executable, "-B", "-X", "utf8", "-m", "app.main"], cwd=str(ROOT), env=env,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                    creationflags=NO_WINDOW,
                )
            self.assertEqual(out.returncode, 0, f"deneme {attempt + 1}: {out.stderr[-1500:]}")


if __name__ == "__main__":
    unittest.main()
