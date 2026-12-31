"""单图独立阈值与点击固定偏移 回归测试"""
import os
import sys
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(__file__).resolve().parent / "data_custom"
if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True)
os.environ["APPDATA"] = str(TMP)
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from PyQt6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app = QApplication(sys.argv)

from app import config, detector, worker

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT  # 隔离运行根目录，避免启动迁移触及项目/成品模板
from _seed_fixture import write_seed_profiles  # noqa: E402
write_seed_profiles(APP_ROOT / "profiles.json")  # 基础分组/脚本夹具

# --- 合成模板：画面中的目标与两张模板相似度均在 0.80~0.95 之间 ---
rng = np.random.default_rng(20261229)
BASE = rng.integers(20, 235, (24, 24, 3), dtype=np.uint8)
TARGET = np.clip(BASE.astype(np.int16) + rng.integers(-44, 44, BASE.shape, dtype=np.int16), 0, 255).astype(np.uint8)
NOISY = np.clip(BASE.astype(np.int16) + rng.integers(-44, 44, BASE.shape, dtype=np.int16), 0, 255).astype(np.uint8)
exact_path = TMP / "exact.png"
noisy_path = TMP / "noisy.png"
cv2.imwrite(str(exact_path), BASE)
cv2.imwrite(str(noisy_path), NOISY)
SCREEN = np.full((100, 160, 3), 128, dtype=np.uint8)
SCREEN[20:44, 50:74] = TARGET
score_exact = detector.find_template(SCREEN, BASE, 0.0)[0]
score_noisy = detector.find_template(SCREEN, NOISY, 0.0)[0]
assert 0.80 < score_exact < 0.95, f"合成相似度不符合预期: {score_exact:.3f}"
assert 0.80 < score_noisy < 0.95, f"合成相似度不符合预期: {score_noisy:.3f}"

# --- 1. detector.match_any_template 逐图阈值 ---
assert detector.match_any_template(SCREEN, [BASE, NOISY], 0.95) is None
assert detector.match_any_template(SCREEN, [BASE, NOISY], 0.95, [0.95, 0.85])[5] == 1
assert detector.match_any_template(SCREEN, [BASE, NOISY], 0.95, [0.80, 0.95])[5] == 0
print(f"[PASS] 单图阈值匹配：exact={score_exact:.3f}, noisy={score_noisy:.3f}")

# --- 2. 配置清洗 ---
rule = config._merge_rule({
    "threshold": 0.95,
    "templates": ["exact.png", "noisy.png"],
    "template_thresholds": {
        "noisy.png": 0.85,
        "exact.png": 0.95,        # 与规则阈值相同 -> 不单独存储
        "missing.png": 0.60,      # 不在识别图列表 -> 丢弃
        "bad.png": 0.10,          # 越界 -> 被裁剪到 0.50，仍应丢弃因不在列表
    },
    "action": {"type": "click", "click_point": [10, 10], "offset_x": 25, "offset_y": -10,
               "offset_range_x": 3, "offset_range_y": 0},
})
assert rule["template_thresholds"] == {"noisy.png": 0.85}, rule["template_thresholds"]
assert rule["action"]["offset_x"] == 25 and rule["action"]["offset_y"] == -10
assert config._merge_rule({"action": {"offset_x": -99999, "offset_y": 99999}})["action"] == {
    **config.new_rule()["action"], "offset_x": -9999, "offset_y": 9999
}
gr = config.normalize_global_detect({
    "enabled": True,
    "rules": [{"templates": ["a.png"], "threshold": 0.90,
               "template_thresholds": {"a.png": 0.77},
               "action": {"offset_x": -25, "offset_y": 12}}],
})["rules"][0]
assert gr["template_thresholds"] == {"a.png": 0.77} and gr["action"]["offset_x"] == -25
print("[PASS] 配置归一化：单图阈值与正负固定偏移清洗")

# --- 3. resolve_action_point 固定偏移 ---
client = (0, 0, 160, 100)
region = (0, 0, 160, 100)
act = {"click_point": [100, 80], "offset_x": 25, "offset_y": -10,
       "offset_range_x": 0, "offset_range_y": 0}
assert worker.AutomationWorker.resolve_action_point(client, region, 0, 0, 24, 24, act) == (125, 70)
act_center = {"click_point": [], "offset_x": 25, "offset_y": -10,
              "offset_range_x": 0, "offset_range_y": 0}
assert worker.AutomationWorker.resolve_action_point(client, region, 0, 0, 24, 24, act_center) == (37, 2)
print("[PASS] 固定偏移：可正可负，选点/模板中心均生效，与随机偏移叠加")

# --- 4. 执行器：单图阈值决定命中与否 ---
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

