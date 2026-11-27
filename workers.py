"""后台异步工作线程：Windows OCR 识别与 PDF ⇄ DOCX 高保真双向转换。"""
import gc
import io
import os
import re
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pymupdf as pdf
from PIL import Image
from PySide6.QtCore import QThread, Signal

from pdf_engine import scan_targets

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]")


def _clean_xml_text(text: str) -> str:
    return escape(_ILLEGAL_XML_RE.sub("", text))


def convert_pdf_to_docx(src_path: str, dst_path: str):
    """零外部依赖：使用 PyMuPDF 提取文字/样式/图片并用标准库打包为合法 .docx。"""
    media_files: list[tuple[str, bytes]] = []
    rel_entries: list[str] = []
    body_parts: list[str] = []
    img_counter = 0

    with pdf.open(src_path) as doc:
        for pno, page in enumerate(doc):
            info = page.get_text("dict")
            blocks = sorted(info.get("blocks", []), key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))

            for block in blocks:
                btype = block.get("type")
                if btype == 0:
                    for line in block.get("lines", []):
                        runs_xml: list[str] = []
                        for span in line.get("spans", []):
                            txt = _clean_xml_text(span.get("text", ""))
                            if not txt:
                                continue
                            size_pt = max(6.0, min(144.0, float(span.get("size", 11.0))))
                            sz_half = int(round(size_pt * 2))
                            color_int = int(span.get("color", 0))
                            rgb_hex = f"{(color_int >> 16) & 0xFF:02X}{(color_int >> 8) & 0xFF:02X}{color_int & 0xFF:02X}"
                            flags = int(span.get("flags", 0))
                            bold_xml = "<w:b/>" if (flags & 16) else ""
                            italic_xml = "<w:i/>" if (flags & 2) else ""
                            rpr = (
                                f'<w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="微软雅黑" w:hAnsi="Calibri"/>'
                                f'{bold_xml}{italic_xml}<w:color w:val="{rgb_hex}"/>'
                                f'<w:sz w:val="{sz_half}"/><w:szCs w:val="{sz_half}"/></w:rPr>'
                            )
                            runs_xml.append(f'<w:r>{rpr}<w:t xml:space="preserve">{txt}</w:t></w:r>')
                        if runs_xml:
                            body_parts.append(f'<w:p>{"".join(runs_xml)}</w:p>')
                elif btype == 1:
                    raw = block.get("image")
                    if not raw:
                        continue
                    try:
                        with Image.open(io.BytesIO(raw)) as im:
                            out_buf = io.BytesIO()
                            im.convert("RGBA").save(out_buf, format="PNG")
                            png_bytes = out_buf.getvalue()
                    except Exception:
                        continue
                    img_counter += 1
                    rid = f"rIdImg{img_counter}"
                    fname = f"media/image{img_counter}.png"
                    media_files.append((f"word/{fname}", png_bytes))
                    rel_entries.append(
                        f'<Relationship Id="{rid}" '
                        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                        f'Target="{fname}"/>'
                    )
                    bbox = block["bbox"]
                    w_pt = max(12.0, float(bbox[2] - bbox[0]))
                    h_pt = max(12.0, float(bbox[3] - bbox[1]))
                    cx = int(w_pt * 12700)
                    cy = int(h_pt * 12700)
                    max_cx = 5669280  # ~6.2 inches
                    if cx > max_cx:
                        ratio = max_cx / cx
                        cx = max_cx
                        cy = max(12700, int(cy * ratio))
                    body_parts.append(
                        f'<w:p><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
                        f'<wp:extent cx="{cx}" cy="{cy}"/>'
                        f'<wp:docPr id="{img_counter}" name="Picture {img_counter}"/>'
                        f'<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                        f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                        f'<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                        f'<pic:nvPicPr><pic:cNvPr id="{img_counter}" name="Picture {img_counter}"/><pic:cNvPicPr/></pic:nvPicPr>'
                        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
                        f'</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
                    )

            if pno < doc.page_count - 1:
                body_parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    if not body_parts:
        body_parts.append("<w:p/>")

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(rel_entries)}'
        '</Relationships>'
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
        f'<w:body>{"".join(body_parts)}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body>'
        '</w:document>'
    )

    dst_file = Path(dst_path).resolve()
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst_file.parent, suffix=".docx.tmp", delete=False) as tmp_fh:
        tmp_path = Path(tmp_fh.name)
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
            zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
            zf.writestr("word/_rels/document.xml.rels", doc_rels.encode("utf-8"))
            zf.writestr("word/document.xml", document_xml.encode("utf-8"))
            for arcname, data in media_files:
                zf.writestr(arcname, data)
        os.replace(tmp_path, dst_file)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


