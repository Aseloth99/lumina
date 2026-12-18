<div align="center">

# Lumina

**Canlı Fotoğrafları ve Hareketli Fotoğrafları tek dosya gibi açan, Windows için fotoğraf ve video görüntüleyici.**

[English](README.md) | Türkçe

[![Lisans: MIT](https://img.shields.io/badge/lisans-MIT-blue.svg)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB)
![Arayüz: PyQt6](https://img.shields.io/badge/aray%C3%BCz-PyQt6-41CD52)
![Başlatıcı: Rust](https://img.shields.io/badge/ba%C5%9Flat%C4%B1c%C4%B1-Rust-CE422B)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light.webp">
  <img src="docs/images/lumina-dark.webp" alt="Lumina: manzara fotoğrafı, alttaki araç çubuğu ve küçük resim şeridi" width="860">
</picture>

</div>

Lumina, bir fotoğrafı kısa videosuyla eşleştirir (Apple Canlı Fotoğraf, Google ya da Samsung Hareketli Fotoğraf, `.livp` arşivleri)
ve "CANLI" düğmesinden oynatır. Bunun dışındaki çoğu medya türünü de aynı pencerede açar: HEIC, AVIF, JPEG XL, kamera RAW,
SVG, HDR ekran görüntüleri ve yaygın video kapsayıcıları. Arayüz, koyu, açık ya da sistem temalı çerçevesiz bir penceredir.

## Öne Çıkanlar

- **Canlı Fotoğraf ve Hareketli Fotoğraf** kendiliğinden eşleşir: gömülü videolar, `.livp` arşivleri, yan yana duran
  `IMG_1234.HEIC` + `IMG_1234.MOV` çiftleri ve adları farklı olan çiftler için Apple `ContentIdentifier` eşleştirmesi.
- **Tek yerde çok biçim**: JPEG, PNG, WebP, GIF, BMP, TIFF, HEIC/HEIF, AVIF, JPEG XL, JPEG 2000, JPEG XR, PSD, SVG/SVGZ ve
  bir düzine kamera RAW biçimi; ayrıca MP4, MOV, MKV, WebM, AVI gibi video kapsayıcıları.
- **Vektörden keskin SVG**: yakınlaştırdıkça görünen bölge, ayrı bir işçi süreçte vektör kaynaktan yeniden çizilir; arayüz donmaz.
- libmpv ile **GPU hızlandırmalı video** (Windows'ta Direct3D 11): kaydırma çubuğunda önizleme karesi, ses ve altyazı parçası seçimi,
  kare kare ilerleme, hız ayarı ve uzun videolarda "kaldığınız yerden devam".
- **Klasörde gezinme**: ok tuşları, küçük resim şeridi, slayt gösterisi ve klasörde dosya belirince otomatik güncelleme.
- **Galeri görünümü** (`G`): klasörün tamamı küçük resim ızgarası olarak; video süresi ve Canlı rozetleri, boyutu değişen karolar,
  arka planda üretilip diskte saklanan küçük resimler. Binlerce dosyalı klasörlerde de akıcı kalır.
- **Düzenle paneli** (`E`): pozlama, kontrast, açık tonlar, gölgeler, doygunluk, sıcaklık, keskinlik ve düzleştirme; canlı
  önizleme, Otomatik, basılı tutunca özgün hâli gösteren Önce düğmesi, aynı oturumda kırpma ve döndürme. Varsayılan kayıt
  kopyadır; özgün dosya yalnızca Üzerine Yaz seçilirse değişir.
- **Dışa aktarma** (`Ctrl+Shift+X`): JPEG, PNG, WebP ya da AVIF; uzun kenara ya da yüzdeye göre boyut, anlık boyut tahmini,
  isteğe bağlı boyut sınırı ve konum bilgisini çıkarma seçeneği.
- **Dosya işleri**: kırpma, JPEG'de kayıpsız döndürme (yalnızca EXIF yönü), yeniden adlandırma, farklı kaydetme,
  klasöre taşıma/kopyalama ve geri alınabilir Geri Dönüşüm Kutusu silmesi.
- **Ayrıntılar paneli**: dosya bilgisi, EXIF (kamera, lens, konum), çözünürlük ve histogram.
- **Metni Kopyala** (`T`): fotoğraftaki ya da ekran görüntüsündeki yazıyı Windows'un yerleşik yazı tanımasıyla
  (internet gerekmez) okur ve panoya kopyalar; "Göster" metni düzeltip yeniden kopyalayabileceğiniz bir pencerede açar.
- **Türkçe ve İngilizce** arayüz, 10 vurgu rengi, sistem tepsisi simgesi ve Rust ile yazılmış hızlı açılış başlatıcısı.

## Özellikler

### Desteklenen Biçimler

| Tür | Uzantılar |
|---|---|
| Apple / HEIF | `.heic` `.heif` `.hif` `.heics` |
| Modern web biçimleri | `.avif` `.avifs` `.webp` `.jxl` `.jp2` |
| JPEG XR (HDR oyun ve Xbox görüntüleri) | `.jxr` `.wdp` `.hdp` (8 bit SDR'ye ton eşlenir) |
| Yaygın piksel biçimleri | `.jpg` `.jpeg` `.jfif` `.png` `.tif` `.tiff` `.bmp` `.gif` `.ico` `.tga` |
| Kamera RAW | `.dng` `.cr2` `.cr3` `.nef` `.nrw` `.arw` `.srf` `.sr2` `.raf` `.rw2` `.orf` `.pef` |
| Katmanlı / vektör | `.psd` `.psb` `.svg` `.svgz` |
| Canlı Fotoğraf arşivi | `.livp` |
| Video | `.mov` `.mp4` `.m4v` `.webm` `.mkv` `.avi` `.ts` `.m2ts` `.mts` `.3gp` `.ogv` `.wmv` `.flv` `.mpeg` `.mpg` |

Kesin listeler [`app/core/matcher.py`](app/core/matcher.py) içinde (`IMAGE_EXTS`, `VIDEO_EXTS`).

### Canlı Fotoğraf ve Hareketli Fotoğraf Eşleştirme

Bir fotoğraf şu sırayla çözülür (bkz. [`app/core/matcher.py`](app/core/matcher.py) içindeki `resolve_live_video`):

| Kaynak | Nasıl bulunur |
|---|---|
| `.livp` arşivi | ZIP okunur, içindeki fotoğraf ve video kullanılır. |
| Samsung Hareketli Fotoğraf | JPEG içindeki `MotionPhoto_Data` işareti / SEFT kuyruğu. |
| Android / Windows Hareketli Fotoğraf v2 | Video öğesinin uzunluğunu veren XMP kapsayıcı dizini. |
| Google mikro video v1, HEIC `mpvd`, eklenmiş MP4 | XMP'deki ofset ya da görüntünün ardındaki `ftyp` kutusu; kullanılmadan önce doğrulanır. |
| Yan yana dosya | Fotoğrafın yanındaki `IMG_1234.MOV`, `.mp4`, `.m4v` ya da `IMG_1234_HEVC.MOV` / `.mp4` (harf büyüklüğü fark etmez). |
| Apple `ContentIdentifier` | Fotoğraftaki GUID, aynı klasördeki bir videonun GUID'iyle eşleştirilir. |

**Ayarlar > Canlı Fotoğraf** sekmesindeki kimlik eşleştirme aracı bir klasörü tarar ve `ContentIdentifier` değeri bir fotoğrafla
eşleşen videoları, çift aynı adı taşısın diye yeniden adlandırır. Yalnızca videoları yeniden adlandırır, var olan hiçbir dosyanın üzerine yazmaz.

### Görüntüleme ve Gezinme

| | |
|---|---|
| Sığdır / Doldur / 1:1 | Sığdır görüntünün tamamını gösterir, Doldur pencereyi kaplar, `1` gerçek pikselleri gösterir. Sığdır/Doldur seçimi hatırlanır. |
| Yakınlaştırma ve kaydırma | Fare tekerleği, `+` / `-`, sürükleyerek kaydırma; çift tıklama tam ekrandır. |
| Döndürme | `R` / `L` ya da araç çubuğu düğmesi. |
| Klasörde gezinme | Ok tuşları ya da `A` / `D`, `Home` / `End`, küçük resim şeridi, dört sıralama (ad ve tarih, artan ya da azalan). |
| Galeri | `G` ya da başlık çubuğundaki ızgara düğmesi. Geçerli sıralamaya uyar ve baktığınız dosyayı seçili getirir; ok tuşları, `Home` / `End` ve `PgUp` / `PgDn` seçimi taşır, `Enter` ya da çift tıklama açar, `Esc` ya da `G` geri döner. `Ctrl` + fare tekerleği ya da `+` / `-` karo boyutunu değiştirir (hatırlanır). Sağ tık dosya işlerini açar; silme, geri alma, yeniden adlandırma ve kopyalama ızgarada da çalışır, karolar başka uygulamalara sürüklenebilir. |
| Slayt gösterisi | `F5`; `Esc` durdurur. |
| Ayrıntılar paneli | `I` ya da `Alt+Enter`: dosya bilgisi, EXIF, çözünürlük, histogram. |
| Tam ekran | `F11` ya da çift tıklama; boştayken arayüz gizlenir. |
| Birden çok pencere | Birden çok Lumina penceresi açık olabilir. |

### Video

| | |
|---|---|
| Oynatma | Windows'ta `vo=gpu` ve Direct3D 11 ile libmpv, donanım çözümü `auto-safe`. libmpv yoksa ya da video çıkışı kurulamazsa Lumina OpenCV yedeğine düşer. |
| Kaydırma önizlemesi | Kaydırma çubuğunun üzerine gelince hedef karenin küçük resmi. |
| Parçalar | Ses ve altyazı seçimi (menü yalnızca dosyada birden fazla parça varsa görünür); `V` ve `B` altyazıyı ve sesi döngüyle değiştirir. Dış altyazı dosyaları menüden açılabilir. |
| Kare ve hız | `,` / `.` bir kare ilerletir/geri alır; `[` `]` (ayrıca `<` `>` ve `Ctrl+Yukarı` / `Ctrl+Aşağı`) hızı değiştirir; `Backspace` sıfırlar; `S` geçerli kareyi PNG olarak kaydeder. |
| Döngü ve devam | `Ctrl+L` döngüyü açar; 3 dakikadan uzun videolarda son konum hatırlanır (Ayarlar'dan kapatılabilir). Döngü kapalıyken video bitince `Sol` / `Sağ` sarmak yerine dosya değiştirir. |
| Ses çıkışı | Çıkış aygıtı Ayarlar'dan seçilir. |

### Düzenleme ve Dosya İşleri

| | |
|---|---|
| Düzenle paneli | `E` ya da kaydırıcı simgeli düğme. Işık (pozlama, kontrast, açık tonlar, gölgeler), renk (doygunluk, sıcaklık), keskinlik ve düzleştirme (±15°, köşeler kendiliğinden kırpılır); hepsi canlı önizlemeli, kaydırıcıya çift tıklamak onu sıfırlar. Otomatik, ışık ayarlarını önerir; Önce düğmesine (ya da `O` tuşuna) basılı tutunca özgün hâli görünür. Panelin içindeki kırpma ve 90° döndürme aynı oturuma aittir ve tek kayıtla yazılır. |
| Düzenlemeyi kaydetme | "Kopya Olarak Kaydet" (panelde `Ctrl+S`) özgün dosyanın yanına `ad (düzenlenmiş).jpg` adıyla yeni dosya yazar. "Üzerine Yaz" önce sorar ve yalnızca düzenleme dışında hiçbir şeyin kaybolmayacağı dosyalarda sunulur; taşınamayan ek veri içeren dosyalar (örneğin birçok telefon JPEG'inin sonundaki ek blok, HDR kazanç haritası, 16 bit ya da çok sayfalı görüntüler) yalnızca kopya olarak kaydedilir. EXIF, renk profili, DPI ve açıklamalar korunur. Kaydedilmemiş değişiklikle çıkılırsa ne yapılacağı sorulur. |
| Dışa aktarma | `Ctrl+Shift+X`: JPEG, PNG, WebP ya da AVIF; özgün boyut, piksel olarak uzun kenar ya da yüzde (hiçbir zaman büyütülmez); kalite; isteğe bağlı MB cinsinden boyut sınırı (önce kalite, sonra ölçüler düşürülür); "Konum bilgisini çıkar" GPS konumunu ve onu taşıyabilen diğer blokları siler. Tahmini boyut seçenekler değiştikçe güncellenir. Özgün dosyanın üzerine yazılmaz. |
| Kırpma | Sürüklenebilir kırpma çerçevesi ve küçük bir araç çubuğu. |
| Kayıpsız döndürme | JPEG'de yalnızca EXIF yön etiketi yazılır, piksellere dokunulmaz. PNG, BMP, TIFF ve WebP yeniden kodlanır. |
| Dosya işleri | Yeniden Adlandır (`F2`), Farklı Kaydet (`Ctrl+S`), dosyayı kopyala (`Ctrl+C`), görüntüyü kopyala (`Ctrl+Shift+C`), yazdır (`Ctrl+P`), Klasörde Göster (`Ctrl+E`). |
| Klasöre taşı / kopyala | Canlı Fotoğraf çiftinin fotoğrafı ve videosu birlikte taşınır; ad çakışmasında ortak sonek eklenir. |
| Silme | `Delete` dosyayı Geri Dönüşüm Kutusu'na gönderir, `Ctrl+Z` geri alır; `Shift+Delete` kalıcı siler. |
| Metni kopyala (OCR) | `T` ya da sağ tık > Kopyala > Metni Kopyala: gösterilen fotoğraftaki yazı Windows tarafından tanınır (Windows 10 ve sonrası, internet gerekmez; Windows'la kurulan yazı tanıma dillerini kullanır) ve panoya kopyalanır. Kısa bir bilgi kapsülü baş kısmını gösterir; "Göster" metni düzeltip yeniden kopyalayabileceğiniz bir pencere açar (seçili bölüm varsa yalnızca o kopyalanır). Önce görünümdeki döndürme uygulanır; dosyaya hiçbir şey yazılmaz. |

### Görünüm ve Sistem

- **Tema**: Sistem, Koyu ya da Açık (nötr gri yüzeyler) ve **10 vurgu rengi**; Ayarlar > Genel.
- **Dil**: Türkçe, İngilizce ya da otomatik.
- **Tepsi simgesi**: Lumina çalışırken görünür; tek tıkla pencere öne gelir, sağ tıkla menü açılır (bekleyen güncelleme,
  Göster/Gizle, Ayarlar, Tema, Dil, Dosya Aç, Çıkış). Pencereyi kapatmak (X ya da `Alt+F4`) veya `Ctrl+Q` uygulamayı kapatır, simge de
  gider ve arka planda hiçbir şey çalışmaz; tepsi ayarı yoktur. Birden çok Lumina süreci çalışıyorsa simgeyi yalnızca biri
  gösterir; o kapanırsa simgeyi bir başkası devralır.
- **Sistem entegrasyonu (yalnızca Windows)**: Lumina ilk açılışta kendini "Birlikte Aç" listesine ekler (yalnızca geçerli
  kullanıcı için, yönetici hakkı gerekmez, sağ tık menüsüne ayrı bir satır eklemez). Ayarlar > Genel > Sistem Entegrasyonu
  onu listeden çıkarır (bir daha eklenmez) ya da geri ekler ve Windows'un Varsayılan Uygulamalar sayfasını açar.

## Kurulum

### Resmî Sürüm

Çalıştırmaya hazır `Lumina.exe`, **https://macik.com.tr** adresinde. Kurulum gerektirmez; video çözücüyü ve görüntü kodeklerini içerir.

Her [GitHub sürümünde](https://github.com/Aseloth99/lumina/releases/latest) o sürümün etiketindeki kaynaktan derlenmiş bir exe de bulunur. Güncellemelerini resmî sürümle aynı kanaldan alır.

**Katılımsız kurulum:** aynı exe `Lumina-Katılımsız.exe` adıyla kaydedilip (adında "Katılımsız" ya da "Katilimsiz" geçmesi yeter) açılınca programı bu kullanıcıya kurar; soru sormaz, yönetici izni istemez: `%LOCALAPPDATA%\Programs\Lumina` klasörüne kopyalanır, Başlat menüsü ve masaüstü kısayolu ile Ayarlar > Uygulamalar'da bir kaydı olur, oradan kaldırılabilir (ya da `Lumina.exe --kaldir`; sessiz kaldırma için `--sessiz` eklenir). Başka bir adla exe taşınabilir olarak çalışır.

### Kaynaktan

Gereksinimler: Windows 10 ya da üstü, Python 3.12+ ve bir libmpv derlemesi (aşağıya bakın).

```powershell
git clone https://github.com/Aseloth99/lumina.git
cd lumina
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

**libmpv** (`libmpv-2.dll`) bu depoda yoktur. Bir Windows libmpv derlemesi indirin (örneğin https://mpv.io/installation/ sayfasında
listelenen Windows derlemelerinin `mpv-dev` arşivleri; Lumina libmpv 0.41 ile geliştirilmiştir) ve `libmpv-2.dll` dosyasını
`vendor/mpv/` içine koyun. Lumina onu önce `LUMINA_MPV_DIR` ortam değişkeninin gösterdiği klasörde, sonra çalıştırılabilir dosyanın
yanında (ya da onun `vendor/mpv/` klasöründe), deponun `vendor/mpv/` klasöründe ve `Program Files\mpv` içinde arar.
Dosya yoksa uygulama yine açılır ve videoyu OpenCV yedeğiyle oynatır.

Çalıştırma:

```powershell
py -3.12 livePhotoViewer.py [dosya-ya-da-klasör]
# ya da
py -3.12 -m app [dosya-ya-da-klasör]
```

`livePhotoViewer.py`, bir konsol bağlı değilse kendini `pythonw.exe` ile yeniden başlatır; böylece açık bir konsol penceresi kalmaz.

## Kullanım

- `Ctrl+O` ile dosya, `Ctrl+Shift+O` ile klasör açın; dosyayı pencereye sürükleyin, komut satırında yol verin ya da
  "Birlikte Aç"ı kullanın.
- "CANLI" düğmesi yalnızca eşleşen videosu olan fotoğraflarda görünür. `Space` oynatır ve duraklatır.
- Güncelleyicinin dahili olarak kullandığı komut satırı bayrakları: `--show-window`, `--minimized`, `--wait-pid <pid>`, `--updated <eski-sürüm>`.

### Klavye Kısayolları

| İşlem | Tuşlar |
|---|---|
| Önceki / sonraki dosya | `Sol` / `Sağ`, `A` / `D`, `PgUp` / `PgDn` (video oynarken oklar 5 sn atlar; oklarla gezinirken kendiliğinden oynayan videoda ilk 3 saniye oklar dosya değiştirmeyi sürdürür, video bitince (döngü kapalı) yine dosya değiştirir; 10 saniyeden kısa videolarda oklar her zaman dosya değiştirir; `A` / `D` ve `PgUp` / `PgDn` her zaman dosya değiştirir) |
| 15 sn atla | `Shift+Sol` / `Shift+Sağ` (ilk 3 saniyede ve video bittikten sonra da her zaman sarar) |
| Galeriyi aç / kapat | `G` (`Esc` de çıkarır); galeride `Enter` seçili dosyayı açar, `+` / `-` ya da `Ctrl` + tekerlek karo boyutunu değiştirir |
| İlk / son dosya | `Home` / `End` |
| Oynat / duraklat (video, Canlı Fotoğraf) | `Space` |
| Kare kare ilerle | `,` / `.` ya da `Ctrl+Sol` / `Ctrl+Sağ` |
| Hızı azalt / artır / sıfırla | `[` / `]`, `<` / `>`, `Ctrl+Aşağı` / `Ctrl+Yukarı`; `Backspace` sıfırlar |
| Döngü | `Ctrl+L` |
| Sesi kapat / aç, ses düzeyi | `M`, `Yukarı` / `Aşağı` |
| Altyazı / ses parçası | `V` / `B` |
| Geçerli kareyi kaydet | `S` |
| Yakınlaştır / uzaklaştır | `+` ya da `=` / `-` |
| Sığdır / gerçek boyut | `0` ya da `Ctrl+0` / `1` ya da `Ctrl+1` |
| Saat yönünde / tersine döndür | `R` ya da `Ctrl+R` / `L` ya da `Ctrl+Shift+R` |
| Tam ekran | `F11` (çift tıklama da çalışır); `Esc` çıkarır |
| Slayt gösterisi | `F5` |
| Ayrıntılar paneli | `I`, `Ctrl+I` ya da `Alt+Enter` |
| Düzenle paneli | `E` (içinde: `Ctrl+S` kopya kaydeder, `O` basılıyken özgün hâl görünür, `R` / `L` döndürür, `Esc` kapatır) |
| Dışa aktar | `Ctrl+Shift+X` |
| Yeniden Adlandır | `F2` |
| Farklı kaydet / yazdır | `Ctrl+S` / `Ctrl+P` |
| Dosyayı kopyala / görüntüyü kopyala / metni kopyala | `Ctrl+C` / `Ctrl+Shift+C` / `T` |
| Dosya aç / klasör aç | `Ctrl+O` / `Ctrl+Shift+O` |
| Klasörde Göster | `Ctrl+E` |
| Sil / geri al / kalıcı sil | `Delete` / `Ctrl+Z` / `Shift+Delete` |
| Ayarlar / hakkında / çıkış | `Ctrl+,` / `F1` / `Ctrl+Q` (`Alt+F4` pencereyi kapatır) |

### Ayarlar

| Sekme | İçerik |
|---|---|
| **Genel** | Dil, tema (Sistem / Koyu / Açık), vurgu rengi, Canlı Fotoğrafları otomatik oynatma, videoda kaldığınız yerden devam, ses çıkış aygıtı, sistem entegrasyonu (Windows). |
| **Canlı Fotoğraf** | Kimlik eşleştirme: videoları `ContentIdentifier` değerine göre fotoğraflarının adıyla yeniden adlandırır. |
| **Hakkında** | Sürüm, "Güncellemeleri Otomatik Kontrol Et", "Güncellemeleri Otomatik Kur", elle güncelleme denetimi, site bağlantısı. |

Ayarlar `QSettings` ile saklanır (Windows kayıt defterinde `HKCU\Software\Lumina`). Video devam konumları
`%LOCALAPPDATA%\Lumina\resume.json` dosyasında, galeri küçük resimleri `%LOCALAPPDATA%\Lumina\thumbs\` klasöründe (yaklaşık 320 MB'ın
altında tutulur, önce en eskiler silinir), çökme günlüğü `%LOCALAPPDATA%\Lumina\logs\crash.log` dosyasındadır.

## Güncelleme ve Duyurular

Lumina günde bir kez macik.com.tr üzerinden yeni sürümü denetler (Ayarlar > Hakkında'dan kapatılır). İstek yalnızca uygulama adını ve
mevcut sürümü taşır. Sunucu bir SHA-256 sağlama toplamı verirse indirme kurulmadan önce doğrulanır; uyuşmazlıkta paket atılır. Arka
planda kurulum yalnızca sağlama toplamı olan paketlerde yapılır; sağlama toplamı yoksa güncelleme penceresi uyarır ve "Yine de Kur"
onayınızı bekler.

- Yeni sürüm varsa başlık çubuğunda **"Güncelle · vX"** düğmesi çıkar. Sürümü, boyutu ve sürüm notlarını gösteren pencereyi açar; tek
  tıkla, betik ya da konsol penceresi olmadan kurar ve Lumina açık görüntünüzle yeniden başlar.
- "Güncellemeleri Otomatik Kur" açıksa (varsayılan; otomatik denetim kapalıyken pasif) yeni sürüm arka planda indirilir ve Lumina'yı
  kapattığınızda kurulur.
- Yeni sürüm açılışta çökerse bir önceki sürüm geri gelir ve o sürüm bir daha önerilmez.
- Sunucu bir **duyuru** gönderirse pencerenin üstünde tek satır olarak görünür ve kapatma düğmesiyle kapatana dek kalır.

Güncellemeyi yerinde kurma yalnızca Windows'ta paketlenmiş `Lumina.exe` içinde çalışır. Diğer sistemlerde güncelleme penceresi bunun yerine
indirme sayfasını açmayı önerir; kaynaktan çalışırken güncelleme kurulamaz.

## Komut satırı (betikler ve yapay zekâ için)

`Lumina.exe --cli <komut>`, betikler ve yapay zekâ ajanları için pencere açmadan dosya ayrıntılarını okur, fotoğraftaki yazıyı okur ve fotoğraf dışa aktarır. stdout'a JSON Lines yazar
(ilerleme satırları, sonra tek bir sonuç satırı: `{"ok": true, ...}` ya da `{"ok": false, "error": {"code", "message"}}`) ve
0 (başarılı), 1 (iş başarısız) ya da 2 (yanlış kullanım) koduyla çıkar. Bilerek görüntüleyici penceresi açan `open` dışında
pencere, tepsi simgesi, güncelleme denetimi, "Birlikte Aç" kaydı ve ayar değişikliği yoktur; Lumina açıkken de çalışır.

| Komut | Ne yapar |
|---|---|
| `info <dosya>` | Tür, boyut, ölçüler, süre ve kare hızı (video), EXIF özeti (kamera, lens, çekim tarihi, ISO, diyafram, pozlama, odak uzaklığı, flaş, renk alanı, GPS) ve Canlı Fotoğraf eşi: gömülü video ya da yanında aynı adlı video. Dosyayı yalnızca okur. |
| `formats` | Lumina'nın açtığı görüntü ve video uzantıları. |
| `export <dosya>` | Başka biçimde ya da boyutta kopya kaydeder: `--out` (klasör ya da dosya adı), `--format jpeg\|png\|webp\|avif`, `--long-edge` ya da `--percent`, `--quality`, `--max-mb` (sığmıyorsa `size_limit` hatası verir ve hiçbir şey yazmaz), `--strip-location`, `--auto-enhance` (Düzenle panelindeki Otomatik), `--overwrite` (var olan `--out` dosyası için; özgün dosya hiçbir zaman değişmez). |
| `open <dosya>` | Dosyayı (ya da klasörü), Dosya Gezgini'nde çift tıklamadaki gibi yeni bir Lumina penceresinde açar ve süreç numarasını verir. Pencere açan tek komuttur. |
| `ocr <dosya>` | Fotoğraftaki yazıyı Windows'un yazı tanımasıyla okur: `text`, görüntü pikselinde kutularıyla `lines`, kullanılan dil `language` ve kurulu diller `languages`; `--lang tr` (ya da `en-US` ...) dili seçer. Yalnızca dosyayı okur. |
| `help [komut]`, `version` | Tüm komutlar, seçenekler ve örnekler JSON olarak; sürüm. |

```powershell
Lumina.exe --cli info "C:\Fotoğraflar\IMG_1234.HEIC" | ConvertFrom-Json
Lumina.exe --cli formats --out formats.json
```

`--result DOSYA` (ya da `--out DOSYA`) sonuç satırını bir dosyaya da yazar. Hızlı açılış başlatıcısı çıktı tanıtıcılarını ve
uygulamanın çıkış kodunu aynen geçirir; terminalden çağrıda ikisi de o konsola bağlanır. Göreli yollar geçerli klasöre göre çözülür.
`Lumina.exe` pencereli bir programdır: cmd.exe ve Windows PowerShell onu yalnızca çıktısı borulandığında ya da yönlendirildiğinde
(ya da `start /wait` ile) bekler. Çağıran başlatıcıyı sonlandırırsa (ör. zaman aşımında) komut `error.code` `cancelled` ile durur.
Lumina.exe indirildikten ya da güncellendikten sonraki ilk komut programı bir kez açar (birkaç saniye; önce
`{"event": "progress", "stage": "unpacking"}` satırı gelir); sonraki komutlar yaklaşık bir saniyede başlar. `info` yalnızca
dosya başlıklarını okur: genişlik ve yükseklik ekranda göründüğü gibidir (EXIF yönü uygulanır), hiçbir şey çözülmez.

## Mimari

```
lumina/
├── app/
│   ├── main.py              giriş noktası (QApplication, güncelleme önyüklemesi, pencere)
│   ├── cli.py               komut satırı (--cli): info, formats, open, export; pencere kodundan önce çalışır
│   ├── core/                pencere öğesi içermeyen mantık (çoğunda Qt bağımlılığı yok)
│   │   ├── cli_io.py        ortak komut satırı altyapısı (JSON Lines, çıkış kodları, konsol, Ctrl+C)
│   │   ├── matcher.py       fotoğraf <-> video çözümü, klasör listesi, kimlikle birleştirme
│   │   ├── protocols.py     Samsung / Hareketli Fotoğraf v2 / Google v1 / HEIC / .livp ofsetleri
│   │   ├── motion_parser.py gömülü MP4'ü geçici dosyaya çıkarma
│   │   ├── uuid_parser.py   Apple ContentIdentifier okuyucu
│   │   ├── image_loader.py  çözme hattı (Pillow, pillow-heif, rawpy, imagecodecs, HDR)
│   │   ├── svg_loader.py    SVG taban çizimi; svg_region.py / svg_worker.py bölgeyi işçi süreçte yeniden çizer
│   │   ├── mpv_backend.py   libmpv arama ve yükleme
│   │   ├── preview_*.py     kaydırma çubuğu önizleme kareleri
│   │   ├── image_edit.py    kayıpsız JPEG döndürme, kırpma, kaydetme, düzenlenmiş kopya ve üzerine yazma güvenliği
│   │   ├── adjust.py        düzenleme hesabı (ton, keskinlik, düzleştirme, kırpma); önizleme ve kayıt aynısını kullanır
│   │   ├── export.py        JPEG / PNG / WebP / AVIF dışa aktarma (boyut, boyut sınırı, konum silme)
│   │   ├── fileops.py       dosya çiftlerini taşıma / kopyalama; win_shell.py (Geri Dönüşüm Kutusu, Gezgin)
│   │   ├── updater.py       güncelleme denetimi; update_installer.py, self_update.py, update_boot.py
│   │   ├── remote_notice.py sunucu duyurusunu ayrıştırma
│   │   └── registry.py      "Birlikte Aç" kaydı (HKCU)
│   ├── ui/                  PyQt6 arayüzü
│   │   ├── main_window.py   ana pencere; media_actions.py düzenleme / dosya eylemleri karışımı
│   │   ├── canvas.py        QGraphicsView tuvali (sığdır, doldur, yakınlaştır, kaydır)
│   │   ├── player.py        libmpv gömme, OpenCV yedeği
│   │   ├── gallery.py       küçük resim ızgarası (arka planda üretim, bellek ve disk önbelleği)
│   │   ├── filmstrip.py, details_panel.py, settings_dialog.py, update_dialog.py, tray.py ...
│   │   └── message_box.py   QMessageBox yerine kullanılan özel mesaj kutuları
│   └── resources/           temalar, stiller, dil dizgileri (tr / en), simge
├── launcher/                Rust hızlı açılış başlatıcısı (cargo projesi)
├── scripts/                 build_fast_exe.py, smoke_exe.py
├── tests/                   unittest takımı (sentetik medya, ikili test dosyası yok)
├── vendor/mpv/              libmpv-2.dll buraya konur (depoda yok)
├── lumina.spec              PyInstaller tanımı
└── livePhotoViewer.py       kaynaktan çalıştırmak için kolay başlatıcı
```

```mermaid
flowchart LR
    F[Dosya ya da klasör] --> M[matcher: yan dosya / gömülü / kimlik]
    M -->|fotoğraf| L[image_loader / svg_loader]
    M -->|video| P[player: libmpv, OpenCV yedeği]
    L --> C[canvas]
    P --> C
    C --> W[ana pencere: şerit, ayrıntılar, tepsi]
```

Rust başlatıcı (`launcher/`) açılış süresi içindir: tek klasörlük bir PyInstaller çıktısı zip'lenip küçük bir çalıştırılabilir dosyanın
sonuna eklenir; başlatıcı bunu sürüm başına bir kez `%LOCALAPPDATA%\Lumina\runtime\<anahtar>\` altına açar ve uygulamayı oradan
başlatır. Böylece her açılışta yüzlerce MB açılmaz.

## Derleme

```powershell
pip install -r requirements-dev.txt

# Hızlı açılan exe: PyInstaller klasör derlemesi + Rust başlatıcı -> dist\Lumina.exe ve dist\Lumina.zip
# (vendor\mpv içinde libmpv-2.dll ve Rust araç zinciri gerekir; ilk derlemede başlatıcının kasaları indirilir)
py -3.12 scripts/build_fast_exe.py

# Ya da başlatıcısız, tek dosyalık exe
py -3.12 -m PyInstaller --noconfirm --clean lumina.spec
```

`lumina.spec`, `vendor/mpv/libmpv-2.dll` ya da `resvg_py` eksikse hata vererek durur. `scripts/smoke_exe.py [exe] [dosya]`, derlenmiş exe'yi
görünmeyen bir masaüstünde, yalıtılmış ayarlarla başlatır; pencerenin açıldığını ve temiz kapandığını denetler.

## Testler

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
py -3.12 -X utf8 -m unittest discover -s tests
```

Takım yalnızca üretilmiş medya kullanır: `tests/_synthetic.py` geçici bir klasöre bir JPEG ve bir HEIC + MOV çifti yazar; diğer testler
OpenCV ile küçük videolar kodlar. libmpv'yi deneyen testler `libmpv-2.dll` ister (yukarıya bakın; klasörünü `LUMINA_MPV_DIR` ile gösterin).
Kayıt defteri testleri `HKCU` altında geçici bir alt ağaçta çalışır. Rust başlatıcının kendi testleri vardır: `launcher/` içinde `cargo test`.

## Platform Desteği

Windows, birincil ve düzenli olarak kullanılan tek platformdur. macOS ve Linux kod yolları (kullanıcı dizinleri, libmpv arama, yazı tipi
seçimi, Wayland altında X11 tercihi, harf duyarsız dosya arama) birim testlidir, ancak uygulama o sistemlerde çalıştırılmamıştır;
orada deneysel sayılmalıdır.

## Üçüncü Taraf Yazılımlar ve Lisanslar

Bu depodaki kaynak kod [MIT Lisansı](LICENSE) ile yayımlanır. Lumina, kendi koşulları olan yazılımlara dayanır:

- **PyQt6**, GPL-3.0 ya da ticari lisansla sunulur (Qt'nin kendisi LGPL-3.0 ve diğer lisanslarla). Buradaki kaynak kod MIT'tir; ancak PyQt6
  içeren bir ikili dağıtırken PyQt6'nın lisans koşulları geçerlidir.
- **libmpv**: resmî ikililerde kullanılan `libmpv-2.dll`, dosya bilgisinde GNU GPL sürüm 2 ya da üstü ile dağıtıldığını bildirir. mpv
  LGPL 2.1 ya da üstü olarak da derlenebilir; gömdüğünüz derlemenin koşullarına bakın. `python-mpv`, GPL-2.0-or-later ya da LGPL-2.1-or-later'dır.
- **resvg-py** (MIT; `resvg` sarmalar, Apache-2.0 ya da MIT) SVG çizer.
- Pillow, pillow-heif, pillow-avif-plugin, rawpy, imagecodecs, OpenCV ve NumPy kendi lisanslarıyla kullanılır; tekerlekleri kendi
  koşulları olan yerel kütüphaneleri (örneğin libheif, LibRaw ve FFmpeg) içerir. Derlemelerde PyInstaller kullanılır.

## Lisans

[MIT](LICENSE) © 2026 Mustafa Açık
