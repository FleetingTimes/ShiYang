"""2.0.14 回归：三条 P0 修复。

1. 纯 NOT 组合条件命中（虚拟命中 tpl_idx=-1）不得抛 IndexError 中止运行；
2. 命中延时 + 识别图专属限制区域叠加时点击坐标不得偏移；
3. 重启程序前主动释放单实例锁，避免新进程撞上「已在运行」弹窗。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v214_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402
import numpy as np  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, input_sim, single_instance, worker  # noqa: E402
from app.ui import MainWindow  # noqa: E402


class FakeScreenCapture:
    def __init__(self, frame):
        self.frame = frame

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def grab(self, region):
        return self.frame


def _base_cfg():
    cfg = config.load_global()
    cfg["hwnd"] = 12345
    cfg["interval_ms"] = 50
    cfg["activate_before_action"] = False
    cfg["input_method"] = "sendinput"
    return cfg


# --- P0-1：纯 NOT 条件命中不得抛异常 ---
print("=== P0-1 纯 NOT 虚拟命中 ===")
tpl_path = TMP / "probe.png"
cv2 = __import__("cv2")
cv2.imwrite(str(tpl_path), np.zeros((10, 10, 3), dtype=np.uint8))

cfg = _base_cfg()
frame = np.zeros((600, 800, 3), dtype=np.uint8)
not_rule = {
    "name": "纯NOT步骤", "enabled": True, "match_mode": "expr",
    "condition": {"op": "AND", "terms": [{"name": "不存在.png", "neg": True}]},
    "action": {"type": "click", "click_point": [120, 90]}, "repeat_limit": 1, "jump_to": -2,
}
gd = {
    "enabled": True, "cooldown_ms": 60000, "rules": [{
        "name": "纯NOT全局", "enabled": True, "match_mode": "expr",
        "templates": ["probe.png"],
        "condition": {"op": "AND", "terms": [{"name": "不存在2.png", "neg": True}]},
        "action": {"type": "none"},
    }], "_template_paths": [str(tpl_path)],
}
w = worker.AutomationWorker(cfg, [(not_rule, [str(tpl_path)])], global_detect=gd, dry_run=True)
w.resolve_target = lambda: (12345, "Fake", (100, 100, 800, 600))
w._sleep_with_global = lambda *a, **k: None
w._sleep_interruptible = lambda *a, **k: True
errors = []
logs = []
w.error.connect(lambda t: errors.append(t))
w.log.connect(lambda t: logs.append(t))
orig_cap = worker.ScreenCapture
worker.ScreenCapture = lambda: FakeScreenCapture(frame)
try:
    w.run()
finally:
    worker.ScreenCapture = orig_cap
assert not errors, errors
assert any("纯 NOT 条件成立" in line for line in logs), logs
assert any("[试运行]" in line and "拟执行" in line for line in logs), logs
print("[PASS] 纯 NOT 全局/主流程命中不再抛 IndexError，流程正常结束")

# --- P0-2：命中延时 + 识别图限制区域点击坐标 ---
print("=== P0-2 命中延时与限制区域 ===")
client = (100, 100, 800, 600)
frame = np.zeros((600, 800, 3), dtype=np.uint8)
frame[210:220, 410:420] = 255  # 对应限制区域 [300,200,200,100] 内 (10,10)
tpl = np.zeros((10, 10, 3), dtype=np.uint8)
tpl[:, :] = 255
tpl_path2 = TMP / "target.png"
cv2.imwrite(str(tpl_path2), tpl)
rule = {
    "name": "区域步骤", "enabled": True, "threshold": 0.5,
    "template_regions": {"target.png": [300, 200, 200, 100]},
    "delay_ms": 40, "repeat_limit": 1, "jump_to": -2,
    "action": {"type": "click"},
}
captured = []
w2 = worker.AutomationWorker(_base_cfg(), [(rule, [str(tpl_path2)])])
w2.resolve_target = lambda: (12345, "Fake", client)
w2._sleep_with_global = lambda *a, **k: None
w2._sleep_interruptible = lambda *a, **k: True
w2._execute = lambda action, x, y, hwnd=None, method="sendinput": (
    captured.append((x, y)) or {"ok": True}
)
worker.ScreenCapture = lambda: FakeScreenCapture(frame)
orig_fg = worker.window.is_foreground
worker.window.is_foreground = lambda h: True  # 2.0.17：关闭前置时 sendinput 仅在前台注入
try:
    w2.run()
finally:
    worker.ScreenCapture = orig_cap
    worker.window.is_foreground = orig_fg
assert len(captured) == 1, captured
assert captured[0] == (405, 305), f"坐标偏移: 期望 (405, 305)，实际 {captured[0]}"
print(f"[PASS] 命中延时后限制区域坐标保持正确: {captured[0]}")

# --- P0-3：重启前释放单实例锁 ---
print("=== P0-3 重启与单实例锁 ===")
assert single_instance.acquire() is True
assert single_instance.acquire() is False
single_instance.release()
assert single_instance.acquire() is True

from PyQt6.QtCore import QProcess  # noqa: E402
state = {"lock_held_at_spawn": None, "window_visible_at_spawn": None, "calls": 0}
orig_spawn = QProcess.startDetached

def _spy_spawn(*args, **kwargs):
    state["calls"] += 1
    state["lock_held_at_spawn"] = single_instance._lock_handle is not None
    state["window_visible_at_spawn"] = mw.isVisible()
    return True, 12345

QProcess.startDetached = staticmethod(_spy_spawn)
mw = None
try:
    mw = MainWindow()
    mw.show()
    mw.restart_application()
finally:
    QProcess.startDetached = orig_spawn
    single_instance.release()
    if mw is not None:
        mw.close()
assert state["calls"] == 1, state
assert state["lock_held_at_spawn"] is False, "拉起新进程时旧进程仍持有锁"
assert state["window_visible_at_spawn"] is False, "拉起新进程时旧窗口尚未关闭"
assert single_instance.acquire() is True
single_instance.release()
print("[PASS] restart_application 先关窗口并释放锁，再拉起新进程")
print("ALL PASS")
