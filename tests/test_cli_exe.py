"""Komut satırı, derlenmiş gerçek Lumina.exe ile uçtan uca (Windows; hızlı açılış başlatıcısı + açılan uygulama).

Yalnızca LU_CLI_EXE ortam değişkeni derlenmiş Lumina.exe'yi (scripts/build_fast_exe.py çıktısı) gösterdiğinde çalışır;
yoksa atlanır:

    set LU_CLI_EXE=<dist>\\Lumina.exe && python -m unittest discover -s tests -p test_cli_exe.py

Denetlenenler: başlatıcının borulu stdout'u ve çıkış kodunu uygulamadan aynen geçirmesi (ASCII JSON satırları, LF),
info / formats / help, terminalden çağrıda üst konsola yazma (başlatıcı + uygulama aynı konsola bağlanır), çıktı dosyaya
yönlendirilmişken çalışma, Katılımsız adlı kopyanın --cli ile hiçbir şey kurmaması, açık bir Lumina varken (tepsi
kilidi tutulurken) çalışma, çalışan uygulamada Qt6Widgets yüklenmemesi ve görünür pencere olmaması, open'ın yeni pencere
komutu (Lumina yerine argümanlarını yazan bir .bat başlatılır: pencere açılmaz).

Yalnızca okuyan komutlar ve sentetik dosyalar: kullanıcı dizinleri (APPDATA / LOCALAPPDATA / TEMP) ve açılan uygulama
klasörü (LUMINA_RUNTIME_DIR) geçicidir. Terminal denemeleri gizli bir konsolda (CREATE_NO_WINDOW) çalışan yardımcı
betikle yapılır; masaüstünde pencere açılmaz, kayıt defterine yazılmaz.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _guard  # noqa: E402,F401
from test_cli import make_jpeg, make_video  # noqa: E402

EXE = os.environ.get("LU_CLI_EXE", "")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PYDLL = f"python{sys.version_info[0]}{sys.version_info[1]}.dll"  # exe aynı Python sürümüyle derlenir

_HARNESS = r'''
import ctypes, json, os, subprocess, sys, time
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
INVALID = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD),
                ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wintypes.DWORD), ("hModule", wintypes.HMODULE),
                ("szModule", wintypes.WCHAR * 256), ("szExePath", wintypes.WCHAR * 260)]


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class INFO(ctypes.Structure):
    _fields_ = [("dwSize", COORD), ("dwCursorPosition", COORD), ("wAttributes", wintypes.WORD),
                ("srWindow", ctypes.c_short * 4), ("dwMaximumWindowSize", COORD)]


k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Module32FirstW.argtypes = k32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                            wintypes.DWORD, wintypes.HANDLE]
k32.SetConsoleScreenBufferSize.argtypes = [wintypes.HANDLE, COORD]


def processes():
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        out[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return out


def children(pid):
    return [(child, name) for child, (ppid, name) in processes().items() if ppid == pid]


def modules(pid):
    snap = k32.CreateToolhelp32Snapshot(0x8 | 0x10, pid)
    if not snap or snap == INVALID:
        return None
    names = []
    entry = MODULEENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    ok = k32.Module32FirstW(snap, ctypes.byref(entry))
    while ok:
        names.append(entry.szModule.lower())
        ok = k32.Module32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return names


def visible_windows(pids):
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and u32.IsWindowVisible(hwnd):
            found.append(owner.value)
        return True

    u32.EnumWindows(proc(cb), 0)
    return found


def widen_console():
    handle = k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    k32.SetConsoleScreenBufferSize(handle, COORD(4000, 400))
    k32.CloseHandle(handle)


def console_text():
    handle = k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    if not handle or handle == INVALID:
        return None
    info = INFO()
    k32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info))
    width, height = info.dwSize.X, info.dwCursorPosition.Y + 1
    buf = ctypes.create_unicode_buffer(width * height)
    read = wintypes.DWORD()
    k32.ReadConsoleOutputCharacterW(handle, buf, width * height, COORD(0, 0), ctypes.byref(read))
    k32.CloseHandle(handle)
    text = buf.value[: read.value]
    return [text[i:i + width].rstrip() for i in range(0, len(text), width)]


mode, report_path, exe = sys.argv[1], sys.argv[2], sys.argv[3]
args = sys.argv[4:]
report = {}
widen_console()
if mode == "console":
    # Hiçbir şey yönlendirilmez: başlatıcının da uygulamanın da std tanıtıcısı yok -> üst konsola bağlanmalılar.
    report["code"] = subprocess.run([exe] + args, timeout=180).returncode
    report["console"] = console_text()
elif mode == "redirect":
    # Terminalde "> dosya": çıktı dosyaya gider (konsola değil), çıkış kodu uygulamanınki.
    log_path = report_path + ".jsonl"
    with open(log_path, "wb") as fh:
        report["code"] = subprocess.run([exe] + args, stdout=fh, timeout=180).returncode
    with open(log_path, "rb") as reader:
        raw = reader.read()
    report["raw_ascii"] = raw.isascii()
    report["lines"] = [json.loads(row) for row in raw.decode("ascii").splitlines() if row.strip()]
    report["console"] = console_text()
elif mode == "console_ctrl_c":
    # Terminalde Ctrl+C, uygulama ilk satırını yazdıktan hemen sonra: başlatıcı ölmemeli (Ctrl+C'yi yok sayar),
    # uygulamanın sonuç satırını ve çıkış kodunu beklemeli. Bu yardımcı Ctrl+C'yi exe başladıktan sonra yok sayar.
    proc = subprocess.Popen([exe] + args)
    deadline, app = time.time() + 120, []
    while time.time() < deadline and proc.poll() is None:
        app = app or [pid for pid, name in children(proc.pid) if name.lower() == "lumina.exe"]
        if any('"event":"progress"' in row for row in console_text() or []):
            break
        time.sleep(0.005)
    k32.SetConsoleCtrlHandler(None, True)
    sent = time.time()
    k32.GenerateConsoleCtrlEvent(0, 0)
    report["code"] = proc.wait(120)
    report["after_ctrl_c"] = time.time() - sent
    report["app_alive_after_launcher"] = [pid for pid in app if pid in processes()]
    report["console"] = console_text()
elif mode == "open_hidden":
    # open, gerçek başlatıcıdan: Lumina penceresi görünmeyen ayrı bir masaüstünde, kum havuzu kipinde açılır
    # (LUMINA_SANDBOX: ayarlar kayıt defteri yerine INI, güncelleme/sayaç/"Birlikte aç" yok; LUMINA_QUIT_MS: kendisi kapanır).
    photo, result_path = args[0], args[1]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD)]

    u32.CreateDesktopW.restype = wintypes.HANDLE
    u32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.c_void_p]
    u32.CloseDesktop.argtypes = [wintypes.HANDLE]
    k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                   wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
                                   ctypes.POINTER(PROCESS_INFORMATION)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    desk_name = f"LuminaCliTest{os.getpid()}"
    desktop = u32.CreateDesktopW(desk_name, None, None, 0, 0x01FF | 0x000F0000, None)
    report["desktop"] = bool(desktop)
    try:
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = f"WinSta0\\{desk_name}"
        pi = PROCESS_INFORMATION()
        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline([exe, "--cli", "open", photo, "--result",
                                                                        result_path]))
        ok = k32.CreateProcessW(None, cmdline, None, None, False, 0, None, None, ctypes.byref(si), ctypes.byref(pi))
        report["started"] = bool(ok)
        k32.WaitForSingleObject(pi.hProcess, 180000)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        report["cli_code"] = code.value
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        with open(result_path, encoding="utf-8") as fh:
            result = json.load(fh)
        report["result"] = result
        app = k32.OpenProcess(0x00100000 | 0x1000 | 0x0001, False, int(result.get("pid") or 0))
        report["alive"] = bool(app) and k32.WaitForSingleObject(app, 0) == 0x102
        if app:
            buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            k32.QueryFullProcessImageNameW(app, 0, buf, ctypes.byref(size))
            report["image"] = buf.value
            # Lumina açıkken komut satırı (normal masaüstünde, çıktısı borulu)
            info = subprocess.run([exe, "--cli", "info", photo], capture_output=True, stdin=subprocess.DEVNULL,
                                  timeout=180, creationflags=0x08000000)
            report["info_while_open"] = [info.returncode] + [json.loads(row) for row in info.stdout.decode("ascii").splitlines()]
            report["windows_on_this_desktop"] = visible_windows({int(result["pid"])})
            report["exited_by_itself"] = k32.WaitForSingleObject(app, 90000) == 0
            if not report["exited_by_itself"]:
                k32.TerminateProcess(app, 1)  # bu testin başlattığı süreç
            k32.CloseHandle(app)
    finally:
        if desktop:
            u32.CloseDesktop(desktop)
elif mode == "inspect":
    # Çalışan uygulamanın yüklü DLL'leri ve pencereleri, süreç bitene dek sık aralıkla (birleşim).
    proc = subprocess.Popen([exe] + args, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    seen, samples, windows, app_pid = set(), 0, [], None
    while proc.poll() is None:
        for pid, name in children(proc.pid):
            if name.lower() == "lumina.exe":
                app_pid = pid
                mods = modules(pid)
                if mods:
                    seen.update(mods)
                    samples += 1
                windows += visible_windows({proc.pid, pid})
        time.sleep(0.01)
    out = proc.stdout.read()
    report.update(code=proc.returncode, modules=sorted(seen), samples=samples, windows=windows,
                  lines=[json.loads(row) for row in out.decode("ascii").splitlines()], app_pid=app_pid)
with open(report_path, "w", encoding="utf-8") as fh:
    json.dump(report, fh)
'''


@unittest.skipUnless(sys.platform == "win32" and EXE and os.path.isfile(EXE), "set LU_CLI_EXE to the built Lumina.exe")
class PackagedCliTests(unittest.TestCase):
    runtime: Path
    home: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.base = Path(tempfile.mkdtemp(prefix="lumina_exe_"))
        cls.runtime = cls.base / "runtime"  # açılan uygulama (~380 MB) bir kez, burada
        cls.home = cls.base / "home"
        for sub in ("roaming", "local", "temp"):
            (cls.home / sub).mkdir(parents=True)
        cls.env = dict(os.environ, LUMINA_RUNTIME_DIR=str(cls.runtime), APPDATA=str(cls.home / "roaming"),
                       LOCALAPPDATA=str(cls.home / "local"), TEMP=str(cls.home / "temp"), TMP=str(cls.home / "temp"))
        cls.media = cls.base / "media"
        cls.media.mkdir()
        cls.photo = make_jpeg(cls.media / "IMG_0001 ş.jpg")
        cls.video = make_video(cls.media / "IMG_0001 ş.MOV", frames=50, fps=25)
        code, cls.first_lines, _, _ = cls.run_exe("--cli", "version")  # ilk çağrı uygulamayı açar
        assert code == 0, cls.first_lines

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, ignore_errors=True)

    @classmethod
    def run_exe(cls, *args: str, exe: str | None = None, env=None, cwd=None):
        t0 = time.time()
        proc = subprocess.run([exe or EXE, *args], capture_output=True, stdin=subprocess.DEVNULL,
                              env=env or cls.env, timeout=300, creationflags=NO_WINDOW, cwd=cwd)
        lines = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
        return proc.returncode, lines, proc.stdout, time.time() - t0

    def harness(self, mode: str, *args: str, exe: str | None = None, env=None) -> dict:
        tmp = Path(tempfile.mkdtemp(prefix="lumina_harness_", dir=self.base))
        script = tmp / "harness.py"
        script.write_text(_HARNESS, encoding="utf-8")
        report = tmp / f"{mode}.json"
        subprocess.run([sys.executable, "-I", "-B", str(script), mode, str(report), exe or EXE, *args], timeout=300,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=NO_WINDOW, env=env or self.env)
        return json.loads(report.read_text(encoding="utf-8"))

    def assertNothingWritten(self) -> None:
        written = [str(p.relative_to(self.home)) for p in self.home.rglob("*") if p.is_file()]
        self.assertEqual(written, [], "the command line writes nothing to the user folders")

    # ------------------------------------------------------------------ temel
    def test_version_is_one_lf_json_line_through_the_launcher_and_quick(self) -> None:
        code, lines, raw, elapsed = self.run_exe("--cli", "version")
        self.assertEqual(code, 0)
        self.assertEqual(lines, [{"ok": True, "command": "version", "app": "Lumina",
                                  "version": lines[0]["version"]}])
        self.assertTrue(raw.endswith(b"}\n") and b"\r" not in raw)
        self.assertLess(elapsed, 15)
        self.assertNothingWritten()

    def test_the_first_call_unpacks_once_and_says_so(self) -> None:
        self.assertEqual(self.first_lines[0], {"event": "progress", "stage": "unpacking"})
        self.assertEqual(self.first_lines[-1]["command"], "version")
        self.assertEqual(len(self.first_lines), 2)
        self.assertEqual(len(list(self.runtime.iterdir())), 1, "one unpacked version, no leftover temporary folder")

    def test_a_damaged_launcher_writes_one_error_line_and_the_result_file(self) -> None:
        damaged = self.base / "bozuk" / "Lumina.exe"
        damaged.parent.mkdir(exist_ok=True)
        shutil.copy2(EXE, damaged)
        with open(damaged, "r+b") as handle:  # izin imzası (son 8 bayt) bozulur
            handle.seek(-1, os.SEEK_END)
            handle.write(b"\xff")
        result = damaged.parent / "sonuç.json"
        code, lines, raw, _ = self.run_exe("--cli", "--out", str(result), "info", str(self.photo), exe=str(damaged))
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["ok"], lines[0]["command"], lines[0]["error"]["code"]),
                         (False, "info", "runtime_unavailable"))
        self.assertTrue(raw.isascii())
        self.assertEqual(json.loads(result.read_text(encoding="utf-8")), lines[0])

    def test_help_formats_and_exit_codes_pass_through_the_launcher(self) -> None:
        code, lines, _, _ = self.run_exe("--cli", "help")
        self.assertEqual(code, 0)
        self.assertEqual([c["name"] for c in lines[-1]["commands"]][:3], ["info", "formats", "open"])
        code, lines, _, _ = self.run_exe("--cli", "formats")
        self.assertEqual(code, 0)
        self.assertIn(".heic", lines[-1]["image"])
        code, lines, _, _ = self.run_exe("--cli", "nope")
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "unknown_command"))
        code, lines, _, _ = self.run_exe("--cli", "info", str(self.media / "yok.jpg"))
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "path_not_found"))
        code, lines, _, _ = self.run_exe("--cli", "open", str(self.media / "yok.txt"))
        self.assertEqual(code, 2)
        self.assertNothingWritten()

    def test_info_of_a_live_photo_pair(self) -> None:
        code, lines, raw, _ = self.run_exe("--cli", "info", str(self.photo))
        self.assertEqual(code, 0, lines[-1])
        self.assertTrue(raw.isascii())
        result = lines[-1]
        self.assertEqual((result["kind"], result["width"], result["height"]), ("image", 64, 48))
        self.assertEqual(result["exif"]["camera"], "Canon EOS R5")
        self.assertEqual(result["exif"]["taken"], "2024-07-01T12:34:56")
        self.assertEqual(result["live"], {"source": "sidecar", "video": str(self.video)})
        code, lines, _, _ = self.run_exe("--cli", "info", "IMG_0001 ş.MOV", cwd=str(self.media))
        self.assertEqual(code, 0, lines[-1])
        clip = lines[-1]
        self.assertEqual((clip["kind"], clip["width"], clip["height"], clip["fps"], clip["duration_seconds"]),
                         ("video", 64, 48, 25.0, 2.0))
        self.assertEqual(clip["paired_photo"], str(self.photo))
        svg = self.media / "boyutsuz.svg"  # QtSvg'ye düşseydi süreç sonuç satırı yazmadan biterdi
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text y="20">a</text></svg>', encoding="utf-8")
        code, lines, _, _ = self.run_exe("--cli", "info", str(svg))
        self.assertEqual((code, lines[-1]["ok"], lines[-1]["readable"], lines[-1]["width"]), (0, True, True, None))
        self.assertNothingWritten()

    def test_the_katilimsiz_named_copy_installs_nothing_in_cli_mode(self) -> None:
        folder = self.base / "indirilen"
        folder.mkdir(exist_ok=True)
        copy = folder / "Lumina-Katılımsız.exe"
        shutil.copy2(EXE, copy)
        root = self.base / "tektik_kok"
        root.mkdir(exist_ok=True)
        env = dict(self.env, TEKTIK_TEST_KOK=str(root))
        code, lines, _, _ = self.run_exe("--cli", "version", exe=str(copy), env=env)
        self.assertEqual((code, lines[-1]["command"]), (0, "version"))
        self.assertEqual(list(root.iterdir()), [], "no install, shortcut or registry record")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["Lumina-Katılımsız.exe"])
        self.assertNothingWritten()

    # ------------------------------------------------------------------ terminal
    def test_a_terminal_call_writes_to_the_parent_console(self) -> None:
        report = self.harness("console", "--cli", "info", str(self.photo))
        self.assertEqual(report["code"], 0, report["console"])
        rows = [row for row in report["console"] or [] if row.startswith("{")]
        self.assertTrue(rows, "nothing reached the console")
        self.assertEqual(json.loads(rows[-1])["command"], "info")
        self.assertEqual(json.loads(rows[-1])["width"], 64)
        report = self.harness("console", "--cli", "nope")
        self.assertEqual(report["code"], 2, "the exit code reaches the shell")

    def test_ctrl_c_in_a_terminal_waits_for_the_apps_result_line(self) -> None:
        """Ctrl+C ilk satırdan hemen sonra: komut ya biter ya da ``cancelled`` ile durur; her iki durumda da başlatıcı
        uygulamanın sonuç satırını ve çıkış kodunu bekler (Ctrl+C ile ölen başlatıcı 0xC000013A döndürürdü)."""
        report = self.harness("console_ctrl_c", "--cli", "info", str(self.video))
        rows = [json.loads(row) for row in report["console"] or [] if row.startswith("{")]
        self.assertTrue(rows and "ok" in rows[-1], report["console"])
        last = rows[-1]
        expected = 0 if last["ok"] else 1
        if not last["ok"]:
            self.assertEqual(last["error"]["code"], "cancelled")
        self.assertEqual(report["code"], expected, f"the launcher returns the app's code ({last})")
        self.assertEqual(report["app_alive_after_launcher"], [], "the launcher ended after the app")
        self.assertLess(report["after_ctrl_c"], 15)

    def test_output_redirected_to_a_file_from_a_terminal(self) -> None:
        report = self.harness("redirect", "--cli", "info", str(self.media / "yok.jpg"))
        self.assertEqual(report["code"], 2)
        self.assertTrue(report["raw_ascii"])
        self.assertEqual(report["lines"][-1]["error"]["code"], "path_not_found")
        self.assertFalse([row for row in report["console"] or [] if row.startswith("{")], "nothing on the console")

    def test_the_running_app_loads_no_qt_widgets_and_shows_no_window(self) -> None:
        report = self.harness("inspect", "--cli", "info", str(self.video))
        self.assertEqual(report["code"], 0, report["lines"][-1:])
        self.assertGreater(report["samples"], 0, "the app process was sampled")
        mods = report["modules"]
        self.assertIn(PYDLL, mods)
        self.assertIn("qt6gui.dll", mods, "sampled after the imports (info reads video through QtGui's QImage)")
        self.assertNotIn("qt6widgets.dll", mods)
        self.assertEqual(report["windows"], [], "no visible window")
        self.assertEqual(report["lines"][-1]["kind"], "video")

    # ------------------------------------------------------------------ open
    def test_open_starts_the_real_app_and_commands_work_while_it_runs(self) -> None:
        """open gerçek başlatıcıdan: dönen pid, çalışan pencere sürecinin kendisi (açılmış uygulama exe'si). Pencere
        görünmeyen ayrı bir masaüstündedir ve kum havuzu kipindedir (ayarlar kayıt defteri yerine bu testin
        klasöründe; güncelleme denetimi, sayaç, "Birlikte aç" kaydı yok) ve birkaç saniye sonra kendisi kapanır."""
        home = self.base / "open_home"
        for sub in ("roaming", "local", "temp", "settings"):
            (home / sub).mkdir(parents=True, exist_ok=True)
        trace = home / "trace.tsv"
        env = dict(self.env, APPDATA=str(home / "roaming"), LOCALAPPDATA=str(home / "local"), TEMP=str(home / "temp"),
                   TMP=str(home / "temp"), LUMINA_SANDBOX=str(home / "settings"), LUMINA_STARTUP_TRACE=str(trace),
                   LUMINA_QUIT_MS="6000")
        report = self.harness("open_hidden", str(self.photo), str(home / "open.json"), env=env)
        self.assertTrue(report["desktop"] and report["started"], report)
        self.assertEqual(report["cli_code"], 0, report)
        result = report["result"]
        self.assertEqual((result["ok"], result["path"], result["new_window"]), (True, str(self.photo), True))
        self.assertTrue(report["alive"], "the pid is the running window, not the launcher that already ended")
        apps = list(self.runtime.glob("*/Lumina.exe"))
        self.assertEqual(os.path.normcase(report["image"]), os.path.normcase(str(apps[0])))
        self.assertEqual(report["info_while_open"][0], 0, "the command line works while Lumina is open")
        self.assertEqual(report["info_while_open"][-1]["width"], 64)
        self.assertEqual(report["windows_on_this_desktop"], [], "nothing on the user's desktop")
        self.assertTrue(report["exited_by_itself"], "the sandboxed window closed itself")
        pids = {line.split("\t")[2] for line in trace.read_text(encoding="utf-8").splitlines() if line.count("\t") >= 2
                and line.startswith("window_shown")}
        self.assertIn(str(result["pid"]), pids, "that process showed the window")

if __name__ == "__main__":
    unittest.main()
