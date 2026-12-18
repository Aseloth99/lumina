"""Komut satırı (--cli, app/cli.py): komut tablosu ve argümanlar, info (görüntü, EXIF, SVG, video, canlı fotoğraf eşi),
formats, open (yeni pencerenin komutu, ortamı ve bayrakları), başlatıcı sonlandırılınca iptal, giriş noktaları.

Pencere açılmaz: `open` testlerinde başlatılan program ya sahte (Popen taklidi) ya da kendi argümanlarını bir dosyaya yazıp
çıkan konsolsuz (DETACHED_PROCESS) bir Python sürecidir; Lumina hiç başlatılmaz. Alt süreç testleri kullanıcı
dizinlerini (APPDATA / LOCALAPPDATA / TEMP) geçici klasöre yönlendirir ve oraya hiçbir şey yazılmadığını doğrular.
Kayıt defterine yazılmaz (_guard).
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _guard  # noqa: E402,F401 — gerçek kayıt defterine yazan test başarısız olur

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import cli  # noqa: E402
from app.core import exif  # noqa: E402
from app.core.cli_io import ListWriter  # noqa: E402
from app.core.matcher import IMAGE_EXTS, VIDEO_EXTS  # noqa: E402
from app.core.version import __version__  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WIN = sys.platform == "win32"


def run_cli(*argv: str) -> tuple[int, list[dict]]:
    writer = ListWriter()
    code = cli.main(list(argv), writer=writer)
    return code, writer.lines


def make_jpeg(path: Path, size=(64, 48), with_exif: bool = True) -> Path:
    from PIL import Image

    img = Image.new("RGB", size, (200, 10, 10))
    if not with_exif:
        img.save(path)
        return path
    data = Image.Exif()
    data[271], data[272], data[306] = "Canon", "EOS R5", "2024:07:01 12:34:56"
    sub = data.get_ifd(0x8769)
    sub[33437], sub[33434], sub[34855], sub[37385], sub[40961], sub[37386] = (18, 10), (1, 125), 200, 1, 1, (50, 1)
    sub[42036] = "RF50mm F1.8 STM"
    gps = data.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (41.0, 0.0, 30.0), "W", (29.0, 0.0, 0.0)
    img.save(path, exif=data)
    return path


def make_video(path: Path, frames: int = 50, size=(64, 48), fps: int = 25) -> Path:
    import cv2
    import numpy as np

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for i in range(frames):
        writer.write(np.full((size[1], size[0], 3), (i * 4) % 255, np.uint8))
    writer.release()
    return path


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lumina_cli_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


# --------------------------------------------------------------------------------------------- argümanlar ve biçim
class ParseTests(TempDirCase):
    def test_help_lists_the_commands_and_version_is_the_apps(self) -> None:
        code, lines = run_cli("help")
        self.assertEqual(code, 0)
        names = [c["name"] for c in lines[-1]["commands"]]
        self.assertEqual(names[:4], ["info", "formats", "open", "export"])
        self.assertIn("help", names)
        self.assertEqual(run_cli("version")[1][-1]["version"], __version__)
        self.assertEqual(run_cli("version")[1][-1]["app"], "Lumina")

    def test_usage_errors_have_codes_and_exit_code_two(self) -> None:
        missing = str(self.tmp / "yok.jpg")
        for argv, code_name in ((("info",), "missing_argument"), (("open",), "missing_argument"),
                                (("info", missing), "path_not_found"), (("open", missing), "path_not_found"),
                                (("info", str(self.tmp)), "invalid_value"), (("info", "  "), "invalid_value"),
                                (("formats", "x"), "too_many_arguments"), (("info", "--bogus", "a"), "unknown_option"),
                                (("nope",), "unknown_command")):
            with self.subTest(argv=argv):
                code, lines = run_cli(*argv)
                self.assertEqual((code, lines[-1]["error"]["code"]), (2, code_name), lines[-1])
                self.assertFalse(lines[-1]["ok"])

    def test_a_stray_argument_is_counted_not_echoed(self) -> None:
        jpg = make_jpeg(self.tmp / "a.jpg")
        code, lines = run_cli("info", str(jpg), "parola-gibi-bir-sey")
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "too_many_arguments"))
        self.assertNotIn("parola", json.dumps(lines))
        self.assertIn("got 2", lines[-1]["error"]["message"])

    def test_result_file(self) -> None:
        out = self.tmp / "sonuç.json"
        code, lines = run_cli("formats", "--out", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), lines[-1])

    def test_relative_paths_use_the_current_folder(self) -> None:
        make_jpeg(self.tmp / "göreli.jpg")
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            code, lines = run_cli("info", "göreli.jpg")
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, lines[-1])
        self.assertEqual(lines[-1]["path"], str(self.tmp / "göreli.jpg"))


# --------------------------------------------------------------------------------------------- info
class InfoTests(TempDirCase):
    def info(self, path: Path) -> dict:
        code, lines = run_cli("info", str(path))
        self.assertEqual(code, 0, lines[-1])
        self.assertEqual(lines[0]["event"], "progress")
        return lines[-1]

    def test_photo_with_exif(self) -> None:
        jpg = make_jpeg(self.tmp / "foto şğ.jpg")
        result = self.info(jpg)
        self.assertEqual((result["kind"], result["supported"], result["extension"]), ("image", True, ".jpg"))
        self.assertEqual((result["readable"], result["width"], result["height"]), (True, 64, 48))
        self.assertEqual(result["size_bytes"], jpg.stat().st_size)
        self.assertEqual(result["name"], "foto şğ.jpg")
        self.assertTrue(result["modified"].startswith(time.strftime("%Y-")))
        self.assertEqual(result["exif"], {
            "camera": "Canon EOS R5", "lens": "RF50mm F1.8 STM", "taken": "2024-07-01T12:34:56", "iso": 200,
            "f_number": 1.8, "exposure_seconds": 0.008, "focal_length_mm": 50.0, "flash_fired": True,
            "color_space": "sRGB", "gps": {"latitude": 41.008333, "longitude": -29.0},
        })
        self.assertIsNone(result["live"])

    def test_the_details_panel_text_is_unchanged(self) -> None:
        """exif.py'deki ayrıştırma ayrıntılar panelinin metnini değiştirmedi (panel ve komut satırı aynı değerleri okur)."""
        details = exif.collect_details(make_jpeg(self.tmp / "panel.jpg"))
        self.assertEqual({k: details[k] for k in ("camera", "lens", "taken", "iso", "aperture", "exposure", "focal",
                                                  "flash", "color_space", "gps", "pixels")}, {
            "camera": "Canon EOS R5", "lens": "RF50mm F1.8 STM", "taken": "01.07.2024 12:34", "iso": "200",
            "aperture": "f/1.8", "exposure": "1/125 sn", "focal": "50 mm", "flash": "Açık (Çaktı)",
            "color_space": "sRGB", "gps": "41.00833, -29.00000", "pixels": "64×48",
        })

    def test_exif_json_mapping(self) -> None:
        self.assertIsNone(cli.exif_json({}))
        self.assertEqual(cli.exif_json({"taken": "garbage ", "iso": "ISO-x", "color_space": 7, "flash": 16,
                                        "exposure": 2.5, "aperture": float("nan")}),
                         {"taken": "garbage", "iso": "ISO-x", "color_space": 7, "flash_fired": False,
                          "exposure_seconds": 2.5})
        self.assertEqual(cli.exif_json({"color_space": 65535, "taken": "2024-07-01T01:02:03"}),
                         {"color_space": "uncalibrated", "taken": "2024-07-01T01:02:03"})

    def test_png_svg_and_unknown_files(self) -> None:
        from PIL import Image

        png = self.tmp / "a.png"
        Image.new("RGBA", (10, 20)).save(png)
        result = self.info(png)
        self.assertEqual((result["width"], result["height"], result["exif"], result["live"]), (10, 20, None, None))
        svg = self.tmp / "v.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80"/>', encoding="utf-8")
        self.assertEqual((self.info(svg)["width"], self.info(svg)["height"]), (120, 80))
        other = self.tmp / "not.txt"
        other.write_text("x", encoding="utf-8")
        result = self.info(other)
        self.assertEqual((result["kind"], result["supported"]), ("other", False))
        self.assertNotIn("width", result)

    def test_an_svg_without_a_size_never_reaches_qtsvg(self) -> None:
        """Boyutsuz, metin içeren SVG: QtSvg, QGuiApplication olmadan süreci düşürürdü (sonuç satırı yok)."""
        from app.core import svg_loader

        svg = self.tmp / "boyutsuz.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text y="20">a</text></svg>', encoding="utf-8")
        with mock.patch.object(svg_loader, "_qt_renderer", side_effect=AssertionError("QtSvg")), \
                mock.patch.object(svg_loader, "_qt_native", side_effect=AssertionError("QtSvg")):
            result = self.info(svg)
            self.assertEqual((result["readable"], result["width"], result["height"], result["problem"]),
                             (True, None, None, None))
            if svg_loader.resvg_py is None:  # resvg kurulu değilse oran ölçülemez; yine de sonuç satırı gelir
                self.assertIsNone(result["aspect_ratio"])
            else:
                self.assertGreater(result["aspect_ratio"], 0)
            with mock.patch.object(svg_loader, "_probe_aspect", return_value=None):
                self.assertIsNone(self.info(svg)["aspect_ratio"])
            broken = self.tmp / "bozuk.svg"
            broken.write_text("<html>not svg</html>", encoding="utf-8")
            result = self.info(broken)
            self.assertEqual((result["readable"], result["problem"]), (False, "cannot_read"))
            self.assertNotIn("aspect_ratio", result)

    def test_a_damaged_image_is_reported_not_raised(self) -> None:
        bad = self.tmp / "bozuk.jpg"
        bad.write_bytes(b"\xff\xd8 not really a jpeg")
        result = self.info(bad)
        self.assertEqual((result["readable"], result["width"], result["height"], result["problem"]),
                         (False, None, None, "cannot_read"))

    def test_sizes_are_as_displayed_with_the_exif_orientation(self) -> None:
        from PIL import Image

        for orientation, size in ((1, (40, 30)), (3, (40, 30)), (6, (30, 40)), (8, (30, 40)), (5, (30, 40))):
            path = self.tmp / f"o{orientation}.jpg"
            data = Image.Exif()
            data[0x0112] = orientation
            Image.new("RGB", (40, 30)).save(path, exif=data)
            with self.subTest(orientation=orientation):
                result = self.info(path)
                self.assertEqual(((result["width"], result["height"]), result["orientation"]), (size, orientation))
        self.assertIsNone(self.info(make_jpeg(self.tmp / "none.jpg", with_exif=False))["orientation"])

    def test_nothing_is_decoded_to_learn_the_size(self) -> None:
        """Yalnızca başlık: PNG'de başlıkta EXIF yoksa Pillow onu bulmak için tüm görüntüyü çözerdi."""
        from PIL import Image, ImageFile, PngImagePlugin

        png = self.tmp / "a.png"
        Image.new("RGB", (300, 200)).save(png)
        with mock.patch.object(PngImagePlugin.PngImageFile, "load", side_effect=AssertionError("decoded")), \
                mock.patch.object(ImageFile.ImageFile, "load", side_effect=AssertionError("decoded")):
            result = self.info(png)
            self.assertEqual((result["readable"], result["width"], result["height"]), (True, 300, 200))
            result = self.info(make_jpeg(self.tmp / "e.jpg", size=(33, 22)))
            self.assertEqual((result["width"], result["exif"]["camera"]), (33, "Canon EOS R5"))

    def test_an_image_over_the_pixel_limit_is_too_large_with_its_declared_size(self) -> None:
        import struct
        import zlib

        from PIL import Image

        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        bomb = self.tmp / "dev.png"  # 20000 x 20000 bildiren, birkaç baytlık PNG
        bomb.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0))
                         + chunk(b"IDAT", zlib.compress(b"\x00" * 10)) + chunk(b"IEND", b""))
        limit = Image.MAX_IMAGE_PIXELS
        result = self.info(bomb)
        self.assertEqual((result["readable"], result["problem"], result["width"], result["height"]),
                         (False, "too_large", 20000, 20000))
        self.assertEqual(Image.MAX_IMAGE_PIXELS, limit, "the limit is restored")

    def test_jpeg_xl_size_comes_from_the_codestream_header(self) -> None:
        import struct

        import imagecodecs
        import numpy as np

        sizes = ((64, 48), (100, 37), (1920, 1080), (12, 10), (513, 7), (8, 8), (31, 640))
        for width, height in sizes:
            stream = imagecodecs.jpegxl_encode(np.zeros((height, width, 3), np.uint8))
            ftyp = struct.pack(">I", 20) + b"ftyp" + b"jxl \x00\x00\x00\x00jxl "
            boxed = (stream, cli._JXL_CONTAINER + ftyp + struct.pack(">I", 8 + len(stream)) + b"jxlc" + stream,
                     cli._JXL_CONTAINER + ftyp + struct.pack(">I", 12 + len(stream)) + b"jxlp" + b"\x80\0\0\0" + stream)
            for data in boxed:
                with self.subTest(size=(width, height), container=data[:4] != b"\xff\x0a"):
                    self.assertEqual(cli.jxl_header(data)[:2], (width, height))
        self.assertIsNone(cli.jxl_header(b"\xff\x0a"), "a truncated header")
        self.assertIsNone(cli.jxl_header(b"\x89PNG\r\n\x1a\n"))
        stream = imagecodecs.jpegxl_encode(np.zeros((30, 50, 3), np.uint8))
        for name in ("a.jxl", "gizli.jpg"):  # uzantısı yanlış olan JPEG XL de açılırken çözülmez
            (self.tmp / name).write_bytes(stream)
            with self.subTest(name=name), \
                    mock.patch.object(imagecodecs, "jpegxl_decode", side_effect=AssertionError("decoded")):
                result = self.info(self.tmp / name)
                self.assertEqual((result["readable"], result["width"], result["height"]), (True, 50, 30))

    def test_jpeg_xr_size_comes_from_its_tags(self) -> None:
        import imagecodecs
        import numpy as np

        for width, height in ((64, 48), (300, 17)):
            self.assertEqual(cli.jxr_size(imagecodecs.jpegxr_encode(np.zeros((height, width, 3), np.uint8))),
                             (width, height))
        path = self.tmp / "a.wdp"
        path.write_bytes(imagecodecs.jpegxr_encode(np.zeros((20, 70, 3), np.uint8)))
        with mock.patch.object(imagecodecs, "jpegxr_decode", side_effect=AssertionError("decoded")):
            result = self.info(path)
        self.assertEqual((result["readable"], result["width"], result["height"]), (True, 70, 20))
        self.assertIsNone(cli.jxr_size(b"II\xbc\x01\xff\xff\xff\xff"))

    def test_camera_raw_size_comes_from_libraw_without_processing(self) -> None:
        raw = self.tmp / "IMG_1.CR3"
        raw.write_bytes(b"raw")
        handle = mock.MagicMock()
        handle.__enter__.return_value.sizes = mock.Mock(width=6000, height=4000, flip=6)
        with mock.patch("rawpy.imread", return_value=handle) as imread:
            result = self.info(raw)
        imread.assert_called_once_with(str(raw))
        handle.__enter__.return_value.postprocess.assert_not_called()
        self.assertEqual((result["kind"], result["readable"], result["width"], result["height"], result["orientation"]),
                         ("image", True, 4000, 6000, 6))
        result = self.info(raw)  # gerçek LibRaw: sahte dosya okunamaz
        self.assertEqual((result["readable"], result["problem"]), (False, "cannot_read"))

    def test_live_photos_are_recognised_without_extracting_anything(self) -> None:
        still = make_jpeg(self.tmp / "IMG_0001.jpg")
        video = make_video(self.tmp / "IMG_0001.MOV")
        result = self.info(still)
        self.assertEqual(result["live"], {"source": "sidecar", "video": str(video)})
        clip = self.info(video)
        self.assertEqual(clip["paired_photo"], str(still))
        motion = self.tmp / "PXL_motion.jpg"
        motion.write_bytes(make_jpeg(self.tmp / "s.jpg").read_bytes() + video.read_bytes())
        temp = self.tmp / "temp"
        temp.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(temp)):
            self.assertEqual(self.info(motion)["live"], {"source": "embedded", "format": "embedded"})
        self.assertEqual(list(temp.iterdir()), [], "no temporary video")
        livp = self.tmp / "a.livp"
        livp.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        result = self.info(livp)
        self.assertEqual((result["kind"], result["live"]), ("live_photo_archive", {"source": "archive"}))

    def test_video(self) -> None:
        clip = make_video(self.tmp / "klip.mp4", frames=50, fps=25)
        result = self.info(clip)
        self.assertEqual((result["kind"], result["readable"], result["width"], result["height"]),
                         ("video", True, 64, 48))
        self.assertEqual((result["fps"], result["duration_seconds"], result["rotation"]), (25.0, 2.0, 0))
        self.assertIsNone(result["paired_photo"])
        broken = self.tmp / "bozuk.mp4"
        broken.write_bytes(b"\x00" * 64)
        result = self.info(broken)
        self.assertEqual((result["readable"], result["duration_seconds"], result["problem"]), (False, None, "cannot_read"))
        self.assertIsNone(self.info(clip)["problem"])


