"""2.0.15 回归：1/2/5/6 四项修复。

1. 无识别图的纯 NOT 全局规则正常加载并生效；
2. 导入失败回滚脚本版本目录与 meta，且导航随 profiles 一起回滚；
5. 暂停期间冻结动作目标等待、NOT 连续确认与全局冷却计时；
6. 跳转目标为禁用/不存在步骤时输出明确日志。
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v215_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402
import numpy as np  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, worker  # noqa: E402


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


# --- 1. 纯 NOT 全局规则（零识别图） ---
print("=== 1 纯 NOT 全局规则 ===")
w = worker.AutomationWorker(_base_cfg(), dry_run=True)
w._running = True
w._cooldown_ms = 0
w._cooldown_until = 0.0
logs = []
w.log.connect(lambda t: logs.append(t))
gd = {
    "enabled": True, "cooldown_ms": 0, "rules": [{
        "name": "纯NOT全局", "enabled": True, "match_mode": "expr",
        "templates": [],
        "condition": {"op": "AND", "terms": [{"name": "不存在.png", "neg": True}]},
        "action": {"type": "none"},
    }], "_template_paths": [],
}
w.global_detect = gd
w._load_global_rules()
assert len(w._global_rules) == 1, w._global_rules
assert any("无需识别图即可生效" in line for line in logs), logs
frame = np.zeros((20, 20, 3), dtype=np.uint8)
assert w._try_global(frame, (0, 0, 20, 20), 1, 1) is True
assert any("纯 NOT 条件成立" in line for line in logs), logs
print("[PASS] 无识别图纯 NOT 全局规则加载并命中，日志明确提示")

# --- 2. 导入事务回滚（导航 + 脚本版本） ---
print("=== 2 导入事务回滚 ===")
profiles = config.load_profiles()
profiles["甲"] = config.new_profile()
config.save_profiles(profiles)
nav = config.load_nav()
nav["groups"] = ["日常", "回滚前分组"]
nav["children"] = dict(nav["children"], **{"回滚前分组": []})
config.save_nav(nav)
before_profiles = (config.user_dir() / "profiles.json").read_bytes()
ver_folder = config.script_version_dir()
ver_meta = config._script_version_meta_path()
before_ver_names = {p.name for p in ver_folder.glob("*.json") if p.name != "meta.json"}
before_ver_meta = ver_meta.read_bytes() if ver_meta.is_file() else None

pkg = TMP / "pkg.zip"
manifest = {"format": config.BUNDLE_FORMAT, "version": config.BUNDLE_VERSION,
            "profiles": ["甲"], "nav": {"groups": ["日常", "导入分组"], "children": {"导入分组": ["甲"]}}}
with zipfile.ZipFile(pkg, "w") as zf:
    zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    zf.writestr("profiles.json", json.dumps({"profiles": {"甲": config.new_profile()}}, ensure_ascii=False))
    zf.writestr("templates/导入分组/甲/pic.png", b"not-an-image")

orig_atomic = config._atomic_write_bytes
def fail_on_image(path, data):
    if str(path).endswith("pic.png"):
        raise OSError("模拟图片写入失败")
    return orig_atomic(path, data)
config._atomic_write_bytes = fail_on_image
try:
    try:
        config.import_config_bundle(pkg, import_global=False, restore_nav=True)
        raise AssertionError("应触发导入失败")
    except ValueError as e:
        assert "已回滚" in str(e), e
finally:
    config._atomic_write_bytes = orig_atomic
assert (config.user_dir() / "profiles.json").read_bytes() == before_profiles, "导航/脚本配置未完整回滚"
after_ver_names = {p.name for p in ver_folder.glob("*.json") if p.name != "meta.json"}
assert after_ver_names == before_ver_names, f"残留孤立脚本版本: {after_ver_names - before_ver_names}"
after_ver_meta = ver_meta.read_bytes() if ver_meta.is_file() else None
assert after_ver_meta == before_ver_meta, "版本元数据未回滚"
print("[PASS] 导入失败后导航、脚本配置、脚本版本与元数据均完整回滚")

# --- 5. 暂停期间计时冻结 ---
print("=== 5 暂停计时口径 ===")
w3 = worker.AutomationWorker(_base_cfg())
w3._running = True
w3.msleep = lambda ms: time.sleep(ms / 1000.0)
w3.resolve_target = lambda: (12345, "Fake", (0, 0, 100, 100))

# 5a: 动作目标等待期间暂停 0.5s，有效等待 200ms 不应在暂停中耗尽
black = np.zeros((100, 100, 3), dtype=np.uint8)
tpl = np.zeros((10, 10, 3), dtype=np.uint8)
tpl[5, 5] = 255  # 非恒定模板，避免纯色模板在零方差区域恒命中
target = np.zeros((100, 100, 3), dtype=np.uint8)
target[40:50, 40:50] = tpl
state = {"show_target": False}
class SwitchingCapture:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def grab(self, region):
        return target if state["show_target"] else black

def _pause_then_resume():
    time.sleep(0.04)
    w3.pause()
    time.sleep(0.55)
    w3.resume()
    state["show_target"] = True

t = threading.Thread(target=_pause_then_resume, daemon=True)
t.start()
found = w3._find_action_target(
    SwitchingCapture(), {"action_wait_ms": 350, "action_threshold": 0.5}, tpl,
    allow_global=False, step_no=1,
)
t.join(3)
assert found is not None, "暂停期间动作目标等待被 monotonic 超时耗尽"
print("[PASS] 动作目标等待在暂停期间冻结")

# 5b: 全局冷却在暂停期间不衰减
w3._cooldown_ms = 300
w3._cooldown_until = w3._active_mono() + 0.3
w3.pause()
time.sleep(0.45)
active_now = w3._active_mono()
w3.resume()
assert active_now < w3._cooldown_until, "暂停期间全局冷却被 monotonic 耗尽"
print("[PASS] 全局冷却在暂停期间冻结")

# 5c: NOT 连续确认接受外部 active_mono 时钟
neg_rule = {"name": "NOT确认", "match_mode": "expr", "threshold": 0.5,
            "condition": {"op": "AND", "terms": [{"name": "probe.png", "neg": True}]}}
neg_state = {}
hit1, _ = worker.AutomationWorker._match_rule(
    black, (0, 0, 100, 100), neg_rule, [tpl], ["probe.png"], [0.5],
    neg_state=neg_state, neg_confirm_ms=200, now=1.0,
)
assert hit1 is None
hit2, _ = worker.AutomationWorker._match_rule(
    black, (0, 0, 100, 100), neg_rule, [tpl], ["probe.png"], [0.5],
    neg_state=neg_state, neg_confirm_ms=200, now=1.1,
)
assert hit2 is None
hit3, _ = worker.AutomationWorker._match_rule(
    black, (0, 0, 100, 100), neg_rule, [tpl], ["probe.png"], [0.5],
    neg_state=neg_state, neg_confirm_ms=200, now=1.25,
)
assert hit3 is not None, "NOT 连续确认未使用传入的有效时钟"
print("[PASS] NOT 连续确认使用扣除暂停的有效时钟")

# --- 6. 跳转到禁用步骤的日志 ---
print("=== 6 跳转禁用步骤日志 ===")
cv2 = __import__("cv2")
tpl_path = TMP / "probe.png"
cv2.imwrite(str(tpl_path), np.zeros((10, 10, 3), dtype=np.uint8))
r1 = {"name": "第1步", "enabled": True, "threshold": 0.5, "repeat_limit": 1,
      "jump_to": 2, "action": {"type": "none"}}
r2 = {"name": "第2步(禁用)", "enabled": False, "threshold": 0.5, "action": {"type": "none"}}
w4 = worker.AutomationWorker(_base_cfg(), [(r1, [str(tpl_path)]), (r2, [])], dry_run=True)
w4.resolve_target = lambda: (12345, "Fake", (0, 0, 100, 100))
w4._sleep_interruptible = lambda *a, **k: True
errs = []
logs4 = []
w4.error.connect(lambda t: errs.append(t))
w4.log.connect(lambda t: logs4.append(t))
worker.ScreenCapture = lambda: FakeScreenCapture(np.zeros((100, 100, 3), dtype=np.uint8))
w4.run()
assert not errs, errs
assert any("跳转目标第 2 步不可用" in line for line in logs4), logs4
print("[PASS] 跳转到禁用步骤输出明确日志并顺序继续")
print("ALL PASS")
