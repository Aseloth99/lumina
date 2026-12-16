"""İşaretle: fotoğrafın üstüne kalem, fosforlu kalem, ok, dikdörtgen, elips, metin ve bulanıklaştırma (pikselleştirme).

Widget yok. Şekiller GÖRÜNTÜ pikseli koordinatlarında saklanır ("model": ekranda gösterilen, görünüm döndürmesi
uygulanmış tam boy görüntü) ve EKLENDİKLERİ SIRAYLA çizilir. Aynı `paint_shapes` hem ekrandaki küçültülmüş önizlemeyi
hem kaydedilen / panoya kopyalanan tam çözünürlüklü sonucu üretir: hedef görüntü modelden farklı boydaysa şekiller
ölçeklenir. Görülen neyse kaydedilen odur.

Bulanıklaştırma geri döndürülemez bir pikselleştirmedir: dikdörtgenin içi, görüntünün sol üst köşesine hizalı bir
ızgaranın bloklarında ORTALAMA renge iner (ayrıntı yok olur; az saydam bir bulanıklık katmanı değildir). O ana dek
çizilmiş her şey (önceki çizgiler dahil) pikselleştirilir; sonra çizilenler üstünde kalır. Blok boyu görüntüye göredir
(`block_size`), önizlemede ölçeğiyle küçülür: ekranda görülen bloklar kaydedilenlerle aynı yerdedir.

Metin, arayüz iş parçacığında (`text_shape`) görüntü koordinatlarında bir yola çevrilir; kaydı yapan iş parçacığı yazı
tipine dokunmaz, yalnızca yolu doldurur.

Kalem çizgisi bırakılınca sadeleştirilir (Ramer-Douglas-Peucker) ve noktalar arası ikinci derece eğrilerle yumuşatılır:
uzun çizgiler binlerce nokta taşımaz, kayıt ve yeniden çizim hızlı kalır.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPolygonF

TOOLS = ("pen", "highlighter", "arrow", "rect", "ellipse", "text", "blur")
TOOL_KEYS = {"pen": "P", "highlighter": "H", "arrow": "A", "rect": "R", "ellipse": "E", "text": "T", "blur": "B"}
# Renk örnekleri (1-8 tuşları). Varsayılan kırmızı.
COLORS = (
    ("red", "#ff3b30"),
    ("orange", "#ff9500"),
    ("yellow", "#ffcc00"),
    ("green", "#34c759"),
    ("blue", "#007aff"),
    ("purple", "#af52de"),
    ("white", "#ffffff"),
    ("black", "#000000"),
)
DEFAULT_COLOR = COLORS[0][1]
WIDTH_LEVELS = 4
DEFAULT_WIDTH = 1
# Kalem kalınlığı: görüntünün uzun kenarının kesri (en az birkaç piksel). Fosforlu kalem bunun HIGHLIGHT_FACTOR katı.
_STROKE_FRACTION = (0.0025, 0.005, 0.009, 0.015)
_STROKE_MIN = (1.5, 2.5, 4.0, 6.0)
HIGHLIGHT_FACTOR = 3.5
HIGHLIGHT_ALPHA = 0.5  # fosforlu kalemin örtücülüğü; Multiply ile açık zeminde renk, koyu zeminde (yazı) koyu kalır
# Metin boyu (piksel yüksekliği): uzun kenarın kesri.
_TEXT_FRACTION = (0.022, 0.034, 0.05, 0.075)
_TEXT_MIN = (12, 16, 22, 30)
TEXT_WEIGHT = QFont.Weight.DemiBold


def _long(size: tuple[int, int]) -> float:
    return float(max(1, max(int(size[0]), int(size[1]))))


def stroke_width(size: tuple[int, int], level: int, tool: str = "pen") -> float:
    """`size` boyutlu görüntüde `level` kalınlığındaki çizginin genişliği (görüntü pikseli)."""
    level = min(max(int(level), 0), WIDTH_LEVELS - 1)
    width = max(_STROKE_MIN[level], _long(size) * _STROKE_FRACTION[level])
    return width * HIGHLIGHT_FACTOR if tool == "highlighter" else width


def text_size(size: tuple[int, int], level: int) -> int:
    """Metnin piksel yüksekliği (görüntü pikseli)."""
    level = min(max(int(level), 0), WIDTH_LEVELS - 1)
    return int(round(max(_TEXT_MIN[level], _long(size) * _TEXT_FRACTION[level])))


def block_size(size: tuple[int, int]) -> float:
    """Pikselleştirme bloğu (görüntü pikseli): kısa kenarın 1/40'ı, en az 8 px."""
    return max(8.0, min(int(size[0]), int(size[1])) / 40.0)