# --------------------------------------------------------------------------------------------- formats
class FormatsTests(unittest.TestCase):
    def test_formats_are_the_viewers_own_lists(self) -> None:
        code, lines = run_cli("formats")
        result = lines[-1]
        self.assertEqual(code, 0)
        self.assertEqual(set(result["image"]), IMAGE_EXTS - {".livp"})
        self.assertEqual(set(result["video"]), VIDEO_EXTS)
        self.assertEqual(result["live_photo_archive"], [".livp"])
        self.assertEqual(result["count"], len(IMAGE_EXTS) + len(VIDEO_EXTS))
        self.assertEqual(result["image"], sorted(result["image"]))
        self.assertIn(".heic", result["image"])
        self.assertIn(".cr3", result["image"])


# --------------------------------------------------------------------------------------------- export
class ExportTests(TempDirCase):
    """`export`: özgün dosyaya hiç dokunmadan başka biçim / boyutta kopya (Dışa Aktar penceresiyle aynı çekirdek)."""

    def photo(self, size=(640, 480)) -> Path:
        return make_jpeg(self.tmp / "a.jpg", size=size)

    def test_default_is_a_jpeg_copy_beside_the_original_that_never_replaces_anything(self) -> None:
        from PIL import Image

        src = self.photo()
        before = src.read_bytes()
        code, lines = run_cli("export", str(src))
        result = lines[-1]
        self.assertEqual(code, 0, lines)
        out = Path(result["path"])
        self.assertEqual((out.parent, out.suffix, out.exists()), (self.tmp, ".jpg", True))
        self.assertNotEqual(out, src)
        self.assertEqual(src.read_bytes(), before, "the original is untouched")
        self.assertEqual((result["format"], result["width"], result["height"], result["quality"]),
                         ("jpeg", 640, 480, 85))
        self.assertEqual(result["size_bytes"], out.stat().st_size)
        self.assertEqual((result["location_removed"], result["auto_enhanced"]), (False, None))
        with Image.open(out) as im:
            self.assertEqual(im.size, (640, 480))
            self.assertTrue(im.getexif().get_ifd(0x8825), "the location is kept unless asked otherwise")
        code, lines = run_cli("export", str(src))  # ikinci kez: yeni ad, ilk kopya da yerinde
        self.assertEqual(code, 0)
        self.assertNotIn(Path(lines[-1]["path"]), (src, out))

    def test_format_follows_the_file_name_and_size_options_shrink_but_never_enlarge(self) -> None:
        from PIL import Image

        src = self.photo()
        for name, extra, fmt, size in (("b.webp", ["--long-edge", "320"], "webp", (320, 240)),
                                       ("c.png", ["--percent", "25"], "png", (160, 120)),
                                       ("d.avif", ["--long-edge", "5000"], "avif", (640, 480)),
                                       ("e.JPEG", [], "jpeg", (640, 480))):
            with self.subTest(name=name):
                out = self.tmp / name
                code, lines = run_cli("export", str(src), "--out", str(out), *extra)
                result = lines[-1]
                self.assertEqual(code, 0, lines)
                self.assertEqual((result["format"], result["width"], result["height"]), (fmt, *size))
                self.assertEqual(result["quality"] is None, fmt == "png")
                with Image.open(out) as im:
                    self.assertEqual((im.format.lower().replace("jpg", "jpeg"), im.size), (fmt, size))

    def test_a_folder_destination_gets_a_free_name_and_format_option_applies(self) -> None:
        src = self.photo()
        folder = self.tmp / "out"
        folder.mkdir()
        code, lines = run_cli("export", str(src), "--out", str(folder), "--format", "png")
        self.assertEqual(code, 0, lines)
        out = Path(lines[-1]["path"])
        self.assertEqual((out.parent, out.suffix), (folder, ".png"))

    def test_strip_location_removes_gps_and_keeps_the_camera(self) -> None:
        from PIL import Image

        src = self.photo()
        out = self.tmp / "clean.jpg"
        code, lines = run_cli("export", str(src), "--out", str(out), "--strip-location")
        self.assertEqual(code, 0, lines)
        self.assertTrue(lines[-1]["location_removed"])
        with Image.open(out) as im:
            data = im.getexif()
            self.assertFalse(dict(data.get_ifd(0x8825)))
            self.assertEqual(data[271], "Canon")
        self.assertNotIn(b"GPS", out.read_bytes())

    def test_size_limit_fits_or_fails_without_writing(self) -> None:
        import numpy as np
        from PIL import Image

        src = self.tmp / "noise.jpg"
        Image.fromarray((np.random.default_rng(7).random((600, 800, 3)) * 255).astype("uint8")).save(src, quality=95)
        out = self.tmp / "small.jpg"
        code, lines = run_cli("export", str(src), "--out", str(out), "--max-mb", "0.05")
        self.assertEqual(code, 0, lines)
        self.assertLessEqual(out.stat().st_size, int(0.05 * 1024 * 1024))
        self.assertLess(lines[-1]["quality"], 85)
        impossible = self.tmp / "none.jpg"
        code, lines = run_cli("export", str(src), "--out", str(impossible), "--max-mb", "0.0001")
        self.assertNotEqual(code, 0)
        self.assertEqual(lines[-1]["error"]["code"], "size_limit")
        self.assertFalse(impossible.exists(), "nothing is written when the limit cannot be met")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["noise.jpg", "small.jpg"], "no leftovers")

    def test_auto_enhance_brightens_a_dark_photo_and_reports_what_it_chose(self) -> None:
        import numpy as np
        from PIL import Image

        rng = np.random.default_rng(3)
        base = np.clip(rng.normal(120, 45, (300, 400, 3)), 0, 255)
        src = self.tmp / "dark.png"
        Image.fromarray((base * 0.3).astype("uint8")).save(src)
        plain, auto = self.tmp / "plain.png", self.tmp / "auto.png"
        self.assertEqual(run_cli("export", str(src), "--out", str(plain))[0], 0)
        code, lines = run_cli("export", str(src), "--out", str(auto), "--auto-enhance")
        self.assertEqual(code, 0, lines)
        chosen = lines[-1]["auto_enhanced"]
        self.assertTrue(chosen and set(chosen) <= {"exposure", "contrast", "highlights", "shadows"}, chosen)
        with Image.open(plain) as a, Image.open(auto) as b:
            self.assertGreater(np.asarray(b).mean(), np.asarray(a).mean() + 10)

    def test_the_original_and_existing_files_are_never_replaced_by_accident(self) -> None:
        src = self.photo()
        before = src.read_bytes()
        for target in (str(src), str(src).upper(), str(self.tmp / "." / "a.jpg")):
            for flags in ([], ["--overwrite"]):
                with self.subTest(target=target, flags=flags):
                    code, lines = run_cli("export", str(src), "--out", target, *flags)
                    self.assertNotEqual(code, 0)
                    # Hep aynı yanıt: "zaten var, --overwrite kullan" denirse o da reddedilirdi (yanıltıcı ipucu).
                    self.assertEqual((code, lines[-1]["error"]["code"]), (2, "invalid_value"))
                    self.assertIn("original", lines[-1]["error"]["message"])
                    self.assertEqual(src.read_bytes(), before)
        other = self.tmp / "other.png"
        other.write_bytes(b"keep me")
        code, lines = run_cli("export", str(src), "--out", str(other))
        self.assertEqual(lines[-1]["error"]["code"], "destination_exists")
        self.assertEqual(other.read_bytes(), b"keep me")
        code, lines = run_cli("export", str(src), "--out", str(other), "--overwrite")
        self.assertEqual(code, 0, lines)
        self.assertNotEqual(other.read_bytes(), b"keep me")

    def test_usage_errors(self) -> None:
        src = self.photo()
        video = make_video(self.tmp / "v.mp4", frames=3)
        cases = (
            (["export", str(self.tmp / "missing.jpg")], "path_not_found"),
            (["export", str(video)], "unsupported_type"),
            (["export", str(src), "--long-edge", "100", "--percent", "50"], "invalid_value"),
            (["export", str(src), "--quality", "0"], "invalid_value"),
            (["export", str(src), "--percent", "101"], "invalid_value"),
            (["export", str(src), "--max-mb", "nan"], "invalid_value"),
            (["export", str(src), "--max-mb", "-1"], "invalid_value"),
            (["export", str(src), "--format", "gif"], "invalid_value"),
            (["export", str(src), "--out", str(self.tmp / "x.gif")], "invalid_value"),
            (["export", str(src), "--out", str(self.tmp / "x.png"), "--format", "jpeg"], "invalid_value"),
            (["export", str(src), "--out", str(self.tmp / "nowhere" / "x.png")], "path_not_found"),
        )
        for argv, expected in cases:
            with self.subTest(argv=argv[1:]):
                code, lines = run_cli(*argv)
                self.assertNotEqual(code, 0)
                self.assertEqual(lines[-1]["error"]["code"], expected, lines[-1])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["a.jpg", "v.mp4"], "errors write nothing")


