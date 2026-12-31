"""检查上限/检查间隔同行与「识别前等待」回归"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_prewait_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QAbstractSpinBox, QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, worker  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

rng = np.random.default_rng(20261228)
TPL_A = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
CLIENT = (0, 0, 200, 140)
blank = rng.integers(20, 235, (140, 200, 3), dtype=np.uint8)
stable = blank.copy()
stable[10:26, 10:26] = TPL_A
tpl_dir = config.profile_template_dir("测试副本")
tpl_dir.mkdir(parents=True, exist_ok=True)
ok, buf = cv2.imencode(".png", TPL_A)
assert ok
buf.tofile(str(tpl_dir / "a.png"))

# --- 1. 配置清洗与往返 ---
rule = config._merge_rule({
    "name": "等待后识别", "templates": ["a.png"],
    "pre_check_delay_ms": 350, "repeat_limit": 5, "check_interval_ms": 100,
})
assert rule["pre_check_delay_ms"] == 350
config.save_profiles({"测试副本": config.normalize_profile({"rules": [rule]})})
assert config.load_profiles()["测试副本"]["rules"][0]["pre_check_delay_ms"] == 350
print("[PASS] pre_check_delay_ms 配置清洗与读写往返")

# --- 2. UI 同行布局与控件往返 ---
main = MainWindow()
main.show()
assert "测试副本" in main.pages
page = main.pages["测试副本"]
page.set_edit_mode(True)
main.select_page("测试副本")
app.processEvents()

assert page.chk_repeat.text() == "检查上限"
assert page.spin_pre_wait.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
# 检查上限与检查间隔位于同一 QHBoxLayout，且上限在左、间隔在右
repeat_parent = page.spin_repeat.parentWidget()
interval_parent = page.spin_check_interval.parentWidget()
assert repeat_parent is interval_parent
assert page.chk_repeat.parentWidget() is repeat_parent
assert page.chk_repeat.geometry().x() < page.spin_check_interval.geometry().x()
assert page.spin_repeat.geometry().x() < page.spin_check_interval.geometry().x()

page.spin_pre_wait.setValue(420)
page.spin_repeat.setValue(7)
page.spin_check_interval.setValue(150)
cfg = page.current_config()
r0 = cfg["rules"][0]
assert r0["pre_check_delay_ms"] == 420
assert r0["repeat_limit"] == 7 and r0["check_interval_ms"] == 150
page._load_rule_to_form(r0)
assert page.spin_pre_wait.value() == 420
assert main.add_profile("新副本", "daily")
new_page = main.pages["新副本"]
assert new_page.spin_pre_wait.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
assert new_page.chk_repeat.text() == "检查上限"
print("[PASS] 检查上限/检查间隔同行，识别前等待控件与新增副本一致")

# --- 3. 执行器端到端：等待期间不消耗检查次数、不提前截图 ---
clicks = []


class FakeCap:
    """模拟前 300ms 画面未稳定，之后目标图才出现"""

    def __init__(self, ready_at):
        self.ready_at = ready_at
        self.calls = 0
        self.first_grab_at = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def grab(self, rect):
        x, y, ww, hh = rect
        if self.first_grab_at is None:
            self.first_grab_at = time.monotonic()
        self.calls += 1
        frame = stable if time.monotonic() >= self.ready_at else blank
        return frame[y:y + hh, x:x + ww].copy()


cap = FakeCap(time.monotonic() + 0.30)
worker.ScreenCapture = lambda: cap
worker.window.is_valid = lambda h: True
worker.window.client_rect = lambda h: CLIENT
worker.window.title = lambda h: "FakeGame"
worker.window.activate = lambda h: True
worker.window.target_is_elevated = lambda h: False
worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": clicks.append((x, y)) or {"ok": True}

rules = [{
    "name": "等待后识别", "enabled": True,
    "templates": ["a.png"], "threshold": 0.85,
    "repeat_check": True, "repeat_limit": 2, "check_interval_ms": 80,
    "pre_check_delay_ms": 320, "delay_ms": 0,
    "jump_to": -1,
    "action": {"type": "click", "click_basis": "template", "template_click_points": {}},
}]
wk = worker.AutomationWorker(
    {"hwnd": 123, "interval_ms": 30, "save_logs": False,
     "input_method": "message", "activate_before_action": True},
    rule_items=[(config._merge_rule(rules[0]), [str(tpl_dir / "a.png")])],
    profile_name="测试副本",
)
logs = []
wk.log.connect(logs.append)
t0 = time.monotonic()
wk.run()
elapsed = time.monotonic() - t0
assert any("识别前等待 320ms" in line for line in logs), logs
assert cap.calls == 1, f"等待期间不应截图，实际 {cap.calls} 次"
assert cap.first_grab_at is not None and cap.first_grab_at - t0 >= 0.30
assert wk.step_stats[0]["checks"] == 1, wk.step_stats
assert wk.step_stats[0]["hits"] == 1 and len(clicks) == 1
assert elapsed >= 0.30, elapsed
assert wk.step_stats[0]["duration_ms"] >= 300
print(f"[PASS] 识别前等待 {elapsed:.2f}s：不截图、不耗上限、等待后首次即命中")

print("ALL PASS")
