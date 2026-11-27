"""现代三栏双主题 PDF 文字编辑器主窗口。"""
import json
import os
from dataclasses import replace
from pathlib import Path

import pymupdf as pdf
from PySide6.QtCore import QByteArray, QEvent, QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QDragEnterEvent, QDropEvent, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from canvas_view import PdfCanvasView
from dialogs import ConvertDialog, ExportImagesDialog, SearchDialog
from inspector_panel import InspectorPanel
from pdf_engine import (
    APP_DIR,
    RESOURCE_DIR,
    CoverMask,
    InsertedImage,
    TextTarget,
    bake_to_doc,
    build_image_stream,
    edit_font,
    export_pages_as_images,
    extract_page_text,
    image_frames,
    native_targets,
    sample_background_color,
    save_document_copy,
    split_export_pages,
)
from theme import build_stylesheet, get_palette, svg_icon
from thumbnail_panel import ThumbnailPanel
from workers import OcrWorker

USER_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "FoldPDF"
USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = USER_DATA_DIR / "settings.json"
MAX_RECENT = 8


def _target_align(target: TextTarget) -> str:
    align = getattr(target, "align", None)
    if align in ("left", "center", "right"):
        return align
    return "center" if target.centered else "left"


def _with_align(target: TextTarget, align: str) -> TextTarget:
    align = align if align in ("left", "center", "right") else "left"
    kwargs: dict = {"centered": align == "center"}
    if "align" in TextTarget.__dataclass_fields__:
        kwargs["align"] = align
    return replace(target, **kwargs)


