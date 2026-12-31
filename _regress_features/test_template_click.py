"""跟随识别图移动点击（click_basis / template_click_points）回归测试"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_click_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, screenshot, worker  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

rng = np.random.default_rng(20261228)
TPL_A = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
TPL_B = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
CLIENT = (0, 0, 200, 140)


def make_screen(ax, ay, bx, by):
    img = rng.integers(20, 235, (140, 200, 3), dtype=np.uint8)
    img[ay:ay + 16, ax:ax + 16] = TPL_A
    img[by:by + 16, bx:bx + 16] = TPL_B
    return img


def save_png(path: Path, img: np.ndarray):
    ok, buf = cv2.imencode(".png", img)
    assert ok
    buf.tofile(str(path))


tpl_dir = config.profile_template_dir("测试副本")
tpl_dir.mkdir(parents=True, exist_ok=True)
save_png(tpl_dir / "a.png", TPL_A)
save_png(tpl_dir / "b.png", TPL_B)
g_dir = APP_ROOT / "assets" / "templates" / config.GLOBAL_TEMPLATE_DIR
g_dir.mkdir(parents=True, exist_ok=True)
save_png(g_dir / "b.png", TPL_B)

# --- 1. 配置清洗与旧版 click_point 兼容 ---
old = config._merge_rule({"templates": ["a.png"], "action": {"click_point": [568, 306]}})
assert old["action"]["click_basis"] == "client" and old["action"]["click_point"] == [568, 306]
assert config.new_rule()["action"]["click_basis"] == "template"
cleaned = config._merge_rule({
    "templates": ["a.png", "b.png"],
    "action": {
        "click_basis": "template",
        "template_click_points": {
            "a.png": [3, 4], "b.png": [12, 2], "ghost.png": [1, 1], "bad.png": "x",
        },
        "click_point": [568, 306],
    },
})
assert cleaned["action"]["template_click_points"] == {"a.png": [3, 4], "b.png": [12, 2]}
assert cleaned["action"]["click_basis"] == "template"
print("[PASS] 配置清洗与旧版固定点击点兼容")

# --- 2. 落点换算：跟随识别图，图移动时点击点跟着走 ---
act = {
    "click_basis": "template",
    "template_click_points": {"a.png": [3, 4], "b.png": [12, 2]},
    "offset_x": 5, "offset_y": -2, "offset_range_x": 0, "offset_range_y": 0,
}
assert worker.AutomationWorker.resolve_action_point(
    CLIENT, (20, 15, 60, 60), 0, 0, 16, 16, act, "a.png"
) == (28, 17)  # 20+3+5, 15+4-2
assert worker.AutomationWorker.resolve_action_point(
    CLIENT, (70, 95, 60, 60), 0, 0, 16, 16, act, "a.png"
) == (78, 97)  # 图从 (20,15) 移到 (70,95)，落点同步移动
assert worker.AutomationWorker.resolve_action_point(
    CLIENT, (70, 95, 60, 60), 0, 0, 16, 16, act, "b.png"
) == (87, 95)
# 未给该图设点 -> 退回图中心 + 固定偏移
assert worker.AutomationWorker.resolve_action_point(
    CLIENT, (70, 95, 60, 60), 0, 0, 16, 16, act, "c.png"
) == (83, 101)
client_act = {"click_basis": "client", "click_point": [568, 306], "offset_x": 2, "offset_y": -3}
assert worker.AutomationWorker.resolve_action_point(
    CLIENT, (20, 15, 60, 60), 0, 0, 16, 16, client_act, "a.png"
) == (570, 303)
print("[PASS] 图内相对点击点跟随图片移动 + 固定/随机偏移叠加")

# --- 3. 端到端执行：连续两帧识别图移动，点击点跟着移动 ---
frames = [make_screen(20, 15, 130, 90), make_screen(60, 30, 100, 105)]
clicks = []

class FakeCap:
    idx = 0
    def __enter__(self): return self
    def __exit__(self, *_a): pass
    def grab(self, rect):
        img = frames[min(FakeCap.idx, len(frames) - 1)]
        FakeCap.idx += 1
        return img[rect[1]:rect[1] + rect[3], rect[0]:rect[0] + rect[2]].copy()

worker.ScreenCapture = FakeCap
worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": clicks.append((x, y)) or {"ok": True}
worker.window.is_valid = lambda h: True
worker.window.client_rect = lambda h: CLIENT
worker.window.title = lambda h: "Fake"
worker.window.target_is_elevated = lambda h: False
worker.window.activate = lambda h: True
worker.input_sim.is_admin = lambda: True

rule = {
    "name": "跟随点击", "enabled": True, "templates": ["a.png", "b.png"],
    "template_thresholds": {"a.png": 0.9, "b.png": 0.9},
    "threshold": 0.9, "jump_to": -1, "repeat_check": True, "repeat_limit": 1,
    "check_interval_ms": 1, "delay_ms": 0,
    "action": {
        "type": "click", "click_basis": "template",
        "template_click_points": {"a.png": [3, 4], "b.png": [12, 2]},
        "offset_x": 0, "offset_y": 0, "offset_range_x": 0, "offset_range_y": 0,
    },
}
w = worker.AutomationWorker(
    {"hwnd": 123, "interval_ms": 10, "loop_enabled": True, "loop_count": 2,
     "activate_before_action": False, "input_method": "message"},
    [(rule, [str(tpl_dir / "a.png"), str(tpl_dir / "b.png")])], {"enabled": False},
)
w.run()
assert clicks == [(23, 19), (63, 34)], clicks
print("[PASS] 端到端：识别图移动两帧，点击点逐帧跟随")

# --- 4. 全局抢占同样按识别图相对点点击 ---
g_clicks = []
worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": g_clicks.append((x, y)) or {"ok": True}
g_rule = {
    "name": "全局", "enabled": True, "templates": ["b.png"], "threshold": 0.9,
    "template_click_points": {"b.png": [12, 2]}, "click_basis": "template",
    "action": {
        "type": "click", "click_basis": "template",
        "template_click_points": {"b.png": [12, 2]},
        "offset_x": 0, "offset_y": 0, "offset_range_x": 0, "offset_range_y": 0,
    },
}
gw = worker.AutomationWorker(
    {"hwnd": 123, "interval_ms": 10, "activate_before_action": False, "input_method": "message"},
    [(rule, [str(tpl_dir / "a.png"), str(tpl_dir / "b.png")])],
    {"enabled": True, "cooldown_ms": 0, "rules": [g_rule], "_template_paths": [str(g_dir / "b.png")]},
)
gw._running = True
gw._load_global_rules()
assert gw._try_global(make_screen(20, 15, 130, 90), CLIENT, 123, 1)
assert g_clicks == [(142, 92)], g_clicks
print("[PASS] 全局抢占按识别图相对点点击")

# --- 5. UI 往返：基准切换、逐图点选、应用到全部 ---
from app.ui import GlobalDetectPage, ProfilePage  # noqa: E402

mw = MainWindow()
mw.show()

mw.bound_hwnd = lambda: 1

ui_cfg = config.normalize_profile({
    "rules": [{
        "name": "跟随点击", "enabled": True, "templates": ["a.png", "b.png"],
        "action": {
            "type": "click", "click_basis": "template",
            "template_click_points": {"a.png": [3, 4]},
        },
    }]
})
p = ProfilePage("测试副本", ui_cfg, mw)
p.show()
p.set_edit_mode(True)
assert p.combo_click_basis.currentData() == "template"
assert (p.spin_click_x.value(), p.spin_click_y.value()) == (3, 4)
assert p.btn_apply_click_all.isEnabled()  # 两张图

p._select_template(1)
assert (p.spin_click_x.value(), p.spin_click_y.value()) == (0, 0)  # b.png 未设点
p.spin_click_x.setValue(12)
p.spin_click_y.setValue(2)
assert p.rules[0]["action"]["template_click_points"]["b.png"] == [12, 2]
p.apply_click_to_all_templates()
assert p.rules[0]["action"]["template_click_points"] == {"a.png": [12, 2], "b.png": [12, 2]}

screenshot.capture_template_click_point = lambda image, prof, name, initial_point=None, parent=None: (7, 8)
p._select_template(0)
p.capture_click_point()
assert p.rules[0]["action"]["template_click_points"] == {"a.png": [7, 8], "b.png": [12, 2]}

# 切换固定窗口基准：保留原客户区点击点与逐图点
p.combo_click_basis.setCurrentIndex(p.combo_click_basis.findData("client"))
screenshot.capture_click_point = lambda hwnd, prof, hint_rect=None, initial_point=None, parent=None: (100, 200)
p.capture_click_point()
assert p.rules[0]["action"]["click_basis"] == "client"
assert p.rules[0]["action"]["click_point"] == [100, 200]
assert p.rules[0]["action"]["template_click_points"] == {"a.png": [7, 8], "b.png": [12, 2]}
p.combo_click_basis.setCurrentIndex(p.combo_click_basis.findData("template"))
assert (p.spin_click_x.value(), p.spin_click_y.value()) == (7, 8)
assert p.rules[0]["action"]["click_point"] == [100, 200]

# 全局检测页同样支持
g_cfg = config.normalize_global_detect({
    "rules": [{"name": "全局跟随", "enabled": True, "templates": ["b.png"],
               "action": {"type": "click", "click_basis": "template",
                          "template_click_points": {"b.png": [9, 3]}}}]
})
g = GlobalDetectPage(g_cfg, mw)
g.show()
g.set_edit_mode(True)  # 全局页默认只读，点选需在编辑态
assert g.combo_click_basis.currentData() == "template"
assert (g.spin_click_x.value(), g.spin_click_y.value()) == (9, 3)
g.capture_click_point()
assert g.rules[0]["action"]["template_click_points"]["b.png"] == [7, 8]
print("[PASS] 界面基准切换、逐图点选、应用到全部与全局页同步")
print("ALL PASS")
