//! Lumina.exe — hızlı açılış başlatıcısı.
//!
//! Eski tek dosyalık (PyInstaller onefile) exe her açılışta içindeki ~380 MB'ı %TEMP%'e açıp kapanınca
//! siliyordu: ilk kare ~2 sn bunun yüzünden gecikiyordu. Bu başlatıcı uygulamanın klasör derlemesini
//! (onedir) sonuna eklenmiş bir zip olarak taşır; her SÜRÜM için yalnızca bir kez
//! `%LOCALAPPDATA%\Lumina\runtime\<anahtar>\` altına açar, sonraki açılışlarda doğrudan oradan başlatır.
//!
//! Exe düzeni: [başlatıcı][payload.zip][iz: ofset u64, uzunluk u64, anahtar 16 bayt, sihir 8 bayt].
//! Anahtar = payload'ın SHA-256 özetinin ilk 16 hex hanesi (derleme betiği yazar): içerik değişince yeni
//! klasör açılır, eski sürümlerin klasörleri sonraki açılışta silinir.
//!
//! Açılan klasör her açılışta bildirim dosyasındaki (`.lumina-ok`: boyut + yol) her dosyanın boyutuyla
//! denetlenir (~250 dosya, birkaç ms): eksik ya da bozulmuş (ör. antivirüs karantinası) bir kurulum
//! yeniden açılır. Uygulamaya kendi yolu `LUMINA_LAUNCHER` ile bildirilir: "Birlikte aç" kaydı, görev
//! çubuğu sabitlemesi ve güncelleyici açılmış kopyayı değil bu exe'yi göstersin.
//!
//! Güncelleme: çalışan Lumina bu exe'yi yeniden adlandırıp yenisini yerine koyar ve yeni başlatıcıyı
//! `--wait-pid <eski süreç>` ile açar. Başlatıcı o süreç çıkana dek (en çok 15 sn) bekler, SONRA uygulamayı açıp eski
//! sürümlerin klasörlerini siler (çalışan eski süreçten klasörünü silmesin); `--wait-pid N` çiftini uygulamaya iletmez.
//! Bu güncelleme sonrası açılışta eski klasör hemen silinemezse (eski sürecin dosyaları çıkıştan sonra kısa süre kilitli
//! kalabilir) birkaç yüz ms aralıkla yeniden denenir; normal açılışlarda yeniden deneme yoktur.

#![windows_subsystem = "windows"]

use std::ffi::{OsStr, OsString};
use std::fs::{self, File};
use std::io::{self, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, SystemTime};

const MAGIC: &[u8; 8] = b"LUMRT\x00\x01\x00";
const TRAILER_LEN: u64 = 8 + 8 + 16 + 8;
const MANIFEST: &str = ".lumina-ok";
const APP_EXE: &str = "Lumina.exe";
/// Başka bir başlatıcının sürmekte olan açma işinin geçici klasörüne bu kadar süre dokunulmaz.
const STALE_TMP: Duration = Duration::from_secs(600);
/// `--wait-pid N`: güncellemeyi kuran eski sürecin çıkışı en çok bu kadar beklenir.
const WAIT_PID_TIMEOUT: Duration = Duration::from_secs(15);
/// Güncelleme sonrası açılışta eski sürecin dosyaları (exe/dll eşlemeleri, antivirüs taraması) çıkıştan hemen sonra birkaç yüz
/// ms daha kilitli kalabilir: eski sürüm klasörü silinemeyen kalırsa bu kadar kez, bu aralıkla yeniden denenir (toplam ~1,5 sn).
const CLEANUP_RETRIES: u32 = 5;
const CLEANUP_RETRY_DELAY: Duration = Duration::from_millis(300);

#[derive(Debug, Clone, PartialEq)]
struct Trailer {
    offset: u64,
    len: u64,
    key: String,
}

fn main() {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    if is_cli(&args) {
        std::process::exit(cli_main(&args));
    }
    let result = std::env::current_exe().map_err(|e| e.to_string()).and_then(|exe| run(&exe));
    if let Err(e) = result {
        message_box(&format!("Lumina başlatılamadı.\nLumina could not start.\n\n{e}"));
        std::process::exit(1);
    }
}

// --- Komut satırı (`Lumina.exe --cli ...`, betikler ve yapay zekâ için) -----------------------------------------------
//
// Uygulama (Python) stdout'una JSON satırları yazar. Başlatıcı: (1) çağıranın verdiği std tanıtıcılarını (boru/dosya ya
// da hiç) uygulamaya AYNEN geçirir, (2) uygulamayı bekler ve onun çıkış kodunu döndürür, (3) terminalden çağrıldıysa
// üst konsola bağlanır (uygulama da `AttachConsole(ATTACH_PARENT_PROCESS)` ile buraya, yani aynı konsola bağlanır) ve
// Ctrl+C / Ctrl+Break'i yok sayar: onları uygulama işler ("cancelled" sonuç satırı), başlatıcı da sonucu bekler.
// Mesaj kutusu, `--wait-pid` ayıklaması, eski sürüm klasörü temizliği ve öne getirme izni yoktur. Açılamazsa tek bir
// JSON hata satırı yazılır.

const CLI_FLAG: &str = "--cli";
/// Başlatıcının kendi ilerleme satırı: uygulama açılırken (sürüm başına bir kez, birkaç saniye).
const UNPACKING_LINE: &str = "{\"event\":\"progress\",\"stage\":\"unpacking\"}\n";

/// Komut satırında başlatıcının yaptığı işler (çağıran çıktıyı ve Ctrl+C'yi bunlara göre ayarlar).
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
enum CliEvent {
    /// Uygulama açılıyor: birkaç saniye sürer, Ctrl+C başlatıcıyı durdurabilir (yarım klasör sonra silinir).
    Unpacking,
    /// Uygulama başlatılmak üzere: bundan sonra Ctrl+C'yi uygulama işler, başlatıcı onun sonucunu bekler.
    Starting,
}

fn is_cli(args: &[OsString]) -> bool {
    args.first().is_some_and(|a| a == CLI_FLAG)
}

fn cli_main(args: &[OsString]) -> i32 {
    let had_stdout = console::prepare_for_cli();
    let mut events = |event: CliEvent| match event {
        CliEvent::Unpacking => console::write_line(UNPACKING_LINE, had_stdout),
        CliEvent::Starting => console::ignore_ctrl_c(),
    };
    let result = std::env::current_exe()
        .map_err(|e| e.to_string())
        .and_then(|exe| runtime_root().and_then(|root| run_cli_with(&exe, &root, args, &mut events)));
    match result {
        Ok(code) => code,
        Err(e) => {
            let line = cli_error_line(args, &format!("Lumina could not start: {e}"));
            console::write_line(&line, had_stdout);
            write_result_file(args, &line);
            1
        }
    }
}

