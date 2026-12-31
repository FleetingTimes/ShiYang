"""日志落盘、按步统计与固定窗口位置 回归测试"""
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(__file__).resolve().parent / "data_logpos"
if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True)
os.environ["APPDATA"] = str(TMP)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from PyQt6.QtWidgets import QApplication

app = QApplication(sys.argv)
from app import config, input_sim, runlog, window, worker
from app.ui import MainWindow

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

# --- 1. RunLogger 落盘、开关与过期清理 ---
logs_dir = config.log_dir()
today = datetime.now().strftime("%Y-%m-%d")
today_file = logs_dir / f"ShiYang_{today}.log"
log = runlog.RunLogger(enabled=True, keep_days=3, profile="示例1")
log.write("第 1 次执行：[开始] -> click")
assert today_file.is_file(), "日志文件未创建"
text = today_file.read_text(encoding="utf-8")
assert " [" + "示例1" + "] 第 1 次执行" in text, text
assert datetime.now().strftime("%Y-%m-%d %H:%M") in text, text
disabled = runlog.RunLogger(enabled=False, profile="示例2")
disabled.write("不应写入")
assert "不应写入" not in today_file.read_text(encoding="utf-8")
old = logs_dir / "ShiYang_2020-01-01.log"
old.write_text("old", encoding="utf-8")
os.utime(old, (time.time() - 30 * 86400, time.time() - 30 * 86400))
assert config.prune_logs(3) >= 1 and not old.exists()
print("[PASS] RunLogger 按日落盘、副本标记、关闭落盘与过期清理")

# --- 2. 执行器按步统计 + 日志落盘 ---
TMP_IMG = TMP / "step.png"
MISS_IMG = TMP / "miss.png"
rng = np.random.default_rng(2026)
tpl = rng.integers(30, 220, (16, 16, 3), dtype=np.uint8)
miss_tpl = rng.integers(0, 255, (16, 16, 3), dtype=np.uint8)
cv2.imwrite(str(TMP_IMG), tpl)
cv2.imwrite(str(MISS_IMG), miss_tpl)
SCREEN = np.full((80, 120, 3), 128, dtype=np.uint8)
SCREEN[10:26, 20:36] = tpl
client = (0, 0, 120, 80)


class FakeCap:
    def __init__(self, *_a, **_kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def grab(self, rect):
        return SCREEN[rect[1]:rect[1] + rect[3], rect[0]:rect[0] + rect[2]].copy()


clicks = []
worker.ScreenCapture = FakeCap
worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": clicks.append((x, y)) or {"ok": True}
worker.window.is_valid = lambda h: True
worker.window.client_rect = lambda h: client
worker.window.title = lambda h: "FakeGame"
worker.window.target_is_elevated = lambda h: False
worker.window.activate = lambda h: True
worker.input_sim.is_admin = lambda: True

rule_hit = {
    "name": "命中步", "enabled": True, "templates": ["step.png"], "threshold": 0.90,
    "jump_to": 0, "repeat_check": True, "repeat_limit": 3,
    "check_interval_ms": 10, "delay_ms": 0,
    "action": {"type": "click", "click_point": [50, 40], "offset_x": 0, "offset_y": 0,
               "offset_range_x": 0, "offset_range_y": 0},
}
rule_miss = dict(rule_hit, name="未命中步", threshold=0.90, repeat_limit=2,
                 action={"type": "none"})
cfg = {"hwnd": 123, "interval_ms": 20, "activate_before_action": False,
       "input_method": "message", "save_logs": True, "log_keep_days": 3}
w = worker.AutomationWorker(
    cfg,
    [(rule_hit, [str(TMP_IMG)]), (rule_miss, [str(MISS_IMG)])],
    {"enabled": False},
    profile_name="测试副本",
)
logs = []
errors = []
w.log.connect(logs.append)
w.error.connect(errors.append)
w.start()
w.wait(5000)
app.processEvents()
assert not errors, f"执行出错: {errors}"
assert clicks == [(50, 40)], f"点击坐标异常: {clicks}"
stats = {s["name"]: s for s in w.step_stats}
assert stats["命中步"]["hits"] == 1 and stats["命中步"]["executed"] == 1
assert stats["命中步"]["checks"] >= 1 and stats["命中步"]["duration_ms"] >= 0
assert stats["未命中步"]["checks"] == 2 and stats["未命中步"]["skipped"] == 1
assert stats["未命中步"]["hits"] == 0 and stats["未命中步"]["executed"] == 0
assert any("按步统计" in s for s in logs), logs
assert any("命中步" in s and "执行 1" in s for s in logs), logs
file_text = today_file.read_text(encoding="utf-8")
assert "[测试副本] ===== 开始运行（测试副本） =====" in file_text, file_text
assert "[测试副本] 按步统计" in file_text, file_text
print("[PASS] 按步统计（命中/执行/检查/跳过/用时）与日志落盘一致")

# 关闭落盘时不新增文件
before = today_file.read_text(encoding="utf-8")
w2 = worker.AutomationWorker(dict(cfg, save_logs=False),
                             [(rule_hit, [str(TMP_IMG)])], {"enabled": False})
w2.log.connect(lambda _s: None)
w2.start()
w2.wait(5000)
app.processEvents()
assert today_file.read_text(encoding="utf-8") == before, "关闭落盘后仍写入文件"
print("[PASS] 关闭日志落盘时零磁盘写入")

# --- 3. 固定窗口位置 Win32 调用参数 ---
calls = []
orig_set_pos = window.user32.SetWindowPos
orig_win_rect = window.window_rect
orig_client_rect = window.client_rect
state = {"cli": (108, 116, 300, 200)}
window.window_rect = lambda h: (state["cli"][0] - 8, state["cli"][1] - 26,
                                state["cli"][2] + 20, state["cli"][3] + 50)
window.client_rect = lambda h: state["cli"]


def fake_set_pos(h, ins, x, y, cx, cy, flags):
    calls.append((x, y, cx, cy, flags))
    state["cli"] = (x + 8, y + 26, state["cli"][2], state["cli"][3])
    return 1


window.user32.SetWindowPos = fake_set_pos
try:
    ok, cli = window.ensure_client_pos(123, 200, 150)
    assert ok and calls == [(192, 124, 0, 0,
                             window.SWP_NOSIZE | window.SWP_NOZORDER | window.SWP_NOACTIVATE)], calls
    assert cli == (200, 150, 300, 200)
finally:
    window.user32.SetWindowPos = orig_set_pos
    window.window_rect = orig_win_rect
    window.client_rect = orig_client_rect
print("[PASS] 固定位置：SetWindowPos 只移动不改大小、不抢焦点")

# --- 4. 设置页固定位置与日志选项往返 ---
main = MainWindow()
sp = main.settings_page
assert "force_window_pos" in config.GLOBAL_DEFAULT and "save_logs" in config.GLOBAL_DEFAULT
sp.check_force_pos.setChecked(True)
sp.spin_game_x.setValue(321)
sp.spin_game_y.setValue(123)
sp.spin_log_keep.setValue(14)
sp.check_save_logs.setChecked(False)
g = main.current_global()
assert g["force_window_pos"] is True and g["game_x"] == 321 and g["game_y"] == 123
assert g["log_keep_days"] == 14 and g["save_logs"] is False
main.save_global()
loaded = config.load_global()
assert loaded["force_window_pos"] is True and loaded["game_x"] == 321
assert loaded["log_keep_days"] == 14 and loaded["save_logs"] is False
print("[PASS] 设置页固定位置与日志配置读写往返")
print("ALL PASS")