class OcrWorker(QThread):
    """后台异步 OCR 线程（支持单页或全文档，绝不阻塞主界面）。"""

    progress = Signal(int, int, str)
    page_done = Signal(int, list)
    finished_all = Signal(int)
    failed = Signal(str)

    def __init__(self, pdf_path: str, page_indices: list[int], language: str, parent=None):
        super().__init__(parent)
        self.pdf_path = pdf_path
        self.page_indices = page_indices
        self.language = language
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        completed = 0
        try:
            with pdf.open(self.pdf_path) as doc:
                total = len(self.page_indices)
                for idx, page_no in enumerate(self.page_indices, start=1):
                    if self._cancelled:
                        break
                    self.progress.emit(idx, total, f"正在识别第 {page_no + 1} 页（{idx}/{total}）…")
                    page = doc[page_no]
                    targets = scan_targets(page, self.language)
                    self.page_done.emit(page_no, targets)
                    completed += 1
            self.finished_all.emit(completed)
        except Exception as exc:
            self.failed.emit(str(exc))


class ConvertWorker(QThread):
    """PDF ⇄ DOCX 双向转换线程：PDF→DOCX 零依赖直出，DOCX→PDF 调用本机 Word COM。"""

    progress = Signal(str)
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, mode: str, src_path: str, dst_path: str, parent=None):
        super().__init__(parent)
        self.mode = mode  # "pdf_to_docx" | "docx_to_pdf"
        self.src_path = str(Path(src_path).resolve())
        self.dst_path = str(Path(dst_path).resolve())

    def run(self):
        if self.mode == "pdf_to_docx":
            self._run_pdf_to_docx()
        elif self.mode == "docx_to_pdf":
            self._run_docx_to_pdf()
        else:
            self.failed.emit(f"未知转换模式: {self.mode}")

    def _run_pdf_to_docx(self):
        try:
            self.progress.emit("正在提取 PDF 版式、文字与图片并生成 Word 文档…")
            convert_pdf_to_docx(self.src_path, self.dst_path)
            if not Path(self.dst_path).is_file() or Path(self.dst_path).stat().st_size == 0:
                raise RuntimeError("转换完成但未生成有效 Word 文件。")
            self.succeeded.emit(self.dst_path)
        except Exception as exc:
            self.failed.emit(f"PDF 转 Word 失败：{exc}")

    def _run_docx_to_pdf(self):
        word = None
        doc = None
        pythoncom = None
        com_inited = False
        try:
            try:
                import pythoncom as _pythoncom
                import win32com.client
                pythoncom = _pythoncom
            except ImportError as exc:
                raise RuntimeError(
                    "当前环境缺少 pywin32 组件，无法调用本机 Word/WPS 引擎进行转换。"
                ) from exc

            pythoncom.CoInitialize()
            com_inited = True
            self.progress.emit("正在调用 Word / WPS 引擎高保真导出为 PDF（保留书签）…")

            last_err = None
            for prog_id in ("Word.Application", "Kwps.Application", "KWPS.Application"):
                try:
                    word = win32com.client.DispatchEx(prog_id)
                    break
                except Exception as exc:
                    last_err = exc
                    word = None

            if word is None:
                raise RuntimeError(
                    "未检测到可用的 Microsoft Word 或 WPS Office，请安装其中之一后再使用 Word 转 PDF 功能。"
                ) from last_err

            word.Visible = False
            try:
                word.DisplayAlerts = 0
            except Exception:
                pass
            try:
                word.AutomationSecurity = 3
            except Exception:
                pass

            try:
                doc = word.Documents.Open(
                    self.src_path,
                    ConfirmConversions=False,
                    ReadOnly=True,
                    AddToRecentFiles=False,
                    PasswordDocument="",
                    Visible=False,
                    OpenAndRepair=False,
                    NoEncodingDialog=True,
                )
            except TypeError:
                doc = word.Documents.Open(
                    self.src_path,
                    ConfirmConversions=False,
                    ReadOnly=True,
                    AddToRecentFiles=False,
                )

            try:
                doc.ExportAsFixedFormat(
                    OutputFileName=self.dst_path,
                    ExportFormat=17,
                    OpenAfterExport=False,
                    OptimizeFor=0,
                    CreateBookmarks=1,
                )
            except Exception:
                doc.ExportAsFixedFormat(self.dst_path, 17)

            if not Path(self.dst_path).is_file() or Path(self.dst_path).stat().st_size == 0:
                raise RuntimeError("转换完成但未生成有效 PDF 文件。")
            self.succeeded.emit(self.dst_path)
        except Exception as exc:
            self.failed.emit(f"Word 转 PDF 失败：{exc}")
        finally:
            if doc is not None:
                try:
                    doc.Close(SaveChanges=0)
                except Exception:
                    pass
                doc = None
            if word is not None:
                try:
                    if hasattr(word, "NormalTemplate"):
                        word.NormalTemplate.Saved = True
                except Exception:
                    pass
                try:
                    word.Quit(SaveChanges=0)
                except Exception:
                    pass
                word = None
            gc.collect()
            if com_inited and pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
