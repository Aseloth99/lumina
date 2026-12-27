<div align="center">

# Lumina

**Windows için fotoğraf ve video görüntüleyici. Pencere gelmeden fotoğraf gelir.**

![Lisans: MIT](https://img.shields.io/badge/lisans-MIT-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Rust ile yazıldı](https://img.shields.io/badge/yaz%C4%B1ld%C4%B1%C4%9F%C4%B1%20dil-Rust-B7410E?logo=rust&logoColor=white)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Svelte 5](https://img.shields.io/badge/Svelte-5-FF3E00?logo=svelte&logoColor=white)

[English](README.md) | Türkçe

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light.webp">
  <img src="docs/images/lumina-dark.webp" alt="Bir fotoğraf, altında film şeridi ve düğme çubuğu" width="860">
</picture>

</div>

Lumina fotoğrafları, Canlı Fotoğrafları ve videoları tek pencerede gösterir: HEIC, AVIF, JPEG XL, kamera RAW, SVG, HDR ekran
görüntüleri ve bilinen video dosyaları. Ayrıca düzenler, üzerine işaret koyar, içindeki yazıyı okur ve dışa aktarır.

2. sürüm Rust ile (Tauri 2, arayüzü Svelte 5) baştan yazıldı. 1. sürümün ayarlarını, favorilerini ve küçük resimlerini kullanır.

> Arayüz Türkçe ve İngilizcedir.

## Öne çıkanlar

- **Hızlı.** Fotoğrafı ekran kartı kendi katmanına çizer, arayüzü beklemez. Sonraki ve önceki fotoğraf siz istemeden hazırdır.
- **Canlı Fotoğraf ve Motion Photo** kendiliğinden tanınır: dosyanın içindeki videolar (Google, Samsung, HEIC), `.livp` arşivleri ve
  `IMG_1234.HEIC` + `IMG_1234.MOV` çiftleri. Oynatmak için **CANLI** düğmesine basın.
- **Galeri** (`G`): bütün klasör günlere ayrılmış olarak; her resim kendi biçiminde ve kırpılmadan (isterseniz kareler hâlinde), videolar süreleriyle. `Ctrl` ve `Shift` ile çok sayıda dosya seçilir.
- **Düzenle** (`E`): ışık, renk, keskinlik, düzleştirme, kırpma. Her adım geri alınabilir, özgün hâliyle karşılaştırılabilir.
- **İşaretle** (`P`): kalem, fosforlu kalem, ok, çizgi, dikdörtgen, elips, metin, numara, spot ışığı ve bulanıklaştırma.
- **Metni Kopyala** (`T`): fotoğraftaki yazı fotoğrafın üzerinde fareyle seçilir. Yazıyı Windows okur, internet gerekmez.
- **Dışa Aktar** (`Ctrl+Shift+X`): JPEG, PNG, WebP, AVIF, JPEG XL, TIFF ya da BMP; tutan bir boyut sınırıyla ve isterseniz konum
  bilgisi olmadan.
- **Video** libmpv ile oynar: zaman çubuğunda önizleme, altyazı, ses parçaları, hız, A-B tekrarı, kare kare ilerleme.
- **İki tasarım**, Cam ve Neumorfik; ikisi de açık, koyu ya da sistem temasında, on vurgu rengiyle.
- Betikler ve yapay zekâ araçları için **komut satırı** (`--cli`, JSON Lines).

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-galeri.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-galeri.webp">
  <img src="docs/images/lumina-dark-galeri.webp" alt="Günlere ayrılmış galeri" width="860">
</picture>
</div>

## Özellikler

### Açtığı dosyalar

| Tür | Uzantılar |
|---|---|
| Fotoğraf | `.jpg` `.jpeg` `.jfif` `.png` `.apng` `.webp` `.gif` `.bmp` `.tif` `.tiff` `.heic` `.heif` `.hif` `.avif` `.jxl` `.jp2` `.ico` `.tga` `.qoi` `.dds` `.exr` `.hdr` ve başkaları |
| JPEG XR (HDR oyun ve Xbox görüntüleri) | `.jxr` `.wdp` `.hdp`, normal parlaklıkta gösterilir |
| Kamera RAW | `.dng` `.cr2` `.cr3` `.nef` `.arw` `.raf` `.rw2` `.orf` `.pef` ve başkaları |
| Katmanlı ve vektör | `.psd` `.psb` `.svg` `.svgz` (SVG her yakınlıkta keskin kalır) |
| Canlı Fotoğraf arşivi | `.livp` |
| Video | `.mp4` `.mov` `.m4v` `.mkv` `.webm` `.avi` `.ts` `.m2ts` `.mts` `.3gp` `.ogv` `.wmv` `.flv` `.mpeg` `.mpg` |

### Bakmak

| | |
|---|---|
| Sığdır, doldur, gerçek boyut | `0`, `2`, `1`; tekerlek imlecin olduğu yere yakınlaşır (isterseniz dosya değiştirir) |
| Klasör | Ok tuşları, film şeridi, yedi sıralama; klasöre dosya gelip gidince liste kendiliğinden yenilenir |
| Slayt gösterisi | `F5`: fotoğraf başına süre, karışık sıra, yavaş süzülme |
| Ayrıntılar | `I`: dosya, kamera, lens, pozlama, konum, histogram |
| Favoriler | `F`; süzgeç yalnızca onları gösterir |
| Pencereler | Her dosya kendi penceresinde ya da hep aynı pencerede |

### Düzenleme ve dosyalar

| | |
|---|---|
| Kaydetme | Varsayılan olarak aslının yanına kopya (`ad (düzenlenmiş).jpg`). *Üzerine Yaz* önce sorar ve yalnızca düzenleme dışında bir şey kaybolmayacaksa sunulur. Çekim bilgileri, renk profili ve başlıklar kalır |
| JPEG döndürme | Tek piksele dokunmadan |
| Dosyalar | Yeniden adlandırma, taşıma, kopyalama, yazdırma, Gezgin'de gösterme. Canlı Fotoğrafın iki yarısı birlikte gider |
| Silme | Geri dönüşüm kutusuna; `Ctrl+Z` geri getirir. `Shift+Delete` sorduktan sonra kalıcı olarak siler |

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-duzenle.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-duzenle.webp">
  <img src="docs/images/lumina-dark-duzenle.webp" alt="Düzenle paneli" width="860">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-neumorfik.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-neumorfik.webp">
  <img src="docs/images/lumina-dark-neumorfik.webp" alt="Neumorfik tasarım" width="860">
</picture>
</div>

## Kurulum

**Resmî sürüm.** `Lumina.exe` dosyasını [macik.com.tr](https://macik.com.tr) adresinden indirin. Tek dosyadır, kurulum istemez.
Güncellemelerin onu değiştirebilmesi için yazabildiğiniz bir klasöre (örneğin Masaüstü) koyun. Microsoft Edge WebView2 Runtime
gerekir; Windows 11'de ve güncel Windows 10'da zaten vardır.

Her [GitHub sürümünde](https://github.com/Aseloth99/lumina/releases/latest) bu deponun o etiketteki kaynağından derlenmiş bir exe de
bulunur. Güncellemelerini resmî sürümle aynı kanaldan alır.

**Katılımsız kurulum:** aynı exe `Lumina-Katılımsız.exe` adıyla kaydedilirse (adında "Katılımsız" ya da "Katilimsiz" geçmesi
yeterlidir) açıldığında soru sormadan ve yönetici izni istemeden Lumina'yı bu kullanıcıya kurar: `%LOCALAPPDATA%\Programs\Lumina`
klasörüne gider, Başlat menüsüne ve masaüstüne kısayol koyar, Ayarlar > Uygulamalar listesine eklenir ve oradan kaldırılabilir (ya da
`Lumina.exe --kaldir`, sessiz kaldırma için `--sessiz`). Başka bir adla exe taşınabilir program olarak çalışır.

Lumina ilk açılışta kendini bu kullanıcının "Birlikte aç" listesine ekler. Ayarlar > Genel'den çıkarılabilir ya da Windows'un
varsayılan uygulamalar sayfası açılabilir.

Dosyaların yeri:

| Ne | Nerede |
|---|---|
| Ayarlar | Kayıt defteri, `HKCU\Software\Lumina\LuminaViewer` (1. sürümle aynı yer) |
| Favoriler | `%APPDATA%\Lumina\favorites.json` |
| Küçük resimler, uzun videolarda kalınan yer, günlük, video kitaplığı | `%LOCALAPPDATA%\Lumina\` |

### Klavye kısayolları

Pencerede `?` tuşu hepsini gösterir.

| Tuşlar | İşlem |
|---|---|
| `←` `→`, `A` `D`, `PgUp` `PgDn` | Önceki, sonraki dosya (video oynarken `←` `→` 5 sn geri ve ileri gider) |
| `Home`, `End` | İlk, son dosya |
| `Shift+←`, `Shift+→` | 15 sn geri, ileri |
| `Boşluk` | Oynat, duraklat (Canlı Fotoğraf da) |
| `,` `.` | Bir kare geri, ileri |
| `[` `]`, `Geri Silme` | Yavaş, hızlı, normal hız |
| `Ctrl+L`, `K` | Tekrarla, A-B tekrarı |
| `M`, `↑` `↓` | Sesi kapat, ses düzeyi |
| `V`, `B` | Sonraki altyazı, sonraki ses parçası |
| `S` | Kareyi resim olarak kaydet |
| `+` `-`, `0` `1` `2` | Yakınlaş, sığdır, gerçek boyut, doldur |
| `R`, `L` | Sağa, sola döndür |
| `F11`, `F5` | Tam ekran, slayt gösterisi |
| `G`, `F`, `I` | Galeri, favori, ayrıntılar |
| `E`, `C`, `P`, `T` | Düzenle, kırp, işaretle, metni kopyala |
| `Ctrl+S`, `Ctrl+Shift+X`, `Ctrl+P` | Farklı kaydet, dışa aktar, yazdır |
| `Ctrl+C`, `Ctrl+Shift+C` | Dosyayı kopyala, görüntüyü kopyala |
| `F2`, `Delete`, `Shift+Delete`, `Ctrl+Z` | Yeniden adlandır, sil, kalıcı sil, geri al |
| `Ctrl+O`, `Ctrl+Shift+O`, `Ctrl+E` | Dosya aç, klasör aç, Gezgin'de göster |
| `Ctrl+N`, `Ctrl+W`, `Ctrl+Q` | Yeni pencere, kapat, çık |
| `Ctrl+,` | Ayarlar |

## Güncellemeler ve duyurular

Lumina ara sıra `https://macik.com.tr/api/updates/check` adresine yeni sürüm olup olmadığını sorar (Ayarlar > Güncelleme'den kapatılabilir
ya da oradaki **Güncellemeleri Denetle** ile elle sorulabilir). İstekte yalnızca uygulamanın adı ve sürümü vardır.

- İndirme adresi `https` olmalı ve `macik.com.tr` alan adında bulunmalıdır; dosya bu işlemci için bir Windows programı olmalı ve
  sunucunun gönderdiği SHA-256 özetiyle eşleşmelidir.
- Çalışan exe yerinde değiştirilir. Yeni sürüm iki kez açılamazsa önceki sürüm geri gelir ve o sürüm bir daha önerilmez.
- **Güncellemeleri Otomatik Kur** açıksa güncelleme son pencere kapandıktan sonra kurulur. Kaydedilmemiş bir düzenleme hiçbir
  zaman yarıda kesilmez.

Sunucu bir duyuru da gönderebilir: pencerede tek satır, düz metin; kapatılınca bir daha gelmez.

## Komut satırı (betikler ve yapay zekâ için)

`Lumina.exe --cli <komut> [seçenekler]` pencere açmadan çalışır: tepsi simgesi, güncelleme denetimi ve ayar değişikliği yoktur. Çıktının
her satırı bir JSON nesnesidir: önce ilerleme satırları `{"event":"progress",...}`, en sonda tek bir sonuç, `{"ok":true,...}` ya da
`{"ok":false,"error":{"code":"...","message":"..."}}`. Çıkış kodları: `0` başarı, `1` iş başarısız, `2` yanlış komut, seçenek ya da
değer. `--result DOSYA` sonucu bir JSON dosyasına da yazar.

| Komut | Ne yapar |
| --- | --- |
| `info <dosya>` | Tür, boyut, ölçüler, süre, kamera bilgileri, konum ve Canlı Fotoğrafın videosu |
| `formats` | Lumina'nın açtığı uzantılar |
| `export <dosya>` | Başka biçimde ya da boyutta kopya: `--out`, `--format jpeg\|png\|webp\|avif\|jxl\|tiff\|bmp`, `--long-edge` ya da `--percent`, `--quality`, `--max-mb`, `--strip-location`, `--auto-enhance`, `--overwrite` (aslının üzerine asla) |
| `frame <video>` | Bir kareyi resim olarak kaydeder: `--at 12.5`, `--out` |
| `ocr <dosya>` | Fotoğraftaki yazı, her satırın yeriyle |
| `open <dosya>` | Dosyayı pencerede açar; pencere açan tek komut |
| `help [komut]`, `version` | Bütün komutlar, seçenekler ve örnekler JSON olarak; sürüm |

```powershell
PS> $r = .\Lumina.exe --cli info "C:\Fotograflar\IMG_1234.HEIC" | ConvertFrom-Json
PS> $r.ok
True
```

`cmd.exe` içinde kabuğun sonucu beklemesi için `start /wait` kullanın ya da çıktıyı bir boruya verin.

## Kaynaktan derleme

Gerekenler: Windows 10 ya da 11, [Rust](https://rustup.rs) (sürüm `rust-toolchain.toml` içinde sabittir, rustup kendisi kurar;
Windows'taki her Rust programı gibi Visual Studio'nun C++ derleme araçları gerekir) ve [Node.js](https://nodejs.org) 22 ya da yenisi.
`PATH` üzerinde [NASM](https://www.nasm.us) varsa görüntü kodlayıcıları daha hızlı assembly yollarını kullanır.

```powershell
git clone https://github.com/Aseloth99/lumina.git
cd lumina
npm ci
npm run build
cargo build --release -p lumina --features custom-protocol
```

Program `target\release\lumina.exe` olur.

**libmpv** (`libmpv-2.dll`) bu depoda yoktur. Onsuz video dışında her şey çalışır. Bir Windows derlemesi indirin (örneğin
https://mpv.io/installation/ sayfasındaki derlemelerin `mpv-dev` arşivleri; Lumina libmpv 0.41 ile geliştirildi) ve `libmpv-2.dll`
dosyasını exe'nin yanına koyun, `LUMINA_MPV` ortam değişkeniyle gösterin ya da derlemeden önce exe'nin içine paketleyin:

```powershell
cargo run --release -p lumina --example pack_mpv -- C:\yol\libmpv-2.dll src-tauri\resources\libmpv.zst
```

`npm run dev` tek başına arayüzü örnek verilerle tarayıcıda açar. Geliştirme derlemesi ayarlarını kendi klasöründe tutar ve kendini
hiçbir zaman güncellemez.

Testler (video oynatanlar için `LUMINA_MPV` gerekir):

```powershell
cargo test --workspace
npm run check
npm test
```

| Klasör | İçinde ne var |
|---|---|
| `crates/lu-core` | Dosya listesi, sıralamalar, adlar, yakınlaştırma ve yerleşim hesapları |
| `crates/lu-image` | Resim okuma, düzenleme ve yazma, renk profilleri, üst veri, Canlı Fotoğraflar |
| `crates/lu-canvas` | Arayüzün altındaki katman: fotoğraf, video ve cam, ekran kartı çizer |
| `src-tauri` | Uygulama: pencereler, dosyalar, düzenleme, güncelleme, komut satırı |
| `src` | Arayüz (Svelte 5) |

Arayüz saydam bir web görünümüdür. Altında fotoğrafı ve videoyu gösteren ayrı bir katman (Windows.UI.Composition ve Direct3D 11) vardır.
Bu yüzden arayüz daha açılırken fotoğraf görünür; yakınlaştırma ve oynatma onu hiç beklemez.

## Üçüncü taraf yazılımlar

Buradaki kaynak kod [MIT Lisansı](LICENSE) altındadır. Resmî sürümlerdeki `libmpv-2.dll` kendisini GNU GPL sürüm 2 ya da sonrası altında
dağıtılıyor diye tanıtır; onu içeren bir derleme dağıtırken o lisansın koşulları geçerlidir. Diğer kitaplıklar (resvg, mozjpeg, libwebp,
ravif ve başkaları) kendi lisanslarıyla kullanılır; listesi `Cargo.lock` ve `package-lock.json` dosyalarındadır.

## Lisans

[MIT](LICENSE)
