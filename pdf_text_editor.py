"""折角 PDF (FoldPDF) 主入口：启用高分屏缩放、应用图标与现代 PySide6 主窗口。"""
import sys
from ctypes import windll
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(APP_DIR / "vendor"))
    sys.path.insert(0, str(APP_DIR))

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from main_window import MainWindow


def main():
    try:
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("FoldPDF.DesktopEditor.v2")
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("折角 PDF")

    ico_path = RESOURCE_DIR / "foldpdf.ico"
    png_path = RESOURCE_DIR / "foldpdf_icon.png"
    if ico_path.is_file():
        app.setWindowIcon(QIcon(str(ico_path)))
    elif png_path.is_file():
        app.setWindowIcon(QIcon(str(png_path)))

    window = MainWindow()
    window.show()

    if len(sys.argv) > 1:
        target = Path(sys.argv[1])
        if target.is_file() and target.suffix.lower() == ".pdf":
            window.open_file(target)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