@dataclass(frozen=True)
class Shape:
    """Tek işaret. `points` görüntü koordinatlarındadır: kalem / fosforlu kalemde çizginin noktaları; ok, dikdörtgen,
    elips ve bulanıklaştırmada iki köşe (ok: kuyruk -> uç); metinde sol üst köşe. `width`: çizgi genişliği, metinde yazı
    boyu. `path`: metnin hazır yolu (görüntü koordinatlarında)."""

    kind: str
    color: str
    width: float
    points: tuple[tuple[float, float], ...]
    text: str = ""
    path: QPainterPath | None = None

    def rect(self) -> QRectF:
        (x0, y0), (x1, y1) = self.points[0], self.points[-1]
        return QRectF(QPointF(min(x0, x1), min(y0, y1)), QPointF(max(x0, x1), max(y0, y1)))

    def bounds(self) -> QRectF:
        """Çizimin kapladığı alan (görüntü koordinatları; kalınlık dahil)."""
        if self.kind == "text" and self.path is not None:
            return self.path.boundingRect()
        if self.kind == "blur":
            return self.rect()
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        pad = self.width * (3.0 if self.kind == "arrow" else 0.75) + 2.0
        return QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys))).adjusted(-pad, -pad, pad, pad)


# --------------------------------------------------------------------------------------------------- yardımcılar
def simplify(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Ramer-Douglas-Peucker: çizgiden en çok `tolerance` sapan ara noktalar atılır (uçlar kalır). Özyinelemesiz."""
    n = len(points)
    if n < 3 or tolerance <= 0:
        return list(points)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tolerance * tolerance
    while stack:
        a, b = stack.pop()
        ax, ay = points[a]
        bx, by = points[b]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        best, best_i = -1.0, -1
        for i in range(a + 1, b):
            px, py = points[i]
            if seg2 <= 1e-12:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / seg2
                t = min(1.0, max(0.0, t))
                d2 = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d2 > best:
                best, best_i = d2, i
        if best > tol2 and best_i > 0:
            keep[best_i] = True
            stack.append((a, best_i))
            stack.append((best_i, b))
    return [p for p, k in zip(points, keep) if k]


def smooth_path(points) -> QPainterPath:
    """Noktalardan yumuşak yol: her ara nokta, komşu orta noktalar arasındaki ikinci derece eğrinin denetim noktasıdır."""
    path = QPainterPath(QPointF(*points[0]))
    if len(points) == 1:
        return path
    if len(points) == 2:
        path.lineTo(QPointF(*points[1]))
        return path
    for i in range(1, len(points) - 1):
        cx, cy = points[i]
        nx, ny = points[i + 1]
        path.quadTo(QPointF(cx, cy), QPointF((cx + nx) / 2.0, (cy + ny) / 2.0))
    path.lineTo(QPointF(*points[-1]))
    return path


def snap_point(p0: tuple[float, float], p1: tuple[float, float], kind: str) -> tuple[float, float]:
    """Shift basılıyken: dikdörtgen / elips kare, ok 45°'lik açılara oturur."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    if kind in ("rect", "ellipse", "blur"):
        side = max(abs(dx), abs(dy))
        return p0[0] + math.copysign(side, dx or 1.0), p0[1] + math.copysign(side, dy or 1.0)
    if kind == "arrow":
        length = math.hypot(dx, dy)
        angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
        return p0[0] + length * math.cos(angle), p0[1] + length * math.sin(angle)
    return p1


def text_font(pixel_size: int) -> QFont:
    """Metin aracının yazı tipi (uygulama yazı tipi, yarı kalın). Satır içi düzenleyici de aynısını kullanır."""
    font = QFont()
    font.setPixelSize(max(1, int(pixel_size)))
    font.setWeight(TEXT_WEIGHT)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def text_shape(text: str, anchor: tuple[float, float], size: int, color: str) -> Shape:
    """Metin işareti: `anchor` yazının sol üst köşesi (görüntü koordinatları). Yol burada (arayüz iş parçacığında)
    kurulur; satır sonları ayrı satırlara konur."""
    font = text_font(size)
    metrics = QFontMetricsF(font)
    path = QPainterPath()
    x, y = float(anchor[0]), float(anchor[1])
    for i, line in enumerate(text.split("\n")):
        path.addText(QPointF(x, y + metrics.ascent() + i * metrics.lineSpacing()), font, line)
    return Shape("text", color, float(size), ((x, y),), text, path)


# ------------------------------------------------------------------------------------------------------- çizim
def _pen(color: QColor, width: float, join=Qt.PenJoinStyle.RoundJoin) -> QPen:
    pen = QPen(color, max(0.5, float(width)))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(join)
    return pen


def arrow_geometry(p0: tuple[float, float], p1: tuple[float, float], width: float):
    """Ok: (gövdenin bittiği nokta, uç üçgeninin köşeleri). Uç kalınlıkla büyür; kısa okta gövdeye yer kalacak kadar
    küçülür (uç, okun boyunun en çok %60'ı). Çok kısa (sıfır boy) okta None."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return None
    ux, uy = dx / length, dy / length
    head = min(max(width * 4.0, 6.0), length * 0.6)
    half = head * 0.6
    bx, by = p1[0] - ux * head, p1[1] - uy * head
    tip = QPointF(p1[0], p1[1])
    left = QPointF(bx - uy * half, by + ux * half)
    right = QPointF(bx + uy * half, by - ux * half)
    # Gövde ucun tabanının biraz içinde biter: yuvarlak başı üçgenin dışına taşmaz.
    shaft_end = (bx + ux * head * 0.35, by + uy * head * 0.35)
    return shaft_end, QPolygonF([tip, left, right])


def draw_shape(painter: QPainter, shape: Shape) -> None:
    """Bir şekli (bulanıklaştırma hariç) `painter`ın o anki dönüşümüyle, görüntü koordinatlarında çizer."""
    color = QColor(shape.color)
    kind = shape.kind
    if kind in ("pen", "highlighter"):
        if kind == "highlighter":
            color.setAlphaF(HIGHLIGHT_ALPHA)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        if len(shape.points) == 1 or all(p == shape.points[0] for p in shape.points):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            x, y = shape.points[0]
            painter.drawEllipse(QPointF(x, y), shape.width / 2.0, shape.width / 2.0)
        else:
            painter.setPen(_pen(color, shape.width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(smooth_path(shape.points))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    elif kind == "arrow":
        geo = arrow_geometry(shape.points[0], shape.points[-1], shape.width)
        if geo is None:
            return
        shaft_end, head = geo
        painter.setPen(_pen(color, shape.width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(*shape.points[0]), QPointF(*shaft_end))
        # Uç: dolu üçgen; ince yuvarlak kenar çizgisi köşeleri yumuşatır
        painter.setPen(_pen(color, max(1.0, shape.width * 0.5)))
        painter.setBrush(QBrush(color))
        painter.drawPolygon(head)
    elif kind == "rect":
        painter.setPen(_pen(color, shape.width, Qt.PenJoinStyle.MiterJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(shape.rect())
    elif kind == "ellipse":
        painter.setPen(_pen(color, shape.width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(shape.rect())
    elif kind == "text" and shape.path is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillPath(shape.path, QBrush(color))


def _grid(lo: int, hi: int, block: float) -> list[int]:
    """[lo, hi) aralığını görüntünün sol üst köşesine hizalı `block` adımlı ızgaradan böler: parçaların başlangıçları."""
    starts = [lo]
    k = math.floor(lo / block) + 1
    while True:
        edge = int(round(k * block))
        if edge >= hi:
            break
        if edge > starts[-1]:
            starts.append(edge)
        k += 1
    return starts


def pixelate(image: QImage, rect: QRectF, block: float) -> None:
    """`image`ın `rect` (görüntü pikseli) içini yerinde pikselleştirir: her blok, bloğun dikdörtgen içinde kalan
    piksellerinin ortalamasına iner. `image` ARGB32_Premultiplied olmalıdır (saydam piksel de doğru ortalanır)."""
    import numpy as np

    w, h = image.width(), image.height()
    x0, y0 = max(0, int(math.floor(rect.left()))), max(0, int(math.floor(rect.top())))
    x1, y1 = min(w, int(math.ceil(rect.right()))), min(h, int(math.ceil(rect.bottom())))
    if x1 - x0 < 1 or y1 - y0 < 1:
        return
    block = max(1.0, float(block))
    region = image.copy(QRect(x0, y0, x1 - x0, y1 - y0))
    if region.format() != QImage.Format.Format_ARGB32_Premultiplied:
        region = region.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    rw, rh, bpl = region.width(), region.height(), region.bytesPerLine()
    ptr = region.constBits()
    ptr.setsize(bpl * rh)
    src = np.frombuffer(ptr, dtype=np.uint8).reshape(rh, bpl)[:, : rw * 4].reshape(rh, rw, 4)
    out = np.empty((rh, rw, 4), dtype=np.uint8)
    xs = np.array(_grid(x0, x1, block), dtype=np.intp) - x0
    widths = np.diff(np.append(xs, rw))
    ys = _grid(y0, y1, block)
    ys = [y - y0 for y in ys] + [rh]
    for top, bottom in zip(ys, ys[1:]):  # bant bant: büyük görüntüde 32 bitlik ara dizi küçük kalır
        band = src[top:bottom].astype(np.uint32)
        sums = np.add.reduceat(band.sum(axis=0), xs, axis=0)  # (bloklar, 4)
        counts = (widths * (bottom - top)).astype(np.uint32)[:, None]
        means = ((sums + counts // 2) // counts).astype(np.uint8)
        out[top:bottom] = np.repeat(means, widths, axis=0)[None, :, :]
    patch = QImage(out.data, rw, rh, rw * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(x0, y0, patch)
    painter.end()


def paint_shapes(target: QImage, shapes, model_size: tuple[int, int]) -> None:
    """`shapes`ı sırayla `target`ın üstüne çizer (yerinde). Şekiller `model_size` boyutlu görüntünün koordinatlarındadır;
    `target` başka boydaysa ölçeklenir. `target` ARGB32_Premultiplied ve aygıt piksel oranı 1 olmalıdır."""
    mw, mh = max(1, int(model_size[0])), max(1, int(model_size[1]))
    sx, sy = target.width() / mw, target.height() / mh
    block = block_size((mw, mh))
    painter: QPainter | None = None
    for shape in shapes:
        if shape.kind == "blur":
            if painter is not None:
                painter.end()
                painter = None
            r = shape.rect()
            pixelate(target, QRectF(r.left() * sx, r.top() * sy, r.width() * sx, r.height() * sy), block * sx)
            continue
        if painter is None:
            painter = QPainter(target)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.scale(sx, sy)
        draw_shape(painter, shape)
    if painter is not None:
        painter.end()


def render(base: QImage, shapes, model_size: tuple[int, int]) -> QImage:
    """`base`in şekillerle birleştirilmiş KOPYASI (ARGB32_Premultiplied, aygıt piksel oranı 1)."""
    out = base.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if out.cacheKey() == base.cacheKey():
        out = base.copy()
    out.setDevicePixelRatio(1.0)
    paint_shapes(out, shapes, model_size)
    return out


# ------------------------------------------------------------------------------------------- tam çözünürlük
def _pil_to_qimage(img) -> QImage:
    import numpy as np

    arr = np.ascontiguousarray(np.asarray(img), dtype=np.uint8)
    h, w = arr.shape[:2]
    fmt = QImage.Format.Format_RGBA8888 if arr.shape[2] == 4 else QImage.Format.Format_RGB888
    qimg = QImage(arr.data, w, h, w * arr.shape[2], fmt)
    return qimg.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)  # kendi belleği olan kopya


def _qimage_to_pil(image: QImage, alpha: bool):
    import numpy as np
    from PIL import Image

    fmt = QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888
    conv = image.convertToFormat(fmt)
    ch = 4 if alpha else 3
    w, h, bpl = conv.width(), conv.height(), conv.bytesPerLine()
    ptr = conv.constBits()
    ptr.setsize(bpl * h)
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, : w * ch].reshape(h, w, ch)
    return Image.fromarray(arr.copy(), "RGBA" if alpha else "RGB")


def _rotate(img, degrees: int):
    """Görünüm döndürmesi (saat yönünde 90° katları) PIL görüntüsüne."""
    from PIL import Image

    deg = int(degrees) % 360
    if deg == 90:
        return img.transpose(Image.Transpose.ROTATE_270)
    if deg == 180:
        return img.transpose(Image.Transpose.ROTATE_180)
    if deg == 270:
        return img.transpose(Image.Transpose.ROTATE_90)
    return img


def render_source(source: Path, shapes, model_size: tuple[int, int], rotation: int = 0):
    """Dosyanın GERÇEK tam çözünürlüklü pikselleri (EXIF yönü uygulanmış, düzenlemeyle aynı kaynak:
    `image_edit.load_edit_source`) + görünüm döndürmesi + işaretler. Döner: (QImage ARGB32_Premultiplied, üst bilgi,
    saydamlık var mı). İş parçacığında çağrılır."""
    from app.core import image_edit

    img, meta = image_edit.load_edit_source(Path(source))
    img = _rotate(img, rotation)
    alpha = img.mode == "RGBA"
    qimg = _pil_to_qimage(img)
    del img
    paint_shapes(qimg, shapes, model_size)
    return qimg, meta, alpha


def save_marked(source: Path, shapes, model_size: tuple[int, int], rotation: int, dest: Path) -> Path:
    """İşaretlenmiş kopyayı `dest`e yazar (özgün dosyaya asla). Biçim, üst bilgi ve atomik yazma düzenleme kaydının
    kurallarıyla aynıdır (`image_edit._save_pil` + `finish_metadata`: EXIF yönü 1, ICC / XMP / DPI korunur); saydamlık
    taşıyamayan hedefte (JPEG, BMP) beyaz zemine oturtulur."""
    from PIL import Image

    from app.core import image_edit

    source, dest = Path(source), Path(dest)
    if image_edit._same_file(source, dest):
        raise ValueError("özgün dosyanın üzerine yazılmaz")
    ext = dest.suffix.lower()
    if ext not in image_edit.ROTATABLE_EXTS:
        raise ValueError(f"{ext} biçiminde kaydetme desteklenmiyor")
    qimg, meta, alpha = render_source(source, shapes, model_size, rotation)
    # Gri kaynak renklenir: gri anahtarlar ve gri ICC profili RGB sonuca taşınmaz.
    meta.pop("source_gray", None)
    meta.pop("gray_icc_profile", None)
    result = _qimage_to_pil(qimg, alpha)
    del qimg
    if result.mode == "RGBA" and (ext in image_edit.JPEG_EXTS or ext == ".bmp"):
        flat = Image.new("RGB", result.size, (255, 255, 255))
        flat.paste(result, mask=result.getchannel("A"))
        result = flat
    image_edit._save_pil(result, dest, meta=image_edit.finish_metadata(meta, result.width, result.height, ext))
    return dest


def clipboard_image(source: Path, shapes, model_size: tuple[int, int], rotation: int = 0) -> QImage:
    """Panoya konacak tam çözünürlüklü sonuç (kendi belleği olan QImage; iş parçacığında üretilir)."""
    qimg, _meta, alpha = render_source(source, shapes, model_size, rotation)
    if not alpha:
        return qimg.convertToFormat(QImage.Format.Format_RGB32)
    return qimg