def _make_draft_target(
    box: pdf.Rect,
    origin: pdf.Point,
    size: float,
    direction: tuple,
    placement: pdf.Rect | None,
    align: str = "left",
) -> TextTarget:
    align = align if align in ("left", "center", "right") else "left"
    kwargs: dict = dict(
        text="",
        box=box,
        origin=origin,
        size=size,
        color=(0.1, 0.14, 0.2),
        opacity=1.0,
        added=True,
        font_name="MicrosoftYaHei",
        direction=direction,
        placement=placement,
        centered=(align == "center"),
    )
    if "align" in TextTarget.__dataclass_fields__:
        kwargs["align"] = align
    return TextTarget(**kwargs)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("折角 PDF")
        self.resize(1380, 880)
        self.setMinimumSize(980, 620)
        self.setAcceptDrops(True)

        self.settings = self._load_settings()
        self.dark = bool(self.settings.get("dark", False))

        self.source_path: Path | None = None
        self.doc: pdf.Document | None = None  # 工作内存副本（支持无损删页/旋转/合并与撤销）
        self.page_no = 0
        self.targets: dict[int, list[TextTarget]] = {}
        self.edits: dict[int, dict[int, tuple[TextTarget, str]]] = {}
        self.image_edits: dict[int, bytes] = {}
        self.masks: dict[int, list[CoverMask]] = {}
        self.inserted_images: dict[int, list[InsertedImage]] = {}

        self.history: list[dict] = []
        self.redo_history: list[dict] = []
        self.saved_signature = None
        self.dirty = False

        self.selected_index: int | None = None
        self.draft_target: TextTarget | None = None
        self.draft_text = ""
        self.draft_size = 11.0
        self.draft_align = "left"
        self.search_dialog: SearchDialog | None = None
        self.ocr_worker: OcrWorker | None = None

        self._build_ui()
        self._bind_shortcuts()
        self.apply_theme()
        self._refresh_recent_list()
        self._update_toolbar_state()

    # -------------------- 设置持久化 --------------------
    def _load_settings(self) -> dict:
        if SETTINGS_FILE.is_file():
            try:
                return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"dark": False, "recent": []}

    def _save_settings(self):
        try:
            SETTINGS_FILE.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _push_recent(self, path: Path):
        items = [p for p in self.settings.get("recent", []) if Path(p) != path and Path(p).is_file()]
        items.insert(0, str(path))
        self.settings["recent"] = items[:MAX_RECENT]
        self._save_settings()
        self._refresh_recent_list()

    # -------------------- 界面搭建 --------------------
    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 顶部融合工具栏
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(54)
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(12, 6, 12, 6)
        tb.setSpacing(3)

        self.brand_icon = QLabel()
        icon_png = RESOURCE_DIR / "foldpdf_icon.png"
        if icon_png.is_file():
            pm = QPixmap(str(icon_png)).scaled(26, 26, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.brand_icon.setPixmap(pm)
        tb.addWidget(self.brand_icon)

        self.doc_title_label = QLabel("未打开文件")
        self.doc_title_label.setMaximumWidth(170)
        self.doc_title_label.setStyleSheet("font-weight: bold; font-size: 13px; margin-left: 4px;")
        tb.addWidget(self.doc_title_label)

        self.dirty_badge = QLabel("未保存")
        self.dirty_badge.setObjectName("DirtyBadge")
        self.dirty_badge.hide()
        tb.addWidget(self.dirty_badge)

        tb.addSpacing(4)
        self.btn_open = self._tool_btn("打开", "open", self.open_dialog, "打开 PDF (Ctrl+O)")
        self.btn_save = self._tool_btn("保存", "save", self.save_as, "另存 PDF (Ctrl+S)")
        self.btn_undo = self._tool_btn("", "undo", self.undo, "撤销 (Ctrl+Z)")
        self.btn_redo = self._tool_btn("", "redo", self.redo, "重做 (Ctrl+Y)")
        for b in (self.btn_open, self.btn_save, self.btn_undo, self.btn_redo):
            tb.addWidget(b)

        tb.addWidget(self._vsep())

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons: dict[str, QToolButton] = {}
        for mode, label, icon_name, tip in (
            ("select", "选择", "select", "点选或拖拽页面文字，在右侧实时编辑"),
            ("add", "加字", "add", "单击放置或拖框插入新文字（默认左对齐，可切换对齐方式）"),
            ("dimension", "标注", "dimension", "保留角度和尺寸线修改工程标注"),
            ("replace_image", "换图", "replace_image", "单击页面已有图片进行替换"),
            ("insert_image", "贴图", "insert_image", "拖出区域插入图片或透明签名"),
            ("mask", "涂抹", "mask", "拖框按周围底色抹除旧印章或杂点"),
        ):
            btn = self._tool_btn(label, icon_name, lambda _=False, m=mode: self.set_mode(m), tip, checkable=True)
            self.mode_group.addButton(btn)
            self.mode_buttons[mode] = btn
            tb.addWidget(btn)
        self.mode_buttons["select"].setChecked(True)

        tb.addWidget(self._vsep())

        self.btn_search = self._tool_btn("查找", "search", self.show_search, "查找与替换 (Ctrl+F)")
        tb.addWidget(self.btn_search)

        self.ocr_lang_value = "简体中文"
        self.btn_ocr = QToolButton()
        self.btn_ocr.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_ocr.setText("OCR")
        self.btn_ocr.setToolTip("Windows 本地文字识别（点击识别本页，下拉可选全文档及语言）")
        self.btn_ocr.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        ocr_menu = QMenu(self)
        ocr_menu.addAction("识别当前页", lambda: self.run_ocr(all_pages=False))
        ocr_menu.addAction("一键识别全部页面", lambda: self.run_ocr(all_pages=True))
        ocr_menu.addSeparator()
        lang_group = QActionGroup(self)
        lang_group.setExclusive(True)
        for lang_name in ("简体中文", "英语", "繁體中文"):
            act = QAction(f"语言：{lang_name}", self, checkable=True)
            act.setChecked(lang_name == self.ocr_lang_value)
            act.triggered.connect(lambda _checked=False, ln=lang_name: setattr(self, "ocr_lang_value", ln))
            lang_group.addAction(act)
            ocr_menu.addAction(act)
        self.btn_ocr.setMenu(ocr_menu)
        self.btn_ocr.clicked.connect(lambda: self.run_ocr(all_pages=False))
        tb.addWidget(self.btn_ocr)

        self.btn_convert = self._tool_btn("转换", "convert", self.show_convert, "PDF ⇄ Word 双向转换")
        tb.addWidget(self.btn_convert)

        self.btn_export = QToolButton()
        self.btn_export.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_export.setText("导出")
        self.btn_export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        exp_menu = QMenu(self)
        exp_menu.addAction("导出为高清图片 (PNG/JPG)…", self.export_images)
        exp_menu.addAction("复制本页纯文本", self.copy_page_text)
        exp_menu.addAction("导出本页文本为 TXT…", self.export_page_txt)
        self.btn_export.setMenu(exp_menu)
        tb.addWidget(self.btn_export)

        tb.addStretch(1)
        self.btn_theme = self._tool_btn("", "theme_dark", self.toggle_theme, "切换浅色/深色模式")
        tb.addWidget(self.btn_theme)
        outer.addWidget(topbar)

        # 中央三栏工作区 / 欢迎页切换
        self.main_stack = QStackedWidget()
        outer.addWidget(self.main_stack, 1)
        self.main_stack.addWidget(self._build_welcome_page())
        self.main_stack.addWidget(self._build_workspace())

        # 底部状态栏
        bottom = QFrame()
        bottom.setObjectName("BottomBar")
        bottom.setFixedHeight(38)
        bb = QHBoxLayout(bottom)
        bb.setContentsMargins(12, 4, 12, 4)
        bb.setSpacing(6)

        self.btn_toggle_left = self._tool_btn("", "sidebar", self.toggle_left_panel, "显示/隐藏页面缩略图")
        bb.addWidget(self.btn_toggle_left)

        self.status_label = QLabel("就绪，拖入 PDF 文件或点击“打开”开始编辑。")
        self.status_label.setObjectName("MutedLabel")
        bb.addWidget(self.status_label, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(150)
        self.progress_bar.hide()
        bb.addWidget(self.progress_bar)

        self.btn_compare = self._tool_btn("对比原稿", "compare", self.toggle_compare, "切换查看原稿与当前编辑效果", checkable=True)
        bb.addWidget(self.btn_compare)
        bb.addWidget(self._vsep())

        self.btn_prev = self._tool_btn("", "prev", lambda: self.navigate(-1), "上一页 (PageUp)")
        self.page_badge = QLabel("0 / 0 页")
        self.page_badge.setStyleSheet("font-weight: bold; min-width: 72px;")
        self.page_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_next = self._tool_btn("", "next", lambda: self.navigate(1), "下一页 (PageDown)")

        self.btn_zoom_out = self._tool_btn("", "zoom_out", lambda: self.change_zoom(1 / 1.2), "缩小")
        self.zoom_label = QLabel("100%")
        self.zoom_label.setStyleSheet("min-width: 44px;")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_zoom_in = self._tool_btn("", "zoom_in", lambda: self.change_zoom(1.2), "放大")
        self.btn_fit = self._tool_btn("适合", "fit", self.fit_page, "适合窗口")
        self.btn_toggle_right = self._tool_btn("", "inspector", self.toggle_right_panel, "显示/隐藏右侧属性面板")

        for w in (
            self.btn_prev, self.page_badge, self.btn_next,
            self._vsep(), self.btn_zoom_out, self.zoom_label, self.btn_zoom_in, self.btn_fit,
            self._vsep(), self.btn_toggle_right,
        ):
            bb.addWidget(w)

        outer.addWidget(bottom)

    def _build_welcome_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("WelcomeCard")
        card.setFixedWidth(520)
        cv = QVBoxLayout(card)
        cv.setContentsMargins(36, 32, 36, 30)
        cv.setSpacing(12)
        cv.setAlignment(Qt.AlignmentFlag.AlignCenter)

        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_png = RESOURCE_DIR / "foldpdf_icon.png"
        if icon_png.is_file():
            pm = QPixmap(str(icon_png)).scaled(84, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            logo.setPixmap(pm)
        cv.addWidget(logo)

        title = QLabel("折角 PDF")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 22px; font-weight: bold;")
        cv.addWidget(title)

        sub = QLabel("所见即所得修改 PDF 文字、工程标注、OCR 识别、自由贴图与 PDF ⇄ Word 转换\n支持直接将 PDF 或 Word 文件拖拽到此处")
        sub.setObjectName("MutedLabel")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        cv.addWidget(sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        open_btn = QPushButton("选择 PDF 文件")
        open_btn.setObjectName("PrimaryBtn")
        open_btn.setFixedHeight(38)
        open_btn.clicked.connect(self.open_dialog)
        conv_btn = QPushButton("PDF ⇄ Word 转换")
        conv_btn.setObjectName("SoftBtn")
        conv_btn.setFixedHeight(38)
        conv_btn.clicked.connect(self.show_convert)
        btn_row.addWidget(open_btn)
        btn_row.addWidget(conv_btn)
        cv.addLayout(btn_row)

        lbl_recent = QLabel("最近打开")
        lbl_recent.setObjectName("SectionTitle")
        lbl_recent.setContentsMargins(0, 8, 0, 0)
        cv.addWidget(lbl_recent)

        self.recent_list = QListWidget()
        self.recent_list.setMaximumHeight(160)
        self.recent_list.itemDoubleClicked.connect(self._open_recent_item)
        cv.addWidget(self.recent_list)

        layout.addWidget(card)
        return page

    def _build_workspace(self) -> QWidget:
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)

        self.thumb_panel = ThumbnailPanel()
        self.thumb_panel.page_selected.connect(self.go_to_page)
        self.thumb_panel.bookmark_selected.connect(self._on_bookmark)
        self.thumb_panel.rotate_requested.connect(self.rotate_page)
        self.thumb_panel.move_requested.connect(self.move_page)
        self.thumb_panel.delete_requested.connect(self.delete_page)
        self.thumb_panel.merge_requested.connect(self.merge_pdf)
        self.thumb_panel.split_requested.connect(self.split_page)
        self.thumb_panel.export_image_requested.connect(self.export_single_image)

        self.canvas_view = PdfCanvasView()
        p = self.canvas_view.paper
        p.target_selected.connect(self._on_target_selected)
        p.target_focus_edit.connect(self._focus_inspector_text)
        p.target_moved.connect(self._on_target_moved)
        p.target_deleted.connect(self._on_target_deleted)
        p.add_clicked.connect(self._on_add_clicked)
        p.draft_moved.connect(self._on_draft_moved)
        p.draft_commit_requested.connect(self._commit_draft)
        p.sample_clicked.connect(self._on_sample_clicked)
        p.dimension_clicked.connect(self._on_dimension_clicked)
        p.replace_image_clicked.connect(self._on_replace_image)
        p.insert_image_dragged.connect(self._on_insert_image)
        p.mask_dragged.connect(self._on_mask_dragged)
        p.zoom_requested.connect(self.change_zoom)
        p.page_step_requested.connect(self.navigate)
        p.scale_changed.connect(lambda sc: self.zoom_label.setText(f"{sc:.0%}"))
        p.render_warning.connect(lambda msg: self.status_label.setText(msg))

        self.inspector = InspectorPanel()
        self.inspector.edit_applied.connect(self._on_inspector_edit)
        self.inspector.delete_requested.connect(self._on_target_deleted)
        self.inspector.restore_requested.connect(self._on_target_restored)
        self.inspector.draft_changed.connect(self._on_draft_changed)
        self.inspector.draft_commit.connect(self._commit_draft)
        self.inspector.draft_cancel.connect(self._cancel_draft)
        self.inspector.draft_sample.connect(lambda: self.set_mode("sample"))
        self.inspector.draft_relocate.connect(lambda: self.set_mode("add"))

        self.splitter.addWidget(self.thumb_panel)
        self.splitter.addWidget(self.canvas_view)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        return self.splitter

    def _tool_btn(self, text: str, icon_name: str, slot, tip: str, checkable: bool = False) -> QToolButton:
        btn = QToolButton()
        btn.setText(text)
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        btn.setProperty("icon_name", icon_name)
        btn.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        btn.clicked.connect(slot)
        return btn

    def _vsep(self) -> QFrame:
        sep = QFrame()
        sep.setObjectName("Separator")
        sep.setFixedHeight(20)
        return sep

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+O"), self, self.open_dialog)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_as)
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, self.save_as)
        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+F"), self, self.show_search)
        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, lambda: self.navigate(-1))
        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, lambda: self.navigate(1))
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self._escape_action)

    # -------------------- 主题切换 --------------------
    def toggle_theme(self):
        self.dark = not self.dark
        self.settings["dark"] = self.dark
        self._save_settings()
        self.apply_theme()

    def apply_theme(self):
        self.setStyleSheet(build_stylesheet(self.dark))
        c = get_palette(self.dark)
        color = c["text_primary"]
        for btn in self.findChildren(QToolButton):
            iname = btn.property("icon_name")
            if iname:
                btn.setIcon(svg_icon(iname, color, 17))
                btn.setIconSize(QSize(17, 17))
        self.btn_ocr.setIcon(svg_icon("ocr", color, 17))
        self.btn_export.setIcon(svg_icon("export", color, 17))
        self.btn_theme.setIcon(svg_icon("theme_light" if self.dark else "theme_dark", color, 17))
        self.canvas_view.paper.set_theme(self.dark)
        self.inspector.set_theme(self.dark)

    # -------------------- 拖放打开 --------------------
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in (".pdf", ".docx", ".doc"):
                    event.acceptProposedAction()
                    return

    def dropEvent(self, event: QDropEvent):
        urls = event.mimeData().urls()
        if not urls:
            return
        path = Path(urls[0].toLocalFile())
        ext = path.suffix.lower()
        if ext == ".pdf":
            self.open_file(path)
        elif ext in (".docx", ".doc"):
            dlg = ConvertDialog(current_pdf=self.source_path, preset_src=path, parent=self)
            dlg.exec()
            if dlg.last_output and dlg.last_output.suffix.lower() == ".pdf" and dlg.last_output.is_file():
                if QMessageBox.question(self, "打开转换结果", f"已生成 {dlg.last_output.name}，是否立即打开编辑？") == QMessageBox.StandardButton.Yes:
                    self.open_file(dlg.last_output)

    def _refresh_recent_list(self):
        self.recent_list.clear()
        valid = []
        for raw in self.settings.get("recent", []):
            p = Path(raw)
            if p.is_file():
                valid.append(str(p))
                self.recent_list.addItem(f"{p.name}   —   {p.parent}")
        if not valid:
            self.recent_list.addItem("（暂无最近打开的 PDF 文件）")
        self.settings["recent"] = valid

    def _open_recent_item(self, item):
        row = self.recent_list.row(item)
        recent = self.settings.get("recent", [])
        if 0 <= row < len(recent):
            self.open_file(Path(recent[row]))

    # -------------------- 文档打开/保存 --------------------
    def open_dialog(self):
        start = str(self.source_path.parent) if self.source_path else ""
        path, _ = QFileDialog.getOpenFileName(self, "打开 PDF 文件", start, "PDF 文件 (*.pdf)")
        if path:
            self.open_file(Path(path))

    def open_file(self, path: Path):
        if self.dirty:
            if QMessageBox.question(self, "未保存修改", "当前文档有未保存的修改，是否放弃并打开新文件？") != QMessageBox.StandardButton.Yes:
                return
        try:
            src = pdf.open(path)
            if not src.is_pdf or not src.page_count or src.needs_pass:
                src.close()
                raise ValueError("请选择有页面且未加密的 PDF 文件。")
            if src.is_encrypted or not (src.permissions & pdf.PDF_PERM_MODIFY):
                src.close()
                raise ValueError("该 PDF 受权限保护，不允许修改。")
            work = pdf.open()
            work.insert_pdf(src)
            toc = src.get_toc(simple=False)
            if toc:
                work.set_toc(toc)
            src.close()
        except Exception as exc:
            QMessageBox.critical(self, "无法打开文件", str(exc))
            return

        self.inspector.cancel_pending()
        if self.doc:
            self.doc.close()
        self.doc = work
        self.source_path = path
        self.page_no = 0
        self.targets.clear()
        self.edits.clear()
        self.image_edits.clear()
        self.masks.clear()
        self.inserted_images.clear()
        self.history.clear()
        self.redo_history.clear()
        self.selected_index = None
        self.draft_target = None
        self.draft_text = ""
        self.draft_align = "left"
        self.dirty = False
        self.saved_signature = self._state_signature()
        self._reset_search_dialog()

        self.doc_title_label.setText(path.name)
        self.setWindowTitle(f"{path.name} - 折角 PDF")
        self._push_recent(path)
        self.main_stack.setCurrentIndex(1)
        self.canvas_view.paper.zoom = 1.0
        self.btn_compare.setChecked(False)
        self.set_mode("select")
        self.thumb_panel.load_document(self.doc, 0)
        self._refresh_all()

    def save_as(self):
        if not self.doc or not self.source_path:
            return
        self.inspector.flush_pending()
        if self.draft_target is not None and self.draft_text.strip():
            self._commit_draft()
        default_name = str(self.source_path.with_name(f"{self.source_path.stem}_已编辑.pdf"))
        dst, _ = QFileDialog.getSaveFileName(self, "另存为 PDF", default_name, "PDF 文件 (*.pdf)")
        if not dst:
            return
        dst_path = Path(dst)
        if dst_path.resolve() == self.source_path.resolve():
            QMessageBox.warning(self, "提示", "为保护原文件安全，请另存为新文件名。")
            return
        try:
            save_document_copy(self.doc, dst_path, self.edits, self.image_edits, self.masks, self.inserted_images)
            self.saved_signature = self._state_signature()
            self.dirty = False
            self._update_toolbar_state()
            self.status_label.setText(f"已成功保存至 {dst_path.name}")
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    # -------------------- 状态快照与撤销/重做 --------------------
    def _state_signature(self):
        return (
            len(self.doc.tobytes()) if self.doc else 0,
            {k: v.copy() for k, v in self.edits.items()},
            self.image_edits.copy(),
            {k: list(v) for k, v in self.masks.items()},
            {k: list(v) for k, v in self.inserted_images.items()},
        )

    def _snapshot(self, include_doc: bool = False) -> dict:
        return {
            "doc_bytes": self.doc.tobytes() if (include_doc and self.doc) else None,
            "page_no": self.page_no,
            "edits": {k: v.copy() for k, v in self.edits.items()},
            "image_edits": self.image_edits.copy(),
            "masks": {k: list(v) for k, v in self.masks.items()},
            "inserted_images": {k: list(v) for k, v in self.inserted_images.items()},
        }

    def _restore_snapshot(self, snap: dict):
        self.inspector.cancel_pending()
        if snap["doc_bytes"] is not None:
            if self.doc:
                self.doc.close()
            self.doc = pdf.open(stream=snap["doc_bytes"], filetype="pdf")
            self.targets.clear()
            self.thumb_panel.load_document(self.doc, snap["page_no"])
            self._reset_search_dialog()
        self.page_no = max(0, min(snap["page_no"], self.doc.page_count - 1)) if self.doc else 0
        self.edits = {k: v.copy() for k, v in snap["edits"].items()}
        self.image_edits = snap["image_edits"].copy()
        self.masks = {k: list(v) for k, v in snap["masks"].items()}
        self.inserted_images = {k: list(v) for k, v in snap["inserted_images"].items()}
        self.selected_index = None
        self.draft_target = None
        self.draft_text = ""
        self.draft_align = "left"
        self.dirty = self._state_signature() != self.saved_signature
        self._refresh_all()

    def _push_history(self, before_snap: dict):
        self.history.append(before_snap)
        self.redo_history.clear()
        self.dirty = self._state_signature() != self.saved_signature
        self._update_toolbar_state()

    def _delegate_focused_edit_undo(self, redo: bool = False) -> bool:
        fw = QApplication.focusWidget()
        if isinstance(fw, (QPlainTextEdit, QLineEdit)):
            (fw.redo if redo else fw.undo)()
            return True
        if isinstance(fw, QAbstractSpinBox) and fw.lineEdit() is not None:
            le = fw.lineEdit()
            (le.redo if redo else le.undo)()
            return True
        return False

    def undo(self):
        if self._delegate_focused_edit_undo(redo=False):
            return
        if not self.history:
            return
        self.inspector.cancel_pending()
        cur = self._snapshot(include_doc=(self.history[-1]["doc_bytes"] is not None))
        self.redo_history.append(cur)
        self._restore_snapshot(self.history.pop())
        self.status_label.setText("已撤销上一步操作。")

    def redo(self):
        if self._delegate_focused_edit_undo(redo=True):
            return
        if not self.redo_history:
            return
        self.inspector.cancel_pending()
        cur = self._snapshot(include_doc=(self.redo_history[-1]["doc_bytes"] is not None))
        self.history.append(cur)
        self._restore_snapshot(self.redo_history.pop())
        self.status_label.setText("已重做上一步操作。")

    # -------------------- 页面数据与渲染 --------------------
    def _current_targets(self, page_no: int | None = None) -> list[TextTarget]:
        pno = self.page_no if page_no is None else page_no
        if pno not in self.targets:
            self.targets[pno] = native_targets(self.doc[pno])
        return self.targets[pno]

    def _text_items(self, page_no: int) -> list[tuple[int, TextTarget, str]]:
        edits = self.edits.get(page_no, {})
        items = []
        for idx, orig in enumerate(self._current_targets(page_no)):
            items.append((idx, *edits.get(idx, (orig, orig.text))))
        for idx, (target, text) in edits.items():
            if target.added:
                items.append((idx, target, text))
        return items

    def _refresh_all(self, sync_inspector: bool = True):
        if not self.doc:
            return
        items = self._text_items(self.page_no)
        draft_pair = self._prepare_draft_pair() if self.draft_target is not None else None
        self.canvas_view.paper.set_document_state(
            doc=self.doc,
            page_no=self.page_no,
            text_items=items,
            page_edits=self.edits.get(self.page_no, {}),
            image_edits=self.image_edits,
            masks=self.masks.get(self.page_no, []),
            inserted_images=self.inserted_images.get(self.page_no, []),
            draft_target=self.draft_target,
            draft_pair=draft_pair,
            show_original=self.btn_compare.isChecked(),
            selected_index=self.selected_index,
        )
        self.thumb_panel.select_page(self.page_no)
        self.page_badge.setText(f"{self.page_no + 1} / {self.doc.page_count} 页")
        self.zoom_label.setText(f"{self.canvas_view.paper.scale:.0%}")

        if sync_inspector:
            if self.draft_target is not None:
                self.inspector.show_draft(
                    self.draft_text,
                    self.draft_size,
                    self.draft_target.font_override,
                    self.draft_target.color,
                    align=_target_align(self.draft_target),
                )
            elif self.selected_index is not None:
                found = next((it for it in items if it[0] == self.selected_index and not it[1].deleted), None)
                if found:
                    self.inspector.show_target(*found)
                else:
                    self.selected_index = None
                    self.inspector.set_idle(f"本页共识别 {len(items)} 处可编辑文字。")
            else:
                self.inspector.set_idle(f"本页共识别 {len(items)} 处可编辑文字。\n无文字的扫描件请点击顶部“OCR 识别”。")

        self._update_toolbar_state()

    def _update_toolbar_state(self):
        has_doc = self.doc is not None
        self.btn_save.setEnabled(has_doc)
        self.btn_undo.setEnabled(bool(self.history))
        self.btn_redo.setEnabled(bool(self.redo_history))
        self.btn_search.setEnabled(has_doc)
        self.btn_ocr.setEnabled(has_doc)
        self.btn_export.setEnabled(has_doc)
        self.btn_compare.setEnabled(has_doc)
        self.dirty_badge.setVisible(self.dirty)

    def set_mode(self, mode: str):
        if mode in self.mode_buttons:
            self.mode_buttons[mode].setChecked(True)
        self.canvas_view.paper.set_mode(mode)
        hints = {
            "select": "选择模式：单击文字在右侧实时编辑，直接拖动可调整位置。",
            "add": "添加文字：单击放置起点，或拖出方框插入文字（默认左对齐，右侧可切换左/中/右对齐）。",
            "sample": "吸取格式：单击页面现有文字，复制它的字体、字号与颜色。",
            "dimension": "工程标注：单击标注文字或数字，保留角度与尺寸线。",
            "replace_image": "替换图片：单击页面上的已有图片进行替换。",
            "insert_image": "自由贴图：在页面上拖出一个矩形区域放入图片或签名。",
            "mask": "涂抹遮挡：在页面上拖出方框，自动采样周围底色抹除旧内容。",
        }
        self.status_label.setText(hints.get(mode, ""))

    def _escape_action(self):
        if self.draft_target is not None:
            self._cancel_draft()
        else:
            self.selected_index = None
            self.set_mode("select")
            self._refresh_all()

    # -------------------- 文字编辑回调 --------------------
    def _on_target_selected(self, payload):
        self.inspector.flush_pending()
        if payload is None:
            self.selected_index = None
            self.inspector.set_idle()
        else:
            idx, target, text = payload
            self.selected_index = idx
            items = dict((i, (t, txt)) for i, t, txt in self._text_items(self.page_no))
            if idx in items:
                target, text = items[idx]
            self.inspector.show_target(idx, target, text)

    def _focus_inspector_text(self):
        if self.selected_index is not None:
            self.inspector.text_edit.setFocus()
            self.inspector.text_edit.selectAll()

    def _on_inspector_edit(self, index, new_text, font_path, ratio, spacing, offset, color, opacity):
        items = dict((i, (t, txt)) for i, t, txt in self._text_items(self.page_no))
        if index not in items:
            return
        target, _ = items[index]
        updated = replace(
            target,
            font_override=font_path,
            size_ratio=ratio,
            letter_spacing=spacing,
            offset=offset,
            color=color,
            opacity=opacity,
            deleted=False,
        )
        self.commit_text_changes([(self.page_no, index, updated, new_text)], sync_inspector=False)

    def _on_target_moved(self, index: int, new_offset: tuple):
        items = dict((i, (t, txt)) for i, t, txt in self._text_items(self.page_no))
        if index not in items:
            return
        target, text = items[index]
        updated = replace(target, offset=new_offset)
        self.commit_text_changes([(self.page_no, index, updated, text)])

    def _on_target_deleted(self, index: int):
        items = dict((i, (t, txt)) for i, t, txt in self._text_items(self.page_no))
        if index not in items:
            return
        target, _ = items[index]
        updated = replace(target, deleted=True)
        self.selected_index = None
        self.commit_text_changes([(self.page_no, index, updated, "")])

    def _on_target_restored(self, index: int):
        before = self._snapshot()
        page_edits = self.edits.get(self.page_no, {})
        if index in page_edits:
            page_edits.pop(index)
            if not page_edits:
                self.edits.pop(self.page_no, None)
            self._push_history(before)
            self._refresh_all()

    def commit_text_changes(self, changes: list[tuple[int, int, TextTarget, str]], sync_inspector: bool = True) -> bool:
        before = self._snapshot()
        try:
            for pno, idx, target, text in changes:
                if text and not target.deleted:
                    edit_font(self.doc[pno], target, text)
                pe = self.edits.setdefault(pno, {})
                orig_list = self._current_targets(pno)
                orig = orig_list[idx] if (not target.added and 0 <= idx < len(orig_list)) else None
                unchanged_native = (
                    orig is not None
                    and not target.deleted
                    and text == orig.text
                    and target.offset == (0.0, 0.0)
                    and abs(target.size_ratio - 1.0) < 1e-4
                    and not target.letter_spacing
                    and not target.font_override
                    and target.color == orig.color
                    and abs(target.opacity - orig.opacity) < 1e-4
                )
                if (target.added and (not text or target.deleted)) or unchanged_native:
                    pe.pop(idx, None)
                else:
                    pe[idx] = (target, text)
                if not pe:
                    self.edits.pop(pno, None)
            self._refresh_all(sync_inspector=sync_inspector)
        except Exception as exc:
            self._restore_snapshot(before)
            QMessageBox.warning(self, "无法应用文字修改", str(exc))
            return False
        self._push_history(before)
        return True

    # -------------------- 添加文字草稿流 --------------------
    def _on_add_clicked(self, rect: pdf.Rect, has_box: bool):
        self.inspector.flush_pending()
        page = self.doc[self.page_no]
        direction = page.derotation_matrix
        axis = pdf.Point(1, 0) * direction - pdf.Point(0, 0) * direction
        cross = pdf.Point(-axis.y, axis.x)
        if has_box:
            anchor = rect.tl + cross * (self.draft_size * 0.92)
        else:
            anchor = rect.tl
        if self.draft_target is not None:
            align = self.draft_align if has_box else "left"
            self.draft_align = align
            updated = replace(
                self.draft_target,
                origin=anchor,
                box=rect if has_box else pdf.Rect(anchor, anchor),
                placement=rect if has_box else None,
            )
            self.draft_target = _with_align(updated, align)
        else:
            self.draft_align = "left"
            self.draft_target = _make_draft_target(
                box=rect if has_box else pdf.Rect(anchor, anchor),
                origin=anchor,
                size=self.draft_size,
                direction=tuple(axis),
                placement=rect if has_box else None,
                align="left",
            )
        self.set_mode("select")
        self._refresh_all()

    def _on_sample_clicked(self, source: TextTarget, text: str):
        if self.draft_target is None:
            self.set_mode("select")
            return
        self.inspector.flush_pending()
        font_override = None
        warn_msg = ""
        try:
            sampled = edit_font(self.doc[self.page_no], source, text)
            if sampled.path and Path(sampled.path).is_file():
                font_override = sampled.path
        except Exception as exc:
            warn_msg = f"（字体自动回退系统字体：{exc}）"

        sampled_size = max(1.0, min(250.0, source.size * source.size_ratio))
        safe_opacity = source.opacity if (source.opacity is not None and source.opacity > 0.05) else 1.0
        self.draft_size = sampled_size
        candidate = replace(
            self.draft_target,
            size=sampled_size,
            font_name=source.font_name,
            font_override=font_override,
            color=source.color,
            flags=source.flags,
            opacity=safe_opacity,
            letter_spacing=source.letter_spacing,
        )
        # 若已有草稿文字且物理字体文件不含草稿字符，立即回退为 None 让引擎自动匹配系统字体
        if self.draft_text.strip() and candidate.font_override is not None:
            try:
                edit_font(self.doc[self.page_no], candidate, self.draft_text)
            except Exception:
                candidate = replace(candidate, font_override=None)
                warn_msg = "（原字体缺少当前输入字符，已自动回退系统字体）"
        self.draft_target = candidate
        self.set_mode("select")
        self._refresh_all()
        self.status_label.setText(f"已吸取格式：{sampled_size:.1f} pt{warn_msg}")

    def _on_draft_changed(self, text: str, size: float, font_override, color: tuple, align: str = "left"):
        self.draft_text = text
        self.draft_size = size
        self.draft_align = align if align in ("left", "center", "right") else "left"
        if self.draft_target is not None:
            updated = replace(self.draft_target, font_override=font_override, color=color)
            self.draft_target = _with_align(updated, self.draft_align)
        self._refresh_all(sync_inspector=False)

    def _on_draft_moved(self, dx: float, dy: float):
        if self.draft_target is None:
            return
        delta = pdf.Point(dx, dy)
        new_origin = self.draft_target.origin + delta
        new_box = self.draft_target.box + (dx, dy, dx, dy)
        new_place = (
            self.draft_target.placement + (dx, dy, dx, dy)
            if self.draft_target.placement is not None
            else None
        )
        self.draft_target = replace(
            self.draft_target,
            origin=new_origin,
            box=new_box,
            placement=new_place,
        )
        self._refresh_all(sync_inspector=False)

    def _prepare_draft_pair(self):
        if self.draft_target is None or not self.draft_text.strip():
            return None
        safe_opacity = (
            self.draft_target.opacity
            if (self.draft_target.opacity is not None and self.draft_target.opacity > 0.05)
            else 1.0
        )
        font_override = self.draft_target.font_override
        if font_override is not None and not Path(font_override).is_file():
            font_override = None
        target = replace(
            self.draft_target,
            size=self.draft_size,
            opacity=safe_opacity,
            font_override=font_override,
        )
        target = _with_align(target, self.draft_align)
        try:
            match = edit_font(self.doc[self.page_no], target, self.draft_text)
        except Exception as exc:
            if target.font_override is not None:
                target = replace(target, font_override=None)
                try:
                    match = edit_font(self.doc[self.page_no], target, self.draft_text)
                    self.status_label.setText("所选字体缺少部分字符，已自动回退系统字体。")
                except Exception as exc2:
                    self.status_label.setText(f"草稿字体匹配失败：{exc2}")
                    return None
            else:
                self.status_label.setText(f"草稿字体匹配失败：{exc}")
                return None

        lines = self.draft_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        max_w = max((match.font.text_length(line, fontsize=self.draft_size) for line in lines), default=1.0)
        lines_cnt = max(1, len(lines))
        axis = pdf.Point(*target.direction)
        cross = pdf.Point(-axis.y, axis.x)
        if not target.placement:
            top = target.origin - cross * self.draft_size
            bottom = target.origin + cross * (self.draft_size * (0.28 + max(0, lines_cnt - 1) * 1.28))
            target.quad = pdf.Quad(top, top + axis * max(1.0, max_w), bottom, bottom + axis * max(1.0, max_w))
            target.box = target.quad.rect
        else:
            target.box = target.placement
        return target, self.draft_text

    def _commit_draft(self):
        self.inspector.flush_pending()
        if self.draft_target is None:
            return False
        if not self.draft_text.strip():
            self.status_label.setText("请先在右侧输入要放置的文字内容。")
            return False
        pair = self._prepare_draft_pair()
        if not pair:
            return False
        idx = min(self.edits.get(self.page_no, {}), default=0)
        idx = min(idx, 0) - 1
        saved_draft_target = self.draft_target
        saved_draft_text = self.draft_text
        saved_draft_align = self.draft_align
        self.draft_target = None
        self.draft_text = ""
        self.draft_align = "left"
        if self.commit_text_changes([(self.page_no, idx, *pair)]):
            self.selected_index = idx
            self._refresh_all()
            self.status_label.setText("新文字已放置。")
            return True
        else:
            self.draft_target = saved_draft_target
            self.draft_text = saved_draft_text
            self.draft_align = saved_draft_align
            self._refresh_all()
            return False

    def _cancel_draft(self):
        self.inspector.cancel_pending()
        self.draft_target = None
        self.draft_text = ""
        self.draft_align = "left"
        self.set_mode("select")
        self._refresh_all()

    # -------------------- 工程标注 / 贴图 / 涂抹 --------------------
    def _on_dimension_clicked(self, idx: int, target: TextTarget, previous: str):
        plain = previous.strip()
        new_val, ok = QInputDialog.getText(
            self,
            "修改工程标注",
            f"修改标注数值或公差（保留原角度、颜色与尺寸线）\n原字体：{target.font_name} · {target.size:.1f} pt",
            text=plain,
        )
        if not ok or new_val == plain:
            return
        if new_val:
            prefix = previous[: len(previous) - len(previous.lstrip())]
            suffix = previous[len(previous.rstrip()) :]
            new_val = prefix + new_val.strip() + suffix
        self.commit_text_changes([(self.page_no, idx, target, new_val)])

    def _on_replace_image(self, pt: pdf.Point):
        matches = [(xref, frame) for xref, frame in image_frames(self.doc[self.page_no]) if pt in frame]
        if not matches:
            self.status_label.setText("此处没有可替换的独立图片对象。")
            return
        xref, frame = min(matches, key=lambda m: m[1].get_area())
        img_path, _ = QFileDialog.getOpenFileName(
            self, "选择替换图片", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)"
        )
        if not img_path:
            return
        before = self._snapshot()
        try:
            self.image_edits[xref] = build_image_stream(img_path, frame)
            self._refresh_all()
        except Exception as exc:
            self._restore_snapshot(before)
            QMessageBox.critical(self, "无法替换图片", str(exc))
            return
        self._push_history(before)
        self.set_mode("select")
        self.status_label.setText("已替换图片。")

    def _on_insert_image(self, rect: pdf.Rect):
        img_path, _ = QFileDialog.getOpenFileName(
            self, "选择要插入的图片或透明签名", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if not img_path:
            return
        before = self._snapshot()
        try:
            stream = build_image_stream(img_path)
            self.inserted_images.setdefault(self.page_no, []).append(InsertedImage(rect=rect, stream=stream))
            self._refresh_all()
        except Exception as exc:
            self._restore_snapshot(before)
            QMessageBox.critical(self, "无法插入图片", str(exc))
            return
        self._push_history(before)
        self.set_mode("select")
        self.status_label.setText("已插入图片/签名。")

    def _on_mask_dragged(self, rect: pdf.Rect):
        before = self._snapshot()
        color = sample_background_color(self.doc[self.page_no], rect)
        self.masks.setdefault(self.page_no, []).append(CoverMask(rect=rect, color=color))
        self._push_history(before)
        self._refresh_all()
        self.status_label.setText("已按周围底色涂抹遮挡选中区域。")

    # -------------------- 异步 OCR --------------------
    def run_ocr(self, all_pages: bool = False):
        if not self.doc:
            return
        if self.ocr_worker and self.ocr_worker.isRunning():
            QMessageBox.information(self, "提示", "后台正在进行文字识别，请稍候。")
            return
        pages = list(range(self.doc.page_count)) if all_pages else [self.page_no]
        langs = {"简体中文": "zh-Hans-CN", "英语": "en-US", "繁體中文": "zh-Hant-HK"}
        lang_tag = langs[self.ocr_lang_value]

        # 将当前工作副本写入临时文件供后台线程只读读取
        tmp_path = USER_DATA_DIR / "_ocr_temp.pdf"
        self.doc.save(tmp_path)

        self.progress_bar.setRange(0, len(pages))
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.btn_ocr.setEnabled(False)

        self.ocr_worker = OcrWorker(str(tmp_path), pages, lang_tag, self)
        self.ocr_worker.progress.connect(self._on_ocr_progress)
        self.ocr_worker.page_done.connect(self._on_ocr_page_done)
        self.ocr_worker.finished_all.connect(lambda n: self._on_ocr_done(n, tmp_path))
        self.ocr_worker.failed.connect(lambda err: self._on_ocr_failed(err, tmp_path))
        self.ocr_worker.start()

    def _on_ocr_progress(self, cur: int, total: int, msg: str):
        self.progress_bar.setValue(cur)
        self.status_label.setText(msg)

    def _on_ocr_page_done(self, page_no: int, recognized: list[TextTarget]):
        targets = self._current_targets(page_no)
        if not any(t.scanned for t in targets):
            targets.extend(
                t for t in recognized
                if not any((t.box & n.box).get_area() > n.box.get_area() * 0.55 for n in targets if not n.scanned)
            )
        if page_no == self.page_no:
            self._refresh_all()

    def _on_ocr_done(self, count: int, tmp_path: Path):
        tmp_path.unlink(missing_ok=True)
        self.progress_bar.hide()
        self.btn_ocr.setEnabled(True)
        self._refresh_all()
        self.status_label.setText(f"OCR 识别完成（共处理 {count} 页），单击文字即可直接修改。")

    def _on_ocr_failed(self, err: str, tmp_path: Path):
        tmp_path.unlink(missing_ok=True)
        self.progress_bar.hide()
        self.btn_ocr.setEnabled(True)
        self.status_label.setText("OCR 识别未完成。")
        QMessageBox.critical(self, "OCR 识别失败", err)

    # -------------------- 页面管理（旋转/删页/调序/合并/拆分） --------------------
    def _bake_before_structural_change(self):
        self.inspector.flush_pending()
        if self.edits or self.image_edits or self.masks or self.inserted_images:
            bake_to_doc(self.doc, self.edits, self.image_edits, self.masks, self.inserted_images)
            self.edits.clear()
            self.image_edits.clear()
            self.masks.clear()
            self.inserted_images.clear()
        self.targets.clear()

    def rotate_page(self, page_no: int, delta: int):
        if not self.doc:
            return
        before = self._snapshot(include_doc=True)
        self._bake_before_structural_change()
        p = self.doc[page_no]
        p.set_rotation((p.rotation + delta) % 360)
        self._push_history(before)
        self.thumb_panel.refresh_page(self.doc, page_no)
        self._reset_search_dialog()
        self._refresh_all()
        self.status_label.setText(f"已旋转第 {page_no + 1} 页。")

    def move_page(self, page_no: int, step: int):
        if not self.doc:
            return
        dst = page_no + step
        if not (0 <= dst < self.doc.page_count):
            return
        before = self._snapshot(include_doc=True)
        self._bake_before_structural_change()
        order = list(range(self.doc.page_count))
        order[page_no], order[dst] = order[dst], order[page_no]
        self.doc.select(order)
        self.page_no = dst
        self._push_history(before)
        self.thumb_panel.load_document(self.doc, self.page_no)
        self._reset_search_dialog()
        self._refresh_all()
        self.status_label.setText(f"已调整页序至第 {dst + 1} 页。")

    def delete_page(self, page_no: int):
        if not self.doc or self.doc.page_count <= 1:
            return
        if QMessageBox.question(self, "确认删除", f"确定删除第 {page_no + 1} 页吗？") != QMessageBox.StandardButton.Yes:
            return
        before = self._snapshot(include_doc=True)
        self._bake_before_structural_change()
        self.doc.delete_page(page_no)
        self.page_no = min(self.page_no, self.doc.page_count - 1)
        self._push_history(before)
        self.thumb_panel.load_document(self.doc, self.page_no)
        self._reset_search_dialog()
        self._refresh_all()
        self.status_label.setText("已删除指定页面。")

    def merge_pdf(self, after_page: int | None = None):
        if not self.doc:
            return
        other_path, _ = QFileDialog.getOpenFileName(self, "选择要合并插入的 PDF", "", "PDF 文件 (*.pdf)")
        if not other_path:
            return
        before = self._snapshot(include_doc=True)
        try:
            self._bake_before_structural_change()
            with pdf.open(other_path) as other:
                if after_page is not None and 0 <= after_page < self.doc.page_count:
                    self.doc.insert_pdf(other, start_at=after_page + 1)
                else:
                    self.doc.insert_pdf(other)
        except Exception as exc:
            self._restore_snapshot(before)
            QMessageBox.critical(self, "合并失败", str(exc))
            return
        self._push_history(before)
        self.thumb_panel.load_document(self.doc, self.page_no)
        self._reset_search_dialog()
        self._refresh_all()
        pos_desc = f"第 {after_page + 1} 页之后" if after_page is not None else "文档末尾"
        self.status_label.setText(f"已在{pos_desc}合并 {Path(other_path).name}。")

    def split_page(self, page_no: int):
        if not self.doc or not self.source_path:
            return
        default = str(self.source_path.with_name(f"{self.source_path.stem}_第{page_no + 1}页.pdf"))
        dst, _ = QFileDialog.getSaveFileName(self, "单独导出此页为 PDF", default, "PDF 文件 (*.pdf)")
        if not dst:
            return
        try:
            split_export_pages(
                self.doc, [page_no], Path(dst), self.edits, self.image_edits, self.masks, self.inserted_images
            )
            self.status_label.setText(f"已导出第 {page_no + 1} 页至 {Path(dst).name}。")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    # -------------------- 导出 / 转换 / 查找 / 视图控制 --------------------
    def export_single_image(self, page_no: int):
        self.export_images(target_page=page_no)

    def export_images(self, target_page: int | None = None):
        if not self.doc or not self.source_path:
            return
        pno = self.page_no if target_page is None else target_page
        dlg = ExportImagesDialog(pno, self.doc.page_count, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择图片导出目录", str(self.source_path.parent))
        if not out_dir:
            return
        scope = dlg.scope_combo.currentData()
        pages = [pno] if scope == "current" else list(range(self.doc.page_count))
        fmt = dlg.fmt_combo.currentData()
        dpi = dlg.dpi_combo.currentData()
        try:
            files = export_pages_as_images(
                self.doc, pages, Path(out_dir), self.source_path.stem, dpi, fmt,
                self.edits, self.image_edits, self.masks, self.inserted_images,
            )
            self.status_label.setText(f"已导出 {len(files)} 张高清图片。")
            QMessageBox.information(self, "导出完成", f"成功导出 {len(files)} 张图片到：\n{out_dir}")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def copy_page_text(self):
        if not self.doc:
            return
        text = extract_page_text(self.doc, self.page_no, self.edits)
        QApplication.clipboard().setText(text)
        self.status_label.setText("已复制本页纯文本到剪贴板。")

    def export_page_txt(self):
        if not self.doc or not self.source_path:
            return
        default = str(self.source_path.with_name(f"{self.source_path.stem}_第{self.page_no + 1}页.txt"))
        dst, _ = QFileDialog.getSaveFileName(self, "导出本页文本", default, "文本文件 (*.txt)")
        if not dst:
            return
        text = extract_page_text(self.doc, self.page_no, self.edits)
        Path(dst).write_text(text, encoding="utf-8")
        self.status_label.setText(f"已导出文本：{Path(dst).name}")

    def show_convert(self):
        dlg = ConvertDialog(current_pdf=self.source_path, parent=self)
        dlg.exec()
        if dlg.last_output and dlg.last_output.suffix.lower() == ".pdf" and dlg.last_output.is_file():
            if QMessageBox.question(self, "打开转换结果", f"已生成 {dlg.last_output.name}，是否立即打开编辑？") == QMessageBox.StandardButton.Yes:
                self.open_file(dlg.last_output)

    def _reset_search_dialog(self):
        if self.search_dialog is not None:
            self.search_dialog.reset_results()

    def clear_search_highlight(self):
        if self.canvas_view.paper.search_highlight is not None:
            self.canvas_view.paper.search_highlight = None
            self.canvas_view.paper.update()

    def show_search(self):
        if not self.doc:
            return
        if self.search_dialog is None:
            self.search_dialog = SearchDialog(self, self)
        self.search_dialog.show()
        self.search_dialog.raise_()
        self.search_dialog.activateWindow()
        self.search_dialog.query_edit.setFocus()
        self.search_dialog.query_edit.selectAll()

    def find_text(self, pattern):
        if not self.doc:
            return
        for pno in range(self.doc.page_count):
            for idx, target, text in self._text_items(pno):
                if target.deleted:
                    continue
                cnt = sum(1 for _ in pattern.finditer(text))
                if cnt:
                    yield pno, idx, target, text, cnt

    def show_search_hit(self, page_no: int, target: TextTarget):
        if not self.doc or not (0 <= page_no < self.doc.page_count):
            return
        if page_no != self.page_no:
            self.go_to_page(page_no)
        dx, dy = target.offset
        hl = target.box + (dx, dy, dx, dy)
        self.canvas_view.paper.search_highlight = hl
        self.canvas_view.paper.update()
        self.canvas_view.scroll_to_page_point((hl.tl + hl.br) / 2)

    def go_to_page(self, page_no: int):
        if not self.doc or not (0 <= page_no < self.doc.page_count):
            return
        self.inspector.flush_pending()
        self.page_no = page_no
        self.selected_index = None
        self.draft_target = None
        self.draft_text = ""
        self.draft_align = "left"
        self.canvas_view.paper.search_highlight = None
        self._refresh_all()

    def _on_bookmark(self, page_no: int, dest: dict):
        self.go_to_page(page_no)
        pt = dest.get("to")
        if isinstance(pt, pdf.Point):
            self.canvas_view.scroll_to_page_point(pt)

    def navigate(self, step: int):
        if self.doc and 0 <= self.page_no + step < self.doc.page_count:
            self.go_to_page(self.page_no + step)

    def change_zoom(self, factor: float):
        if not self.doc:
            return
        self.canvas_view.paper.zoom = min(8.0, max(0.35, self.canvas_view.paper.zoom * factor))
        self._refresh_all()

    def fit_page(self):
        if not self.doc:
            return
        self.canvas_view.paper.zoom = 1.0
        self._refresh_all()

    def toggle_compare(self):
        self._refresh_all()

    def toggle_left_panel(self):
        self.thumb_panel.setVisible(not self.thumb_panel.isVisible())

    def toggle_right_panel(self):
        self.inspector.setVisible(not self.inspector.isVisible())

    def closeEvent(self, event):
        if self.dirty:
            ans = QMessageBox.question(self, "未保存修改", "当前文档尚有未保存的修改，确定退出吗？")
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self.ocr_worker and self.ocr_worker.isRunning():
            self.ocr_worker.cancel()
            self.ocr_worker.wait(1500)
        if self.doc:
            self.doc.close()
        event.accept()
