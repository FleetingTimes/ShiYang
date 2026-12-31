"""每张识别图独立限制区域（template_regions）回归测试"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_regions_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app = QApplication.instance() or QApplication([])

from app import config, worker  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

# --- 合成两张不同模板，分别位于画面两侧 ---
rng = np.random.default_rng(20261228)
TPL_A = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
TPL_B = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
SCREEN = rng.integers(20, 235, (140, 200, 3), dtype=np.uint8)
SCREEN[15:31, 20:36] = TPL_A
SCREEN[90:106, 130:146] = TPL_B
REGION_A = [10, 5, 50, 50]
REGION_B = [110, 75, 60, 50]
CLIENT = (0, 0, 200, 140)

def save_png(path: Path, img: np.ndarray):
    """中文路径安全写图：imencode + tofile"""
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

# --- 1. 配置清洗与旧 region 迁移 ---
migrated = config._merge_rule({
    "templates": ["a.png", "b.png"], "region": [10, 5, 50, 50], "threshold": 0.85
})
assert "region" not in migrated
assert migrated["template_regions"] == {"a.png": REGION_A, "b.png": REGION_A}
cleaned = config._merge_rule({
    "templates": ["a.png", "b.png"],
    "template_regions": {"a.png": REGION_A, "b.png": [0, 0, 0, 0], "ghost.png": [1, 1, 5, 5]},
})
assert cleaned["template_regions"] == {"a.png": REGION_A}, cleaned["template_regions"]
gr = config.normalize_global_detect({
    "rules": [{"templates": ["b.png"], "region": REGION_B, "threshold": 0.90}]
})["rules"][0]
assert "region" not in gr and gr["template_regions"] == {"b.png": REGION_B}
print("[PASS] 配置清洗与旧版步骤级 region 自动迁移")

# --- 2. _match_rule 按每张图自己的区域匹配并换算坐标 ---
rule = {"threshold": 0.85, "template_regions": {"a.png": REGION_A, "b.png": REGION_B}}
hit, region = worker.AutomationWorker._match_rule(
    SCREEN, CLIENT, rule, [TPL_A, TPL_B], ["a.png", "b.png"], [0.9, 0.9]
)
assert hit is not None and hit[5] == 0, hit
assert region == (10, 5, 50, 50), region
assert (hit[1], hit[2], hit[3], hit[4]) == (10, 10, 16, 16), hit

# A 的区域里没有 A -> 不命中；B 在自己区域里命中
rule2 = {"threshold": 0.85, "template_regions": {"a.png": [0, 0, 10, 10], "b.png": REGION_B}}
hit2, region2 = worker.AutomationWorker._match_rule(
    SCREEN, CLIENT, rule2, [TPL_A, TPL_B], ["a.png", "b.png"], [0.9, 0.9]
)
assert hit2 is not None and hit2[5] == 1, hit2
assert region2 == (110, 75, 60, 50), region2
assert (hit2[1], hit2[2]) == (20, 15), hit2
no_hit, _ = worker.AutomationWorker._match_rule(
    SCREEN, CLIENT, {"template_regions": {"a.png": [0, 0, 10, 10]}},
    [TPL_A], ["a.png"], [0.9]
)
assert no_hit is None
print("[PASS] 逐图独立限制区域匹配与命中坐标换算")

# --- 3. 执行器端到端：点击中心按命中图的区域换算 + 图级跳转 ---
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
worker.window.client_rect = lambda h: CLIENT
worker.window.title = lambda h: "FakeGame"
worker.window.target_is_elevated = lambda h: False
worker.window.activate = lambda h: True
worker.input_sim.is_admin = lambda: True

step_rule = config._merge_rule({
    "name": "双图分流",
    "enabled": True,
    "templates": ["a.png", "b.png"],
    "threshold": 0.85,
    "template_regions": {"a.png": [0, 0, 10, 10], "b.png": REGION_B},
    "template_jumps": {"b.png": -1},
    "repeat_check": True,
    "repeat_limit": 2,
    "check_interval_ms": 10,
    "action": {"type": "click", "click_point": [], "offset_x": 0, "offset_y": 0,
               "offset_range_x": 0, "offset_range_y": 0},
})
w = worker.AutomationWorker(
    {"hwnd": 123, "interval_ms": 10, "activate_before_action": False, "input_method": "message"},
    [(step_rule, [str(tpl_dir / "a.png"), str(tpl_dir / "b.png")])],
    {"enabled": False},
)
logs = []
w.log.connect(logs.append)
w.run()
# B 位于客户区 (130, 90)，16x16 中心为 (138, 98)
assert clicks == [(138, 98)], clicks
assert any("b.png" in line for line in logs), logs
print("[PASS] 执行器：按图级区域命中 B，点击中心与图级跳转正确")

# --- 4. 全局抢占同样使用图级区域 ---
g_clicks = []
worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": g_clicks.append((x, y)) or {"ok": True}
g_rule = config._merge_global_rule({
    "name": "全局B", "enabled": True, "templates": ["b.png"], "threshold": 0.85,
    "template_regions": {"b.png": REGION_B},
})
gw = worker.AutomationWorker(
    {"hwnd": 123, "interval_ms": 10, "activate_before_action": False, "input_method": "message"},
    [],
    {"enabled": True, "cooldown_ms": 0,
     "rules": [g_rule], "_template_paths": [str(g_dir / "b.png")]},
)
gw._load_global_rules()
gw._running = True
taken = gw._try_global(SCREEN, CLIENT, 123, 1)
gw._running = False
assert taken and g_clicks == [(138, 98)], (taken, g_clicks)
print("[PASS] 全局抢占使用单图限制区域")

# --- 5. UI 往返：选中图切换、编辑、应用到全部、删图清理 ---
(APP_ROOT / "profiles.json").write_text(
    '{"profiles": {"测试副本": {}}}', encoding="utf-8"
)
mw = MainWindow()
p = mw.pages["测试副本"]
p.set_edit_mode(True)
p.load_config({
    "interval_ms": 200, "loop_enabled": False, "loop_count": 1, "global_detect": True,
    "rules": [{
        "name": "步骤1", "enabled": True, "templates": ["a.png", "b.png"], "threshold": 0.85,
        "template_regions": {"a.png": REGION_A, "b.png": REGION_B},
        "action": {"type": "click", "click_point": [], "offset_x": 0, "offset_y": 0,
                   "offset_range_x": 0, "offset_range_y": 0},
    }],
})
assert [s.value() for s in p.region_inputs] == REGION_A
p._select_template(1)
assert [s.value() for s in p.region_inputs] == REGION_B
p.region_inputs[0].setValue(120)
assert p.current_config()["rules"][0]["template_regions"]["b.png"] == [120, 75, 60, 50]
assert p.current_config()["rules"][0]["template_regions"]["a.png"] == REGION_A
p.apply_region_to_all()
assert p.current_config()["rules"][0]["template_regions"] == {
    "a.png": [120, 75, 60, 50], "b.png": [120, 75, 60, 50]
}
p.remove_template_at(1)
assert "b.png" not in p.current_config()["rules"][0]["template_regions"]

g = mw.global_detect_page
g.load_config(config.normalize_global_detect({
    "enabled": True, "cooldown_ms": 800,
    "rules": [{"templates": ["b.png"], "threshold": 0.90, "template_regions": {"b.png": REGION_B}}],
}))
g.set_edit_mode(True)  # 全局页默认只读，限制区域改动需在编辑态
assert [s.value() for s in g.region_inputs] == REGION_B
g.region_inputs[1].setValue(80)
assert g.rules[0]["template_regions"]["b.png"] == [110, 80, 60, 50]
print("[PASS] 副本页/全局页 UI 选中图区域切换、应用到全部与删除同步")
mw.close()
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
