"""折角 PDF (FoldPDF) 主入口：启用高分屏缩放、应用图标与现代 PySide6 主窗口。"""
import os
import sys
import traceback
from ctypes import windll
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(APP_DIR / "vendor"))
    sys.path.insert(0, str(APP_DIR))

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow


def _crash_log_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    log_dir = base / "FoldPDF"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "crash.log"


def _install_exception_hook():
    def _handle_exception(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        trace_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log_path = None
        try:
            log_path = _crash_log_path()
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n=== {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n")
                fh.write(trace_text)
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None:
                detail = f"程序发生未预期错误：{exc_value}"
                if log_path is not None:
                    detail += f"\n\n错误日志已保存至：\n{log_path}"
                QMessageBox.critical(None, "折角 PDF - 程序异常", detail)
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _handle_exception


def main():
    _install_exception_hook()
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
