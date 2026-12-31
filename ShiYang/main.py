import ctypes
import sys

# 必须在创建 QApplication 之前设置 DPI 感知，否则截图物理像素与界面逻辑坐标会错位
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor v2
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from PyQt6.QtGui import QFont, QFontDatabase, QIcon
from PyQt6.QtWidgets import QApplication
from app import single_instance, theme
from app.ui import MainWindow


def _set_app_icon():
    """设置窗口与任务栏图标（与关于页同源于 assets/app_icon.*）。"""
    from app.nav_pane import _asset_path
    for name in ("app_icon.ico", "app_icon.png"):
        path = _asset_path(name)
        if path is not None:
            QApplication.setWindowIcon(QIcon(str(path)))
            return


def main():
    if not single_instance.acquire():
        sys.exit(1)
    app = QApplication(sys.argv)
    # Fusion + 应用级 QSS：保证弹出层（QMenu 等顶层窗口）与主界面样式一致
    app.setStyle("Fusion")
    app.setStyleSheet(theme.qss())
    _set_app_icon()
    # 显式加载微软雅黑，避免部分环境下中文显示为方框
    try:
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        app.setFont(QFont("Microsoft YaHei", 10))
    except Exception:
        pass
    window = MainWindow()
    window.show()
    code = app.exec()
    single_instance.release()
    sys.exit(code)


if __name__ == "__main__":
    main()
