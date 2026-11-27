import io
import re
import winreg
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf as pdf


def normalize(name):
    name = re.sub(r"^[A-Z]{6}\+", "", name)
    name = re.sub(r"(?:[ -]?Regular|PSMT|MT)$", "", name, flags=re.I)
    name = re.sub(r"PS(?=[ -]*(?:Bold|Italic|Oblique)\b)", "", name, flags=re.I)
    return "".join(char for char in name.casefold() if char.isalnum())


@dataclass
class Match:
    key: str
    label: str
    font: pdf.Font
    kind: str
    path: Path | None = None

    def covers(self, text):
        return all(
            (char.isspace() or ord(char) < 32 or self.font.has_glyph(ord(char), fallback=False))
            for char in text
        )


BASE_FONTS = {
    "helvetica": "helv", "helveticabold": "hebo", "helveticaoblique": "heit",
    "helveticaboldoblique": "hebi", "timesroman": "tiro", "timesbold": "tibo",
    "timesitalic": "tiit", "timesbolditalic": "tibi", "courier": "cour",
    "courierbold": "cobo", "courieroblique": "coit", "courierboldoblique": "cobi",
}
WINDOWS_ALIASES = {
    "arialunicodems": "ARIALUNI.ttf", "simsun": "simsun.ttc", "宋体": "simsun.ttc",
    "simhei": "simhei.ttf", "黑体": "simhei.ttf", "fangsong": "simfang.ttf",
    "仿宋": "simfang.ttf", "kaiti": "simkai.ttf", "楷体": "simkai.ttf",
    "microsoftyahei": "msyh.ttc", "微软雅黑": "msyh.ttc",
    "microsoftyaheibold": "msyhbd.ttc", "microsoftyaheilight": "msyhl.ttc",
    "arial": "arial.ttf", "arialbold": "arialbd.ttf", "arialitalic": "ariali.ttf",
    "arialbolditalic": "arialbi.ttf", "timesnewroman": "times.ttf",
    "timesnewromanbold": "timesbd.ttf", "timesnewromanitalic": "timesi.ttf",
    "timesnewromanbolditalic": "timesbi.ttf",
}


@lru_cache
def windows_catalog(font_dir):
    catalog = {name: font_dir / filename for name, filename in WINDOWS_ALIASES.items()}
    registry_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, registry_path) as registry:
                for index in range(winreg.QueryInfoKey(registry)[1]):
                    name, filename, _ = winreg.EnumValue(registry, index)
                    if not isinstance(filename, str) or not filename:
                        continue
                    path = Path(filename)
                    if not path.is_absolute():
                        path = font_dir / path
                    first_face = re.sub(r"\s*\([^)]*\)$", "", name).split(" & ", 1)[0]
                    catalog.setdefault(normalize(first_face), path)
        except OSError:
            continue
    return catalog


@lru_cache(maxsize=24)
def file_font(path):
    return pdf.Font(fontfile=str(path))


@lru_cache
def builtin_font(code):
    return pdf.Font(code)


def embedded_font(doc, page, xref, original_name, text):
    try:
        raw = doc.extract_font(xref)[3]
        if not raw:
            return None
        font = pdf.Font(fontbuffer=raw)
        if all(
            (char.isspace() or ord(char) < 32 or font.has_glyph(ord(char), fallback=False))
            for char in text
        ):
            return font

        # Some CID subsets keep glyph outlines but omit the Unicode cmap.
        # Recover mappings only for glyphs that MuPDF decoded from this page.
        from fontTools.ttLib import TTFont
        from fontTools.ttLib.tables._c_m_a_p import CmapSubtable, table__c_m_a_p

        with TTFont(io.BytesIO(raw)) as subset:
            order = subset.getGlyphOrder()
            cmap = dict(subset.getBestCmap() or {})
            for trace in page.get_texttrace():
                if normalize(trace["font"]) != normalize(original_name):
                    continue
                for codepoint, glyph, _, _ in trace["chars"]:
                    if 0 < glyph < len(order) and 0 < codepoint <= 0x10FFFF and codepoint != 0xFFFD:
                        cmap.setdefault(codepoint, order[glyph])
            if not all(
                (char.isspace() or ord(char) < 32 or ord(char) in cmap)
                for char in text
            ):
                return None
            subset["cmap"] = table__c_m_a_p("cmap")
            subset["cmap"].tableVersion = 0
            mapping = CmapSubtable.newSubtable(12)
            mapping.platformID, mapping.platEncID, mapping.language = 3, 10, 0
            mapping.cmap = cmap
            subset["cmap"].tables = [mapping]
            rebuilt = io.BytesIO()
            subset.save(rebuilt)
            return pdf.Font(fontbuffer=rebuilt.getvalue())
    except Exception:
        return None


def fallback_files(target):
    name = normalize(target.font_name)
    bold = bool(target.flags & pdf.TEXT_FONT_BOLD) or "bold" in name
    italic = bool(target.flags & pdf.TEXT_FONT_ITALIC) or "italic" in name or "oblique" in name
    style = ("b" if bold else "") + ("i" if italic else "")
    if target.flags & pdf.TEXT_FONT_MONOSPACED:
        return [f"cour{style}.ttf", "msyh.ttc"]
    if "fangsong" in name:
        return ["simfang.ttf", "simsun.ttc", "msyh.ttc"]
    if target.flags & pdf.TEXT_FONT_SERIFED or "song" in name:
        return [f"times{style}.ttf", "simsun.ttc", "msyh.ttc"]
    arial_style = {"": "", "b": "bd", "i": "i", "bi": "bi"}[style]
    return [f"arial{arial_style}.ttf", "msyhbd.ttc" if bold else "msyh.ttc", "ARIALUNI.ttf"]