cfg_run = {"hwnd": 123, "interval_ms": 20, "activate_before_action": False, "input_method": "message"}
base_rule = {"name": "单图阈值步", "enabled": True, "templates": ["exact.png", "noisy.png"],
             "threshold": 0.95, "jump_to": -1, "repeat_check": True, "repeat_limit": 2,
             "check_interval_ms": 20, "delay_ms": 0,
             "action": {"type": "click", "click_point": [100, 80], "offset_x": 25, "offset_y": -10,
                        "offset_range_x": 0, "offset_range_y": 0}}

# 无单图覆盖 -> exact 0.89 < 0.95 且 noisy 刚才也是 0.89 < 0.95 -> 不命中
w0 = worker.AutomationWorker(cfg_run, [(dict(base_rule, template_thresholds={}),
                                        [str(exact_path), str(noisy_path)])], {"enabled": False})
logs0 = []
w0.log.connect(logs0.append)
w0.start(); w0.wait(5000); app.processEvents()
assert clicks == [], f"不应命中: {clicks}"

# 给 noisy 单独阈值 0.85 -> 命中且坐标含固定偏移 (+25, -10)
w1 = worker.AutomationWorker(cfg_run, [(dict(base_rule, template_thresholds={"noisy.png": 0.85}),
                                        [str(exact_path), str(noisy_path)])], {"enabled": False})
logs1 = []
errors1 = []
w1.log.connect(logs1.append)
w1.error.connect(errors1.append)
w1.start(); w1.wait(5000); app.processEvents()
assert clicks == [(125, 70)], f"固定偏移坐标异常: {clicks}, logs={logs1}, errors={errors1}"
assert any("noisy.png" in s and "0.85" in s for s in logs1), logs1
print("[PASS] 执行器单图阈值 + 固定偏移落点一致")

# --- 5. 全局检测同样支持单图阈值 ---
clicks.clear()
gd = {"enabled": True, "cooldown_ms": 0, "rules": [
    {"name": "全局", "enabled": True, "templates": ["exact.png", "noisy.png"],
     "threshold": 0.95, "template_thresholds": {"noisy.png": 0.85}, "delay_ms": 0,
     "action": {"type": "click", "click_point": [20, 30], "offset_x": -5, "offset_y": 7,
                "offset_range_x": 0, "offset_range_y": 0, "injection": ""}}
], "_template_paths": [str(exact_path), str(noisy_path)]}
w2 = worker.AutomationWorker(cfg_run, [], gd)
logs2 = []
w2.log.connect(logs2.append)
w2._load_global_rules()
w2._running = True
assert w2._try_global(SCREEN, client, 123, 1) is True
assert clicks == [(15, 37)], f"全局固定偏移异常: {clicks}"
assert any("[全局] 命中「noisy.png」" in s for s in logs2), logs2
print("[PASS] 全局检测单图阈值与固定偏移")

# --- 6. UI 往返：副本页与全局页 ---
from app import ui
mw = ui.MainWindow()
p = mw.pages["示例1"]
p.set_edit_mode(True)
p.template_names = ["exact.png", "noisy.png"]
p.template_thresholds = {}
p._refresh_template_cards(1)
p.spin_tpl_threshold.setValue(0.92)
p.spin_ox.setValue(25)
p.spin_oy.setValue(-10)
cfg_p = p.current_config()
assert cfg_p["rules"][0]["template_thresholds"] == {"noisy.png": 0.92}, cfg_p["rules"][0]["template_thresholds"]
assert cfg_p["rules"][0]["action"]["offset_x"] == 25 and cfg_p["rules"][0]["action"]["offset_y"] == -10
p._load_rule_to_form(cfg_p["rules"][0])
p._refresh_template_cards(1)  # 选中 noisy.png
assert abs(p.spin_tpl_threshold.value() - 0.92) < 1e-6 and p.spin_ox.value() == 25 and p.spin_oy.value() == -10
p.spin_tpl_threshold.setValue(0.0)  # 跟随
assert p.current_config()["rules"][0]["template_thresholds"] == {}

gp = mw.global_detect_page
gp.set_edit_mode(True)  # 全局页默认只读，阈值/偏移改动需先进入编辑态
gp.template_names = ["noisy.png"]
gp.template_thresholds = {}
gp._refresh_template_cards(0)
gp.spin_tpl_threshold.setValue(0.88)
gp.spin_ox.setValue(-15)
gp.spin_oy.setValue(9)
gcfg = gp.current_config()
assert gcfg["rules"][0]["template_thresholds"] == {"noisy.png": 0.88}
assert gcfg["rules"][0]["action"]["offset_x"] == -15 and gcfg["rules"][0]["action"]["offset_y"] == 9
gp._load_rule_to_form(gcfg["rules"][0])
assert abs(gp.spin_tpl_threshold.value() - 0.88) < 1e-6 and gp.spin_ox.value() == -15
print("[PASS] 副本页 / 全局页 UI 往返与「跟随」语义")
print("ALL PASS")
