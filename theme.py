"""现代双主题配色与极简线性 SVG 图标系统。"""
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

LIGHT_THEME = {
    "bg_window": "#F7F8FA",
    "bg_panel": "#FFFFFF",
    "bg_panel_alt": "#F2F4F8",
    "bg_canvas": "#ECEFF4",
    "bg_hover": "#EEF1F6",
    "bg_active": "#FDECEB",
    "bg_input": "#FFFFFF",
    "border": "#E1E5ED",
    "border_strong": "#CBD2DF",
    "text_primary": "#1E2430",
    "text_secondary": "#5E697D",
    "text_muted": "#8D97A8",
    "accent": "#E05245",
    "accent_hover": "#C94236",
    "accent_pressed": "#B3362B",
    "accent_text": "#FFFFFF",
    "paper_shadow": "rgba(25, 35, 55, 28)",
    "danger": "#D9383A",
    "success": "#249F65",
}

DARK_THEME = {
    "bg_window": "#1C1F26",
    "bg_panel": "#232730",
    "bg_panel_alt": "#2A2F3A",
    "bg_canvas": "#16181D",
    "bg_hover": "#2F3542",
    "bg_active": "#3F2626",
    "bg_input": "#1B1E25",
    "border": "#323846",
    "border_strong": "#434B5D",
    "text_primary": "#E8ECF2",
    "text_secondary": "#A7B1C2",
    "text_muted": "#727D90",
    "accent": "#EC6457",
    "accent_hover": "#F0786C",
    "accent_pressed": "#D14E42",
    "accent_text": "#FFFFFF",
    "paper_shadow": "rgba(0, 0, 0, 80)",
    "danger": "#E85A5A",
    "success": "#36B87A",
}


def get_palette(dark: bool) -> dict[str, str]:
    return DARK_THEME if dark else LIGHT_THEME


def build_stylesheet(dark: bool) -> str:
    c = get_palette(dark)
    return f"""
    QMainWindow, QDialog {{
        background-color: {c['bg_window']};
        color: {c['text_primary']};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QWidget {{
        color: {c['text_primary']};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    }}
    QFrame#TopBar {{
        background-color: {c['bg_panel']};
        border-bottom: 1px solid {c['border']};
    }}
    QFrame#SidePanel, QFrame#InspectorPanel {{
        background-color: {c['bg_panel']};
        border-right: 1px solid {c['border']};
    }}
    QFrame#InspectorPanel {{
        border-right: none;
        border-left: 1px solid {c['border']};
    }}
    QFrame#BottomBar {{
        background-color: {c['bg_panel']};
        border-top: 1px solid {c['border']};
    }}
    QFrame#WelcomeCard {{
        background-color: {c['bg_panel']};
        border: 1px solid {c['border']};
        border-radius: 16px;
    }}
    QFrame#SubCard {{
        background-color: {c['bg_panel_alt']};
        border: 1px solid {c['border']};
        border-radius: 10px;
    }}
    QFrame#Separator {{
        background-color: {c['border']};
        max-width: 1px;
        min-width: 1px;
    }}
    QLabel#MutedLabel {{
        color: {c['text_secondary']};
        font-size: 12px;
    }}
    QLabel#SectionTitle {{
        color: {c['text_secondary']};
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel#DirtyBadge {{
        background-color: {c['bg_active']};
        color: {c['accent']};
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton, QToolButton {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 5px 7px;
        color: {c['text_primary']};
        font-size: 12px;
    }}
    QPushButton:hover, QToolButton:hover {{
        background-color: {c['bg_hover']};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background-color: {c['border']};
    }}
    QPushButton:checked, QToolButton:checked {{
        background-color: {c['bg_active']};
        color: {c['accent']};
        border: 1px solid {c['accent']};
        font-weight: bold;
    }}
    QPushButton:disabled, QToolButton:disabled {{
        color: {c['text_muted']};
    }}
    QPushButton#PrimaryBtn {{
        background-color: {c['accent']};
        color: {c['accent_text']};
        border: none;
        font-weight: bold;
        padding: 6px 14px;
    }}
    QPushButton#PrimaryBtn:hover {{
        background-color: {c['accent_hover']};
    }}
    QPushButton#PrimaryBtn:pressed {{
        background-color: {c['accent_pressed']};
    }}
    QPushButton#SoftBtn {{
        background-color: {c['bg_panel_alt']};
        border: 1px solid {c['border']};
        padding: 5px 12px;
    }}
    QPushButton#SoftBtn:hover {{
        background-color: {c['bg_hover']};
        border-color: {c['border_strong']};
    }}
    QPushButton#DangerBtn {{
        background-color: transparent;
        border: 1px solid {c['border']};
        color: {c['danger']};
        padding: 5px 12px;
    }}
    QPushButton#DangerBtn:hover {{
        background-color: {c['bg_active']};
        border-color: {c['danger']};
    }}
    QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
        background-color: {c['bg_input']};
        border: 1px solid {c['border']};
        border-radius: 7px;
        padding: 5px 8px;
        color: {c['text_primary']};
        selection-background-color: {c['accent']};
        selection-color: #FFFFFF;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
        border: 1px solid {c['accent']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {c['bg_panel']};
        border: 1px solid {c['border']};
        selection-background-color: {c['bg_active']};
        selection-color: {c['accent']};
        outline: 0;
    }}
    QListWidget, QTreeWidget {{
        background-color: {c['bg_panel']};
        border: none;
        outline: 0;
    }}
    QListWidget::item {{
        border-radius: 8px;
        padding: 6px;
        margin: 2px 6px;
    }}
    QListWidget::item:hover, QTreeWidget::item:hover {{
        background-color: {c['bg_hover']};
    }}
    QListWidget::item:selected, QTreeWidget::item:selected {{
        background-color: {c['bg_active']};
        color: {c['accent']};
    }}
    QTabWidget::pane {{
        border: none;
        background-color: {c['bg_panel']};
    }}
    QTabBar::tab {{
        background-color: transparent;
        color: {c['text_secondary']};
        padding: 8px 14px;
        border-bottom: 2px solid transparent;
        font-weight: bold;
        font-size: 12px;
    }}
    QTabBar::tab:selected {{
        color: {c['accent']};
        border-bottom: 2px solid {c['accent']};
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {c['border_strong']};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c['text_muted']};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c['border_strong']};
        border-radius: 4px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c['text_muted']};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}
    QProgressBar {{
        background-color: {c['bg_panel_alt']};
        border: 1px solid {c['border']};
        border-radius: 5px;
        text-align: center;
        height: 10px;
    }}
    QProgressBar::chunk {{
        background-color: {c['accent']};
        border-radius: 4px;
    }}
    QMenu {{
        background-color: {c['bg_panel']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 18px;
        border-radius: 5px;
    }}
    QMenu::item:selected {{
        background-color: {c['bg_active']};
        color: {c['accent']};
    }}
    QScrollArea#InspectorScroll, QScrollArea#InspectorScroll > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}
    QSplitter::handle {{
        background-color: {c['border']};
    }}
    QToolTip {{
        background-color: {c['bg_panel']};
        color: {c['text_primary']};
        border: 1px solid {c['border_strong']};
        border-radius: 6px;
        padding: 4px 8px;
        font-size: 12px;
    }}
    """


