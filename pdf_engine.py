"""PDF 核心编辑引擎：文字提取、OCR、背景色采样、多行排版、自由贴图、涂抹遮挡与页面管理。"""
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from statistics import median

import pymupdf as pdf
from PIL import Image, ImageOps

from font_match import Match, choose_font, file_font

APP_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
WINDOWS = Path(os.environ.get("SystemRoot", r"C:\Windows"))
FONT_DIR = WINDOWS / "Fonts"


@dataclass
class TextTarget:
    text: str
    box: pdf.Rect
    origin: pdf.Point
    size: float
    color: tuple
    glyphs: tuple = ()
    scanned: bool = False
    font_name: str = ""
    flags: int = 0
    anchors: tuple = ()
    ink_width: float = 0
    ocr_face: Match | None = None
    horizontal_size: float = 0
    opacity: float = 1.0
    erase_box: pdf.Rect | None = None
    bg_color: tuple | None = None
    added: bool = False
    font_override: Path | None = None
    size_ratio: float = 1.0
    letter_spacing: float = 0.0
    offset: tuple = (0.0, 0.0)
    direction: tuple = (1.0, 0.0)
    quad: pdf.Quad | None = None
    placement: pdf.Rect | None = None
    centered: bool = False
    align: str = "left"
    deleted: bool = False


@dataclass
class InsertedImage:
    rect: pdf.Rect
    stream: bytes
    keep_aspect: bool = True


@dataclass
class CoverMask:
    rect: pdf.Rect
    color: tuple


def sample_background_color(page: pdf.Page, rect: pdf.Rect) -> tuple[float, float, float]:
    """采样矩形四周外扩窄环像素的中位数 RGB，返回归一化 (r, g, b)。"""
    try:
        visible = page.rect * page.derotation_matrix
        outer = (rect + (-3.0, -3.0, 3.0, 3.0)) & visible
        if outer.width <= 0 or outer.height <= 0:
            return (1.0, 1.0, 1.0)
        clip = outer * page.rotation_matrix
        pix = page.get_pixmap(matrix=pdf.Matrix(2, 2), colorspace=pdf.csRGB, clip=clip, annots=False)
        if pix.width < 3 or pix.height < 3:
            return (1.0, 1.0, 1.0)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        w, h = img.size
        samples: list[tuple[int, int, int]] = []
        for x in range(w):
            samples.append(img.getpixel((x, 0)))
            samples.append(img.getpixel((x, h - 1)))
        for y in range(1, h - 1):
            samples.append(img.getpixel((0, y)))
            samples.append(img.getpixel((w - 1, y)))
        if not samples:
            return (1.0, 1.0, 1.0)
        r = median(p[0] for p in samples) / 255.0
        g = median(p[1] for p in samples) / 255.0
        b = median(p[2] for p in samples) / 255.0
        return (round(r, 4), round(g, 4), round(b, 4))
    except Exception:
        return (1.0, 1.0, 1.0)


