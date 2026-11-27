"""右侧实时属性检视面板：所见即所得修改文字、字体、字号、颜色、字距、位置与草稿放置。"""
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from font_match import friendly_font_catalog
from pdf_engine import FONT_DIR, TextTarget
from theme import get_palette, svg_icon


class InspectorPanel(QFrame):
    """右侧实时属性面板。"""

    # index, new_text, font_path, size_ratio, letter_spacing, offset, color, opacity
    edit_applied = Signal(int, str, object, float, float, tuple, tuple, float)
    delete_requested = Signal(int)
    restore_requested = Signal(int)
    # text, size, font_path, color, align
    draft_changed = Signal(str, float, object, tuple, str)
    draft_commit = Signal()
    draft_cancel = Signal()
    draft_sample = Signal()
    draft_relocate = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("InspectorPanel")
        self.setFixedWidth(286)
        self.dark = False
        self._current_index: int | None = None
        self._current_target: TextTarget | None = None
        self._current_color: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._draft_color: tuple[float, float, float] = (0.1, 0.14, 0.2)
        self._draft_align: str = "left"
        self._suppress = False
        self._fonts = friendly_font_catalog(FONT_DIR)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self._emit_edit)

        self._draft_debounce = QTimer(self)
        self._draft_debounce.setSingleShot(True)
        self._draft_debounce.setInterval(120)
        self._draft_debounce.timeout.connect(self._emit_draft)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self.header_label = QLabel("属性检视")
        self.header_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(self.header_label)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("InspectorScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        self.scroll.setWidget(self.stack)
        layout.addWidget(self.scroll, 1)

        self.stack.addWidget(self._build_idle_page())
        self.stack.addWidget(self._build_edit_page())
        self.stack.addWidget(self._build_draft_page())

    def _build_idle_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 6, 0, 0)
        v.setSpacing(12)

        card = QFrame()
        card.setObjectName("SubCard")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(12, 12, 12, 12)
        cv.setSpacing(6)
        t1 = QLabel("快速上手")
        t1.setStyleSheet("font-weight: bold;")
        cv.addWidget(t1)
        tips = QLabel(
            "• 单击页面文字即可在此处实时修改\n"
            "• 直接拖拽文字可对齐附近行/列（自动磁吸参考线）\n"
            "• 方向键微调 1pt（Shift+方向键 5pt）\n"
            "• Ctrl + 滚轮缩放，按住空格拖动画布\n"
            "• 按 Delete 键一键删除选中文字"
        )
        tips.setObjectName("MutedLabel")
        tips.setWordWrap(True)
        cv.addWidget(tips)
        v.addWidget(card)

        self.page_summary = QLabel("请打开 PDF 文档开始编辑。")
        self.page_summary.setObjectName("MutedLabel")
        self.page_summary.setWordWrap(True)
        v.addWidget(self.page_summary)
        v.addStretch(1)
        return page

    def _build_edit_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(10)

        self.target_meta = QLabel("")
        self.target_meta.setObjectName("MutedLabel")
        self.target_meta.setWordWrap(True)
        v.addWidget(self.target_meta)

        lbl_txt = QLabel("文字内容（支持回车换行）")
        lbl_txt.setObjectName("SectionTitle")
        v.addWidget(lbl_txt)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setMaximumHeight(92)
        self.text_edit.textChanged.connect(self._schedule_emit)
        v.addWidget(self.text_edit)

        lbl_font = QLabel("字体")
        lbl_font.setObjectName("SectionTitle")
        v.addWidget(lbl_font)
        self.font_combo = QComboBox()
        self.font_combo.addItem("自动匹配原字体", None)
        for label, path in self._fonts:
            self.font_combo.addItem(label, path)
        self.font_combo.currentIndexChanged.connect(self._emit_now)
        v.addWidget(self.font_combo)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)

        lbl_size = QLabel("字号 (pt)")
        lbl_size.setObjectName("SectionTitle")
        grid.addWidget(lbl_size, 0, 0)
        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(1.0, 500.0)
        self.size_spin.setDecimals(1)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.valueChanged.connect(self._schedule_emit)
        grid.addWidget(self.size_spin, 1, 0)

        lbl_color = QLabel("文字颜色")
        lbl_color.setObjectName("SectionTitle")
        grid.addWidget(lbl_color, 0, 1)
        self.color_btn = QPushButton("选择颜色")
        self.color_btn.setObjectName("SoftBtn")
        self.color_btn.clicked.connect(self._pick_color)
        grid.addWidget(self.color_btn, 1, 1)

        lbl_sp = QLabel("字距 (pt)")
        lbl_sp.setObjectName("SectionTitle")
        grid.addWidget(lbl_sp, 2, 0)
        self.spacing_spin = QDoubleSpinBox()
        self.spacing_spin.setRange(-20.0, 50.0)
        self.spacing_spin.setDecimals(1)
        self.spacing_spin.setSingleStep(0.5)
        self.spacing_spin.valueChanged.connect(self._schedule_emit)
        grid.addWidget(self.spacing_spin, 3, 0)

        lbl_op = QLabel("不透明度")
        lbl_op.setObjectName("SectionTitle")
        grid.addWidget(lbl_op, 2, 1)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(10, 100)
        self.opacity_slider.valueChanged.connect(self._schedule_emit)
        grid.addWidget(self.opacity_slider, 3, 1)

        lbl_x = QLabel("右移 (pt)")
        lbl_x.setObjectName("SectionTitle")
        grid.addWidget(lbl_x, 4, 0)
        self.x_spin = QDoubleSpinBox()
        self.x_spin.setRange(-1000.0, 1000.0)
        self.x_spin.setDecimals(1)
        self.x_spin.valueChanged.connect(self._schedule_emit)
        grid.addWidget(self.x_spin, 5, 0)

        lbl_y = QLabel("下移 (pt)")
        lbl_y.setObjectName("SectionTitle")
        grid.addWidget(lbl_y, 4, 1)
        self.y_spin = QDoubleSpinBox()
        self.y_spin.setRange(-1000.0, 1000.0)
        self.y_spin.setDecimals(1)
        self.y_spin.valueChanged.connect(self._schedule_emit)
        grid.addWidget(self.y_spin, 5, 1)

        v.addLayout(grid)

        row_btns = QHBoxLayout()
        self.restore_btn = QPushButton("恢复原样")
        self.restore_btn.setObjectName("SoftBtn")
        self.restore_btn.clicked.connect(
            lambda: self.restore_requested.emit(self._current_index) if self._current_index is not None else None
        )
        self.delete_btn = QPushButton("删除文字")
        self.delete_btn.setObjectName("DangerBtn")
        self.delete_btn.clicked.connect(
            lambda: self.delete_requested.emit(self._current_index) if self._current_index is not None else None
        )
        row_btns.addWidget(self.restore_btn)
        row_btns.addWidget(self.delete_btn)
        v.addLayout(row_btns)
        v.addStretch(1)
        return page

    def _build_draft_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(10)

        info = QLabel("正在添加新文字（直接在画布拖动可自动对齐）")
        info.setObjectName("MutedLabel")
        info.setWordWrap(True)
        v.addWidget(info)

        lbl = QLabel("新文字内容（支持多行）")
        lbl.setObjectName("SectionTitle")
        v.addWidget(lbl)
        self.draft_text = QPlainTextEdit()
        self.draft_text.setMaximumHeight(92)
        self.draft_text.textChanged.connect(self._schedule_draft_emit)
        self.draft_text.installEventFilter(self)
        v.addWidget(self.draft_text)

        lbl_df = QLabel("字体")
        lbl_df.setObjectName("SectionTitle")
        v.addWidget(lbl_df)
        self.draft_font_combo = QComboBox()
        self.draft_font_combo.addItem("默认（微软雅黑）", None)
        for label, path in self._fonts:
            self.draft_font_combo.addItem(label, path)
        self.draft_font_combo.currentIndexChanged.connect(self._emit_draft_now)
        v.addWidget(self.draft_font_combo)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        lbl_s = QLabel("字号 (pt)")
        lbl_s.setObjectName("SectionTitle")
        grid.addWidget(lbl_s, 0, 0)
        self.draft_size = QDoubleSpinBox()
        self.draft_size.setRange(1.0, 250.0)
        self.draft_size.setValue(11.0)
        self.draft_size.setDecimals(1)
        self.draft_size.setSingleStep(0.5)
        self.draft_size.valueChanged.connect(self._schedule_draft_emit)
        grid.addWidget(self.draft_size, 1, 0)

        lbl_dc = QLabel("文字颜色")
        lbl_dc.setObjectName("SectionTitle")
        grid.addWidget(lbl_dc, 0, 1)
        self.draft_color_btn = QPushButton("#1A2433")
        self.draft_color_btn.setObjectName("SoftBtn")
        self.draft_color_btn.clicked.connect(self._pick_draft_color)
        grid.addWidget(self.draft_color_btn, 1, 1)
        v.addLayout(grid)

        lbl_align = QLabel("对齐方式")
        lbl_align.setObjectName("SectionTitle")
        v.addWidget(lbl_align)
        align_row = QHBoxLayout()
        align_row.setSpacing(6)
        self.align_group = QButtonGroup(self)
        self.align_group.setExclusive(True)
        self.align_buttons: dict[str, QPushButton] = {}
        for key, label in (("left", "左对齐"), ("center", "居中"), ("right", "右对齐")):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, a=key: self._set_draft_align(a))
            self.align_group.addButton(btn)
            self.align_buttons[key] = btn
            align_row.addWidget(btn)
        self.align_buttons["left"].setChecked(True)
        v.addLayout(align_row)

        row1 = QHBoxLayout()
        self.sample_btn = QPushButton("吸取页面格式")
        self.sample_btn.setObjectName("SoftBtn")
        self.sample_btn.clicked.connect(self.draft_sample.emit)
        self.relocate_btn = QPushButton("重新点选")
        self.relocate_btn.setObjectName("SoftBtn")
        self.relocate_btn.clicked.connect(self.draft_relocate.emit)
        row1.addWidget(self.sample_btn)
        row1.addWidget(self.relocate_btn)
        v.addLayout(row1)

        row2 = QHBoxLayout()
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("SoftBtn")
        cancel_btn.clicked.connect(self.draft_cancel.emit)
        ok_btn = QPushButton("放置文字")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.setToolTip("放置文字 (Ctrl+Enter)")
        ok_btn.clicked.connect(self._on_commit_clicked)
        row2.addWidget(cancel_btn)
        row2.addWidget(ok_btn)
        v.addLayout(row2)

        hint = QLabel("提示：画布上按住预览框可直接拖拽位置，靠近同行文字会自动吸附对齐（按住 Alt 自由移动，Ctrl+Enter 快速放置）。")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addStretch(1)
        return page

    def set_theme(self, dark: bool):
        self.dark = dark
        c = get_palette(dark)
        self.delete_btn.setIcon(svg_icon("delete", c["danger"], 15))
        self.sample_btn.setIcon(svg_icon("eyedropper", c["text_primary"], 15))
        self._refresh_color_btn(self.color_btn, self._current_color)
        self._refresh_color_btn(self.draft_color_btn, self._draft_color)

    def flush_pending(self):
        """立即冲刷尚未触发的防抖编辑/草稿定时器，避免切换目标或保存时丢字。"""
        if self._debounce.isActive():
            self._debounce.stop()
            self._emit_edit()
        if self._draft_debounce.isActive():
            self._draft_debounce.stop()
            self._emit_draft()

    def cancel_pending(self):
        """取消所有挂起的防抖定时器（用于撤销/重做/切换文档）。"""
        self._debounce.stop()
        self._draft_debounce.stop()

    def eventFilter(self, obj, event):
        if obj is self.draft_text and event.type() == QEvent.Type.KeyPress:
            if (
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            ):
                self._on_commit_clicked()
                return True
        return super().eventFilter(obj, event)

    def _on_commit_clicked(self):
        self.flush_pending()
        self.draft_commit.emit()

    def _set_draft_align(self, align: str):
        if align not in ("left", "center", "right"):
            align = "left"
        self._draft_align = align
        self._emit_draft_now()

    def set_idle(self, summary: str = ""):
        self.cancel_pending()
        self._current_index = None
        self._current_target = None
        if summary:
            self.page_summary.setText(summary)
        self.stack.setCurrentIndex(0)

    def show_target(self, index: int, target: TextTarget, text: str, focus_text: bool = False):
        self.cancel_pending()
        self._suppress = True
        self._current_index = index
        self._current_target = target
        self._current_color = tuple(target.color[:3]) if target.color else (0.0, 0.0, 0.0)

        kind = "扫描 OCR 文字" if target.scanned else ("新增文字" if target.added else f"原生字体：{target.font_name}")
        self.target_meta.setText(f"{kind} · 原字号 {target.size:.1f} pt")

        if self.text_edit.toPlainText() != text:
            self.text_edit.setPlainText(text)
        font_idx = 0
        if target.font_override:
            for i in range(1, self.font_combo.count()):
                if self.font_combo.itemData(i) == target.font_override:
                    font_idx = i
                    break
        if self.font_combo.currentIndex() != font_idx:
            self.font_combo.setCurrentIndex(font_idx)

        target_size = max(1.0, target.size * target.size_ratio)
        if abs(self.size_spin.value() - target_size) > 1e-3:
            self.size_spin.setValue(target_size)
        if abs(self.spacing_spin.value() - target.letter_spacing) > 1e-3:
            self.spacing_spin.setValue(target.letter_spacing)
        if abs(self.x_spin.value() - target.offset[0]) > 1e-3:
            self.x_spin.setValue(target.offset[0])
        if abs(self.y_spin.value() - target.offset[1]) > 1e-3:
            self.y_spin.setValue(target.offset[1])
        op_val = max(10, min(100, round(target.opacity * 100)))
        if self.opacity_slider.value() != op_val:
            self.opacity_slider.setValue(op_val)
        self._refresh_color_btn(self.color_btn, self._current_color)
        self.restore_btn.setEnabled(not target.added)
        self._suppress = False
        self.stack.setCurrentIndex(1)
        if focus_text:
            self.text_edit.setFocus()
            self.text_edit.selectAll()

    def show_draft(
        self,
        text: str,
        size: float,
        font_override: Path | None = None,
        color: tuple[float, float, float] = (0.1, 0.14, 0.2),
        align: str = "left",
        focus_text: bool = True,
    ):
        self.cancel_pending()
        self._suppress = True
        self._draft_color = tuple(color[:3])
        self._draft_align = align if align in ("left", "center", "right") else "left"
        if self.draft_text.toPlainText() != text:
            self.draft_text.setPlainText(text)
        if abs(self.draft_size.value() - size) > 1e-3:
            self.draft_size.setValue(size)
        font_idx = 0
        if font_override:
            for i in range(1, self.draft_font_combo.count()):
                if self.draft_font_combo.itemData(i) == font_override:
                    font_idx = i
                    break
        if self.draft_font_combo.currentIndex() != font_idx:
            self.draft_font_combo.setCurrentIndex(font_idx)
        if self._draft_align in self.align_buttons:
            self.align_buttons[self._draft_align].setChecked(True)
        self._refresh_color_btn(self.draft_color_btn, self._draft_color)
        self._suppress = False
        self.stack.setCurrentIndex(2)
        if focus_text:
            self.draft_text.setFocus()

    def _refresh_color_btn(self, btn: QPushButton, rgb: tuple[float, float, float]):
        r, g, b = (int(max(0.0, min(1.0, v)) * 255) for v in rgb)
        hex_color = f"#{r:02X}{g:02X}{b:02X}"
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        fg = "#111111" if lum > 145 else "#FFFFFF"
        btn.setText(hex_color)
        btn.setStyleSheet(
            f"background-color: {hex_color}; color: {fg}; border: 1px solid #999; border-radius: 7px; padding: 5px;"
        )

    def _pick_color(self):
        r, g, b = (int(max(0.0, min(1.0, v)) * 255) for v in self._current_color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, "选择文字颜色")
        if chosen.isValid():
            self._current_color = (
                round(chosen.redF(), 4),
                round(chosen.greenF(), 4),
                round(chosen.blueF(), 4),
            )
            self._refresh_color_btn(self.color_btn, self._current_color)
            self._emit_edit()

    def _pick_draft_color(self):
        r, g, b = (int(max(0.0, min(1.0, v)) * 255) for v in self._draft_color)
        chosen = QColorDialog.getColor(QColor(r, g, b), self, "选择新文字颜色")
        if chosen.isValid():
            self._draft_color = (
                round(chosen.redF(), 4),
                round(chosen.greenF(), 4),
                round(chosen.blueF(), 4),
            )
            self._refresh_color_btn(self.draft_color_btn, self._draft_color)
            self._emit_draft_now()

    def _schedule_emit(self):
        if not self._suppress:
            self._debounce.start()

    def _emit_now(self):
        if not self._suppress:
            self._debounce.stop()
            self._emit_edit()

    def _emit_edit(self):
        if self._suppress or self._current_index is None or self._current_target is None:
            return
        new_text = self.text_edit.toPlainText()
        font_path: Path | None = self.font_combo.currentData()
        new_size = self.size_spin.value()
        ratio = new_size / max(0.5, self._current_target.size)
        spacing = self.spacing_spin.value()
        offset = (self.x_spin.value(), self.y_spin.value())
        opacity = self.opacity_slider.value() / 100.0
        self.edit_applied.emit(
            self._current_index, new_text, font_path, ratio, spacing, offset, self._current_color, opacity
        )

    def _schedule_draft_emit(self):
        if not self._suppress:
            self._draft_debounce.start()

    def _emit_draft_now(self):
        if not self._suppress:
            self._draft_debounce.stop()
            self._emit_draft()

    def _emit_draft(self):
        if not self._suppress:
            self.draft_changed.emit(
                self.draft_text.toPlainText(),
                self.draft_size.value(),
                self.draft_font_combo.currentData(),
                self._draft_color,
                self._draft_align,
            )
