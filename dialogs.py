"""现代交互对话框：查找与替换、PDF ⇄ Word 双向格式转换、高清图片导出、工程标注修改。"""
import os
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from workers import ConvertWorker


class SearchDialog(QDialog):
    """非模态查找和替换窗口。"""

    def __init__(self, editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.hits = []
        self.setWindowTitle("查找与替换")
        self.resize(620, 420)
        self.setMinimumSize(480, 320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        row1 = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("输入要查找的文字…")
        self.query_edit.returnPressed.connect(self.refresh)
        btn_find = QPushButton("查找")
        btn_find.setObjectName("PrimaryBtn")
        btn_find.clicked.connect(self.refresh)
        row1.addWidget(self.query_edit, 1)
        row1.addWidget(btn_find)
        form.addRow("查找文字", row1)

        row2 = QHBoxLayout()
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("输入替换后的新文字…")
        self.case_check = QCheckBox("区分大小写")
        row2.addWidget(self.replace_edit, 1)
        row2.addWidget(self.case_check)
        form.addRow("替换为", row2)
        layout.addLayout(form)

        self.feedback = QLabel("输入关键词后点击“查找”或按回车。")
        self.feedback.setObjectName("MutedLabel")
        layout.addWidget(self.feedback)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["页码", "匹配内容"])
        self.tree.setColumnWidth(0, 68)
        self.tree.itemDoubleClicked.connect(lambda *_: self.locate())
        self.tree.itemClicked.connect(lambda *_: self.locate())
        layout.addWidget(self.tree, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_loc = QPushButton("定位高亮")
        btn_loc.setObjectName("SoftBtn")
        btn_loc.clicked.connect(self.locate)
        btn_one = QPushButton("替换选中项")
        btn_one.setObjectName("SoftBtn")
        btn_one.clicked.connect(lambda: self.apply(False))
        btn_all = QPushButton("全部替换")
        btn_all.setObjectName("PrimaryBtn")
        btn_all.clicked.connect(lambda: self.apply(True))
        btns.addWidget(btn_loc)
        btns.addWidget(btn_one)
        btns.addWidget(btn_all)
        layout.addLayout(btns)
        self.query_edit.setFocus()

    def _pattern(self):
        q = self.query_edit.text()
        if not q.strip():
            return None
        literal = r"\s+".join(re.escape(piece) for piece in re.split(r"\s+", q))
        return re.compile(literal, 0 if self.case_check.isChecked() else re.IGNORECASE)

    def reset_results(self):
        self.tree.clear()
        self.hits = []
        self.feedback.setText("文档已更新，请重新点击“查找”。")
        if hasattr(self.editor, "clear_search_highlight"):
            self.editor.clear_search_highlight()

    def refresh(self):
        pat = self._pattern()
        self.tree.clear()
        self.hits = list(self.editor.find_text(pat)) if pat else []
        for idx, (page_no, _, _, text, _) in enumerate(self.hits):
            item = QTreeWidgetItem([f"第 {page_no + 1} 页", text])
            item.setData(0, Qt.ItemDataRole.UserRole, idx)
            self.tree.addTopLevelItem(item)
        total_matches = sum(h[-1] for h in self.hits)
        self.feedback.setText(f"共找到 {total_matches} 处匹配（{len(self.hits)} 个文字对象）")
        if self.tree.topLevelItemCount() > 0:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
            self.locate()
        elif hasattr(self.editor, "clear_search_highlight"):
            self.editor.clear_search_highlight()

    def locate(self):
        item = self.tree.currentItem()
        if not item:
            return
        idx = item.data(0, Qt.ItemDataRole.UserRole)
        if idx is not None and 0 <= idx < len(self.hits):
            page_no, _, target, _, _ = self.hits[idx]
            self.editor.show_search_hit(page_no, target)

    def apply(self, all_hits: bool):
        pat = self._pattern()
        if not pat:
            return
        latest = list(self.editor.find_text(pat))
        if all_hits:
            hits = latest
            count = sum(h[-1] for h in hits)
            if not count:
                return
            if QMessageBox.question(self, "确认全部替换", f"确定要替换全部 {count} 处匹配文字吗？") != QMessageBox.StandardButton.Yes:
                return
        else:
            item = self.tree.currentItem()
            if not item:
                return
            idx = item.data(0, Qt.ItemDataRole.UserRole)
            if idx is None or not (0 <= idx < len(self.hits)):
                self.refresh()
                return
            key = self.hits[idx][:2]
            hits = [h for h in latest if h[:2] == key]

        rep = self.replace_edit.text()
        changes = [
            (page_no, index, target, pat.sub(lambda _: rep, text, count=0 if all_hits else 1))
            for page_no, index, target, text, _ in hits
        ]
        if changes and self.editor.commit_text_changes(changes):
            self.editor.show_search_hit(changes[0][0], changes[0][2])
        self.refresh()

    def reject(self):
        if hasattr(self.editor, "clear_search_highlight"):
            self.editor.clear_search_highlight()
        super().reject()

    def closeEvent(self, event):
        if hasattr(self.editor, "clear_search_highlight"):
            self.editor.clear_search_highlight()
        super().closeEvent(event)


class ConvertDialog(QDialog):
    """PDF ⇄ Word (DOCX) 双向转换弹窗。"""

    open_pdf_requested = None

    def __init__(self, current_pdf: Path | None = None, preset_src: Path | None = None, parent=None):
        super().__init__(parent)
        self.current_pdf = current_pdf
        self.worker: ConvertWorker | None = None
        self.last_output: Path | None = None
        self.setWindowTitle("PDF ⇄ Word 双向格式转换")
        self.resize(540, 320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        desc = QLabel("支持 PDF 转为可编辑 Word 文档，以及 Word 高保真导出为 PDF（保留书签）。")
        desc.setObjectName("MutedLabel")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        mode_row = QHBoxLayout()
        self.rb_p2w = QRadioButton("PDF 转为 Word (.docx)")
        self.rb_w2p = QRadioButton("Word (.docx/.doc) 转为 PDF")
        mode_row.addWidget(self.rb_p2w)
        mode_row.addWidget(self.rb_w2p)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        form = QFormLayout()
        form.setSpacing(8)
        src_row = QHBoxLayout()
        self.src_edit = QLineEdit()
        btn_src = QPushButton("选择文件…")
        btn_src.setObjectName("SoftBtn")
        btn_src.clicked.connect(self._browse_src)
        src_row.addWidget(self.src_edit, 1)
        src_row.addWidget(btn_src)
        form.addRow("源文件", src_row)

        dst_row = QHBoxLayout()
        self.dst_edit = QLineEdit()
        btn_dst = QPushButton("另存路径…")
        btn_dst.setObjectName("SoftBtn")
        btn_dst.clicked.connect(self._browse_dst)
        dst_row.addWidget(self.dst_edit, 1)
        dst_row.addWidget(btn_dst)
        form.addRow("输出文件", dst_row)
        layout.addLayout(form)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.status_label = QLabel("请选择要转换的文件。")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        btns = QHBoxLayout()
        self.open_folder_btn = QPushButton("打开所在文件夹")
        self.open_folder_btn.setObjectName("SoftBtn")
        self.open_folder_btn.hide()
        self.open_folder_btn.clicked.connect(self._open_folder)
        btns.addWidget(self.open_folder_btn)
        btns.addStretch(1)

        self.close_btn = QPushButton("关闭")
        self.close_btn.setObjectName("SoftBtn")
        self.close_btn.clicked.connect(self.reject)
        self.start_btn = QPushButton("开始转换")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.clicked.connect(self._start)
        btns.addWidget(self.close_btn)
        btns.addWidget(self.start_btn)
        layout.addLayout(btns)

        self.rb_p2w.toggled.connect(self._on_mode_changed)
        if preset_src and preset_src.suffix.lower() in (".docx", ".doc"):
            self.rb_w2p.setChecked(True)
            self._set_src(preset_src)
        elif current_pdf:
            self.rb_p2w.setChecked(True)
            self._set_src(current_pdf)
        else:
            self.rb_p2w.setChecked(True)

    def _on_mode_changed(self):
        src = Path(self.src_edit.text().strip()) if self.src_edit.text().strip() else None
        if src:
            self._suggest_dst(src)

    def _set_src(self, path: Path):
        self.src_edit.setText(str(path))
        self._suggest_dst(path)

    def _suggest_dst(self, src: Path):
        ext = ".docx" if self.rb_p2w.isChecked() else ".pdf"
        self.dst_edit.setText(str(src.with_suffix(ext)))

    def _browse_src(self):
        flt = "PDF 文件 (*.pdf)" if self.rb_p2w.isChecked() else "Word 文档 (*.docx *.doc)"
        start = str(self.current_pdf.parent) if self.current_pdf else ""
        path, _ = QFileDialog.getOpenFileName(self, "选择源文件", start, flt)
        if path:
            self._set_src(Path(path))

    def _browse_dst(self):
        flt = "Word 文档 (*.docx)" if self.rb_p2w.isChecked() else "PDF 文件 (*.pdf)"
        path, _ = QFileDialog.getSaveFileName(self, "输出文件位置", self.dst_edit.text(), flt)
        if path:
            self.dst_edit.setText(path)

    def _start(self):
        src = Path(self.src_edit.text().strip())
        dst = Path(self.dst_edit.text().strip())
        if not src.is_file():
            QMessageBox.warning(self, "提示", "请先选择有效的源文件。")
            return
        if not str(dst):
            QMessageBox.warning(self, "提示", "请指定输出文件路径。")
            return
        mode = "pdf_to_docx" if self.rb_p2w.isChecked() else "docx_to_pdf"
        self.start_btn.setEnabled(False)
        self.close_btn.setEnabled(False)
        self.open_folder_btn.hide()
        self.progress.show()
        self.worker = ConvertWorker(mode, str(src), str(dst), self)
        self.worker.progress.connect(self.status_label.setText)
        self.worker.succeeded.connect(self._on_ok)
        self.worker.failed.connect(self._on_err)
        self.worker.start()

    def _on_ok(self, out_path: str):
        self.last_output = Path(out_path)
        self.progress.hide()
        self.start_btn.setEnabled(True)
        self.close_btn.setEnabled(True)
        self.open_folder_btn.show()
        self.status_label.setText(f"转换完成：{self.last_output.name}")

    def _on_err(self, msg: str):
        self.progress.hide()
        self.start_btn.setEnabled(True)
        self.close_btn.setEnabled(True)
        self.status_label.setText(msg)
        QMessageBox.critical(self, "转换失败", msg)

    def _open_folder(self):
        if self.last_output and self.last_output.exists():
            os.startfile(str(self.last_output.parent))

    def _is_running(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def reject(self):
        if self._is_running():
            QMessageBox.information(self, "正在转换", "格式转换正在进行中，请等待完成后再关闭窗口。")
            return
        super().reject()

    def closeEvent(self, event):
        if self._is_running():
            QMessageBox.information(self, "正在转换", "格式转换正在进行中，请等待完成后再关闭窗口。")
            event.ignore()
            return
        super().closeEvent(event)


class ExportImagesDialog(QDialog):
    """导出高清图片对话框。"""

    def __init__(self, current_page: int, total_pages: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出为高清图片")
        self.resize(360, 200)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        form = QFormLayout()
        self.scope_combo = QComboBox()
        self.scope_combo.addItem(f"仅导出当前页（第 {current_page + 1} 页）", "current")
        self.scope_combo.addItem(f"导出全部页面（共 {total_pages} 页）", "all")
        form.addRow("导出范围", self.scope_combo)

        self.fmt_combo = QComboBox()
        self.fmt_combo.addItem("PNG 无损高清", "png")
        self.fmt_combo.addItem("JPG 通用压缩", "jpg")
        form.addRow("图片格式", self.fmt_combo)

        self.dpi_combo = QComboBox()
        self.dpi_combo.addItem("150 DPI（清晰够用）", 150)
        self.dpi_combo.addItem("200 DPI（推荐打印/汇报）", 200)
        self.dpi_combo.addItem("300 DPI（超清印刷级）", 300)
        self.dpi_combo.setCurrentIndex(1)
        form.addRow("分辨率", self.dpi_combo)
        layout.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("SoftBtn")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("选择目录并导出")
        ok.setObjectName("PrimaryBtn")
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        layout.addLayout(btns)