def native_targets(page: pdf.Page) -> list[TextTarget]:
    """提取页面原生可编辑文字对象。"""
    results: list[TextTarget] = []
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    trace_metrics = {
        (round(x, 3), round(y, 3), codepoint): (trace["size"], bounds)
        for trace in page.get_texttrace()
        for codepoint, _, (x, y), bounds in trace["chars"]
    }
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            if line["wmode"]:
                continue
            direction = line["dir"]
            axis = pdf.Point(*direction)
            for span in line["spans"]:
                chars = span["chars"]
                text = "".join(char["c"] for char in chars)
                if not text.strip() or "\ufffd" in text:
                    continue
                glyphs = []
                for char in chars:
                    if not char["c"].strip():
                        continue
                    glyph = pdf.Rect(char["bbox"])
                    x, y = char["origin"]
                    metrics = trace_metrics.get((round(x, 3), round(y, 3), ord(char["c"])))
                    if metrics and abs(direction[1]) < 0.02 and metrics[1][2] - metrics[1][0] < 0.01:
                        glyph.x0, glyph.x1 = x - 0.05, x + 0.05
                    glyphs.append(glyph)
                x, y = chars[0]["origin"]
                horizontal_size, _ = trace_metrics.get((round(x, 3), round(y, 3), ord(text[0])), (0, None))
                quad = pdf.recover_quad(direction, span)
                origin = pdf.Point(span["origin"])
                results.append(TextTarget(
                    text=text,
                    box=pdf.Rect(span["bbox"]),
                    origin=origin,
                    size=span["size"],
                    color=pdf.sRGB_to_pdf(span["color"]),
                    glyphs=tuple(glyphs),
                    font_name=span["font"],
                    flags=span["flags"],
                    anchors=tuple(pdf.Point(char["origin"]) for char in chars),
                    ink_width=max((corner - origin) * axis for corner in quad),
                    horizontal_size=horizontal_size,
                    opacity=span.get("alpha", 255) / 255.0,
                    direction=direction,
                    quad=quad,
                ))
    return results


def _sanitize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")


def _effective_align(target: TextTarget) -> str:
    align = (getattr(target, "align", "left") or "left").lower()
    if align not in ("left", "center", "right"):
        align = "left"
    if target.centered and align == "left":
        return "center"
    return align