/// Açılmış uygulamayı (gerekirse önce açar) argümanlarla AYNEN çalıştırır, bekler ve çıkış kodunu döndürür.
fn run_cli_with(exe: &Path, root: &Path, args: &[OsString], events: &mut dyn FnMut(CliEvent)) -> Result<i32, String> {
    let trailer = read_trailer(exe).map_err(|e| format!("damaged or incomplete file: {e}"))?;
    let dir = root.join(&trailer.key);
    remove_abandoned_tmp(root);
    if !verify(&dir) {
        events(CliEvent::Unpacking);
        extract(exe, &trailer, root, &dir).map_err(|e| format!("could not unpack ({}): {e}", dir.display()))?;
    }
    events(CliEvent::Starting);
    run_and_wait(&dir.join(APP_EXE), args, exe)
}

fn run_and_wait(app: &Path, args: &[OsString], launcher: &Path) -> Result<i32, String> {
    // std tanıtıcıları devralınır (Stdio::inherit): boru/dosya aynen, hiç yoksa uygulamaya da yok (kendisi konsola bağlanır)
    let status = Command::new(app)
        .args(args)
        .env("LUMINA_LAUNCHER", launcher)
        .status()
        .map_err(|e| format!("{}: {e}", app.display()))?;
    Ok(status.code().unwrap_or(1))
}

/// Yarıda kalmış açma klasörleri (`<anahtar>.tmp<pid>`): açan süreç artık yoksa (ör. açarken Ctrl+C) silinir.
/// Silinen klasör sayısı.
fn remove_abandoned_tmp(root: &Path) -> usize {
    let Ok(entries) = fs::read_dir(root) else { return 0 };
    let mut removed = 0;
    for e in entries.flatten() {
        let name = e.file_name();
        let Some(pid) = name.to_str().and_then(tmp_owner_pid) else { continue };
        if pid != std::process::id() && !process_running(pid) && fs::remove_dir_all(e.path()).is_ok() {
            removed += 1;
        }
    }
    removed
}

/// `0123456789abcdef.tmp1234` -> 1234 (açan başlatıcının süreç numarası).
fn tmp_owner_pid(name: &str) -> Option<u32> {
    let (key, rest) = name.split_once('.')?;
    let pid = rest.strip_prefix("tmp")?;
    let hex = key.len() == 16 && key.bytes().all(|b| b.is_ascii_hexdigit());
    if !hex || pid.is_empty() || !pid.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    pid.parse().ok()
}

/// Süreç hâlâ çalışıyor mu? Açılamıyorsa yalnızca "böyle bir süreç yok" hatasında çalışmıyor sayılır (erişim engeli: çalışıyor).
#[cfg(windows)]
fn process_running(pid: u32) -> bool {
    const SYNCHRONIZE: u32 = 0x0010_0000;
    const ERROR_INVALID_PARAMETER: i32 = 87;
    const WAIT_TIMEOUT: u32 = 0x102;
    unsafe {
        let handle = OpenProcess(SYNCHRONIZE, 0, pid);
        if handle.is_null() {
            return io::Error::last_os_error().raw_os_error() != Some(ERROR_INVALID_PARAMETER);
        }
        let running = WaitForSingleObject(handle, 0) == WAIT_TIMEOUT;
        CloseHandle(handle);
        running
    }
}

#[cfg(not(windows))]
fn process_running(pid: u32) -> bool {
    PathBuf::from(format!("/proc/{pid}")).exists()
}

/// `--cli` sonrasındaki argümanlar: komut adı (seçenek olmayan ilk argüman; yoksa "help") ve sonuç dosyası
/// (`--result` ya da `--out`, `--ad=değer` biçimi de). Uygulamanın ayrıştırması gibi seçenek değeri komut sayılmaz.
fn cli_parse(args: &[OsString]) -> (String, Option<PathBuf>) {
    let mut command: Option<String> = None;
    let (mut result, mut out) = (None, None);
    let mut rest = args.iter().skip(1);
    while let Some(arg) = rest.next() {
        let text = arg.to_string_lossy().into_owned();
        if let Some(option) = text.strip_prefix("--") {
            let (name, inline) = match option.split_once('=') {
                Some((n, v)) => (n.to_string(), Some(OsString::from(v))),
                None => (option.to_string(), None),
            };
            if name == "result" || name == "out" {
                let value = inline.or_else(|| rest.next().cloned()).filter(|v| !v.is_empty()).map(PathBuf::from);
                if name == "result" {
                    result = value;
                } else {
                    out = value;
                }
            }
        } else if !text.starts_with('-') && command.is_none() {
            command = Some(text);
        }
    }
    (command.unwrap_or_else(|| "help".to_string()), result.or(out))
}

/// Komut adı: `--cli`den sonraki ilk seçenek olmayan argüman, seçenek değerleri atlanır (yoksa "help").
fn cli_command_name(args: &[OsString]) -> String {
    cli_parse(args).0
}

/// Hata satırı `--result` / `--out` ile istenen dosyaya da yazılır (elden geldiğince: yazılamazsa sessizce geçilir).
fn write_result_file(args: &[OsString], line: &str) {
    if let Some(path) = cli_parse(args).1 {
        let _ = fs::write(path, line);
    }
}

/// Uygulamanın sonuç satırıyla aynı biçim: `{"ok":false,"command":...,"error":{"code":...,"message":...}}`.
fn cli_error_line(args: &[OsString], message: &str) -> String {
    format!(
        "{{\"ok\":false,\"command\":{},\"error\":{{\"code\":\"runtime_unavailable\",\"message\":{}}}}}\n",
        json_string(&cli_command_name(args)),
        json_string(message)
    )
}