def estimate_scan_face(page, target, font_dir):
    from PIL import Image, ImageChops, ImageOps

    def features(pix):
        image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        ink = ImageOps.invert(ImageOps.autocontrast(image))
        box = ink.point(lambda val: 255 if val >= 75 else 0).getbbox()
        if not box:
            return None
        ink = ink.crop(box)
        return ink.resize((180, 30)), ink.width / ink.height

    original = page.get_pixmap(
        matrix=pdf.Matrix(3, 3),
        colorspace=pdf.csGRAY,
        clip=target.box * page.rotation_matrix,
    )
    ref = features(original)
    if ref is None or len(target.text.strip()) < 2:
        return None
    best = None
    for filename in ("arial.ttf", "arialbd.ttf", "times.ttf", "timesbd.ttf", "msyh.ttc",
                     "msyhbd.ttc", "simsun.ttc", "simhei.ttf", "simfang.ttf", "simkai.ttf"):
        path = font_dir / filename
        if not path.is_file():
            continue
        font = file_font(path)
        match = Match(str(path), font.name, font, "OCR 近似", path)
        if not match.covers(target.text):
            continue
        with pdf.open() as doc:
            width = font.text_length(target.text, fontsize=24)
            sample = doc.new_page(width=width+8, height=36)
            sample.insert_text((3, 26), target.text, fontsize=24, fontname="Sample", fontfile=str(path))
            measured = features(sample.get_pixmap(colorspace=pdf.csGRAY))
        if measured:
            diff = ImageChops.difference(ref[0], measured[0])
            score = sum(count * val for val, count in enumerate(diff.histogram())) / (180 * 30 * 255)
            score += abs(ref[1] - measured[1]) / max(ref[1], measured[1]) * 0.35
            if best is None or score < best[0]:
                best = (score, match)
    return best[1] if best else None


def choose_font(page, target, text, font_dir):
    name = normalize(target.font_name)
    if target.scanned:
        if target.ocr_face is None:
            target.ocr_face = estimate_scan_face(page, target, font_dir)
        if target.ocr_face and target.ocr_face.covers(text):
            return target.ocr_face
    else:
        path = windows_catalog(font_dir).get(name)
        if path and path.is_file():
            font = file_font(path)
            candidate = Match(str(path), font.name, font, "原字体", path)
            if candidate.covers(text):
                return candidate
        if name in BASE_FONTS:
            code = BASE_FONTS[name]
            font = builtin_font(code)
            candidate = Match(code, font.name, font, "原字体")
            if candidate.covers(text):
                return candidate
        for xref, _, _, base, *_ in page.get_fonts():
            if normalize(base) == name:
                try:
                    font = embedded_font(page.parent, page, xref, target.font_name, text)
                    if font:
                        candidate = Match(f"embedded:{xref}:{text}", base, font, "嵌入字体")
                        if candidate.covers(text):
                            return candidate
                except Exception:
                    continue
    for filename in fallback_files(target):
        path = font_dir / filename
        if path.is_file():
            font = file_font(path)
            candidate = Match(str(path), font.name, font, "近似字体", path)
            if candidate.covers(text):
                return candidate
    raise ValueError("原字体和可用替代字体都缺少部分字符。")


PREFERRED_FONTS = (
    ("微软雅黑", "msyh.ttc"),
    ("微软雅黑 粗体", "msyhbd.ttc"),
    ("微软雅黑 细体", "msyhl.ttc"),
    ("宋体", "simsun.ttc"),
    ("新宋体", "simsun.ttc"),
    ("黑体", "simhei.ttf"),
    ("楷体", "simkai.ttf"),
    ("仿宋", "simfang.ttf"),
    ("等线", "Deng.ttf"),
    ("等线 粗体", "Dengb.ttf"),
    ("Arial", "arial.ttf"),
    ("Arial Bold", "arialbd.ttf"),
    ("Times New Roman", "times.ttf"),
    ("Times New Roman Bold", "timesbd.ttf"),
    ("Calibri", "calibri.ttf"),
    ("Consolas", "consola.ttf"),
    ("Courier New", "cour.ttf"),
)


@lru_cache
def friendly_font_catalog(font_dir: Path) -> list[tuple[str, Path]]:
    """返回（易读字体名，字体路径）列表，常用中英文字体置顶。"""
    results: list[tuple[str, Path]] = []
    seen_paths: set[str] = set()
    seen_labels: set[str] = set()

    for label, filename in PREFERRED_FONTS:
        path = font_dir / filename
        if path.is_file():
            norm = str(path.resolve()).casefold()
            if label not in seen_labels and norm not in seen_paths:
                results.append((label, path))
                seen_labels.add(label)
                seen_paths.add(norm)

    extra: list[tuple[str, Path]] = []
    registry_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, registry_path) as registry:
                for index in range(winreg.QueryInfoKey(registry)[1]):
                    name, filename, _ = winreg.EnumValue(registry, index)
                    if not isinstance(filename, str) or not filename:
                        continue
                    path = Path(filename)
                    if not path.is_absolute():
                        path = font_dir / path
                    if not path.is_file() or path.suffix.lower() not in {".ttf", ".ttc", ".otf"}:
                        continue
                    norm = str(path.resolve()).casefold()
                    if norm in seen_paths:
                        continue
                    clean_name = re.sub(r"\s*\([^)]*\)$", "", name).split(" & ", 1)[0].strip()
                    if not clean_name or clean_name in seen_labels:
                        continue
                    seen_paths.add(norm)
                    seen_labels.add(clean_name)
                    extra.append((clean_name, path))
        except OSError:
            continue

    extra.sort(key=lambda item: item[0].casefold())
    results.extend(extra)
    return results
