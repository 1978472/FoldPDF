"""左侧导航栏：可视化页面缩略图（支持右键页面管理）与 PDF 原生书签切换。"""
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

import pymupdf as pdf


class ThumbnailPanel(QFrame):
    """左侧缩略图与书签面板。"""

    page_selected = Signal(int)
    bookmark_selected = Signal(int, dict)
    rotate_requested = Signal(int, int)  # page_no, angle_delta
    move_requested = Signal(int, int)    # page_no, step (-1 or +1)
    delete_requested = Signal(int)
    merge_requested = Signal(int)        # after_page_no
    split_requested = Signal(int)
    export_image_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setFixedWidth(220)
        self._suppress = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(0)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # 缩略图页
        self.thumb_list = QListWidget()
        self.thumb_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.thumb_list.setIconSize(QSize(148, 196))
        self.thumb_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.thumb_list.setMovement(QListWidget.Movement.Static)
        self.thumb_list.setSpacing(8)
        self.thumb_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumb_list.currentRowChanged.connect(self._on_thumb_changed)
        self.thumb_list.customContextMenuRequested.connect(self._show_context_menu)
        self.tabs.addTab(self.thumb_list, "页面缩略图")

        # 书签页
        self.bookmark_tree = QTreeWidget()
        self.bookmark_tree.setHeaderHidden(True)
        self.bookmark_tree.setIndentation(14)
        self.bookmark_tree.itemClicked.connect(self._on_bookmark_clicked)
        self.tabs.addTab(self.bookmark_tree, "文档书签")

    def load_document(self, doc: pdf.Document | None, current_page: int = 0):
        self._suppress = True
        self.thumb_list.clear()
        self.bookmark_tree.clear()
        if not doc:
            self._suppress = False
            return

        dpr = max(1.0, self.devicePixelRatioF())
        for idx in range(doc.page_count):
            icon = self._render_page_icon(doc[idx], dpr)
            item = QListWidgetItem(icon, f"第 {idx + 1} 页")
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.thumb_list.addItem(item)

        if 0 <= current_page < doc.page_count:
            self.thumb_list.setCurrentRow(current_page)

        toc = doc.get_toc(simple=False)
        if toc:
            parents = {0: self.bookmark_tree.invisibleRootItem()}
            for level, title, page_num, dest in toc:
                parent = parents.get(level - 1, self.bookmark_tree.invisibleRootItem())
                node = QTreeWidgetItem(parent, [title.strip() or f"第 {page_num} 页"])
                node.setData(0, Qt.ItemDataRole.UserRole, (max(0, page_num - 1), dest or {}))
                parents[level] = node
                if level <= 2:
                    node.setExpanded(True)
        else:
            empty_node = QTreeWidgetItem(self.bookmark_tree, ["（该文档暂无书签）"])
            empty_node.setDisabled(True)

        self._suppress = False

    def _render_page_icon(self, page: pdf.Page, dpr: float) -> QIcon:
        scale = min(148.0 / max(1.0, page.rect.width), 196.0 / max(1.0, page.rect.height))
        pix = page.get_pixmap(matrix=pdf.Matrix(scale * dpr, scale * dpr), alpha=False)
        qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        pm = QPixmap.fromImage(qimg)
        pm.setDevicePixelRatio(dpr)
        icon = QIcon()
        icon.addPixmap(pm, QIcon.Mode.Normal, QIcon.State.Off)
        icon.addPixmap(pm, QIcon.Mode.Selected, QIcon.State.Off)
        return icon

    def refresh_page(self, doc: pdf.Document | None, page_no: int):
        if not doc or not (0 <= page_no < doc.page_count) or not (0 <= page_no < self.thumb_list.count()):
            return
        item = self.thumb_list.item(page_no)
        if item is not None:
            item.setIcon(self._render_page_icon(doc[page_no], max(1.0, self.devicePixelRatioF())))

    def select_page(self, page_no: int):
        if 0 <= page_no < self.thumb_list.count() and self.thumb_list.currentRow() != page_no:
            self._suppress = True
            self.thumb_list.setCurrentRow(page_no)
            self._suppress = False

    def _on_thumb_changed(self, row: int):
        if not self._suppress and row >= 0:
            self.page_selected.emit(row)

    def _on_bookmark_clicked(self, item: QTreeWidgetItem, _col: int):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data:
            page_no, dest = data
            self.bookmark_selected.emit(page_no, dest)

    def _show_context_menu(self, pos):
        item = self.thumb_list.itemAt(pos)
        if not item:
            return
        row = self.thumb_list.row(item)
        total = self.thumb_list.count()
        menu = QMenu(self)

        act_cw = QAction("顺时针旋转 90°", self)
        act_cw.triggered.connect(lambda: self.rotate_requested.emit(row, 90))
        act_ccw = QAction("逆时针旋转 90°", self)
        act_ccw.triggered.connect(lambda: self.rotate_requested.emit(row, -90))
        menu.addAction(act_cw)
        menu.addAction(act_ccw)
        menu.addSeparator()

        act_up = QAction("上移一页", self)
        act_up.setEnabled(row > 0)
        act_up.triggered.connect(lambda: self.move_requested.emit(row, -1))
        act_down = QAction("下移一页", self)
        act_down.setEnabled(row < total - 1)
        act_down.triggered.connect(lambda: self.move_requested.emit(row, 1))
        menu.addAction(act_up)
        menu.addAction(act_down)
        menu.addSeparator()

        act_merge = QAction("在此后合并其他 PDF…", self)
        act_merge.triggered.connect(lambda: self.merge_requested.emit(row))
        act_split = QAction("单独导出此页为 PDF…", self)
        act_split.triggered.connect(lambda: self.split_requested.emit(row))
        act_img = QAction("导出此页为高清图片…", self)
        act_img.triggered.connect(lambda: self.export_image_requested.emit(row))
        menu.addAction(act_merge)
        menu.addAction(act_split)
        menu.addAction(act_img)
        menu.addSeparator()

        act_del = QAction("删除此页", self)
        act_del.setEnabled(total > 1)
        act_del.triggered.connect(lambda: self.delete_requested.emit(row))
        menu.addAction(act_del)

        menu.exec(self.thumb_list.mapToGlobal(pos))