/// JSON metni; ASCII dışı karakterler \uXXXX (uygulamanın çıktısı gibi, konsol kod sayfasından bağımsız).
fn json_string(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 || (c as u32) > 0x7e => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

#[cfg(windows)]
mod console {
    use std::io::Write;

    type Handle = *mut core::ffi::c_void;
    const STD_INPUT_HANDLE: u32 = -10i32 as u32;
    const STD_OUTPUT_HANDLE: u32 = -11i32 as u32;
    const STD_ERROR_HANDLE: u32 = -12i32 as u32;
    const ATTACH_PARENT_PROCESS: u32 = u32::MAX;

    #[link(name = "kernel32")]
    extern "system" {
        fn GetStdHandle(which: u32) -> Handle;
        fn SetStdHandle(which: u32, handle: Handle) -> i32;
        fn AttachConsole(pid: u32) -> i32;
        fn SetConsoleCtrlHandler(handler: Option<unsafe extern "system" fn(u32) -> i32>, add: i32) -> i32;
    }

    unsafe extern "system" fn ignore_ctrl_c_handler(ctrl_type: u32) -> i32 {
        // CTRL_C_EVENT / CTRL_BREAK_EVENT: uygulama işler, başlatıcı onun sonucunu bekler. Kapatma/oturum: varsayılan.
        i32::from(ctrl_type == 0 || ctrl_type == 1)
    }

    fn valid(handle: Handle) -> bool {
        !handle.is_null() && handle as isize != -1
    }

    /// Üst konsola bağlanır (varsa). Bağlanmak std tanıtıcılarını konsola çevirebilir: eski değerler geri yazılır,
    /// uygulama çağıranın verdiğini (ya da hiçbirini) alır. Dönüş: stdout verilmiş miydi.
    pub fn prepare_for_cli() -> bool {
        unsafe {
            let saved: Vec<(u32, Handle)> = [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE]
                .iter()
                .map(|&which| (which, GetStdHandle(which)))
                .collect();
            AttachConsole(ATTACH_PARENT_PROCESS);
            for (which, handle) in &saved {
                SetStdHandle(*which, if valid(*handle) { *handle } else { std::ptr::null_mut() });
            }
            valid(saved[1].1)
        }
    }

    /// Uygulama başlatılırken: Ctrl+C / Ctrl+Break artık uygulamanın ("cancelled"); başlatıcı onun sonucunu bekler.
    /// (Açma sırasında henüz kurulmaz: orada Ctrl+C başlatıcıyı durdurur.)
    pub fn ignore_ctrl_c() {
        unsafe {
            SetConsoleCtrlHandler(Some(ignore_ctrl_c_handler), 1);
        }
    }

    /// Başlatıcının kendi satırları (açma ilerlemesi, hata): stdout verildiyse oraya, yoksa bağlanılan konsola (kabuk istemi zaten yazıldı:
    /// yeni satırda başlar).
    pub fn write_line(line: &str, had_stdout: bool) {
        if had_stdout {
            let mut out = std::io::stdout();
            let _ = out.write_all(line.as_bytes()).and_then(|_| out.flush());
        } else if let Ok(mut con) = std::fs::OpenOptions::new().write(true).open("CONOUT$") {
            let _ = con.write_all(format!("\r\n{line}").as_bytes());
        }
    }
}

#[cfg(not(windows))]
mod console {
    use std::io::Write;

    pub fn prepare_for_cli() -> bool {
        true
    }

    pub fn ignore_ctrl_c() {}

    pub fn write_line(line: &str, _had_stdout: bool) {
        let _ = std::io::stdout().write_all(line.as_bytes());
    }
}

fn run(exe: &Path) -> Result<(), String> {
    run_with(exe, &runtime_root()?, std::env::args_os().skip(1).collect())
}

fn run_with(exe: &Path, root: &Path, args: Vec<OsString>) -> Result<(), String> {
    let (wait_pid, child_args) = split_wait_pid(args);
    let trailer = read_trailer(exe).map_err(|e| format!("Bozuk ya da eksik dosya: {e}"))?;
    let dir = root.join(&trailer.key);
    if !verify(&dir) {
        extract(exe, &trailer, root, &dir).map_err(|e| format!("Açılamadı ({}): {e}", dir.display()))?;
    }
    // Güncelleme sonrası açılış: eski süreç çıkana dek bekle. Açma ve eski klasörleri silme işi ondan SONRA gelir.
    if let Some(pid) = wait_pid {
        wait_for_pid(pid, WAIT_PID_TIMEOUT);
    }
    let child = Command::new(dir.join(APP_EXE))
        .args(&child_args)
        .env("LUMINA_LAUNCHER", exe)
        .spawn()
        .map_err(|e| format!("{}: {e}", dir.join(APP_EXE).display()))?;
    // Başlatıcı birazdan kapanır: penceresini öne getirme hakkını uygulamaya devret.
    allow_foreground(child.id());
    if wait_pid.is_some() {
        // Güncelleme sonrası açılış: eski süreç az önce çıktı, klasörünün dosyaları birkaç yüz ms daha kilitli olabilir (~380 MB
        // bir sonraki açılışa kalmasın). Normal açılışlarda yeniden deneme YOK: açık duran eski sürüm penceresi için bekletmeyiz.
        cleanup_old_retrying(root, &trailer.key, APP_EXE, CLEANUP_RETRIES, CLEANUP_RETRY_DELAY);
    } else {
        cleanup_old(root, &trailer.key);
    }
    Ok(())
}

/// `--wait-pid N` (ya da `--wait-pid=N`) çiftini komut satırından ayırır: (beklenecek süreç, uygulamaya iletilecek argümanlar).
/// Değer sayı değilse (ör. bir dosya yolu) yutulmaz, yalnızca bayrak atılır.
fn split_wait_pid(args: impl IntoIterator<Item = OsString>) -> (Option<u32>, Vec<OsString>) {
    let mut pid = None;
    let mut rest = Vec::new();
    let mut it = args.into_iter().peekable();
    while let Some(arg) = it.next() {
        if arg == "--wait-pid" {
            let value = it.peek().and_then(|v| v.to_str()).and_then(|v| v.parse::<u32>().ok());
            if let Some(n) = value {
                it.next();
                if pid.is_none() {
                    pid = Some(n);
                }
            }
        } else if let Some(v) = arg.to_str().and_then(|a| a.strip_prefix("--wait-pid=")) {
            if let (None, Ok(n)) = (pid, v.parse::<u32>()) {
                pid = Some(n);
            }
        } else {
            rest.push(arg);
        }
    }
    (pid, rest)
}

fn runtime_root() -> Result<PathBuf, String> {
    // Testler / duman testi kendi klasörünü verir (kullanıcınınkine dokunulmasın).
    if let Some(dir) = std::env::var_os("LUMINA_RUNTIME_DIR").filter(|d| !d.is_empty()) {
        return Ok(PathBuf::from(dir));
    }
    let base = std::env::var_os("LOCALAPPDATA").filter(|d| !d.is_empty()).ok_or("LOCALAPPDATA tanımsız")?;
    Ok(PathBuf::from(base).join("Lumina").join("runtime"))
}

fn read_trailer(exe: &Path) -> io::Result<Trailer> {
    let mut f = File::open(exe)?;
    let size = f.metadata()?.len();
    if size < TRAILER_LEN {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "iz yok"));
    }
    f.seek(SeekFrom::Start(size - TRAILER_LEN))?;
    let mut t = [0u8; TRAILER_LEN as usize];
    f.read_exact(&mut t)?;
    parse_trailer(&t, size)
}

fn parse_trailer(t: &[u8], file_size: u64) -> io::Result<Trailer> {
    let bad = |what: &str| io::Error::new(io::ErrorKind::InvalidData, what.to_string());
    if t.len() != TRAILER_LEN as usize || &t[32..40] != MAGIC {
        return Err(bad("iz imzası yok"));
    }
    let offset = u64::from_le_bytes(t[0..8].try_into().unwrap());
    let len = u64::from_le_bytes(t[8..16].try_into().unwrap());
    let key = std::str::from_utf8(&t[16..32]).map_err(|_| bad("anahtar"))?.to_string();
    if !key.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(bad("anahtar"));
    }
    if offset.checked_add(len).is_none_or(|end| end > file_size - TRAILER_LEN) {
        return Err(bad("payload sınırları"));
    }
    Ok(Trailer { offset, len, key })
}

