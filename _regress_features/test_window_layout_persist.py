"""强制固定游戏窗口大小/位置：数值改动自动保存，重开保留上次值"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_layout_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
config.user_config_path().unlink(missing_ok=True)

expected = (1366, 768, 120, -40)
mw = ui.MainWindow()
try:
    sp = mw.settings_page
    sp.spin_game_w.setValue(expected[0])
    sp.spin_game_h.setValue(expected[1])
    sp.spin_game_x.setValue(expected[2])
    sp.spin_game_y.setValue(expected[3])

    deadline = time.time() + 3
    while time.time() < deadline:
        app.processEvents()
        g = config.load_global()
        if (g.get("game_width"), g.get("game_height"), g.get("game_x"), g.get("game_y")) == expected:
            break
        time.sleep(0.05)
    g = config.load_global()
    assert (g.get("game_width"), g.get("game_height"), g.get("game_x"), g.get("game_y")) == expected, g
    mw.close()

    mw2 = ui.MainWindow()
    sp2 = mw2.settings_page
    actual = (sp2.spin_game_w.value(), sp2.spin_game_h.value(),
              sp2.spin_game_x.value(), sp2.spin_game_y.value())
    assert actual == expected, f"重开后丢失: {actual} != {expected}"
    mw2.close()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS (宽高与坐标自动保存并在重开后恢复)")
