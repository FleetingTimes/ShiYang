"""2.0.13 回归：侧栏分组容器不得短暂作为顶层窗口闪现。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v213_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "windows"  # 该用例需与真实 Windows 顶层窗口行为一致

from PyQt6.QtCore import QObject, QEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

mw = None
spy = None
try:
    # 构造 3 个脚本 + 2 个展开分组，覆盖原先「展开分组先 setHidden(False) 再 addWidget」的路径
    profiles = {}
    for name in ("甲", "乙", "丙"):
        p = config.new_profile()
        p["rules"][0]["templates"] = []
        profiles[name] = p
    config.save_profiles(profiles)
    nav = config.load_nav()
    nav["groups"] = ["日常", "扩展"]
    nav["top"] = ["日常", "扩展", "全局", "设置"]
    nav["children"] = {"日常": ["甲", "乙"], "扩展": ["丙"]}
    nav["expanded"] = {"日常": True, "扩展": True}
    config.save_nav(nav)

    class TopLevelSpy(QObject):
        def __init__(self):
            super().__init__()
            self.shows = []

        def eventFilter(self, obj, ev):
            try:
                if ev.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.parent() is None:
                    self.shows.append((type(obj).__name__, obj.windowTitle()))
            except RuntimeError:
                pass
            return False

    spy = TopLevelSpy()
    app._v213_spy = spy  # 保活，避免事件过滤器在退出阶段悬垂
    app.installEventFilter(spy)
    mw = MainWindow()
    mw.show()
    assert len(spy.shows) == 1 and spy.shows[0][0] == "MainWindow", spy.shows
    print("[PASS] 启动期只有 MainWindow 一个顶层窗口，无分组容器闪现")

    # 反复重建侧栏也不得产生额外顶层窗口，且容器 parent 与显隐状态正确
    spy.shows.clear()
    for _ in range(3):
        mw._rebuild_nav()
    assert spy.shows == [], spy.shows
    for group, (btn, child_box, _layout) in mw.group_widgets.items():
        assert child_box.parent() is mw.groups_layout.parentWidget(), (group, child_box.parent())
        assert child_box.isHidden() is False, group
    print("[PASS] 多次重建侧栏无顶层闪现，分组容器均挂在侧栏且展开正确")

    # 收起 / 展开仍正常工作
    mw.toggle_group("日常")
    assert mw.group_widgets["日常"][1].isHidden()
    mw.toggle_group("日常")
    assert not mw.group_widgets["日常"][1].isHidden()
    assert spy.shows == [], spy.shows
    print("[PASS] 分组展开/收起交互正常且无顶层闪现")
    print("ALL PASS")
finally:
    if spy is not None:
        app.removeEventFilter(spy)
    if mw is not None:
        mw.close()
    shutil.rmtree(TMP, ignore_errors=True)