/// Bildirimdeki her dosya yerinde ve boyutu doğru mu.
fn verify(dir: &Path) -> bool {
    let Ok(text) = fs::read_to_string(dir.join(MANIFEST)) else { return false };
    let mut any = false;
    for line in text.lines().filter(|l| !l.is_empty()) {
        let Some((size, rel)) = line.split_once('\t') else { return false };
        let Ok(size) = size.parse::<u64>() else { return false };
        match fs::metadata(dir.join(rel)) {
            Ok(m) if m.is_file() && m.len() == size => any = true,
            _ => return false,
        }
    }
    any && dir.join(APP_EXE).is_file()
}

/// Exe'nin içindeki zip'i okuyan pencere (konumsal okuma: her iş parçacığı kendi dosya tanıtıcısıyla).
struct Slice {
    f: File,
    base: u64,
    len: u64,
    pos: u64,
}

impl Read for Slice {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let left = self.len.saturating_sub(self.pos);
        if left == 0 || buf.is_empty() {
            return Ok(0);
        }
        let n = buf.len().min(left as usize);
        let got = read_at(&self.f, &mut buf[..n], self.base + self.pos)?;
        self.pos += got as u64;
        Ok(got)
    }
}

impl Seek for Slice {
    fn seek(&mut self, to: SeekFrom) -> io::Result<u64> {
        let next = match to {
            SeekFrom::Start(p) => p as i128,
            SeekFrom::End(d) => self.len as i128 + d as i128,
            SeekFrom::Current(d) => self.pos as i128 + d as i128,
        };
        if next < 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "negatif konum"));
        }
        self.pos = next as u64;
        Ok(self.pos)
    }
}

#[cfg(windows)]
fn read_at(f: &File, buf: &mut [u8], offset: u64) -> io::Result<usize> {
    std::os::windows::fs::FileExt::seek_read(f, buf, offset)
}

#[cfg(not(windows))]
fn read_at(f: &File, buf: &mut [u8], offset: u64) -> io::Result<usize> {
    std::os::unix::fs::FileExt::read_at(f, buf, offset)
}

fn open_payload(exe: &Path, t: &Trailer) -> io::Result<zip::ZipArchive<BufReader<Slice>>> {
    let slice = Slice { f: File::open(exe)?, base: t.offset, len: t.len, pos: 0 };
    zip::ZipArchive::new(BufReader::with_capacity(256 * 1024, slice)).map_err(io::Error::other)
}

/// Zip'i geçici bir klasöre açar (birkaç iş parçacığıyla), bildirimi yazar ve klasörü yerine taşır.
fn extract(exe: &Path, t: &Trailer, root: &Path, dir: &Path) -> io::Result<()> {
    fs::create_dir_all(root)?;
    let tmp = root.join(format!("{}.tmp{}", t.key, std::process::id()));
    let _ = fs::remove_dir_all(&tmp);
    fs::create_dir_all(&tmp)?;
    let result = extract_into(exe, t, &tmp).and_then(|manifest| {
        fs::write(tmp.join(MANIFEST), manifest)?;
        place(&tmp, dir)
    });
    if result.is_err() {
        let _ = fs::remove_dir_all(&tmp);
    }
    result
}