def scan_targets(page: pdf.Page, language: str) -> list[TextTarget]:
    """调用 Windows OCR 识别页面文字并采样周围底色。"""
    script_path = RESOURCE_DIR / "windows_ocr.ps1"
    if not script_path.is_file():
        raise RuntimeError(f"缺少 OCR 脚本文件：{script_path}")

    visible = page.rect
    scale = min(3.0, 2400.0 / max(visible.width, visible.height))
    with tempfile.TemporaryDirectory() as directory:
        image = Path(directory) / "page.png"
        page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=False).save(image)
        powershell = WINDOWS / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        result_path = Path(directory) / "result.json"
        try:
            result = subprocess.run(
                [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(script_path), str(image), str(result_path), language],
                capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Windows 文字识别超时，请稍后重试。") from exc
        if result.returncode:
            stderr_text = (result.stderr or b"").decode("utf-8", errors="ignore").strip()
            if "OCR language unavailable" in stderr_text:
                raise RuntimeError(f"所选 OCR 语言包（{language}）未安装，请在 Windows 语言设置中添加。")
            detail = f"（{stderr_text.splitlines()[0][:120]}）" if stderr_text else ""
            raise RuntimeError(f"Windows 文字识别失败，请检查所选识别语言是否已安装。{detail}")
        lines = json.loads(result_path.read_text(encoding="utf-8-sig"))

    derot = page.derotation_matrix
    p0 = pdf.Point(0.0, 0.0) * derot
    p1 = pdf.Point(1.0, 0.0) * derot
    dvec = p1 - p0
    dlen = (dvec.x * dvec.x + dvec.y * dvec.y) ** 0.5 or 1.0
    direction = (dvec.x / dlen, dvec.y / dlen)

    targets: list[TextTarget] = []
    vboxes: list[pdf.Rect] = []
    for line in lines:
        vbox = pdf.Rect(*(v / scale for v in line["Box"]))
        box = vbox * derot
        text = re.sub(
            r"(?<=[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]) +(?=[\u3400-\u9fff\u3000-\u303f\uff00-\uffef])",
            "",
            line["Text"],
        )
        size = vbox.height * 0.93
        v_origin = pdf.Point(vbox.x0, vbox.y1 - vbox.height * 0.1)
        origin = v_origin * derot
        vboxes.append(vbox)
        targets.append(TextTarget(
            text=text,
            box=box,
            origin=origin,
            size=size,
            color=(0.0, 0.0, 0.0),
            scanned=True,
            ink_width=vbox.width,
            direction=direction,
        ))
    for idx, target in enumerate(targets):
        vbox = vboxes[idx]
        pad = min(4.0, max(0.9, vbox.height * 0.20))
        v_erase = vbox + (-pad, -pad, pad, pad)
        for other_idx, other_vbox in enumerate(vboxes):
            if other_idx == idx or other_vbox.x0 >= vbox.x1 or other_vbox.x1 <= vbox.x0:
                continue
            if other_vbox.y1 <= vbox.y0:
                v_erase.y0 = max(v_erase.y0, (other_vbox.y1 + vbox.y0) / 2.0)
            if other_vbox.y0 >= vbox.y1:
                v_erase.y1 = min(v_erase.y1, (other_vbox.y0 + vbox.y1) / 2.0)
        erase = v_erase * derot
        target.erase_box = erase
        target.bg_color = sample_background_color(page, erase)
    return targets


def edit_font(page: pdf.Page, target: TextTarget, text: str) -> Match:
    """为目标文字选择或验证最匹配的字体。"""
    clean_text = _sanitize_text(text).replace("\n", "")
    if target.font_override:
        font = file_font(target.font_override)
        match = Match(str(target.font_override), font.name, font, "手动字体", target.font_override)
        if not match.covers(clean_text):
            raise ValueError("所选字体缺少其中一些字符，请更换其他字体。")
        return match
    return choose_font(page, target, clean_text, FONT_DIR)


def projected_bounds(corners, axis: pdf.Point) -> pdf.Rect:
    cross = pdf.Point(-axis.y, axis.x)
    extents = [(corner * axis, corner * cross) for corner in corners]
    return pdf.Rect(
        min(x for x, _ in extents), min(y for _, y in extents),
        max(x for x, _ in extents), max(y for _, y in extents),
    )


def text_layout(target: TextTarget, text: str, match: Match):
    """计算文字排版尺寸、变换矩阵与各段绘制坐标（支持多行换行与左/中/右对齐）。"""
    text = _sanitize_text(text)
    lines = text.split("\n")
    single_line = len(lines) == 1
    first_line = lines[0]

    orig_clean = _sanitize_text(target.text).replace("\n", " ")
    original_width = (
        match.font.text_length(orig_clean, fontsize=target.size)
        if orig_clean and match.covers(orig_clean) else 0
    )
    stretch = target.ink_width / original_width if original_width and target.ink_width else 1.0
    vertical_scale = 1.0
    if target.horizontal_size and 0.5 <= target.horizontal_size / target.size <= 2.0:
        stretch = target.horizontal_size / target.size
        vertical_scale = 1.0 / stretch
    if not 0.5 <= stretch <= 2.0:
        stretch = 1.0

    size = target.size * target.size_ratio
    axis = pdf.Point(*target.direction)
    cross = pdf.Point(-axis.y, axis.x)
    if target.ink_width > 0:
        available = target.ink_width
    else:
        available = projected_bounds(
            (target.box.tl, target.box.br, target.box.bl, target.box.tr), axis
        ).width
    projected = None
    if target.placement:
        projected = projected_bounds(
            (target.placement.tl, target.placement.br, target.placement.bl, target.placement.tr), axis
        )
        available = projected.width

    align = _effective_align(target)
    use_box_layout = projected is not None

    max_line_width = max((match.font.text_length(line, fontsize=size) for line in lines), default=0.0)
    if max_line_width and available:
        if target.added and use_box_layout:
            if not (single_line and align == "left"):
                stretch = max(0.35, min(stretch, available / max_line_width))
        elif not target.added:
            stretch = max(0.35, min(stretch, available / max_line_width))

    origin = target.origin
    line_height = size * vertical_scale * 1.28
    offset = pdf.Point(*target.offset)
    dx, dy = target.direction
    matrix = pdf.Matrix(stretch * dx, -stretch * dy, vertical_scale * dy, vertical_scale * dx, 0, 0)

    if (
        single_line
        and target.size_ratio == 1
        and len(first_line) == len(target.anchors)
        and not use_box_layout
        and not target.centered
        and all(
            abs(match.font.glyph_advance(ord(old)) - match.font.glyph_advance(ord(new))) < 0.025
            for old, new in zip(target.text, first_line)
        )
    ):
        chunks = list(zip(target.anchors, first_line))
        positions = [
            (point + offset + axis * (index * target.letter_spacing), chunk)
            for index, (point, chunk) in enumerate(chunks)
        ]
        return size, matrix, positions

    positions: list[tuple[pdf.Point, str]] = []
    total_lines = len(lines)
    for row_idx, line_text in enumerate(lines):
        if not line_text:
            continue
        line_width = match.font.text_length(line_text, fontsize=size)
        occupied = line_width * stretch + max(0, len(line_text) - 1) * target.letter_spacing
        if projected is not None:
            if align == "center":
                x = projected.x0 + (projected.width - occupied) / 2.0
                total_block_h = (total_lines - 1) * line_height
                mid_y = (projected.y0 + projected.y1) / 2.0
                baseline = mid_y - total_block_h / 2.0 + row_idx * line_height
                baseline += (match.font.ascender + match.font.descender) * size * vertical_scale / 2.0
                line_origin = axis * x + cross * baseline
            elif align == "right":
                x = projected.x1 - occupied
                baseline = projected.y0 + size * vertical_scale * 0.92 + row_idx * line_height
                line_origin = axis * x + cross * baseline
            else:
                x = projected.x0
                baseline = projected.y0 + size * vertical_scale * 0.92 + row_idx * line_height
                line_origin = axis * x + cross * baseline
        else:
            line_origin = origin + cross * (row_idx * line_height)

        if target.letter_spacing:
            point = line_origin
            for idx, char in enumerate(line_text):
                positions.append((point + offset + axis * (idx * target.letter_spacing), char))
                point += axis * (match.font.glyph_advance(ord(char)) * size * stretch)
        else:
            positions.append((line_origin + offset, line_text))
    return size, matrix, positions


def apply_edits(
    page: pdf.Page,
    edits: list[tuple[TextTarget, str]],
    masks: list[CoverMask] | tuple[CoverMask, ...] = (),
    inserted_images: list[InsertedImage] | tuple[InsertedImage, ...] = (),
):
    """将文字编辑、涂抹遮挡和自由贴图应用到指定页面。"""
    prepared = [(target, replacement, edit_font(page, target, replacement))
                for target, replacement in edits if replacement and not target.deleted]
    has_native_edit = any(
        target.glyphs and not target.scanned and not target.added
        for target, _ in edits
    )
    if has_native_edit and any(page.annots(types=(pdf.PDF_ANNOT_REDACT,)) or ()):
        raise ValueError("本页存在待处理的 PDF 涂黑批注，请先在原工具中处理。")

    for target, _ in edits:
        if target.scanned or target.added:
            continue
        for glyph in target.glyphs:
            center = (glyph.tl + glyph.br) / 2
            pad = min(glyph.width, glyph.height, 1.0) * 0.1
            if pad > 0:
                page.add_redact_annot(
                    pdf.Rect(center.x - pad, center.y - pad, center.x + pad, center.y + pad),
                    fill=False, cross_out=False,
                )
    if has_native_edit:
        page.apply_redactions(
            images=pdf.PDF_REDACT_IMAGE_NONE,
            graphics=pdf.PDF_REDACT_LINE_ART_NONE,
        )

    for target, _ in edits:
        if target.scanned:
            fill_color = target.bg_color or (1.0, 1.0, 1.0)
            page.draw_rect(target.erase_box or target.box, color=None, fill=fill_color, overlay=True)

    for mask in masks:
        page.draw_rect(mask.rect, color=None, fill=mask.color, overlay=True)

    for item in inserted_images:
        page.insert_image(item.rect, stream=item.stream, keep_proportion=item.keep_aspect, overlay=True)

    resources = {name for _, _, _, _, name, *_ in page.get_fonts()}
    installed: dict[str, str] = {}
    for target, replacement, match in prepared:
        if match.key not in installed:
            index = len(resources)
            resource = f"ReplacementFont{index}"
            while resource in resources:
                index += 1
                resource = f"ReplacementFont{index}"
            if match.path:
                page.insert_font(fontname=resource, fontfile=str(match.path))
            else:
                page.insert_font(fontname=resource, fontbuffer=match.font.buffer)
            resources.add(resource)
            installed[match.key] = resource
        size, matrix, positions = text_layout(target, replacement, match)
        for point, text in positions:
            page.insert_text(
                point, text, fontsize=size, fontname=installed[match.key],
                color=target.color, fill_opacity=target.opacity,
                morph=(point, matrix), overlay=True,
            )


def image_frames(page: pdf.Page) -> list[tuple[int, pdf.Rect]]:
    return [
        (item["xref"], pdf.Rect(item["bbox"]))
        for item in page.get_image_info(xrefs=True)
        if item["xref"]
    ]


def build_image_stream(path: str | Path, frame: pdf.Rect | None = None, max_dim: int = 2600) -> bytes:
    """将外部图片转为保留透明通道的高清 PNG 字节流。"""
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert("RGBA")
        if frame is not None and frame.width > 0 and frame.height > 0:
            factor = min(24.0, max_dim / max(frame.width, frame.height))
            dimensions = (max(1, round(frame.width * factor)), max(1, round(frame.height * factor)))
            image = ImageOps.contain(image, dimensions, Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", dimensions)
            canvas.paste(image, ((dimensions[0] - image.width) // 2, (dimensions[1] - image.height) // 2))
            image = canvas
        elif max(image.width, image.height) > max_dim:
            image.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        result = BytesIO()
        image.save(result, format="PNG")
        return result.getvalue()


def file_stamp(path: Path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def bake_to_doc(
    doc: pdf.Document,
    edits: dict[int, dict[int, tuple[TextTarget, str]]],
    image_edits: dict[int, bytes] | None = None,
    masks: dict[int, list[CoverMask]] | None = None,
    inserted_images: dict[int, list[InsertedImage]] | None = None,
):
    """将全部增量修改写入目标 PDF 文档对象。"""
    masks = masks or {}
    inserted_images = inserted_images or {}
    all_pages = set(edits.keys()) | set(masks.keys()) | set(inserted_images.keys())
    for page_no in sorted(all_pages):
        if not 0 <= page_no < doc.page_count:
            continue
        page_edits = list(edits.get(page_no, {}).values())
        page_masks = masks.get(page_no, [])
        page_imgs = inserted_images.get(page_no, [])
        if page_edits or page_masks or page_imgs:
            apply_edits(doc[page_no], page_edits, page_masks, page_imgs)

    pending_images = dict(image_edits or {})
    if pending_images:
        for page in doc:
            for xref, _ in image_frames(page):
                if xref in pending_images:
                    page.replace_image(xref, stream=pending_images.pop(xref))
            if not pending_images:
                break
        if pending_images:
            raise ValueError("部分已替换的图片对象无法定位，保存中止。")


def save_document_copy(
    source_doc: pdf.Document,
    destination: Path,
    edits: dict[int, dict[int, tuple[TextTarget, str]]],
    image_edits: dict[int, bytes] | None = None,
    masks: dict[int, list[CoverMask]] | None = None,
    inserted_images: dict[int, list[InsertedImage]] | None = None,
):
    """基于当前工作文档生成最终 PDF 副本并原子替换目标文件。"""
    destination = Path(destination).resolve()
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staged = Path(directory) / "edited.pdf"
        raw_bytes = source_doc.tobytes()
        with pdf.open(stream=raw_bytes, filetype="pdf") as output:
            bake_to_doc(output, edits, image_edits, masks, inserted_images)
            if any(edits.values()):
                output.subset_fonts()
            output.save(staged, garbage=3, deflate=True)
        with pdf.open(staged) as check:
            if not check.page_count:
                raise ValueError("导出文件没有任何页面。")
        os.replace(staged, destination)


def export_pages_as_images(
    doc: pdf.Document,
    page_indices: list[int],
    out_dir: Path,
    stem: str,
    dpi: int = 200,
    fmt: str = "png",
    edits: dict | None = None,
    image_edits: dict | None = None,
    masks: dict | None = None,
    inserted_images: dict | None = None,
) -> list[Path]:
    """将指定页导出为高清 PNG 或 JPG 图片。"""
    scale = dpi / 72.0
    out_dir.mkdir(parents=True, exist_ok=True)
    exported: list[Path] = []
    edits = edits or {}
    image_edits = image_edits or {}
    masks = masks or {}
    inserted_images = inserted_images or {}
    raw_bytes = doc.tobytes()
    with pdf.open(stream=raw_bytes, filetype="pdf") as cloned:
        if image_edits:
            pending_images = dict(image_edits)
            for page in cloned:
                for xref, _ in image_frames(page):
                    if xref in pending_images:
                        page.replace_image(xref, stream=pending_images.pop(xref))
                if not pending_images:
                    break
        for page_no in page_indices:
            if not 0 <= page_no < cloned.page_count:
                continue
            page = cloned[page_no]
            page_edits = list(edits.get(page_no, {}).values())
            page_masks = masks.get(page_no, [])
            page_imgs = inserted_images.get(page_no, [])
            if page_edits or page_masks or page_imgs:
                apply_edits(page, page_edits, page_masks, page_imgs)
            pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)
            ext = "jpg" if fmt.lower() in ("jpg", "jpeg") else "png"
            out_path = out_dir / f"{stem}_第{page_no + 1}页.{ext}"
            if ext == "jpg":
                Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(out_path, "JPEG", quality=95)
            else:
                pix.save(str(out_path))
            exported.append(out_path)
    return exported


def extract_page_text(doc: pdf.Document, page_no: int, edits: dict | None = None) -> str:
    """提取指定页当前文本（包含已编辑/已 OCR 文字）。"""
    edits = edits or {}
    page_edits = edits.get(page_no, {})
    if not page_edits:
        return doc[page_no].get_text("text").strip()
    with pdf.open() as tmp:
        tmp.insert_pdf(doc, from_page=page_no, to_page=page_no)
        apply_edits(tmp[0], list(page_edits.values()))
        return tmp[0].get_text("text").strip()


def split_export_pages(
    doc: pdf.Document,
    page_indices: list[int],
    dest_path: Path,
    edits: dict | None = None,
    image_edits: dict | None = None,
    masks: dict | None = None,
    inserted_images: dict | None = None,
):
    """将选中页合并拆分为新 PDF 文件。"""
    edits = edits or {}
    image_edits = image_edits or {}
    masks = masks or {}
    inserted_images = inserted_images or {}
    raw_bytes = doc.tobytes()
    with pdf.open(stream=raw_bytes, filetype="pdf") as cloned:
        if image_edits:
            pending_images = dict(image_edits)
            for page in cloned:
                for xref, _ in image_frames(page):
                    if xref in pending_images:
                        page.replace_image(xref, stream=pending_images.pop(xref))
                if not pending_images:
                    break
        selected_pages = sorted({idx for idx in page_indices if 0 <= idx < cloned.page_count})
        for pno in selected_pages:
            page_edits = list(edits.get(pno, {}).values())
            page_masks = masks.get(pno, [])
            page_imgs = inserted_images.get(pno, [])
            if page_edits or page_masks or page_imgs:
                apply_edits(cloned[pno], page_edits, page_masks, page_imgs)
        with pdf.open() as out:
            for old_idx in page_indices:
                if 0 <= old_idx < cloned.page_count:
                    out.insert_pdf(cloned, from_page=old_idx, to_page=old_idx)
            if any(edits.get(idx) for idx in selected_pages):
                out.subset_fonts()
            out.save(dest_path, garbage=3, deflate=True)
