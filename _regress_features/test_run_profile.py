"""跨脚本调用（run_profile）一期回归测试"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_run_profile_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, ui, worker  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

CLIENT = (0, 0, 160, 160)
rng = np.random.default_rng(7)
base = rng.integers(10, 60, (160, 160, 3), dtype=np.uint8)    # 非纯色背景
bright = rng.integers(180, 250, (160, 160, 3), dtype=np.uint8)  # 非纯色目标块，避免 CCOEFF 退化误判


def make_frame(rects):
    frame = base.copy()
    for x, y, w, h in rects:
        frame[y:y + h, x:x + w] = bright[y:y + h, x:x + w]
    return frame


def save_tpl(profile, name, frame, rect):
    folder = APP_ROOT / "assets" / "templates" / profile
    folder.mkdir(parents=True, exist_ok=True)
    x, y, w, h = rect
    ok, buf = cv2.imencode(".png", frame[y:y + h, x:x + w])
    assert ok
    buf.tofile(str(folder / name))


F_MAIN = make_frame([(20, 20, 40, 40)])
F_SUB = make_frame([(100, 100, 40, 40)])
F_MAIN2 = make_frame([(20, 100, 40, 40)])
F_BLANK = make_frame([])
save_tpl("流程A", "main.png", F_MAIN, (20, 20, 40, 40))
save_tpl("流程A", "main2.png", F_MAIN2, (20, 100, 40, 40))
save_tpl("流程B", "sub.png", F_SUB, (100, 100, 40, 40))
save_tpl("流程C", "act.png", F_SUB, (100, 100, 40, 40))

# --- 1. 配置清洗与目标解析 ---
default_action = config._merge_rule({})["action"]
assert default_action["run_profile"] == "" and default_action["run_loops"] == 1
assert default_action["run_timeout_ms"] == 0 and default_action["run_on_error"] == "skip"
assert default_action["run_end_scope"] == "chain"
cleaned = config._merge_rule({"action": {
    "type": "run_profile", "run_profile": " 流程B ", "run_variant": "方案A",
    "run_loops": 0, "run_timeout_ms": -5, "run_on_error": "bad", "run_end_scope": "bad",
}})["action"]
assert cleaned["type"] == "run_profile" and cleaned["run_profile"] == "流程B"
assert cleaned["run_loops"] == 1 and cleaned["run_timeout_ms"] == 0
assert cleaned["run_on_error"] == "skip" and cleaned["run_end_scope"] == "chain"
assert config._merge_global_rule({"action": {"type": "run_profile"}})["action"]["type"] == "click"

profiles = {
    "流程A": config.normalize_profile({"rules": [config._merge_rule({
        "name": "去流程B", "templates": ["main.png"],
        "action": {"type": "run_profile", "run_profile": "流程B", "run_variant": "方案A"},
    })]}),
    "流程B": config.normalize_profile({
        "active_variant": "方案A",
        "variants": {"方案A": {"rules": [config._merge_rule({
            "name": "打一次", "templates": ["sub.png"],
            "action": {"type": "click", "click_basis": "client", "click_point": [110, 110]},
        })]}},
        "rules": [config._merge_rule({"name": "默认步", "templates": ["sub.png"]})],
    }),
}
sub_eff, chosen, err = config.resolve_sub_profile(profiles, "流程B", "方案A")
assert not err and chosen == "方案A" and sub_eff["rules"][0]["name"] == "打一次"
sub_eff, chosen, err = config.resolve_sub_profile(profiles, "流程B", "")
assert not err and chosen == "方案A"  # 空方案名跟随目标当前启用方案
assert config.resolve_sub_profile(profiles, "不存在", "")[2]
assert config.resolve_sub_profile(profiles, "流程B", "不存在方案")[2]
assert config.find_run_profile_refs(profiles, "流程B", "方案A") == ["「流程A」的步骤「去流程B」"]

assert config.update_run_profile_refs(profiles, rename_variant=("流程B", "方案A", "快速")) == 1
assert profiles["流程A"]["rules"][0]["action"]["run_variant"] == "快速"
assert config.update_run_profile_refs(profiles, rename_profile=("流程B", "流程B2")) == 1
assert profiles["流程A"]["rules"][0]["action"]["run_profile"] == "流程B2"
assert config.update_run_profile_refs(profiles, remove_profile="流程B2") == 1
assert profiles["流程A"]["rules"][0]["action"]["run_profile"] == ""
print("[PASS] 配置清洗、目标解析、副本/方案引用同步")

# --- 2. 端到端执行器：真实 fake 截图 + 调用与返回 ---
clicks, logs = [], []


class FakeCap:
    def __init__(self, frames, phase_frames=None):
        self.frames = list(frames)
        self.phase_frames = phase_frames or {}
        self.phase = "main"
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def grab(self, rect):
        x, y, ww, hh = rect
        source = self.phase_frames.get(self.phase)
        if source is not None:
            return source[y:y + hh, x:x + ww].copy()
        idx = min(self.calls, len(self.frames) - 1)
        self.calls += 1
        return self.frames[idx][y:y + hh, x:x + ww].copy()


def setup_env(frames, phase_frames=None):
    cap = FakeCap(frames, phase_frames)
    worker.ScreenCapture = lambda: cap
    worker.window.is_valid = lambda h: True
    worker.window.client_rect = lambda h: CLIENT
    worker.window.title = lambda h: "FakeGame"
    worker.window.activate = lambda h: True
    worker.window.target_is_elevated = lambda h: False
    worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": (
        clicks.append((x, y, method)) or {"ok": True}
    )
    return cap


BASE_CFG = {"hwnd": 123, "interval_ms": 25, "save_logs": False,
            "input_method": "message", "activate_before_action": True}
PROFILES = {
    "流程A": config.normalize_profile({"rules": [
        config._merge_rule({"name": "入口", "templates": ["main.png"], "action": {
            "type": "run_profile", "run_profile": "流程B", "run_variant": "方案A",
            "run_loops": 1, "run_on_error": "skip",
        }}),
        config._merge_rule({"name": "后续", "templates": ["main2.png"], "action": {
            "type": "click", "click_basis": "client", "click_point": [30, 110],
        }}),
    ]}),
    "流程B": config.normalize_profile({"variants": {"方案A": {
        "interval_ms": 20,
        "rules": [config._merge_rule({"name": "打一次", "templates": ["sub.png"], "action": {
            "type": "click", "click_basis": "client", "click_point": [110, 110],
        }})],
    }}}),
}


def run_once(rule_items, frames, profile_name="流程A", profiles=None, dry_run=False,
             phase_frames=None):
    clicks.clear()
    logs.clear()
    cap = setup_env(frames, phase_frames)
    wk = worker.AutomationWorker(
        BASE_CFG, rule_items=rule_items, global_detect={},
        dry_run=dry_run, profile_name=profile_name,
        profiles_snapshot=profiles if profiles is not None else PROFILES,
    )
    wk.log.connect(logs.append)
    wk.error.connect(logs.append)
    orig_invoke = worker.AutomationWorker._invoke_sub_profile

    def phase_invoke(self, action, step_label):
        cap.phase = "sub"
        try:
            return orig_invoke(self, action, step_label)
        finally:
            cap.phase = "main_after"

    if phase_frames:
        worker.AutomationWorker._invoke_sub_profile = phase_invoke
    try:
        wk.run()
    finally:
        worker.AutomationWorker._invoke_sub_profile = orig_invoke
    return wk


def items_for(profile_cfg, folder="流程A"):
    return [(r, [str(APP_ROOT / "assets" / "templates" / folder / n)
                 for n in r.get("templates", [])])
            for r in profile_cfg["rules"]]


main_items = items_for(PROFILES["流程A"])
wk = run_once(main_items, [F_MAIN, F_SUB, F_MAIN2, F_MAIN2])
assert clicks == [(110, 110, "message"), (30, 110, "message")], clicks
text = "\n".join(logs)
assert "调用子流程「流程B / 方案A」×1 遍" in text
assert "[子:流程B / 方案A] " in text
assert "子流程「流程B / 方案A」执行完毕，返回主流程继续" in text
assert text.index("调用子流程") < text.index("子流程开始") < text.index("子流程结束") < text.index("返回主流程继续")
print("[PASS] 端到端：命中后调用目标方案、点击子流程目标、返回主流程继续下一步")

# --- 3. 执行遍数 ---
multi = config.normalize_profile({"rules": [config._merge_rule({
    "name": "入口", "templates": ["main.png"], "action": {
        "type": "run_profile", "run_profile": "流程B", "run_variant": "方案A", "run_loops": 2,
    },
})]})
multi_items = items_for(multi)
wk = run_once(multi_items, [F_MAIN, F_SUB, F_SUB, F_SUB])
assert clicks == [(110, 110, "message"), (110, 110, "message")], clicks
assert "子流程结束：2/2 遍" in "\n".join(logs)
print("[PASS] run_loops：子流程按指定遍数执行")

# --- 4. 超时保护与异常策略 ---
timeout_rule = config._merge_rule({
    "name": "入口", "templates": ["main.png"],
    "action": {"type": "run_profile", "run_profile": "流程B", "run_variant": "方案A",
               "run_timeout_ms": 180, "run_on_error": "skip"},
})
timeout_profiles = {
    "流程A": config.normalize_profile({"rules": [timeout_rule, PROFILES["流程A"]["rules"][1]]}),
    "流程B": config.normalize_profile({"variants": {"方案A": {"rules": [config._merge_rule({
        "name": "等不到", "templates": ["sub.png"], "repeat_check": True, "repeat_limit": 0,
    })]}}}),
}
t_items = items_for(timeout_profiles["流程A"])
t0 = time.monotonic()
wk = run_once(t_items, [F_MAIN], profiles=timeout_profiles,
              phase_frames={"sub": F_BLANK, "main_after": F_MAIN2})
assert 0.1 < time.monotonic() - t0 < 3.0
assert "超时（180ms）" in "\n".join(logs)
assert clicks == [(30, 110, "message")], clicks  # skip -> 回到主流程下一步
print("[PASS] 子流程超时：按 skip 策略返回主流程继续")

stop_rule = config._merge_rule({**timeout_rule, "action": {**timeout_rule["action"], "run_on_error": "stop"}})
stop_profiles = {"流程A": config.normalize_profile({"rules": [stop_rule, PROFILES["流程A"]["rules"][1]]}),
                 "流程B": timeout_profiles["流程B"]}
s_items = items_for(stop_profiles["流程A"])
wk = run_once(s_items, [F_MAIN], profiles=stop_profiles, phase_frames={"sub": F_BLANK})
assert "超时（180ms），按策略停止整条链" in "\n".join(logs)
assert clicks == [], clicks
print("[PASS] 子流程超时：按 stop 策略终止整条链")

# --- 5. 目标缺失 / 方案缺失 ---
for missing_action, expect in (
    ({"type": "run_profile", "run_profile": "不存在", "run_on_error": "skip"}, "目标副本「不存在」不存在"),
    ({"type": "run_profile", "run_profile": "流程B", "run_variant": "无此方案", "run_on_error": "skip"}, "不存在参数方案「无此方案」"),
):
    m_rule = config._merge_rule({"name": "入口", "templates": ["main.png"], "action": missing_action})
    m_items = [(m_rule, [str(APP_ROOT / "assets" / "templates" / "流程A" / "main.png")]),
               main_items[1]]
    wk = run_once(m_items, [F_MAIN, F_MAIN2, F_MAIN2])
    assert expect in "\n".join(logs) and clicks == [(30, 110, "message")], logs
print("[PASS] 目标副本/方案缺失：清晰报错并按 skip 继续主流程")

# --- 6. 禁止嵌套/自调用 ---
nested_profiles = {
    "流程A": PROFILES["流程A"],
    "流程B": config.normalize_profile({"variants": {"方案A": {"rules": [config._merge_rule({
        "name": "再调流程C", "templates": ["sub.png"],
        "action": {"type": "run_profile", "run_profile": "流程C", "run_on_error": "skip"},
    })]}}}),
    "流程C": config.normalize_profile({"rules": [config._merge_rule({"name": "流程C步", "templates": ["act.png"]})]}),
}
wk = run_once(main_items, [F_MAIN, F_SUB, F_MAIN2, F_MAIN2], profiles=nested_profiles)
assert "不支持嵌套或自调用" in "\n".join(logs)
assert "返回主流程继续" in "\n".join(logs)
print("[PASS] 一期禁止嵌套调用，并按策略返回主流程")

# --- 7. 子流程「结束运行」作用域 ---
for scope, expect_clicks in (
    ("sub", [(110, 110, "message"), (30, 110, "message")]),
    ("chain", [(110, 110, "message")]),
):
    scope_rule = config._merge_rule({"name": "入口", "templates": ["main.png"], "action": {
        "type": "run_profile", "run_profile": "流程B", "run_variant": "结束方案",
        "run_end_scope": scope,
    }})
    scope_profiles = {
        "流程A": config.normalize_profile({"rules": [scope_rule, PROFILES["流程A"]["rules"][1]]}),
        "流程B": config.normalize_profile({"variants": {"结束方案": {"rules": [config._merge_rule({
            "name": "提前结束", "templates": ["sub.png"], "jump_to": -2,
            "action": {"type": "click", "click_basis": "client", "click_point": [110, 110]},
        })]}}}),
    }
    sc_items = items_for(scope_profiles["流程A"])
    wk = run_once(sc_items, [F_MAIN, F_SUB, F_MAIN2, F_MAIN2], profiles=scope_profiles)
    assert clicks == expect_clicks, (scope, clicks)
print("[PASS] 子流程「结束运行」作用域：仅结束子流程 / 终止整条链")

# --- 8. 试运行不进入子流程 ---
wk = run_once(main_items, [F_MAIN, F_MAIN2, F_MAIN2], dry_run=True)
assert clicks == [] and "试运行不进入子流程" in "\n".join(logs)
print("[PASS] 试运行只打印调用，不进入子流程、不注入输入")

# --- 9. UI：控件往返与副本/方案引用同步 ---
ui.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
ui.QMessageBox.warning = staticmethod(lambda *a, **k: None)
ui.QInputDialog.getText = staticmethod(lambda *a, **k: ("新方案", True))
main = ui.MainWindow()
main.show()
for name in ("主副本", "子副本", "其他"):
    assert main.add_profile(name, "daily")
p = main.pages["主副本"]
main.select_page("主副本")
p.set_edit_mode(True)
app.processEvents()
p.combo_action.setCurrentIndex(p.combo_action.findData("run_profile"))
assert p.run_profile_box.isVisible() and p.run_profile_opt_box.isVisible()
assert p.combo_run_profile.findData("主副本") < 0  # 排除自身
p.combo_run_profile.setCurrentIndex(p.combo_run_profile.findData("子副本"))
p.combo_run_variant.addItem("方案A", "方案A")
p.combo_run_variant.setCurrentIndex(p.combo_run_variant.findData("方案A"))
p.spin_run_loops.setValue(3)
p.spin_run_timeout.setValue(2500)
p.combo_run_on_error.setCurrentIndex(p.combo_run_on_error.findData("stop"))
p.combo_run_end_scope.setCurrentIndex(p.combo_run_end_scope.findData("sub"))
act = p.rules[p._current_index]["action"]
assert act["run_profile"] == "子副本" and act["run_variant"] == "方案A"
assert act["run_loops"] == 3 and act["run_timeout_ms"] == 2500
assert act["run_on_error"] == "stop" and act["run_end_scope"] == "sub"
main.save_profile("主副本", p.current_config())

target = main.pages["子副本"]
target.variants["方案A"] = config.effective_profile(target.current_config())
target.active_variant = "方案A"
target._apply_variant_config("方案A", save_current=False)
target.set_edit_mode(True)
target.rename_variant()
act = main.pages["主副本"].rules[0]["action"]
assert act["run_variant"] == "新方案"  # 方案改名后跨脚本引用同步更新
main.delete_profile("子副本", confirm=False, remove_templates=False)
assert main.pages["主副本"].rules[0]["action"]["run_profile"] == ""
assert config.load_profiles()["主副本"]["rules"][0]["action"]["run_profile"] == ""
print("[PASS] UI 控件往返、参数方案改名与副本删除的引用同步")
print("ALL PASS")