fn extract_into(exe: &Path, t: &Trailer, out: &Path) -> io::Result<String> {
    let count = open_payload(exe, t)?.len();
    let workers = std::thread::available_parallelism().map_or(2, |n| n.get()).clamp(1, 4).min(count.max(1));
    let parts: Vec<io::Result<Vec<(u64, String)>>> = std::thread::scope(|s| {
        let handles: Vec<_> = (0..workers)
            .map(|w| {
                s.spawn(move || -> io::Result<Vec<(u64, String)>> {
                    let mut zip = open_payload(exe, t)?;
                    let mut done = Vec::new();
                    for i in (w..count).step_by(workers) {
                        let mut entry = zip.by_index(i).map_err(io::Error::other)?;
                        // Zip içinden klasör dışına yazma (../) olmasın.
                        let Some(rel) = entry.enclosed_name() else {
                            return Err(io::Error::new(io::ErrorKind::InvalidData, "güvensiz yol"));
                        };
                        let path = out.join(&rel);
                        if entry.is_dir() {
                            fs::create_dir_all(&path)?;
                            continue;
                        }
                        if let Some(parent) = path.parent() {
                            fs::create_dir_all(parent)?;
                        }
                        let mut w = BufWriter::with_capacity(256 * 1024, File::create(&path)?);
                        let size = io::copy(&mut entry, &mut w)?;
                        w.flush()?;
                        done.push((size, rel.to_string_lossy().replace('/', "\\")));
                    }
                    Ok(done)
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap_or_else(|_| Err(io::Error::other("iş parçacığı çöktü")))).collect()
    });
    let mut manifest = String::new();
    for part in parts {
        for (size, rel) in part? {
            manifest.push_str(&format!("{size}\t{rel}\n"));
        }
    }
    Ok(manifest)
}

/// Açılan klasörü yerine koyar. Aynı anda başka bir başlatıcı da açtıysa onunki kullanılır.
fn place(tmp: &Path, dir: &Path) -> io::Result<()> {
    if fs::rename(tmp, dir).is_ok() {
        return Ok(());
    }
    if verify(dir) {
        let _ = fs::remove_dir_all(tmp);
        return Ok(());
    }
    // Bozuk eski kopya: kenara al (içinden açık dosya varsa silinemeyebilir), yenisini koy.
    if dir.exists() {
        let aside = dir.with_extension(format!("old{}", std::process::id()));
        fs::rename(dir, &aside)?;
        let _ = fs::remove_dir_all(&aside);
    }
    fs::rename(tmp, dir)
}

/// Eski sürümlerin klasörleri ve yarım kalmış açma işleri. Kullanımdaki (açık) bir eski sürüm silinemez;
/// bir sonraki açılışta yeniden denenir.
fn cleanup_old(root: &Path, key: &str) -> usize {
    cleanup_old_named(root, key, APP_EXE)
}

/// Eski sürüm klasörlerini siler; SİLİNEMEYEN (kullanımda ya da dosyaları kilitli) klasör sayısını döndürür.
fn cleanup_old_named(root: &Path, key: &str, exe_name: &str) -> usize {
    let Ok(entries) = fs::read_dir(root) else { return 0 };
    let mut left = 0;
    for e in entries.flatten() {
        let name = e.file_name();
        let Some(name) = name.to_str() else { continue };
        if name == key || !is_runtime_dir_name(name) {
            continue;
        }
        if name.starts_with(key) && is_recent(&e.path()) {
            continue; // aynı sürümü şu an açan başka bir başlatıcının geçici klasörü
        }
        if in_use(&e.path().join(exe_name)) {
            left += 1; // eski sürümden çalışan başka bir Lumina penceresi var: klasörü kısmen silinip bozulmasın
            continue;
        }
        let _ = fs::remove_dir_all(e.path());
        if e.path().exists() {
            left += 1; // bir dosya kilitliydi (antivirüs, az önce çıkan süreç): sonra yeniden denenir
        }
    }
    left
}

/// `cleanup_old_named`; silinemeyen klasör kalırsa `retries` kez, `delay` arayla yeniden dener. true: hepsi silindi.
/// Yalnızca güncelleme sonrası açılışta kullanılır (eski süreç az önce çıktı ve kilitleri kısa süre sonra düşer).
fn cleanup_old_retrying(root: &Path, key: &str, exe_name: &str, retries: u32, delay: Duration) -> bool {
    for attempt in 0..=retries {
        if cleanup_old_named(root, key, exe_name) == 0 {
            return true;
        }
        if attempt < retries {
            std::thread::sleep(delay);
        }
    }
    false
}

/// Uygulama exe'si şu an çalışıyor mu? Çalışan bir exe yazmak için açılamaz; dosya yoksa kullanımda değildir.
fn in_use(exe: &Path) -> bool {
    match fs::OpenOptions::new().write(true).open(exe) {
        Ok(_) => false,
        Err(e) => e.kind() != io::ErrorKind::NotFound,
    }
}

fn is_runtime_dir_name(name: &str) -> bool {
    let hex = |s: &str| s.len() == 16 && s.bytes().all(|b| b.is_ascii_hexdigit());
    match name.split_once('.') {
        None => hex(name),
        Some((k, rest)) => hex(k) && (rest.starts_with("tmp") || rest.starts_with("old")),
    }
}

fn is_recent(path: &Path) -> bool {
    fs::metadata(path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| SystemTime::now().duration_since(t).ok())
        .is_some_and(|age| age < STALE_TMP)
}

fn wide(s: &OsStr) -> Vec<u16> {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        s.encode_wide().chain(Some(0)).collect()
    }
    #[cfg(not(windows))]
    {
        s.to_string_lossy().encode_utf16().chain(Some(0)).collect()
    }
}

#[cfg(windows)]
#[link(name = "user32")]
extern "system" {
    fn MessageBoxW(hwnd: *mut core::ffi::c_void, text: *const u16, caption: *const u16, utype: u32) -> i32;
    fn AllowSetForegroundWindow(pid: u32) -> i32;
}

/// Süreç `pid` çıkana dek (en çok `timeout`) bekler. Süreç yoksa ya da açılamıyorsa (zaten çıkmış) hemen döner.
/// true: süreç çıktı (ya da yok); false: zaman aşımı.
#[cfg(windows)]
fn wait_for_pid(pid: u32, timeout: Duration) -> bool {
    const SYNCHRONIZE: u32 = 0x0010_0000;
    if pid == std::process::id() {
        return true; // kendimizi beklemeyiz
    }
    unsafe {
        let handle = OpenProcess(SYNCHRONIZE, 0, pid);
        if handle.is_null() {
            return true;
        }
        let ms = timeout.as_millis().min(u128::from(u32::MAX - 1)) as u32;
        let done = WaitForSingleObject(handle, ms) == 0; // WAIT_OBJECT_0
        CloseHandle(handle);
        done
    }
}

#[cfg(not(windows))]
fn wait_for_pid(pid: u32, timeout: Duration) -> bool {
    let proc_dir = PathBuf::from(format!("/proc/{pid}"));
    let start = std::time::Instant::now();
    while proc_dir.exists() {
        if start.elapsed() >= timeout {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    true
}

fn message_box(text: &str) {
    #[cfg(windows)]
    unsafe {
        const MB_ICONERROR: u32 = 0x10;
        let t = wide(&OsString::from(text));
        let c = wide(OsStr::new("Lumina"));
        MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_ICONERROR);
    }
    #[cfg(not(windows))]
    eprintln!("{text}");
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn OpenProcess(desired_access: u32, inherit_handle: i32, process_id: u32) -> *mut core::ffi::c_void;
    fn WaitForSingleObject(handle: *mut core::ffi::c_void, milliseconds: u32) -> u32;
    fn CloseHandle(handle: *mut core::ffi::c_void) -> i32;
}

fn allow_foreground(pid: u32) {
    #[cfg(windows)]
    unsafe {
        AllowSetForegroundWindow(pid);
    }
    #[cfg(not(windows))]
    let _ = pid;
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;
    use std::process::Stdio;
    use std::time::Instant;

    fn temp_dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("lumina-launcher-test-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    /// A fake exe: some "program" bytes, a zip with a few files, the trailer.
    fn fake_exe(dir: &Path, key: &str, files: &[(&str, &[u8])]) -> (PathBuf, Trailer) {
        let mut zip_bytes = Vec::new();
        {
            let mut w = zip::ZipWriter::new(Cursor::new(&mut zip_bytes));
            let opts = zip::write::SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            for (name, data) in files {
                w.start_file(*name, opts).unwrap();
                w.write_all(data).unwrap();
            }
            w.finish().unwrap();
        }
        let program = vec![0x4Du8; 5000];
        let mut exe = program.clone();
        exe.extend_from_slice(&zip_bytes);
        let t = Trailer { offset: program.len() as u64, len: zip_bytes.len() as u64, key: key.to_string() };
        exe.extend_from_slice(&t.offset.to_le_bytes());
        exe.extend_from_slice(&t.len.to_le_bytes());
        exe.extend_from_slice(key.as_bytes());
        exe.extend_from_slice(MAGIC);
        let path = dir.join("Lumina.exe");
        fs::write(&path, exe).unwrap();
        (path, t)
    }

    const KEY: &str = "0123456789abcdef";

    #[test]
    fn trailer_round_trips_and_rejects_garbage() {
        let d = temp_dir("trailer");
        let (exe, t) = fake_exe(&d, KEY, &[("Lumina.exe", b"inner")]);
        assert_eq!(read_trailer(&exe).unwrap(), t);
        let plain = d.join("plain.exe");
        fs::write(&plain, vec![0u8; 100]).unwrap();
        assert!(read_trailer(&plain).is_err(), "an exe without a payload is refused");
        let mut bad = fs::read(&exe).unwrap();
        let n = bad.len();
        bad[n - 24] = b'z'; // not hex
        assert!(parse_trailer(&bad[n - 40..], n as u64).is_err());
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn extracts_once_verifies_and_replaces_a_damaged_copy() {
        let d = temp_dir("extract");
        let big = vec![7u8; 300_000];
        let (exe, t) = fake_exe(
            &d,
            KEY,
            &[("Lumina.exe", b"inner exe"), ("_internal/python312.dll", &big), ("_internal/a/b/c.pyd", b"c"), ("x.txt", b"xx")],
        );
        let root = d.join("runtime");
        let dir = root.join(KEY);
        assert!(!verify(&dir));
        extract(&exe, &t, &root, &dir).unwrap();
        assert!(verify(&dir));
        assert_eq!(fs::read(dir.join("_internal").join("python312.dll")).unwrap().len(), 300_000);
        assert_eq!(fs::read(dir.join("_internal/a/b/c.pyd")).unwrap(), b"c");
        let manifest = fs::read_to_string(dir.join(MANIFEST)).unwrap();
        assert_eq!(manifest.lines().count(), 4);
        assert!(fs::read_dir(&root).unwrap().count() == 1, "no temporary folder left behind");

        // A file damaged (or deleted by an antivirus): the check fails and a new extraction repairs it.
        fs::write(dir.join("x.txt"), b"x").unwrap();
        assert!(!verify(&dir));
        extract(&exe, &t, &root, &dir).unwrap();
        assert!(verify(&dir));
        assert_eq!(fs::read(dir.join("x.txt")).unwrap(), b"xx");
        fs::remove_file(dir.join("_internal/a/b/c.pyd")).unwrap();
        assert!(!verify(&dir));
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn a_zip_entry_that_escapes_the_folder_is_refused() {
        let d = temp_dir("slip");
        let (exe, t) = fake_exe(&d, KEY, &[("Lumina.exe", b"x"), ("../evil.txt", b"no")]);
        let root = d.join("runtime");
        assert!(extract(&exe, &t, &root, &root.join(KEY)).is_err());
        assert!(!root.join("evil.txt").exists() && !d.join("evil.txt").exists());
        assert!(!root.join(KEY).exists());
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn old_versions_and_abandoned_extractions_are_removed_but_nothing_else() {
        let d = temp_dir("cleanup");
        for name in [KEY, "fedcba9876543210", "fedcba9876543210.tmp42", "keep-me", "0123456789abcdef.tmp7"] {
            fs::create_dir_all(d.join(name)).unwrap();
        }
        fs::write(d.join("notes.txt"), b"x").unwrap();
        cleanup_old(&d, KEY);
        let mut left: Vec<String> = fs::read_dir(&d).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect();
        left.sort();
        // Our own version stays, and so does a fresh temporary folder of it (another launcher may be extracting).
        assert_eq!(left, vec![KEY.to_string(), "0123456789abcdef.tmp7".into(), "keep-me".into(), "notes.txt".into()]);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn runtime_dir_names() {
        assert!(is_runtime_dir_name("0123456789abcdef"));
        assert!(is_runtime_dir_name("0123456789abcdef.tmp123"));
        assert!(is_runtime_dir_name("0123456789abcdef.old9"));
        assert!(!is_runtime_dir_name("0123456789abcde"));
        assert!(!is_runtime_dir_name("settings"));
        assert!(!is_runtime_dir_name("0123456789abcdef.bak"));
    }

    fn os(args: &[&str]) -> Vec<OsString> {
        args.iter().map(OsString::from).collect()
    }

    #[test]
    fn the_wait_pid_pair_is_taken_out_and_never_reaches_the_app() {
        let (pid, rest) = split_wait_pid(os(&["--wait-pid", "123", "--updated", "1.0.0", "--show-window", r"C:\Fotoğraflar\a b.jpg"]));
        assert_eq!(pid, Some(123));
        assert_eq!(rest, os(&["--updated", "1.0.0", "--show-window", r"C:\Fotoğraflar\a b.jpg"]));
        let (pid, rest) = split_wait_pid(os(&["foto.jpg", "--wait-pid=77"]));
        assert_eq!((pid, rest), (Some(77), os(&["foto.jpg"])));
        let (pid, rest) = split_wait_pid(os(&["a.jpg", "b.jpg"]));
        assert_eq!((pid, rest), (None, os(&["a.jpg", "b.jpg"])), "without the flag nothing changes");
        let (pid, rest) = split_wait_pid(Vec::<OsString>::new());
        assert_eq!((pid, rest), (None, vec![]));
    }

    #[test]
    fn a_wait_pid_without_a_number_never_swallows_a_file_path() {
        let (pid, rest) = split_wait_pid(os(&["--wait-pid", "foto.jpg"]));
        assert_eq!((pid, rest), (None, os(&["foto.jpg"])), "only the flag is dropped");
        let (pid, rest) = split_wait_pid(os(&["foto.jpg", "--wait-pid"]));
        assert_eq!((pid, rest), (None, os(&["foto.jpg"])));
        let (pid, rest) = split_wait_pid(os(&["--wait-pid=abc", "foto.jpg"]));
        assert_eq!((pid, rest), (None, os(&["foto.jpg"])));
    }

    #[cfg(windows)]
    fn system_cmd() -> PathBuf {
        PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_else(|| OsString::from(r"C:\Windows"))).join("System32").join("cmd.exe")
    }

    /// A harmless process that exits after `seconds` seconds (opens no console window).
    #[cfg(windows)]
    fn sleeper(seconds: u32) -> std::process::Child {
        Command::new(system_cmd())
            .args(["/C", &format!("ping -n {} 127.0.0.1 >nul", seconds + 1)])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap()
    }

    #[cfg(windows)]
    fn wait_until(mut cond: impl FnMut() -> bool) -> bool {
        for _ in 0..40 {
            if cond() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        cond()
    }

    #[cfg(windows)]
    #[test]
    fn waits_for_the_process_to_exit_and_does_not_wait_for_one_that_is_gone() {
        let mut child = sleeper(1);
        let t = Instant::now();
        assert!(wait_for_pid(child.id(), Duration::from_secs(30)), "the process exited");
        assert!(t.elapsed() >= Duration::from_millis(400), "it really waited");
        child.wait().unwrap();
        let t = Instant::now();
        assert!(wait_for_pid(u32::MAX - 7, Duration::from_secs(30)), "a process that does not exist is not waited for");
        assert!(t.elapsed() < Duration::from_secs(3));
        assert!(wait_for_pid(std::process::id(), Duration::from_secs(30)), "never wait for ourselves");
    }

    #[cfg(windows)]
    #[test]
    fn gives_up_when_the_process_outlives_the_timeout() {
        let mut child = sleeper(8);
        let t = Instant::now();
        assert!(!wait_for_pid(child.id(), Duration::from_millis(300)));
        assert!(t.elapsed() < Duration::from_secs(5));
        child.kill().unwrap();
        child.wait().unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_running_exe_counts_as_in_use() {
        let d = temp_dir("inuse");
        let probe = d.join("LuminaProbe.exe");
        fs::copy(system_cmd(), &probe).unwrap();
        assert!(!in_use(&probe), "an idle exe can be opened for writing");
        assert!(!in_use(&d.join("yok.exe")), "a missing file is not in use");
        let mut child = Command::new(&probe)
            .args(["/C", "ping -n 4 127.0.0.1 >nul"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        assert!(in_use(&probe), "a running image cannot be opened for writing");
        child.wait().unwrap();
        assert!(wait_until(|| !in_use(&probe)), "free again once the process is gone");
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn a_version_folder_whose_app_is_still_running_is_not_cleaned() {
        // Another Lumina window may still run from an old version while the new one starts: its folder must not be half-deleted.
        let d = temp_dir("busy");
        let busy = d.join("fedcba9876543210");
        let idle = d.join("aaaaaaaaaaaaaaaa");
        for dir in [&busy, &idle] {
            fs::create_dir_all(dir).unwrap();
            fs::write(dir.join("data.txt"), b"x").unwrap();
        }
        fs::copy(system_cmd(), busy.join("LuminaProbe.exe")).unwrap();
        let mut child = Command::new(busy.join("LuminaProbe.exe"))
            .args(["/C", "ping -n 4 127.0.0.1 >nul"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        cleanup_old_named(&d, KEY, "LuminaProbe.exe");
        assert!(busy.join("data.txt").exists(), "the folder of a running app is left alone");
        assert!(!idle.exists(), "an unused old version is removed");
        child.wait().unwrap();
        assert!(wait_until(|| {
            cleanup_old_named(&d, KEY, "LuminaProbe.exe");
            !busy.exists()
        }));
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn the_app_is_started_only_after_the_waited_process_has_exited() {
        // The real flow: the "Lumina.exe" inside the fake exe is a harmless copy of cmd.exe; opening waits for `--wait-pid`.
        let d = temp_dir("waitrun");
        let payload = fs::read(system_cmd()).unwrap();
        let (exe, _t) = fake_exe(&d, KEY, &[("Lumina.exe", &payload), ("x.txt", b"x")]);
        let root = d.join("runtime");
        let mut old_process = sleeper(2);
        let args = os(&["--wait-pid", &old_process.id().to_string(), "/C", "exit"]);
        let t = Instant::now();
        run_with(&exe, &root, args).unwrap();
        assert!(t.elapsed() >= Duration::from_millis(1200), "the new version waited for the old process: {:?}", t.elapsed());
        assert!(root.join(KEY).join(".lumina-ok").exists(), "the app was unpacked");
        old_process.wait().unwrap();
        let _ = wait_until(|| fs::remove_dir_all(&d).is_ok());
    }

    /// An old version folder whose app (a harmless copy of cmd.exe) runs `ping -n <count>`: returns (folder, running process).
    #[cfg(windows)]
    fn busy_old_folder(d: &Path, name: &str, seconds: u32) -> (PathBuf, std::process::Child) {
        let dir = d.join(name);
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("data.txt"), b"x").unwrap();
        fs::copy(system_cmd(), dir.join(APP_EXE)).unwrap();
        let child = Command::new(dir.join(APP_EXE))
            .args(["/C", &format!("ping -n {} 127.0.0.1 >nul", seconds + 1)])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        (dir, child)
    }

    #[cfg(windows)]
    #[test]
    fn cleanup_reports_how_many_old_folders_it_could_not_remove() {
        let d = temp_dir("left");
        let (busy, mut child) = busy_old_folder(&d, "fedcba9876543210", 3);
        let idle = d.join("aaaaaaaaaaaaaaaa");
        fs::create_dir_all(&idle).unwrap();
        assert_eq!(cleanup_old_named(&d, KEY, APP_EXE), 1, "only the folder of the running app is left");
        assert!(busy.exists() && !idle.exists());
        child.wait().unwrap();
        assert!(wait_until(|| cleanup_old_named(&d, KEY, APP_EXE) == 0));
        assert!(!busy.exists());
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn retrying_cleanup_removes_a_folder_that_becomes_free_shortly_after() {
        // The update case: the old process exits a moment after the first attempt; its folder must not wait for the next launch.
        let d = temp_dir("retry");
        let (busy, mut child) = busy_old_folder(&d, "fedcba9876543210", 2);
        let t = Instant::now();
        assert!(cleanup_old_retrying(&d, KEY, APP_EXE, 40, Duration::from_millis(100)), "gave up although the process exited");
        assert!(!busy.exists(), "the old version folder is gone");
        assert!(t.elapsed() >= Duration::from_millis(500), "it really waited for the process: {:?}", t.elapsed());
        assert!(t.elapsed() < Duration::from_secs(8));
        child.wait().unwrap();
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn retrying_cleanup_gives_up_after_the_retries_and_never_touches_a_folder_in_use() {
        let d = temp_dir("giveup");
        let (busy, mut child) = busy_old_folder(&d, "fedcba9876543210", 8);
        let t = Instant::now();
        assert!(!cleanup_old_retrying(&d, KEY, APP_EXE, 2, Duration::from_millis(100)));
        assert!(t.elapsed() < Duration::from_secs(4), "bounded wait: {:?}", t.elapsed());
        assert!(busy.join("data.txt").exists(), "a running version's folder is left intact");
        child.kill().unwrap();
        child.wait().unwrap();
        assert!(wait_until(|| cleanup_old_named(&d, KEY, APP_EXE) == 0));
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn retrying_cleanup_returns_at_once_when_nothing_is_left() {
        let d = temp_dir("nothing");
        fs::create_dir_all(d.join(KEY)).unwrap();
        fs::create_dir_all(d.join("fedcba9876543210")).unwrap();
        let t = Instant::now();
        assert!(cleanup_old_retrying(&d, KEY, APP_EXE, 5, Duration::from_millis(500)));
        assert!(t.elapsed() < Duration::from_millis(400), "no pointless waiting: {:?}", t.elapsed());
        assert!(!d.join("fedcba9876543210").exists() && d.join(KEY).exists());
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn after_an_update_restart_the_old_version_folder_is_gone_when_the_launcher_returns() {
        // The real flow (K3): `--wait-pid <old process>`; the old runtime folder is removed right after it exits, not at the next launch.
        let d = temp_dir("k3");
        let payload = fs::read(system_cmd()).unwrap();
        let (exe, _t) = fake_exe(&d, KEY, &[("Lumina.exe", &payload), ("x.txt", b"x")]);
        let root = d.join("runtime");
        let (old_dir, mut old_process) = busy_old_folder(&root, "fedcba9876543210", 2);
        let args = os(&["--wait-pid", &old_process.id().to_string(), "/C", "exit"]);
        run_with(&exe, &root, args).unwrap();
        assert!(!old_dir.exists(), "the ~380 MB old version folder was removed right after the update restart");
        assert!(root.join(KEY).join(MANIFEST).exists(), "the new version stays");
        old_process.wait().unwrap();
        let _ = wait_until(|| fs::remove_dir_all(&d).is_ok());
    }

    #[test]
    fn only_a_leading_cli_flag_selects_the_command_line() {
        assert!(is_cli(&os(&["--cli", "info", "a.jpg"])));
        assert!(is_cli(&os(&["--cli"])));
        assert!(!is_cli(&os(&["a.jpg", "--cli"])), "a file path first: the window opens as before");
        assert!(!is_cli(&os(&["--CLI"])) && !is_cli(&os(&["--cli=1"])) && !is_cli(&[]));
    }

    #[test]
    fn the_error_line_has_the_apps_result_shape_and_is_ascii() {
        assert_eq!(cli_command_name(&os(&["--cli", "--out", "x", "info"])), "info", "an option value is not the command");
        assert_eq!(cli_command_name(&os(&["--cli", "--result=r.json", "formats"])), "formats");
        assert_eq!(cli_command_name(&os(&["--cli", "--out", "x"])), "help");
        assert_eq!(cli_command_name(&os(&["--cli", "info", "a.jpg"])), "info");
        assert_eq!(cli_command_name(&os(&["--cli"])), "help");
        let line = cli_error_line(&os(&["--cli", "info"]), "Açılamadı \"C:\\x\"\n😀");
        assert_eq!(
            line,
            "{\"ok\":false,\"command\":\"info\",\"error\":{\"code\":\"runtime_unavailable\",\"message\":\
             \"A\\u00e7\\u0131lamad\\u0131 \\\"C:\\\\x\\\"\\n\\ud83d\\ude00\"}}\n"
        );
        assert!(line.is_ascii() && line.ends_with("}\n") && !line.contains('\r'));
        assert_eq!(json_string("\u{1}\t"), "\"\\u0001\\t\"");
    }

    #[test]
    fn the_error_line_also_goes_to_the_requested_result_file() {
        assert_eq!(cli_parse(&os(&["--cli", "info", "a", "--out", "o.json"])).1, Some(PathBuf::from("o.json")));
        assert_eq!(cli_parse(&os(&["--cli", "--out=o.json", "--result", "r.json"])).1, Some(PathBuf::from("r.json")));
        assert_eq!(cli_parse(&os(&["--cli", "info", "--out="])).1, None);
        assert_eq!(cli_parse(&os(&["--cli", "info", "a.jpg"])).1, None);
        let d = temp_dir("cliresult");
        let file = d.join("sonuç.json");
        let args = os(&["--cli", "info", "--result", file.to_str().unwrap()]);
        let line = cli_error_line(&args, "x");
        write_result_file(&args, &line);
        assert_eq!(fs::read_to_string(&file).unwrap(), line);
        write_result_file(&os(&["--cli", "info", "--out", d.join("yok").join("r.json").to_str().unwrap()]), &line);
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn abandoned_unpack_folders_are_removed_only_when_their_launcher_is_gone() {
        let d = temp_dir("abandoned");
        let mut ended = Command::new(system_cmd()).args(["/C", "exit"]).spawn().unwrap();
        let dead = ended.id();
        ended.wait().unwrap();
        let mut alive = Command::new(system_cmd()).args(["/C", "ping -n 30 127.0.0.1 >nul"]).spawn().unwrap();
        let own = std::process::id();
        let names = [format!("{KEY}.tmp{dead}"), format!("{KEY}.tmp{own}"), format!("{KEY}.tmp{}", alive.id()),
                     format!("{KEY}.old{dead}"), "keep-me.tmp1".to_string(), KEY.to_string()];
        for name in &names {
            fs::create_dir_all(d.join(name).join("sub")).unwrap();
        }
        assert_eq!(remove_abandoned_tmp(&d), 1);
        let mut left: Vec<String> = fs::read_dir(&d).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect();
        left.sort();
        let mut expected: Vec<String> = names[1..].to_vec();
        expected.sort();
        assert_eq!(left, expected, "only the folder of the ended launcher goes");
        assert_eq!(tmp_owner_pid("0123456789abcdef.tmp42"), Some(42));
        assert_eq!(tmp_owner_pid("0123456789abcdef.tmp"), None);
        assert_eq!(tmp_owner_pid("0123456789abcdef.old42"), None);
        assert_eq!(tmp_owner_pid("short.tmp42"), None);
        alive.kill().unwrap();
        alive.wait().unwrap();
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn the_command_line_waits_and_returns_the_apps_exit_code() {
        let t = Instant::now();
        let code = run_and_wait(&system_cmd(), &os(&["/C", "ping -n 2 127.0.0.1 >nul & exit 5"]), Path::new("x.exe")).unwrap();
        assert_eq!(code, 5, "the app's exit code is passed on");
        assert!(t.elapsed() >= Duration::from_millis(700), "it waited for the app: {:?}", t.elapsed());
        assert!(run_and_wait(&PathBuf::from(r"C:\yok\Lumina.exe"), &[], Path::new("x.exe")).is_err());
    }

    #[cfg(windows)]
    #[test]
    fn the_command_line_passes_every_argument_unchanged_and_cleans_nothing() {
        // The fake app (a copy of cmd.exe) ignores the leading `--cli` and runs `/C`: it writes what it was given.
        let d = temp_dir("cli");
        let payload = fs::read(system_cmd()).unwrap();
        let (exe, _t) = fake_exe(&d, KEY, &[("Lumina.exe", &payload), ("x.txt", b"x")]);
        let root = d.join("runtime");
        let old = root.join("fedcba9876543210");
        fs::create_dir_all(&old).unwrap();
        let out = d.join("args.txt");
        let args = os(&["--cli", "/C", "echo", "--wait-pid", "5", ">", out.to_str().unwrap(), "&", "exit", "2"]);
        let t = Instant::now();
        let mut events = Vec::new();
        assert_eq!(run_cli_with(&exe, &root, &args, &mut |e| events.push(e)).unwrap(), 2, "the app's exit code");
        assert!(t.elapsed() < Duration::from_secs(10), "no --wait-pid wait: {:?}", t.elapsed());
        assert_eq!(events, [CliEvent::Unpacking, CliEvent::Starting], "the first call unpacks, then starts the app");
        events.clear();
        run_cli_with(&exe, &root, &args, &mut |e| events.push(e)).unwrap();
        assert_eq!(events, [CliEvent::Starting], "already unpacked: no unpacking line");
        assert!(fs::read_to_string(&out).unwrap().contains("--wait-pid 5"), "the pair reaches the app untouched");
        assert!(root.join(KEY).join(MANIFEST).exists(), "the app was unpacked");
        assert!(old.exists(), "the command line never removes old version folders");
        let _ = wait_until(|| fs::remove_dir_all(&d).is_ok());
    }

    #[cfg(windows)]
    #[test]
    fn a_damaged_exe_gives_an_error_instead_of_a_message_box() {
        let d = temp_dir("clibad");
        let plain = d.join("Lumina.exe");
        fs::write(&plain, vec![0u8; 100]).unwrap();
        let mut events = Vec::new();
        let err = run_cli_with(&plain, &d.join("runtime"), &os(&["--cli", "version"]), &mut |e| events.push(e)).unwrap_err();
        assert!(events.is_empty(), "nothing was started");
        assert!(err.contains("damaged"), "{err}");
        let _ = fs::remove_dir_all(&d);
    }

    #[cfg(windows)]
    #[test]
    fn a_normal_launch_does_not_wait_for_a_running_old_version() {
        // No `--wait-pid`: a still-open window of an older version must not delay the launcher (no retry loop).
        let d = temp_dir("normal");
        let payload = fs::read(system_cmd()).unwrap();
        let (exe, _t) = fake_exe(&d, KEY, &[("Lumina.exe", &payload), ("x.txt", b"x")]);
        let root = d.join("runtime");
        let (old_dir, mut old_process) = busy_old_folder(&root, "fedcba9876543210", 4);
        let t = Instant::now();
        run_with(&exe, &root, os(&["/C", "exit"])).unwrap();
        assert!(t.elapsed() < Duration::from_millis(1300), "launcher stayed around: {:?}", t.elapsed());
        assert!(old_dir.exists(), "the running old version's folder is untouched");
        old_process.kill().unwrap();
        old_process.wait().unwrap();
        let _ = wait_until(|| fs::remove_dir_all(&d).is_ok());
    }
}
