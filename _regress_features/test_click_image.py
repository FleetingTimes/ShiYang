"""动作「点击图片」回归测试：命中识别图后二次识别目标图片并点击，支持独立限制范围"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_imgact_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, worker  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

rng = np.random.default_rng(20261228)
TPL_A = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
TPL_B = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
CLIENT = (0, 0, 200, 140)


def make_screen(ax=10, ay=10, bx=120, by=80):
    img = rng.integers(20, 235, (140, 200, 3), dtype=np.uint8)
    img[ay:ay + 16, ax:ax + 16] = TPL_A
    img[by:by + 16, bx:bx + 16] = TPL_B
    return img


def save_png(path: Path, img: np.ndarray):
    ok, buf = cv2.imencode(".png", img)
    assert ok
    buf.tofile(str(path))


tpl_dir = APP_ROOT / "assets" / "templates" / "测试副本"
tpl_dir.mkdir(parents=True, exist_ok=True)
save_png(tpl_dir / "a.png", TPL_A)
save_png(tpl_dir / "b.png", TPL_B)
g_dir = APP_ROOT / "assets" / "templates" / config.GLOBAL_TEMPLATE_DIR
g_dir.mkdir(parents=True, exist_ok=True)
save_png(g_dir / "b.png", TPL_B)

# --- 1. 配置清洗与持久化 ---
rule = config._merge_rule({
    "name": "点击目标",
    "templates": ["a.png"],
    "action": {
        "type": "click_image",
        "action_template": "b.png",
        "action_region": [80, 40, 100, 80],
        "action_threshold": 0.88,
        "action_wait_ms": 1500,
        "action_click_point": [4, 6],
        "offset_x": 2, "offset_y": -1,
    },
})
act = rule["action"]
assert act["type"] == "click_image"
assert act["action_template"] == "b.png"
assert act["action_region"] == [80, 40, 100, 80]
assert act["action_threshold"] == 0.88
assert act["action_wait_ms"] == 1500
assert act["action_click_point"] == [4, 6]
config.save_profiles({"测试副本": config.normalize_profile({"rules": [rule]})})
loaded = config.load_profiles()["测试副本"]["rules"][0]["action"]
assert loaded == act, (loaded, act)
bundle = TMP / "bundle.zip"
config.export_config_bundle(bundle)
config.save_profiles({})
config.import_config_bundle(bundle)
assert config.load_profiles()["测试副本"]["rules"][0]["action"] == act
print("[PASS] click_image 配置清洗、保存、导入导出往返")

# --- 2. 目标图加载与落点换算 ---
w = worker.AutomationWorker(
    {"hwnd": 0, "interval_ms": 50, "save_logs": False},
    rule_items=[(rule, [str(tpl_dir / "a.png")])],
    profile_name="测试副本",
)
logs = []
w.log.connect(logs.append)
tpl, name = w._load_action_image(act, "测试副本")
assert tpl is not None and name == "b.png"
assert w._load_action_image({"type": "click_image", "action_template": ""}, "测试副本")[0] is None
assert w._load_action_image({"type": "click_image", "action_template": "nope.png"}, "测试副本")[0] is None
assert w._load_action_image({"type": "click"}, "测试副本")[0] is None
# region 是屏幕坐标 (80,40,100,80)，B 命中在裁剪区内 (40,40)，图内点 (4,6) + 固定偏移 (2,-1)
assert worker.AutomationWorker.resolve_action_image_point(
    (80, 40, 100, 80), 40, 40, 16, 16, act
) == (80 + 40 + 4 + 2, 40 + 40 + 6 - 1)
assert worker.AutomationWorker.resolve_action_image_point(
    (80, 40, 100, 80), 40, 40, 16, 16, {**act, "action_click_point": []}
) == (80 + 40 + 8 + 2, 40 + 40 + 8 - 1)
print("[PASS] 目标图加载、图内点击点与偏移换算")

# --- 3. 完整流程：识别 A -> 查 B（限制区域内）-> 点击 B ---
clicks = []


class FakeCap:
    def __init__(self, frames):
        self.frames = list(frames)
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def grab(self, rect):
        x, y, ww, hh = rect
        idx = min(self.calls, len(self.frames) - 1)
        self.calls += 1
        return self.frames[idx][y:y + hh, x:x + ww].copy()


def setup_env(frames):
    cap = FakeCap(frames)
    worker.ScreenCapture = lambda: cap
    worker.window.is_valid = lambda h: True
    worker.window.client_rect = lambda h: CLIENT
    worker.window.title = lambda h: "FakeGame"
    worker.window.activate = lambda h: True
    worker.window.target_is_elevated = lambda h: False
    worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": clicks.append((x, y, method)) or {"ok": True}
    return cap


def run_once(rule_data, frames, dry_run=False):
    clicks.clear()
    setup_env(frames)
    wk = worker.AutomationWorker(
        {"hwnd": 123, "interval_ms": 30, "save_logs": False,
         "input_method": "message", "activate_before_action": True},
        rule_items=[(rule_data, [str(tpl_dir / "a.png")])],
        profile_name="测试副本",
        dry_run=dry_run,
    )
    wk.log.connect(logs.append)
    wk.error.connect(logs.append)
    wk.run()
    return wk


simple_rule = config._merge_rule({
    "name": "测试点击图片",
    "templates": ["a.png"],
    "repeat_check": True,
    "repeat_limit": 1,
    "action": {
        "type": "click_image",
        "action_template": "b.png",
        "action_region": [80, 40, 100, 80],
        "action_threshold": 0.85,
        "action_wait_ms": 600,
    },
})
wk = run_once(simple_rule, [make_screen(10, 10, 120, 80)])
assert clicks == [(128, 88, "message")], clicks  # B 中心 = 120+8, 80+8
assert wk.step_stats[0]["executed"] == 1
assert any("点击图片「b.png」" in t for t in logs)
print("[PASS] 命中 A 后在 B 限制区域内找到 B 并点击 B 中心")

# --- 4. 目标图在限制区域外：不点击 ---
wk = run_once(simple_rule, [make_screen(10, 10, 20, 110)])
assert clicks == [], clicks
assert wk.step_stats[0]["executed"] == 0
assert any("未找到动作目标图片" in t for t in logs)
print("[PASS] 目标图落在限制区域外时不点击")

# --- 5. 目标图延迟出现：在等待窗口内命中并点击 ---
wk = run_once(simple_rule, [make_screen(10, 10, 20, 110), make_screen(10, 10, 120, 80)], dry_run=True)
assert clicks == [], clicks  # 试运行绝不注入
assert wk.step_stats[0]["executed"] == 1
assert any("[试运行]" in t and "点击图片「b.png」" in t for t in logs)
print("[PASS] 等待目标图出现 + 试运行不注入")

# --- 6. UI 往返：切换「点击图片」并显示目标图行 ---
main = MainWindow()
page = main.pages["测试副本"]
page.combo_action.setCurrentIndex(page.combo_action.findData("click_image"))
assert not page.click_image_tools_box.isHidden()
assert not page.action_image_box.isHidden()
assert page.key_box.isHidden()
assert not page.click_coord_box.isHidden()
assert page.combo_click_basis.isHidden()
assert page.btn_apply_click_all.isHidden()
assert page.lbl_click_coord.text() == "点击点:"
# 切回普通 click：跟随识别图 / 应用到全部 仍应显示并生效
page.combo_action.setCurrentIndex(page.combo_action.findData("click"))
assert not page.combo_click_basis.isHidden()
assert not page.btn_apply_click_all.isHidden()
assert page.lbl_click_coord.text() == "坐标:"
page.combo_action.setCurrentIndex(page.combo_action.findData("click_image"))
assert page.combo_click_basis.isHidden()
assert page.btn_apply_click_all.isHidden()
# 全局页同样隐藏
gpage = main.global_detect_page
gpage.combo_action.setCurrentIndex(gpage.combo_action.findData("click_image"))
assert gpage.combo_click_basis.isHidden()
assert gpage.btn_apply_click_all.isHidden()
gpage.combo_action.setCurrentIndex(gpage.combo_action.findData("click"))
assert not gpage.combo_click_basis.isHidden()
assert not gpage.btn_apply_click_all.isHidden()
page.action_template_name = "b.png"
page.action_region = [80, 40, 100, 80]
page.spin_action_threshold.setValue(0.88)
page.spin_action_wait.setValue(1500)
page._action_click_point = [4, 6]
page._refresh_action_image()
page._commit_current_rule()
assert page.rules[0]["action"]["action_template"] == "b.png"
assert page.rules[0]["action"]["action_click_point"] == [4, 6]
page.add_rule()
page.on_rule_selected(0)
assert page.action_template_name == "b.png"
assert page.action_region == [80, 40, 100, 80]
assert page.spin_action_threshold.value() == 0.88
assert page.spin_action_wait.value() == 1500
assert page._action_click_point == [4, 6]
print("[PASS] UI 切换、提交与切换规则往返")
print("ALL PASS")
