"""多图逻辑组合 AND / OR / NOT 回归测试"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_logic_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, worker, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

rng = np.random.default_rng(20261229)
TPL_A = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
TPL_B = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
CLIENT = (0, 0, 200, 140)


def make_screen(ax=None, ay=None, bx=None, by=None):
    img = rng.integers(20, 235, (140, 200, 3), dtype=np.uint8)
    if ax is not None:
        img[ay:ay + 16, ax:ax + 16] = TPL_A
    if bx is not None:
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
save_png(g_dir / "a.png", TPL_A)
save_png(g_dir / "b.png", TPL_B)

# --- 1. 配置清洗与往返 ---
cond = {
    "op": "AND",
    "terms": [
        {"type": "tpl", "name": "a.png", "neg": False},
        {"type": "tpl", "name": "b.png", "neg": True},
        {"type": "tpl", "name": "不存在.png", "neg": False},
    ],
}
rule = config._merge_rule({
    "name": "看到开始且无弹窗",
    "templates": ["a.png", "b.png"],
    "match_mode": "expr",
    "condition": cond,
    "not_confirm_ms": 250,
})
assert rule["match_mode"] == "expr"
assert rule["not_confirm_ms"] == 250
assert len(rule["condition"]["terms"]) == 2  # 不存在的图被剔除
assert rule["condition"]["terms"][1]["neg"] is True
config.save_profiles({"测试副本": config.normalize_profile({"rules": [rule]})})
reloaded = config.load_profiles()["测试副本"]["rules"][0]
assert reloaded["condition"] == rule["condition"]
assert reloaded["match_mode"] == "expr"
assert config._merge_rule({"templates": ["a.png"], "match_mode": "expr"})["match_mode"] == "any"
assert config._merge_rule({"templates": ["a.png"], "match_mode": "bad"})["match_mode"] == "any"
bundle = TMP / "bundle.zip"
config.export_config_bundle(bundle)
config.save_profiles({})
config.import_config_bundle(bundle)
assert config.load_profiles()["测试副本"]["rules"][0]["condition"] == rule["condition"]
print("[PASS] 组合条件配置清洗、持久化与导入导出往返")

# --- 2. _match_rule：any / all / expr AND+NOT / OR / 纯 NOT ---
paths = [str(tpl_dir / "a.png"), str(tpl_dir / "b.png")]
names = ["a.png", "b.png"]
thresholds = [0.85, 0.85]
tpls = [worker.load_template(p) for p in paths]

frame_both = make_screen(10, 10, 120, 80)
frame_only_a = make_screen(10, 10)
frame_only_b = make_screen(None, None, 120, 80)
frame_none = make_screen()

any_rule = {**rule, "match_mode": "any"}
all_rule = {**rule, "match_mode": "all"}
expr_rule = {**rule, "match_mode": "expr", "condition": {
    "op": "AND",
    "terms": [
        {"type": "tpl", "name": "a.png", "neg": False},
        {"type": "tpl", "name": "b.png", "neg": True},
    ],
}}
or_rule = {**rule, "match_mode": "expr", "condition": {
    "op": "OR",
    "terms": [
        {"type": "tpl", "name": "a.png", "neg": False},
        {"type": "tpl", "name": "b.png", "neg": False},
    ],
}}
pure_not = {**rule, "match_mode": "expr", "condition": {
    "op": "AND",
    "terms": [{"type": "tpl", "name": "b.png", "neg": True}],
}}

def hit_of(r, frame):
    return worker.AutomationWorker._match_rule(frame, CLIENT, r, tpls, names, thresholds)[0]

assert hit_of(any_rule, frame_only_a) is not None
assert hit_of(all_rule, frame_only_a) is None
assert hit_of(all_rule, frame_both) is not None
assert hit_of(expr_rule, frame_only_a) is not None          # A 在、B 不在 -> 命中
assert hit_of(expr_rule, frame_both) is None                # A 在、B 也在 -> NOT 失败
assert hit_of(expr_rule, frame_only_b) is None              # A 不在 -> 命中失败
assert hit_of(expr_rule, frame_none) is None
assert hit_of(or_rule, frame_only_b) is not None
assert hit_of(or_rule, frame_none) is None
virtual = hit_of(pure_not, frame_only_a)
assert virtual is not None and virtual[5] == -1             # 纯 NOT 虚拟命中
assert hit_of(pure_not, frame_both) is None
print("[PASS] any / all / AND+NOT / OR / 纯 NOT 判定正确")

# --- 3. 每图只匹配一次缓存 ---
orig_find = worker.find_template
call_count = {"n": 0}

def counted_find(screen, tpl, thr):
    call_count["n"] += 1
    return orig_find(screen, tpl, thr)

worker.find_template = counted_find
try:
    hit_of(expr_rule, frame_only_a)
finally:
    worker.find_template = orig_find
assert call_count["n"] == 2, call_count
print("[PASS] 一张截图内每张识别图只匹配一次（缓存生效）")

# --- 4. not_confirm_ms：NOT 连续未出现确认 ---
state = {}
assert worker.AutomationWorker._match_rule(
    frame_only_a, CLIENT, {**expr_rule, "not_confirm_ms": 120}, tpls, names, thresholds,
    neg_state=state, neg_confirm_ms=120,
)[0] is None  # 首次记录未出现时刻，尚未满 120ms
import time
time.sleep(0.15)
assert worker.AutomationWorker._match_rule(
    frame_only_a, CLIENT, {**expr_rule, "not_confirm_ms": 120}, tpls, names, thresholds,
    neg_state=state, neg_confirm_ms=120,
)[0] is not None
assert worker.AutomationWorker._match_rule(
    frame_both, CLIENT, {**expr_rule, "not_confirm_ms": 120}, tpls, names, thresholds,
    neg_state=state, neg_confirm_ms=120,
)[0] is None
print("[PASS] NOT 连续未出现确认时长生效，重新出现即清零")

# --- 5. 端到端 worker：组合条件命中后点击并输出组合判定日志 ---
clicks = []
logs = []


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


def run_once(rule_data, frames, global_detect=None):
    clicks.clear()
    logs.clear()
    setup_env(frames)
    wk = worker.AutomationWorker(
        {"hwnd": 123, "interval_ms": 25, "save_logs": False,
         "input_method": "message", "activate_before_action": True},
        rule_items=[(rule_data, paths)],
        global_detect=global_detect,
        profile_name="测试副本",
    )
    wk.log.connect(logs.append)
    wk.error.connect(logs.append)
    wk.run()
    return wk


e2e_rule = config._merge_rule({
    "name": "组合命中点击",
    "templates": ["a.png", "b.png"],
    "match_mode": "expr",
    "condition": expr_rule["condition"],
    "repeat_check": True,
    "repeat_limit": 3,
    "action": {"type": "click", "click_basis": "client", "click_point": [50, 50]},
})
# 第 1 帧 A+B 都在（不满足）-> 第 2 帧只有 A（满足）
wk = run_once(e2e_rule, [frame_both, frame_only_a])
assert clicks == [(50, 50, "message")], clicks
assert wk.step_stats[0]["hits"] == 1 and wk.step_stats[0]["checks"] == 2
assert any("组合判定" in t and "命中" in t for t in logs), logs
print("[PASS] 端到端：跳过不满足帧，条件成立后执行点击并打印组合判定日志")

# 上限内始终不满足 -> 不点击
wk = run_once(e2e_rule, [frame_both])
assert clicks == [] and wk.step_stats[0]["skipped"] == 1
print("[PASS] 上限内条件始终不成立时不误点")

# --- 6. 全局抢占同样支持组合条件 ---
g_rule = config._merge_global_rule({
    "name": "全局组合",
    "templates": ["a.png", "b.png"],
    "match_mode": "expr",
    "condition": expr_rule["condition"],
    "action": {"type": "click", "click_basis": "client", "click_point": [88, 66]},
})
gd = {"enabled": True, "cooldown_ms": 1000, "rules": [g_rule]}
wk = run_once(config._merge_rule({
    "name": "普通步", "templates": ["a.png"], "repeat_check": True, "repeat_limit": 1,
}), [frame_only_a], global_detect=gd)
assert clicks[0] == (88, 66, "message"), clicks  # 全局抢占优先，执行全局点击
assert wk.global_stats["takeovers"] == 1
print("[PASS] 全局抢占规则支持组合条件")

# --- 7. UI：两页组合行、条件对话框与表单往返 ---
main = ui.MainWindow()
main.show()
assert main.add_profile("组合副本", "日常")
page = main.pages["组合副本"]
page.set_edit_mode(True)
main.select_page("组合副本")
app.processEvents()
assert page.combo_match_mode.findData("expr") >= 0
page.combo_match_mode.setCurrentIndex(page.combo_match_mode.findData("all"))
assert page.btn_match_condition.isHidden()
# 无条件时切换到「自定义组合」会自动弹出条件对话框；测试中模拟用户取消，应回退到任一命中
from PyQt6.QtWidgets import QDialog  # noqa: E402
ui._MatchConditionDialog.exec = lambda self: QDialog.DialogCode.Rejected
page.combo_match_mode.setCurrentIndex(page.combo_match_mode.findData("expr"))
assert page.combo_match_mode.currentData() == "any"
page.condition = {  # 预置条件，再切到 expr 即不会弹窗
    "op": "AND", "terms": [{"type": "tpl", "name": "a.png", "neg": False}]
}
page.combo_match_mode.setCurrentIndex(page.combo_match_mode.findData("expr"))
assert not page.btn_match_condition.isHidden()

cond_ui = {
    "op": "AND",
    "terms": [
        {"op": "OR", "terms": [
            {"type": "tpl", "name": "a.png", "neg": False},
            {"type": "tpl", "name": "b.png", "neg": False},
        ]},
        {"type": "tpl", "name": "b.png", "neg": True},
    ],
}
dlg = ui._MatchConditionDialog(["a.png", "b.png"], cond_ui, 300, page)
assert dlg.chk_positive["b.png"].isChecked() is False  # 同图不能既必须出现又必须不出现
assert dlg.combo_pos_op.currentData() == "OR"
assert dlg.spin_neg_confirm.value() == 300
dlg.chk_positive["a.png"].setChecked(True)
dlg.chk_negative["b.png"].setChecked(True)
res_cond, res_ms = dlg.result()
assert res_ms == 300
assert any(t.get("neg") and t.get("name") == "b.png" for t in res_cond["terms"])

page.condition = res_cond
page.not_confirm_ms = res_ms
page.combo_match_mode.setCurrentIndex(page.combo_match_mode.findData("expr"))
page._commit_current_rule()
saved_rule = page.current_config()["rules"][0]
assert saved_rule["match_mode"] == "expr"
assert saved_rule["condition"]["terms"] == res_cond["terms"]
assert saved_rule["not_confirm_ms"] == 300
assert "a.png" in page.lbl_match_summary.text()

gpage = main.global_detect_page
gpage.set_edit_mode(True)  # 全局页默认只读，组合判定改动需在编辑态
gpage.combo_match_mode.setCurrentIndex(gpage.combo_match_mode.findData("all"))
gpage._commit_current_rule()
assert gpage.current_config()["rules"][0]["match_mode"] == "all"
print("[PASS] 副本页/全局页组合控件、条件对话框与配置往返")

print("ALL PASS")
