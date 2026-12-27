<div align="center">

# Lumina

**A photo and video viewer for Windows. The picture is there before the window is.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Built with Rust](https://img.shields.io/badge/built%20with-Rust-B7410E?logo=rust&logoColor=white)
![Tauri 2](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white)
![Svelte 5](https://img.shields.io/badge/Svelte-5-FF3E00?logo=svelte&logoColor=white)

English | [Türkçe](README.tr.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light.webp">
  <img src="docs/images/lumina-dark.webp" alt="A photo with the filmstrip and the bar of buttons under it" width="860">
</picture>

</div>

Lumina shows photos, Live Photos and videos in one window: HEIC, AVIF, JPEG XL, camera RAW, SVG, HDR screenshots and the usual
video files. It also edits them, marks them up, reads the text in them and exports them.

Version 2 is a rewrite in Rust (Tauri 2 with a Svelte 5 interface). It keeps the settings, favourites and thumbnails of version 1.

> The interface is available in Turkish and English.

## Highlights

- **Fast.** The photo is drawn by the graphics card on a layer of its own and does not wait for the interface. The next and the
  previous picture are ready before you ask for them.
- **Live Photo and Motion Photo** are recognised by themselves: videos inside the file (Google, Samsung, HEIC), `.livp` archives,
  and `IMG_1234.HEIC` + `IMG_1234.MOV` pairs. Hold or click **LIVE** to play them.
- **Gallery** (`G`): the whole folder by days, every picture in its own shape and nothing cut off (or in squares, if you like them better), with the length of the videos. Select many files with `Ctrl` and `Shift`.
- **Edit** (`E`): light, colour, sharpness, straighten, crop, with undo for every step and a comparison with the original.
- **Mark up** (`P`): pen, highlighter, arrow, line, rectangle, ellipse, text, numbers, a spotlight and blur.
- **Copy text** (`T`): the text in a photo can be selected with the mouse, right on the picture. Read by Windows, without a network.
- **Export** (`Ctrl+Shift+X`): JPEG, PNG, WebP, AVIF, JPEG XL, TIFF or BMP, with a size limit that holds and without the location if
  you like.
- **Video** through libmpv: preview pictures over the time bar, subtitles, audio tracks, speed, A-B repeat, single frames.
- **Two designs**, Glass and Neumorphic, each in light, dark or system theme, with ten accent colors.
- **A command line** for scripts and AI agents (`--cli`, JSON Lines).

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-galeri.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-galeri.webp">
  <img src="docs/images/lumina-dark-galeri.webp" alt="The gallery, by days" width="860">
</picture>
</div>

## Features

### Files it opens

| Kind | Extensions |
|---|---|
| Photos | `.jpg` `.jpeg` `.jfif` `.png` `.apng` `.webp` `.gif` `.bmp` `.tif` `.tiff` `.heic` `.heif` `.hif` `.avif` `.jxl` `.jp2` `.ico` `.tga` `.qoi` `.dds` `.exr` `.hdr` and others |
| JPEG XR (HDR game and Xbox captures) | `.jxr` `.wdp` `.hdp`, shown with ordinary brightness |
| Camera RAW | `.dng` `.cr2` `.cr3` `.nef` `.arw` `.raf` `.rw2` `.orf` `.pef` and others |
| Layered and vector | `.psd` `.psb` `.svg` `.svgz` (SVG stays sharp at every zoom) |
| Live Photo archive | `.livp` |
| Video | `.mp4` `.mov` `.m4v` `.mkv` `.webm` `.avi` `.ts` `.m2ts` `.mts` `.3gp` `.ogv` `.wmv` `.flv` `.mpeg` `.mpg` |

### Looking

| | |
|---|---|
| Fit, fill, actual size | `0`, `2`, `1`; the wheel zooms to the pointer (or changes files, as you set it) |
| Folder | Arrow keys, filmstrip, seven orders, live updates when files appear or go |
| Slideshow | `F5`: seconds per picture, mixed order, slow drift |
| Details | `I`: file, camera, lens, exposure, place, histogram |
| Favourites | `F`; the filter shows only them |
| Windows | Every file in a window of its own, or always the same one |

### Editing and files

| | |
|---|---|
| Saving | A copy beside the original by default (`name (edited).jpg`). *Overwrite* asks first and is offered only where nothing but the edit is lost. Capture data, colour profile and captions stay |
| Turning a JPEG | Without touching a pixel |
| Files | Rename, move, copy, print, show in Explorer. Both halves of a Live Photo move together |
| Delete | To the Recycle Bin, with `Ctrl+Z` to bring it back. `Shift+Delete` deletes for good, after a question |

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-duzenle.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-duzenle.webp">
  <img src="docs/images/lumina-dark-duzenle.webp" alt="The edit panel" width="860">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lumina-dark-neumorfik.webp">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/lumina-light-neumorfik.webp">
  <img src="docs/images/lumina-dark-neumorfik.webp" alt="The Neumorphic design" width="860">
</picture>
</div>

## Installation

**Official binary.** Download `Lumina.exe` from [macik.com.tr](https://macik.com.tr). It is a single file and needs no installer.
Put it in a folder you can write to (for example the Desktop) so that updates can replace it. It needs the Microsoft Edge WebView2
Runtime, which Windows 11 and current Windows 10 already have.

Each [GitHub release](https://github.com/Aseloth99/lumina/releases/latest) also carries an exe built from this repository's source at
that version's tag. It takes its updates from the same channel as the official build.

**Unattended install:** the same exe saved as `Lumina-Katılımsız.exe` (any file name containing "Katılımsız" or "Katilimsiz" works)
installs Lumina for the current user when opened, without questions or administrator rights: it goes to
`%LOCALAPPDATA%\Programs\Lumina`, gets Start menu and desktop shortcuts and an entry in Settings > Apps, where it can be removed (or
`Lumina.exe --kaldir`, with `--sessiz` for a silent removal). Under any other name the exe runs as a portable app.

On its first start Lumina adds itself to the "Open with" list of the current user. Settings > General removes it again, or opens the
Windows page for default apps.

Where things are stored:

| What | Where |
|---|---|
| Settings | The registry, `HKCU\Software\Lumina\LuminaViewer` (the same place as version 1) |
| Favourites | `%APPDATA%\Lumina\favorites.json` |
| Thumbnails, places in long videos, log, the video library | `%LOCALAPPDATA%\Lumina\` |

### Keyboard shortcuts

`?` shows them in the window.

| Keys | Action |
|---|---|
| `←` `→`, `A` `D`, `PgUp` `PgDn` | Previous, next file (`←` `→` go 5 s back and on while a video plays) |
| `Home`, `End` | First, last file |
| `Shift+←`, `Shift+→` | 15 s back, on |
| `Space` | Play, pause (also a Live Photo) |
| `,` `.` | One frame back, on |
| `[` `]`, `Backspace` | Slower, faster, normal speed |
| `Ctrl+L`, `K` | Repeat, A-B repeat |
| `M`, `↑` `↓` | Sound off, volume |
| `V`, `B` | Next subtitles, next audio track |
| `S` | Save the frame as a picture |
| `+` `-`, `0` `1` `2` | Zoom, fit, actual size, fill |
| `R`, `L` | Turn right, left |
| `F11`, `F5` | Full screen, slideshow |
| `G`, `F`, `I` | Gallery, favourite, details |
| `E`, `C`, `P`, `T` | Edit, crop, mark up, copy text |
| `Ctrl+S`, `Ctrl+Shift+X`, `Ctrl+P` | Save as, export, print |
| `Ctrl+C`, `Ctrl+Shift+C` | Copy the file, copy the picture |
| `F2`, `Delete`, `Shift+Delete`, `Ctrl+Z` | Rename, delete, delete for good, undo |
| `Ctrl+O`, `Ctrl+Shift+O`, `Ctrl+E` | Open a file, open a folder, show in Explorer |
| `Ctrl+N`, `Ctrl+W`, `Ctrl+Q` | New window, close, quit |
| `Ctrl+,` | Settings |

## Updates and announcements

Lumina asks `https://macik.com.tr/api/updates/check` from time to time whether a newer version exists (turn it off in Settings >
Updates, or press **Check for Updates** there). The request carries the app's name and its version, nothing else.

- The download address must use `https` and belong to `macik.com.tr`; the file must be a Windows program for this CPU and match the
  SHA-256 checksum the server sends.
- The running exe is replaced in place. If the new version fails to start twice, the previous one comes back and that version is not
  offered again.
- With **Install Updates Automatically** on, an update goes in by itself after the last window has closed. An update never interrupts
  an edit that is not saved.

The server can also send an announcement: one line in the window, plain text, gone for good once closed.

## Command line (for scripts and AI)

`Lumina.exe --cli <command> [options]` works without opening a window: no tray icon, no update check, no change of a setting. Every
line on stdout is one JSON object: progress lines `{"event":"progress",...}` and, last, exactly one result, `{"ok":true,...}` or
`{"ok":false,"error":{"code":"...","message":"..."}}`. Exit codes: `0` success, `1` the job failed, `2` wrong command, option or
value. `--result FILE` also writes the result to a JSON file.

| Command | What it does |
| --- | --- |
| `info <file>` | Type, size, dimensions, duration, camera data, place, and the video of a Live Photo |
| `formats` | The extensions Lumina opens |
| `export <file>` | A copy in another format or size: `--out`, `--format jpeg\|png\|webp\|avif\|jxl\|tiff\|bmp`, `--long-edge` or `--percent`, `--quality`, `--max-mb`, `--strip-location`, `--auto-enhance`, `--overwrite` (never the original) |
| `frame <video>` | One frame as a picture: `--at 12.5`, `--out` |
| `ocr <file>` | The text in a photo, with the place of every line |
| `open <file>` | Opens a window with the file, the only command that does |
| `help [command]`, `version` | Every command, option and example as JSON; the version |

```powershell
PS> $r = .\Lumina.exe --cli info "C:\Photos\IMG_1234.HEIC" | ConvertFrom-Json
PS> $r.ok
True
```

In `cmd.exe`, use `start /wait` or pipe the output so that the shell waits for the result.

## Building from source

Requirements: Windows 10 or 11, [Rust](https://rustup.rs) (the toolchain is pinned in `rust-toolchain.toml`; rustup installs it by
itself; like every Rust program on Windows it needs the C++ build tools of Visual Studio) and [Node.js](https://nodejs.org) 22 or
newer. With [NASM](https://www.nasm.us) on the `PATH` the image encoders use the faster assembly paths.

```powershell
git clone https://github.com/Aseloth99/lumina.git
cd lumina
npm ci
npm run build
cargo build --release -p lumina --features custom-protocol
```

The program is `target\release\lumina.exe`.

**libmpv** (`libmpv-2.dll`) is not part of this repository. Without it everything but videos works. Download a Windows build (for
example the `mpv-dev` archives of the builds listed at https://mpv.io/installation/; Lumina is developed against libmpv 0.41) and put
`libmpv-2.dll` beside the exe, or name it with the environment variable `LUMINA_MPV`, or pack it into the exe before you build:

```powershell
cargo run --release -p lumina --example pack_mpv -- C:\path\to\libmpv-2.dll src-tauri\resources\libmpv.zst
```

`npm run dev` alone serves the interface in a browser with sample data. A development build keeps its settings in a folder of its own
and never updates itself.

Tests (those that play videos need `LUMINA_MPV`):

```powershell
cargo test --workspace
npm run check
npm test
```

| Folder | What is in it |
|---|---|
| `crates/lu-core` | The list of files, orders, names, zoom and layout arithmetic |
| `crates/lu-image` | Reading, editing and writing pictures, colour profiles, metadata, Live Photos |
| `crates/lu-canvas` | The layer under the interface: photo, video and glass, drawn by the graphics card |
| `src-tauri` | The app: windows, files, editing, updates, command line |
| `src` | The interface (Svelte 5) |

The interface is a transparent web view. Under it lies a layer of its own (Windows.UI.Composition with Direct3D 11) that shows the
photo and the video. That is why a picture appears while the interface is still starting, and why zooming and playing never wait for it.

## Third-party software

The source code here is under the [MIT License](LICENSE). The `libmpv-2.dll` in the official builds reports itself as distributed
under the GNU GPL, version 2 or later; when you distribute a build that contains it, its terms apply. The other libraries (among them
resvg, mozjpeg, libwebp and ravif) are used under their own licences, listed in `Cargo.lock` and `package-lock.json`.

## License

[MIT](LICENSE)