# --------------------------------------------------------------------------------------------- open
class OpenTests(TempDirCase):
    def test_the_new_window_command_is_the_open_with_command(self) -> None:
        """Derlenmiş sürümde bu sürecin kendi exe'si (başlatıcının başlattığı gibi): pid, pencerenin kendisi."""
        runtime = self.tmp / "runtime" / "0123456789abcdef" / "Lumina.exe"
        photo = self.tmp / "a b.jpg"
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", str(runtime)), \
                mock.patch.dict(os.environ, {"LUMINA_LAUNCHER": str(self.tmp / "Downloads" / "Lumina.exe")}):
            self.assertEqual(cli.launch_command(photo), ([str(runtime), str(photo)], str(runtime.parent)))
        argv, cwd = cli.launch_command(photo)  # kaynaktan
        self.assertEqual((Path(argv[1]).name, argv[2], cwd), ("livePhotoViewer.py", str(photo), str(ROOT)))
        self.assertIn(Path(argv[0]).name.lower(), ("pythonw.exe", "python.exe", Path(sys.executable).name.lower()))

    def test_the_new_window_does_not_inherit_this_processs_runtime_variables(self) -> None:
        extra = {"_MEIPASS2": "x", "_PYI_APPLICATION_HOME_DIR": "x", "PYTHONHOME": "x", "PYTHONPATH": "x",
                 "LUMINA_LAUNCHER": r"C:\x\Lumina.exe", "LUMINA_KEEP_ME": "1"}
        with mock.patch.dict(os.environ, extra):
            env = cli.launch_env()
        self.assertEqual(env.get("LUMINA_KEEP_ME"), "1")
        self.assertEqual(env.get("LUMINA_LAUNCHER"), r"C:\x\Lumina.exe", "the window knows the user's Lumina.exe")
        for key in ("_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "PYTHONHOME", "PYTHONPATH"):
            self.assertNotIn(key, env)

    def test_open_starts_one_detached_window_and_returns_its_pid(self) -> None:
        photo = make_jpeg(self.tmp / "a.jpg")
        fake = mock.Mock(pid=4242)
        with mock.patch.object(cli.subprocess, "Popen", return_value=fake) as popen:
            code, lines = run_cli("open", str(photo))
        self.assertEqual(code, 0, lines[-1])
        self.assertEqual(lines[-1], {"ok": True, "command": "open", "path": str(photo), "pid": 4242,
                                     "new_window": True})
        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertEqual(args[0][-1], str(photo))
        if WIN:
            flags = kwargs["creationflags"]
            self.assertTrue(flags & subprocess.DETACHED_PROCESS and flags & subprocess.CREATE_NEW_PROCESS_GROUP)
            self.assertTrue(flags & 0x01000000, "breaks away from the caller's job first")
        self.assertEqual((kwargs["stdin"], kwargs["stdout"], kwargs["stderr"]), (subprocess.DEVNULL,) * 3)

    def test_a_job_that_forbids_breakaway_still_opens_the_window(self) -> None:
        photo = make_jpeg(self.tmp / "a.jpg")
        fake = mock.Mock(pid=7)
        denied = OSError(13, "Access is denied")
        with mock.patch.object(cli.subprocess, "Popen", side_effect=[denied, fake]) as popen:
            code, lines = run_cli("open", str(photo))
        self.assertEqual((code, lines[-1]["pid"]), (0, 7))
        if WIN:
            self.assertFalse(popen.call_args_list[1].kwargs["creationflags"] & 0x01000000)
        with mock.patch.object(cli.subprocess, "Popen", side_effect=OSError(2, "not found")):
            code, lines = run_cli("open", str(photo))
        self.assertEqual((code, lines[-1]["error"]["code"]), (1, "launch_failed"))

    def test_folders_open_unknown_files_do_not(self) -> None:
        other = self.tmp / "not.txt"
        other.write_text("x", encoding="utf-8")
        with mock.patch.object(cli.subprocess, "Popen", return_value=mock.Mock(pid=1)) as popen:
            code, lines = run_cli("open", str(other))
            self.assertEqual((code, lines[-1]["error"]["code"]), (1, "unsupported_type"))
            popen.assert_not_called()
            code, lines = run_cli("open", str(self.tmp))
            self.assertEqual((code, lines[-1]["path"]), (0, str(self.tmp)))

    @unittest.skipUnless(WIN, "Windows")
    def test_a_real_detached_start_gets_the_path_and_a_clean_environment(self) -> None:
        """Gerçek CreateProcess (Lumina yerine argümanlarını yazan konsolsuz bir Python): pencere yok."""
        report = self.tmp / "report.json"
        script = ("import json, os, sys; json.dump({'argv': sys.argv[1:], 'env': sorted(os.environ)}, "
                  f"open({str(report)!r}, 'w', encoding='utf-8'))")
        photo = make_jpeg(self.tmp / "ğ ş.jpg")
        with mock.patch.dict(os.environ, {"_PYI_X": "1", "LUMINA_LAUNCHER": "x"}):
            proc = cli.spawn_window([sys.executable, "-c", script, str(photo)], str(self.tmp))
        proc.wait(30)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(data["argv"], [str(photo)])
        self.assertNotIn("_PYI_X", data["env"])
        self.assertIn("LUMINA_LAUNCHER", data["env"])


# --------------------------------------------------------------------------------------------- başlatıcı
_CHILD = r"""
import json, os, sys, threading, time
sys.path.insert(0, os.environ["LU_ROOT"])
from app import cli
launcher = os.environ["LU_LAUNCHER"]
cli._LauncherDeath.GRACE = float(os.environ["LU_GRACE"])
mode = os.environ["LU_MODE"]

def slow(ctx):
    ctx.progress(stage="waiting", pid=os.getpid())
    if mode == "stuck":
        threading.Event().wait()  # kesilemeyen bekleme (bir çözücünün içinde takılmış gibi)
    while True:
        time.sleep(0.05)

cli._formats = slow
assert cli._LauncherDeath().watch(launcher), "the parent is the launcher"
code = cli.main(["formats"])
sys.exit(code)
"""

_PARENT = r"""
import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-B", "-c", os.environ["LU_CHILD"]])  # stdout/stderr devralınır
time.sleep(120)
"""


class LauncherDeathTests(unittest.TestCase):
    """Çağıran (ör. zaman aşımında) başlatıcıyı sonlandırınca asıl süreç de durur: sonuç satırı ``cancelled``."""

    def run_tree(self, mode: str, grace: float = 10.0) -> tuple[list[dict], float]:
        env = dict(os.environ, LU_ROOT=str(ROOT), LU_LAUNCHER=sys.executable, LU_CHILD=_CHILD, LU_MODE=mode,
                   LU_GRACE=str(grace))
        parent = subprocess.Popen([sys.executable, "-B", "-c", _PARENT], stdout=subprocess.PIPE, env=env,
                                  stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.addCleanup(parent.stdout.close)
        lines: list[dict] = []
        first = parent.stdout.readline()
        lines.append(json.loads(first))
        child_pid = lines[0]["pid"]
        killed = time.monotonic()
        parent.kill()
        parent.wait(10)
        for raw in parent.stdout:  # boru, asıl süreç bitince kapanır
            lines.append(json.loads(raw))
        elapsed = time.monotonic() - killed
        self.addCleanup(lambda: subprocess.run(["taskkill", "/F", "/PID", str(child_pid)], capture_output=True,
                                               creationflags=NO_WINDOW) if _alive(child_pid) else None)
        self.assertFalse(_alive(child_pid), "the command process is gone")
        return lines, elapsed

    @unittest.skipUnless(WIN, "Windows")
    def test_the_command_is_cancelled_with_a_result_line(self) -> None:
        lines, elapsed = self.run_tree("sleep")
        self.assertEqual(lines[-1]["error"]["code"], "cancelled")
        self.assertLess(elapsed, 8)

    @unittest.skipUnless(WIN, "Windows")
    def test_a_command_stuck_in_native_code_still_ends(self) -> None:
        lines, elapsed = self.run_tree("stuck", grace=1.0)
        self.assertEqual(lines[-1]["event"], "progress", "no result line: the process was ended")
        self.assertLess(elapsed, 8)

    def test_only_the_real_launcher_is_watched(self) -> None:
        self.assertFalse(cli._LauncherDeath().start(), "not frozen: nothing to watch")
        if WIN:
            # hiçbir zaman çalışan bir süreç (dolayısıyla üst süreç) olamayacak bir dosya: bu test dosyası
            self.assertFalse(cli._LauncherDeath().watch(os.path.abspath(__file__)), "the parent is another program")
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"], creationflags=NO_WINDOW,
                                    stdin=subprocess.DEVNULL)
            try:
                self.assertFalse(cli._LauncherDeath().watch(sys.executable, parent=proc.pid),
                                 "a process that started after us is not our launcher")
            finally:
                proc.kill()
                proc.wait(10)


def _alive(pid: int) -> bool:
    if not WIN:
        return False
    import ctypes

    k32 = ctypes.WinDLL("kernel32")
    handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return k32.WaitForSingleObject(handle, 3000) != 0
    finally:
        k32.CloseHandle(handle)


# --------------------------------------------------------------------------------------------- giriş noktaları
# Komut satırının yükleyebileceği uygulama modülleri (izin listesi): pencere, tepsi, güncelleme, kurulum, ayar ve kayıt
# defteri modülleri burada yok. Yeni bir içe aktarma bu listeye ancak gözden geçirilerek eklenir.
ALLOWED_APP_MODULES = {
    "app", "app.cli", "app.core", "app.core.cli_io", "app.core.version", "app.core.matcher", "app.core.fs_case",
    "app.core.protocols", "app.core.motion_parser", "app.core.uuid_parser", "app.core.exif", "app.core.image_loader",
    "app.core.qt_safe", "app.core.startup_trace", "app.core.svg_loader", "app.core.svg_region", "app.core.video_io",
    "app.core.applog", "app.core.crashlog",  # yalnızca beklenmeyen hatanın günlüğü
    "app.core.export", "app.core.image_edit", "app.core.adjust",  # export komutu (Qt içermez)
    "app.core.ocr",  # ocr komutu: yalnızca ctypes + WinRT (Qt, winreg yok)
}

_PROBE = r"""
import json, os, runpy, sys
preloaded = set(sys.modules)  # yorumlayıcının kendi açılışı (site paketleri) sayılmaz
entry, report = os.environ["LU_ENTRY"], os.environ["LU_REPORT"]
sys.path.insert(0, os.environ["LU_ROOT"])
sys.argv = [entry, "--cli", *json.loads(os.environ["LU_ARGS"])]
code = None
try:
    runpy.run_path(entry, run_name="__main__")
except SystemExit as exc:
    code = exc.code
allowed = set(json.loads(os.environ["LU_ALLOWED"]))
forbidden = sorted(m for m in set(sys.modules) - preloaded
                   if ((m == "app" or m.startswith("app.")) and m not in allowed)
                   or m.startswith(("PyQt6.QtWidgets", "PyQt6.QtMultimedia", "mpv", "winreg")))
app = None
if "PyQt6.QtGui" in sys.modules:
    from PyQt6.QtGui import QGuiApplication
    app = QGuiApplication.instance() is not None
with open(report, "w", encoding="utf-8") as fh:
    json.dump({"code": code, "qt": sorted(m for m in sys.modules if m.startswith("PyQt6.")), "forbidden": forbidden,
               "app": app}, fh)
sys.stdout.flush()
"""


class MainEntryTests(TempDirCase):
    """Gerçek giriş noktaları alt süreçte, borulu stdout ile (ajanın çağırdığı gibi); kullanıcı dizinleri geçici."""

    def run_entry(self, entry: str, *argv: str) -> tuple[int, list[dict], dict, bytes]:
        report = self.tmp / "report.json"
        home = self.tmp / "home"
        env = dict(os.environ, LU_ROOT=str(ROOT), LU_ENTRY=str(ROOT / entry), LU_REPORT=str(report),
                   LU_ARGS=json.dumps(list(argv)), LU_ALLOWED=json.dumps(sorted(ALLOWED_APP_MODULES)), APPDATA=str(home / "roaming"), LOCALAPPDATA=str(home / "local"),
                   TEMP=str(home / "temp"), TMP=str(home / "temp"))
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP"):
            os.makedirs(env[key], exist_ok=True)
        proc = subprocess.run([sys.executable, "-B", "-c", _PROBE], capture_output=True, env=env, timeout=180,
                              cwd=str(self.tmp), stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        lines = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
        data = json.loads(report.read_text(encoding="utf-8"))
        written = [str(p.relative_to(home)) for p in home.rglob("*") if p.is_file()]
        self.assertEqual(written, [], "nothing is written to the user folders")
        return data["code"], lines, data, proc.stdout

    def test_both_entry_points_run_the_command_line_before_the_app(self) -> None:
        photo = make_jpeg(self.tmp / "a.jpg")
        for entry in ("livePhotoViewer.py", "app/main.py"):
            for argv, qt_free in ((("version",), True), (("formats",), True), (("help", "info"), True),
                                  (("info", str(photo)), False)):
                with self.subTest(entry=entry, argv=argv):
                    code, lines, report, raw = self.run_entry(entry, *argv)
                    self.assertEqual(code, 0, lines)
                    self.assertTrue(lines[-1]["ok"])
                    self.assertTrue(raw.endswith(b"}\n") and b"\r" not in raw)
                    self.assertEqual(report["forbidden"], [], "no window, tray, update, install or registry module")
                    self.assertNotIn("PyQt6.QtWidgets", report["qt"])
                    self.assertIn(report["app"], (None, False), "no Q(Gui)Application")
                    if qt_free:
                        self.assertEqual(report["qt"], [], "no Qt at all")

    def test_an_svg_without_a_size_gets_a_result_line_in_a_real_process(self) -> None:
        """QtSvg'ye düşülseydi süreç (QGuiApplication olmadan yazı tipi) qFatal ile biter, sonuç satırı yazılmazdı."""
        svg = self.tmp / "boyutsuz.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text y="20">a</text></svg>', encoding="utf-8")
        code, lines, report, _ = self.run_entry("livePhotoViewer.py", "info", str(svg))
        self.assertEqual((code, lines[-1]["ok"], lines[-1]["readable"], lines[-1]["width"]), (0, True, True, None))
        self.assertEqual(report["forbidden"], [])

    def test_exit_codes_pass_through(self) -> None:
        code, lines, _, _ = self.run_entry("livePhotoViewer.py", "info", str(self.tmp / "yok.jpg"))
        self.assertEqual((code, lines[-1]["error"]["code"]), (2, "path_not_found"))
        code, lines, _, _ = self.run_entry("app/main.py", "open", str(self.tmp / "x.txt"))
        self.assertEqual(code, 2)

    def test_the_cli_imports_no_window_or_system_module(self) -> None:
        tree = ast.parse((ROOT / "app" / "cli.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
                if node.module == "app.core":
                    names.update(f"app.core.{alias.name}" for alias in node.names)
        banned = sorted(n for n in names if ((n == "app" or n.startswith("app.")) and n not in ALLOWED_APP_MODULES)
                        or n.startswith(("PyQt6", "winreg")))
        self.assertEqual(banned, [])
        self.assertIn("app.core.exif", names, "the check sees imports inside functions")

    def test_the_branch_comes_before_the_qt_imports(self) -> None:
        text = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertLess(text.index('sys.argv[1] == "--cli"'), text.index("from PyQt6"))
        source = (ROOT / "livePhotoViewer.py").read_text(encoding="utf-8")
        self.assertLess(source.index('sys.argv[1] == "--cli"'), source.index("    _bootstrap()"))


if __name__ == "__main__":
    unittest.main()
