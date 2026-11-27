"""高分屏 PDF 交互画布：悬停高亮、直拖文字与草稿、智能磁吸对齐辅助线、多模式框选与无极缩放。"""
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QScrollArea, QWidget

import pymupdf as pdf
from pdf_engine import TextTarget, apply_edits, image_frames, projected_bounds
from theme import get_palette


class _PaperWidget(QWidget):
    """内部画布纸张承载控件，按物理像素比例渲染并处理鼠标/键盘交互。"""

    target_selected = Signal(object)  # (index, target, text) or None
    target_focus_edit = Signal()
    target_moved = Signal(int, tuple)  # index, (dx, dy)
    target_deleted = Signal(int)
    add_clicked = Signal(object, bool)  # pdf.Rect, centered
    draft_moved = Signal(float, float)  # dx, dy in page points
    draft_commit_requested = Signal()
    sample_clicked = Signal(object, str)  # TextTarget, text
    dimension_clicked = Signal(int, object, str)
    replace_image_clicked = Signal(object)  # pdf.Point
    insert_image_dragged = Signal(object)  # pdf.Rect
    mask_dragged = Signal(object)  # pdf.Rect
    zoom_requested = Signal(float)  # factor
    page_step_requested = Signal(int)  # -1 or +1
    scale_changed = Signal(float)
    render_warning = Signal(str)

    def __init__(self, scroll_area: QScrollArea, parent=None):
        super().__init__(parent)
        self.scroll_area = scroll_area
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.dark = False
        self.mode = "select"
        self.doc: pdf.Document | None = None
        self.page_no = 0
        self.zoom = 1.0
        self.scale = 1.0
        self.show_original = False

        self.text_items_list: list[tuple[int, TextTarget, str]] = []
        self.page_edits: dict[int, tuple[TextTarget, str]] = {}
        self.draft_pair: tuple[TextTarget, str] | None = None
        self.draft_target: TextTarget | None = None
        self.image_edits: dict[int, bytes] = {}
        self.masks: list = []
        self.inserted_images: list = []

        self.pixmap: QPixmap | None = None
        self.paper_rect = QRectF()
        self.hover_index: int | None = None
        self.hover_image_rect: pdf.Rect | None = None
        self.selected_index: int | None = None
        self.search_highlight: pdf.Rect | None = None

        self._dragging_target = False
        self._dragging_draft = False
        self._drag_origin_pt: pdf.Point | None = None
        self._drag_start_offset: tuple[float, float] = (0.0, 0.0)
        self._drag_live_offset: tuple[float, float] | None = None
        self._draft_live_delta: tuple[float, float] = (0.0, 0.0)
        # 智能对齐磁吸参考线: [("h", y_page), ("v", x_page)]
        self.snap_guides: list[tuple[str, float]] = []

        self._box_start: pdf.Point | None = None
        self._box_current: pdf.Point | None = None

        self._panning = False
        self._pan_start = QPoint()
        self._space_held = False
        self._cached_image_frames: list[tuple[int, pdf.Rect]] = []
        self._wheel_accum = 0
        self._last_wheel_page_ts = 0.0

    def set_theme(self, dark: bool):
        self.dark = dark
        self.update()

    def set_mode(self, mode: str):
        self.mode = mode
        self._box_start = None
        self._box_current = None
        self.hover_image_rect = None
        self._dragging_target = False
        self._dragging_draft = False
        self._drag_origin_pt = None
        self._drag_live_offset = None
        self._draft_live_delta = (0.0, 0.0)
        self.snap_guides = []
        if mode in ("add", "insert_image", "mask", "sample", "dimension", "replace_image"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def set_document_state(
        self,
        doc: pdf.Document | None,
        page_no: int,
        text_items: list[tuple[int, TextTarget, str]],
        page_edits: dict[int, tuple[TextTarget, str]],
        image_edits: dict[int, bytes],
        masks: list,
        inserted_images: list,
        draft_target: TextTarget | None = None,
        draft_pair: tuple[TextTarget, str] | None = None,
        show_original: bool = False,
        selected_index: int | None = None,
        search_highlight: pdf.Rect | None = None,
    ):
        self.doc = doc
        self.page_no = page_no
        self.text_items_list = text_items
        self.page_edits = page_edits
        self.image_edits = image_edits
        self.masks = masks
        self.inserted_images = inserted_images
        self.draft_target = draft_target
        self.draft_pair = draft_pair
        self.show_original = show_original
        self.selected_index = selected_index
        self.search_highlight = search_highlight
        self.render_page()

    def render_page(self):
        if not self.doc or not (0 <= self.page_no < self.doc.page_count):
            self.pixmap = None
            self.resize(self.scroll_area.viewport().size())
            self.update()
            return

        page = self.doc[self.page_no]
        self._cached_image_frames = image_frames(page)
        vp = self.scroll_area.viewport().size()
        pad = 32
        avail_w = max(200, vp.width() - pad * 2)
        avail_h = max(200, vp.height() - pad * 2)
        fit_scale = min(avail_w / page.rect.width, avail_h / page.rect.height)
        self.scale = max(0.15, min(fit_scale * self.zoom, 4200.0 / max(page.rect.width, page.rect.height)))

        dpr = max(1.0, self.devicePixelRatioF())
        render_scale = self.scale * dpr

        def _render_with(include_draft: bool):
            with pdf.open() as preview:
                edits = [] if self.show_original else list(self.page_edits.values())
                if include_draft and self.draft_pair and not self.show_original:
                    edits.append(self.draft_pair)
                masks = [] if self.show_original else self.masks
                ins_imgs = [] if self.show_original else self.inserted_images
                frames = self._cached_image_frames if self.image_edits and not self.show_original else []

                if edits or masks or ins_imgs or any(xref in self.image_edits for xref, _ in frames):
                    preview.insert_pdf(self.doc, from_page=self.page_no, to_page=self.page_no)
                    p = preview[0]
                    if edits or masks or ins_imgs:
                        apply_edits(p, edits, masks, ins_imgs)
                    replaced = set()
                    for (src_xref, _), (dst_xref, _) in zip(frames, image_frames(p)):
                        if src_xref in self.image_edits and dst_xref not in replaced:
                            p.replace_image(dst_xref, stream=self.image_edits[src_xref])
                            replaced.add(dst_xref)
                    return p.get_pixmap(matrix=pdf.Matrix(render_scale, render_scale), alpha=False)
                return page.get_pixmap(matrix=pdf.Matrix(render_scale, render_scale), alpha=False)

        try:
            pix = _render_with(include_draft=True)
        except Exception as exc:
            if self.draft_pair:
                self.render_warning.emit(f"草稿预览渲染失败：{exc}")
                try:
                    pix = _render_with(include_draft=False)
                except Exception:
                    pix = page.get_pixmap(matrix=pdf.Matrix(render_scale, render_scale), alpha=False)
            else:
                self.render_warning.emit(f"页面预览渲染失败：{exc}")
                pix = page.get_pixmap(matrix=pdf.Matrix(render_scale, render_scale), alpha=False)

        qimg = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        pm = QPixmap.fromImage(qimg)
        pm.setDevicePixelRatio(dpr)
        self.pixmap = pm

        logical_w = pm.width() / dpr
        logical_h = pm.height() / dpr
        total_w = max(vp.width(), int(logical_w) + pad * 2)
        total_h = max(vp.height(), int(logical_h) + pad * 2)
        self.resize(total_w, total_h)
        px = (total_w - logical_w) / 2.0
        py = (total_h - logical_h) / 2.0
        self.paper_rect = QRectF(px, py, logical_w, logical_h)
        self.scale_changed.emit(self.scale)
        self.update()

    def _to_page_point(self, pos: QPointF) -> pdf.Point:
        page = self.doc[self.page_no]
        return pdf.Point(
            (pos.x() - self.paper_rect.x()) / self.scale,
            (pos.y() - self.paper_rect.y()) / self.scale,
        ) * page.derotation_matrix

    def _to_viewport_point(self, pt: pdf.Point) -> QPointF:
        p = pt * self.doc[self.page_no].rotation_matrix
        return QPointF(
            self.paper_rect.x() + p.x * self.scale,
            self.paper_rect.y() + p.y * self.scale,
        )

    def _target_polygon(self, target: TextTarget, extra_offset: tuple[float, float] | None = None) -> QPolygonF:
        dx, dy = extra_offset if extra_offset is not None else target.offset
        offset = pdf.Point(dx, dy)
        pts = (
            (target.quad.ul, target.quad.ur, target.quad.lr, target.quad.ll)
            if target.quad
            else (target.box.tl, target.box.tr, target.box.br, target.box.bl)
        )
        return QPolygonF([self._to_viewport_point(corner + offset) for corner in pts])

    def _draft_hit_rect(self) -> pdf.Rect | None:
        if self.draft_target is None:
            return None
        if self.draft_target.placement:
            base = self.draft_target.placement
            if self.draft_pair is not None and self.draft_pair[0].box.width > 1:
                base = base | self.draft_pair[0].box
            return base + (-6, -6, 6, 6)
        if self.draft_pair is not None and self.draft_pair[0].box.width > 1:
            return self.draft_pair[0].box + (-8, -8, 8, 8)
        o = self.draft_target.origin
        s = max(12.0, self.draft_target.size)
        return pdf.Rect(o.x - 12, o.y - s - 6, o.x + max(60.0, s * 3), o.y + 10)

    def _hit_test_draft(self, pt: pdf.Point) -> bool:
        r = self._draft_hit_rect()
        return r is not None and (pt in r)

    def _hit_test_text(self, pt: pdf.Point, native_only: bool = False):
        radius = 4.5 / max(0.1, self.scale)
        candidates = []
        for index, target, text in self.text_items_list:
            if target.deleted:
                continue
            if native_only and (target.scanned or target.added):
                continue
            dx, dy = target.offset
            shifted = pt - pdf.Point(dx, dy)
            if shifted not in target.box + (-radius, -radius, radius, radius):
                continue
            if target.quad:
                axis = pdf.Point(*target.direction)
                cross = pdf.Point(-axis.y, axis.x)
                box = projected_bounds(target.quad, axis)
                shifted_p = pdf.Point(shifted * axis, shifted * cross)
            else:
                box = target.box
                shifted_p = shifted
            if shifted_p in box + (-radius, -radius, radius, radius):
                candidates.append((index, target, text, shifted_p not in box, target.scanned, box.get_area()))
        if not candidates:
            return None
        best = min(candidates, key=lambda item: (item[3], item[4], item[5]))
        return best[0], best[1], best[2]

    def compute_snap(
        self,
        base_x: float,
        base_y: float,
        dx: float,
        dy: float,
        exclude_index: int | None = None,
        threshold: float = 4.5,
    ) -> tuple[float, float, list[tuple[str, float]]]:
        """计算与同页其他文字基线 Y 和左边缘 X 的磁吸偏移与辅助线。"""
        cur_x = base_x + dx
        cur_y = base_y + dy
        best_x_dist = threshold
        best_y_dist = threshold
        snap_x = None
        snap_y = None

        for idx, other, _ in self.text_items_list:
            if other.deleted or idx == exclude_index:
                continue
            ox = other.origin.x + other.offset[0]
            oy = other.origin.y + other.offset[1]
            dist_x = abs(cur_x - ox)
            if dist_x < best_x_dist:
                best_x_dist = dist_x
                snap_x = ox
            dist_y = abs(cur_y - oy)
            if dist_y < best_y_dist:
                best_y_dist = dist_y
                snap_y = oy

        guides: list[tuple[str, float]] = []
        if snap_x is not None:
            dx = snap_x - base_x
            guides.append(("v", snap_x))
        if snap_y is not None:
            dy = snap_y - base_y
            guides.append(("h", snap_y))
        return dx, dy, guides

    def paintEvent(self, event):
        c = get_palette(self.dark)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(c["bg_canvas"]))

        if not self.pixmap or not self.doc:
            return

        for spread, alpha in ((10, 14), (5, 22), (2, 32)):
            shadow_rect = self.paper_rect.adjusted(-spread + 2, -spread + 4, spread + 2, spread + 4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(shadow_rect, 4, 4)

        painter.drawPixmap(self.paper_rect.topLeft(), self.pixmap)
        painter.setPen(QPen(QColor(c["border"]), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.paper_rect)

        if self.show_original:
            return

        accent = QColor(c["accent"])

        if self.search_highlight:
            rot = self.doc[self.page_no].rotation_matrix
            b = self.search_highlight * rot
            r = QRectF(
                self.paper_rect.x() + b.x0 * self.scale,
                self.paper_rect.y() + b.y0 * self.scale,
                b.width * self.scale,
                b.height * self.scale,
            )
            painter.setPen(QPen(accent, 2.0))
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 36))
            painter.drawRect(r)

        if self.hover_index is not None and self.hover_index != self.selected_index:
            for idx, target, _ in self.text_items_list:
                if idx == self.hover_index and not target.deleted:
                    painter.setPen(QPen(accent, 1.4, Qt.PenStyle.DashLine))
                    painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 18))
                    painter.drawPolygon(self._target_polygon(target))
                    break

        if self.selected_index is not None:
            for idx, target, _ in self.text_items_list:
                if idx == self.selected_index and not target.deleted:
                    painter.setPen(QPen(accent, 2.0))
                    painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 22))
                    painter.drawPolygon(self._target_polygon(target, self._drag_live_offset))
                    break

        if self.mode == "replace_image" and self.hover_image_rect:
            rot = self.doc[self.page_no].rotation_matrix
            b = self.hover_image_rect * rot
            r = QRectF(
                self.paper_rect.x() + b.x0 * self.scale,
                self.paper_rect.y() + b.y0 * self.scale,
                b.width * self.scale,
                b.height * self.scale,
            )
            painter.setPen(QPen(accent, 2.2))
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 28))
            painter.drawRect(r)

        # 添加文字草稿定位提示（支持拖动实时预览框；无论左/中/右对齐，只要存在 placement 均绘制虚线框）
        if self.draft_target is not None:
            dx, dy = self._draft_live_delta
            if self.draft_target.placement:
                tl = self._to_viewport_point(self.draft_target.placement.tl + pdf.Point(dx, dy))
                br = self._to_viewport_point(self.draft_target.placement.br + pdf.Point(dx, dy))
                painter.setPen(QPen(accent, 1.8, Qt.PenStyle.DashLine))
                painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 18))
                painter.drawRect(QRectF(tl, br).normalized())
            else:
                pt = self._to_viewport_point(self.draft_target.origin + pdf.Point(dx, dy))
                painter.setPen(QPen(accent, 2.0))
                painter.drawLine(QPointF(pt.x() - 8, pt.y()), QPointF(pt.x() + 8, pt.y()))
                painter.drawLine(QPointF(pt.x(), pt.y() - 8), QPointF(pt.x(), pt.y() + 8))
                hit_r = self._draft_hit_rect()
                if hit_r:
                    tl = self._to_viewport_point(hit_r.tl + pdf.Point(dx, dy))
                    br = self._to_viewport_point(hit_r.br + pdf.Point(dx, dy))
                    painter.setPen(QPen(accent, 1.3, Qt.PenStyle.DashLine))
                    painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 14))
                    painter.drawRect(QRectF(tl, br).normalized())

        # 智能磁吸对齐参考线（基于页面未旋转可见框两端点映射，兼容 90°/180°/270° 旋转页）
        if self.snap_guides:
            guide_pen = QPen(QColor("#E5484D"), 1.2, Qt.PenStyle.DashLine)
            painter.setPen(guide_pen)
            page = self.doc[self.page_no]
            visible = page.rect * page.derotation_matrix
            for kind, coord in self.snap_guides:
                if kind == "h":
                    p1 = self._to_viewport_point(pdf.Point(visible.x0, coord))
                    p2 = self._to_viewport_point(pdf.Point(visible.x1, coord))
                else:
                    p1 = self._to_viewport_point(pdf.Point(coord, visible.y0))
                    p2 = self._to_viewport_point(pdf.Point(coord, visible.y1))
                painter.drawLine(p1, p2)

        if self._box_start and self._box_current:
            p1 = self._to_viewport_point(self._box_start)
            p2 = self._to_viewport_point(self._box_current)
            rect = QRectF(p1, p2).normalized()
            painter.setPen(QPen(accent, 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 30))
            painter.drawRect(rect)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._panning:
            delta = event.globalPosition().toPoint() - self._pan_start
            self._pan_start = event.globalPosition().toPoint()
            hbar = self.scroll_area.horizontalScrollBar()
            vbar = self.scroll_area.verticalScrollBar()
            hbar.setValue(hbar.value() - delta.x())
            vbar.setValue(vbar.value() - delta.y())
            return

        if not self.doc or self.show_original:
            return

        pt = self._to_page_point(event.position())
        allow_snap = not bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)

        if self._dragging_draft and self._drag_origin_pt is not None and self.draft_target is not None:
            delta = pt - self._drag_origin_pt
            dx, dy = delta.x, delta.y
            if allow_snap:
                dx, dy, guides = self.compute_snap(
                    self.draft_target.origin.x, self.draft_target.origin.y, dx, dy
                )
                self.snap_guides = guides
            else:
                self.snap_guides = []
            self._draft_live_delta = (dx, dy)
            self.update()
            return

        if self._dragging_target and self._drag_origin_pt is not None and self.selected_index is not None:
            delta = pt - self._drag_origin_pt
            dx = self._drag_start_offset[0] + delta.x
            dy = self._drag_start_offset[1] + delta.y
            cur_target = next((t for i, t, _ in self.text_items_list if i == self.selected_index), None)
            if cur_target and allow_snap:
                dx, dy, guides = self.compute_snap(
                    cur_target.origin.x, cur_target.origin.y, dx, dy, exclude_index=self.selected_index
                )
                self.snap_guides = guides
            else:
                self.snap_guides = []
            self._drag_live_offset = (dx, dy)
            self.update()
            return

        if self._box_start is not None:
            self._box_current = pt
            self.update()
            return

        if self.mode == "replace_image":
            hits = [rect for _, rect in self._cached_image_frames if pt in rect]
            new_hover = min(hits, key=lambda r: r.get_area()) if hits else None
            if new_hover != self.hover_image_rect:
                self.hover_image_rect = new_hover
                self.update()
            return

        if self.mode == "select" and self._hit_test_draft(pt):
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            return

        if self.mode in ("select", "dimension", "sample"):
            hit = self._hit_test_text(pt, native_only=(self.mode == "dimension"))
            new_hover = hit[0] if hit else None
            if new_hover != self.hover_index:
                self.hover_index = new_hover
                self.update()
            if self.mode == "select":
                self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event: QMouseEvent):
        self.setFocus()
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_held
        ):
            self._panning = True
            self._pan_start = event.globalPosition().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        if event.button() != Qt.MouseButton.LeftButton or not self.doc or self.show_original:
            return

        pt = self._to_page_point(event.position())
        visible = self.doc[self.page_no].rect * self.doc[self.page_no].derotation_matrix

        if self.mode in ("add", "insert_image", "mask"):
            if pt in visible:
                self._box_start = pt
                self._box_current = pt
                self.update()
            return

        if self.mode == "replace_image":
            self.replace_image_clicked.emit(pt)
            return

        # 优先支持在 select 模式下直接拖动待放置的新文字草稿
        if self.mode == "select" and self._hit_test_draft(pt):
            self._dragging_draft = True
            self._drag_origin_pt = pt
            self._draft_live_delta = (0.0, 0.0)
            self.snap_guides = []
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
            return

        hit = self._hit_test_text(pt, native_only=(self.mode == "dimension"))
        if self.mode == "sample":
            if hit:
                self.sample_clicked.emit(hit[1], hit[2])
            return
        if self.mode == "dimension":
            if hit:
                self.dimension_clicked.emit(*hit)
            return

        if hit:
            idx, target, text = hit
            self.selected_index = idx
            self.target_selected.emit((idx, target, text))
            self._dragging_target = True
            self._drag_origin_pt = pt
            self._drag_start_offset = target.offset
            self._drag_live_offset = target.offset
            self.snap_guides = []
            self.update()
        else:
            self.selected_index = None
            self.target_selected.emit(None)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._panning:
            self._panning = False
            self.set_mode(self.mode)
            return

        if event.button() != Qt.MouseButton.LeftButton or not self.doc:
            return

        if self._dragging_draft:
            self._dragging_draft = False
            dx, dy = self._draft_live_delta
            self._draft_live_delta = (0.0, 0.0)
            self._drag_origin_pt = None
            self.snap_guides = []
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if abs(dx) > 0.2 or abs(dy) > 0.2:
                self.draft_moved.emit(dx, dy)
            self.update()
            return

        if self._dragging_target:
            self._dragging_target = False
            self.snap_guides = []
            if (
                self.selected_index is not None
                and self._drag_live_offset is not None
                and (
                    abs(self._drag_live_offset[0] - self._drag_start_offset[0]) > 0.2
                    or abs(self._drag_live_offset[1] - self._drag_start_offset[1]) > 0.2
                )
            ):
                self.target_moved.emit(self.selected_index, self._drag_live_offset)
            self._drag_live_offset = None
            self._drag_origin_pt = None
            self.update()
            return

        if self._box_start is not None:
            start = self._box_start
            end = self._to_page_point(event.position())
            self._box_start = None
            self._box_current = None
            visible = self.doc[self.page_no].rect * self.doc[self.page_no].derotation_matrix
            rect = pdf.Rect(start, end).normalize() & visible
            is_box = rect.width * self.scale >= 14 and rect.height * self.scale >= 12
            if self.mode == "add":
                self.add_clicked.emit(rect if is_box else pdf.Rect(start, start), is_box)
            elif self.mode == "insert_image" and is_box:
                self.insert_image_dragged.emit(rect)
            elif self.mode == "mask" and is_box:
                self.mask_dragged.emit(rect)
            self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self.mode == "select" and self.selected_index is not None:
            self.target_focus_edit.emit()

    def wheelEvent(self, event: QWheelEvent):
        delta = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if delta > 0:
                self.zoom_requested.emit(1.18)
            elif delta < 0:
                self.zoom_requested.emit(1 / 1.18)
            event.accept()
            return
        if self.doc and delta != 0:
            vbar = self.scroll_area.verticalScrollBar()
            at_top = vbar.value() <= vbar.minimum()
            at_bottom = vbar.value() >= vbar.maximum()
            if (delta > 0 and at_top) or (delta < 0 and at_bottom):
                now = time.monotonic()
                if now - self._last_wheel_page_ts >= 0.28:
                    self._wheel_accum += delta
                    if abs(self._wheel_accum) >= 120:
                        step = -1 if self._wheel_accum > 0 else 1
                        self._wheel_accum = 0
                        self._last_wheel_page_ts = now
                        self.page_step_requested.emit(step)
                event.accept()
                return
            self._wheel_accum = 0
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return

        if self.draft_target is not None and not self.show_original:
            step = 3.0 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.5
            if event.key() == Qt.Key.Key_Left:
                self.draft_moved.emit(-step, 0.0)
                return
            elif event.key() == Qt.Key.Key_Right:
                self.draft_moved.emit(step, 0.0)
                return
            elif event.key() == Qt.Key.Key_Up:
                self.draft_moved.emit(0.0, -step)
                return
            elif event.key() == Qt.Key.Key_Down:
                self.draft_moved.emit(0.0, step)
                return
            elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.draft_commit_requested.emit()
                return

        if self.selected_index is not None and not self.show_original:
            step = 5.0 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1.0
            dx, dy = 0.0, 0.0
            if event.key() == Qt.Key.Key_Left:
                dx = -step
            elif event.key() == Qt.Key.Key_Right:
                dx = step
            elif event.key() == Qt.Key.Key_Up:
                dy = -step
            elif event.key() == Qt.Key.Key_Down:
                dy = step
            elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self.target_deleted.emit(self.selected_index)
                return
            if dx or dy:
                for idx, target, _ in self.text_items_list:
                    if idx == self.selected_index:
                        self.target_moved.emit(idx, (target.offset[0] + dx, target.offset[1] + dy))
                        return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self.set_mode(self.mode)
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        if self._space_held or self._panning:
            self._space_held = False
            self._panning = False
            self.set_mode(self.mode)
        super().focusOutEvent(event)


class PdfCanvasView(QScrollArea):
    """带平滑滚动条的 PDF 画布容器。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.paper = _PaperWidget(self)
        self.setWidget(self.paper)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(60)
        self._resize_timer.timeout.connect(self.paper.render_page)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start()

    def scroll_to_page_point(self, pt: pdf.Point):
        if not self.paper.doc:
            return
        vp_pt = self.paper._to_viewport_point(pt)
        vp = self.viewport().size()
        self.horizontalScrollBar().setValue(max(0, int(vp_pt.x() - vp.width() / 2)))
        self.verticalScrollBar().setValue(max(0, int(vp_pt.y() - vp.height() / 2)))