SVG_PATHS = {
    "open": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "redo": '<path d="M15 14l5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>',
    "select": '<path d="M4 4l7 17 2.5-6.5L20 12 4 4z"/>',
    "add": '<path d="M4 7V4h12v3"/><path d="M10 4v14"/><path d="M7 18h6"/><path d="M19 13v6"/><path d="M16 16h6"/>',
    "dimension": '<path d="M4 7v10"/><path d="M20 7v10"/><path d="M4 12h16"/><path d="M8 9l-4 3 4 3"/><path d="M16 9l4 3-4 3"/>',
    "replace_image": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M21 15l-5-5L5 20"/>',
    "insert_image": '<rect x="3" y="5" width="14" height="14" rx="2"/><path d="M3 16l4-4 4 4"/><path d="M19 4v6"/><path d="M16 7h6"/>',
    "mask": '<path d="M7 21h10"/><path d="M5.5 13.5L14 5a2.1 2.1 0 0 1 3 0l2 2a2.1 2.1 0 0 1 0 3l-8.5 8.5a2 2 0 0 1-1.4.6H6l-1.5-1.5a2 2 0 0 1 1-3.1z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4.2-4.2"/>',
    "ocr": '<path d="M4 8V5a1 1 0 0 1 1-1h3"/><path d="M16 4h3a1 1 0 0 1 1 1v3"/><path d="M4 16v3a1 1 0 0 0 1 1h3"/><path d="M16 20h3a1 1 0 0 0 1-1v-3"/><path d="M8 9h8"/><path d="M12 9v6"/>',
    "convert": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><path d="M8 13h8"/><path d="M13 10l3 3-3 3"/>',
    "export": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 5 17 10"/><line x1="12" y1="5" x2="12" y2="17"/>',
    "compare": '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="12" y1="4" x2="12" y2="20"/>',
    "theme_dark": '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    "theme_light": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="M4.93 4.93l1.41 1.41"/><path d="M17.66 17.66l1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="M6.34 17.66l-1.41 1.41"/><path d="M19.07 4.93l-1.41 1.41"/>',
    "sidebar": '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="9" y1="4" x2="9" y2="20"/>',
    "inspector": '<rect x="3" y="4" width="18" height="16" rx="2"/><line x1="15" y1="4" x2="15" y2="20"/>',
    "prev": '<polyline points="15 18 9 12 15 6"/>',
    "next": '<polyline points="9 18 15 12 9 6"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16" y2="16"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16" y2="16"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "fit": '<path d="M4 8V5a1 1 0 0 1 1-1h3"/><path d="M16 4h3a1 1 0 0 1 1 1v3"/><path d="M4 16v3a1 1 0 0 0 1 1h3"/><path d="M16 20h3a1 1 0 0 0 1-1v-3"/>',
    "delete": '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/>',
    "eyedropper": '<path d="M19 5l-4-4-2.5 2.5 4 4L19 5z"/><path d="M14.5 7.5L5 17v3h3l9.5-9.5"/>',
}


def svg_icon(name: str, color: str, size: int = 18) -> QIcon:
    """使用 QtSvg 高分屏抗锯齿渲染极简线性图标。"""
    body = SVG_PATHS.get(name, SVG_PATHS["select"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.85" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)
