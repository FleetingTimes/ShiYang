"""2.0.20 回归：收敛修复（全局/普通步骤共用取点与匹配、NOT 确认、注入安全、导入与收尾）。

1. 全局规则 NOT 连续未出现确认（not_confirm_ms）按有效时钟生效；
2. SendInput 点击指针未移动到位时不再按下鼠标；
3. 最终点击坐标夹取到目标窗口客户区内（普通步骤与全局接管共用入口）；
4. 声明但加载失败的识别图不再让 NOT 条件成立；
5. 零模板纯 NOT 规则可经配置清洗持久化并在流程中参与判定；
6. 点击被跳过时不再按规则 jump_to 跳转/结束运行；
7. 即时试匹配：无启用规则/抓取失败清理旧面板；切换规则清 NOT 状态；正向项未满足不提示确认中；
8. 绑定窗口失效清空并落盘；ui_settings 无重复导入块；
9. 导入脚本到分组：归位失败不误报“导入失败”，已导入结果仍应用；
10. start_worker 旧线程未退出时不替换 worker 引用。
"""
import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v220_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402
import numpy as np  # noqa: E402
import cv2  # noqa: E402

app = QApplication.instance() or QApplication([])
warns = []
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: warns.append(a))

from app import config, input_sim, instant_match, nav_pane, ui, window, worker  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
(APP_ROOT / "profiles.json").write_text(
    json.dumps({"nav": {"groups": [], "children": {}, "expanded": {}}, "profiles": {}}),
    encoding="utf-8",
)
(APP_ROOT / "global.json").write_text(
    json.dumps({"enabled": True, "cooldown_ms": 800, "rules": []}), encoding="utf-8"
)
TPL_ROOT = TMP / "tpl_root"
TPL_ROOT.mkdir(parents=True, exist_ok=True)
config.templates_root = lambda: TPL_ROOT

rng = np.random.default_rng(2020)
PAT = rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
PAT2 = rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
cv2.imwrite(str(TPL_ROOT / "a220.png"), PAT)
cv2.imwrite(str(TPL_ROOT / "b220.png"), PAT2)
CLIENT = (120, 80, 400, 300)
CFG_BASE = {**config.load_global(), "hwnd": 1234, "hwnd_pid": 99, "interval_ms": 50,
            "activate_before_action": False, "input_method": "sendinput"}
main = ui.MainWindow()

# --- 1. 全局规则 NOT 连续未出现确认时长生效 ---
clock = [100.0]
grule = {
    "name": "全局NOT确认", "match_mode": "expr", "templates": [],
    "condition": {"op": "AND", "terms": [{"name": "boss.png", "neg": True}]},
    "not_confirm_ms": 500, "delay_ms": 0, "action": {"type": "none"},
}
w = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=True)
w._running = True
w._cooldown_ms = 0
w._active_mono = lambda: clock[0]
w._global_rules = [(grule, [], [], [], None, "")]
blank = np.zeros((300, 400, 3), dtype=np.uint8)
assert w._try_global(blank, CLIENT, 1234, 1) is False, "NOT 未满确认时长不应命中"
clock[0] = 100.2
assert w._try_global(blank, CLIENT, 1234, 1) is False, "仅过 0.2s 不应命中"
clock[0] = 100.6
assert w._try_global(blank, CLIENT, 1234, 1) is True, "满 0.5s 应命中"
assert w.global_stats["takeovers"] == 1, w.global_stats
print("[PASS] 1 全局规则 NOT 连续未出现确认时长按有效时钟生效")

# --- 2. SendInput 点击指针未移动到位不按键 ---
sent = []
orig_move, orig_send, orig_sleep = input_sim.move_to, input_sim._send, input_sim.time.sleep
input_sim.move_to = lambda x, y: (False, "SetCursorPos", "指针被锁")
input_sim._send = lambda *a, **k: (sent.append(a) or (True, 0))
input_sim.time.sleep = lambda s: None
try:
    info = input_sim.click(10, 20, hwnd=1, method="sendinput")
finally:
    input_sim.move_to, input_sim._send, input_sim.time.sleep = orig_move, orig_send, orig_sleep
assert info["ok"] is False and "已放弃点击" in info["error"], info
assert sent == [], "指针未到位时不应发送任何鼠标按键事件"
print("[PASS] 2 SendInput 点击指针未移动到目标点时直接放弃，不再按下鼠标")

# --- 3. 最终点击点夹取到客户区内 ---
wc = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=True)
clogs = []
wc.log.connect(clogs.append)
action = {"type": "click", "click_basis": "client", "click_point": [9999, -50],
          "offset_x": 0, "offset_y": 0, "offset_range_x": 0, "offset_range_y": 0}
ax, ay, desc, skip = wc._resolve_action_click(
    CLIENT, (120, 80, 400, 300), (0.9, 0, 0, 1, 1, 0), ["a220.png"], action, None, "", None, 1
)
assert skip == "" and (ax, ay) == (120 + 400 - 1, 80), (ax, ay, skip)
assert any("夹取到客户区内" in s for s in clogs), clogs
# 原点非 (0,0) 时同样夹取到客户区范围
action2 = {"type": "click", "click_basis": "client", "click_point": [-100, 9999],
           "offset_x": 0, "offset_y": 0, "offset_range_x": 0, "offset_range_y": 0}
ax2, ay2, _d, _s = wc._resolve_action_click(
    CLIENT, (120, 80, 400, 300), (0.9, 0, 0, 1, 1, 0), ["a220.png"], action2, None, "", None, 1
)
assert (ax2, ay2) == (120, 80 + 300 - 1), (ax2, ay2)
print("[PASS] 3 最终点击坐标夹取到目标窗口客户区内并提示")

# --- 4. 缺失识别图不成立 NOT ---
frame = np.zeros((300, 400, 3), dtype=np.uint8)
frame[40:56, 40:56] = PAT
missing_rule = {
    "match_mode": "expr", "threshold": 0.9,
    "condition": {"op": "AND", "terms": [
        {"name": "a.png", "neg": False}, {"name": "b.png", "neg": True},
    ]},
}
hit_ok, _ = worker.AutomationWorker._match_rule(
    frame, (0, 0, 400, 300), missing_rule, [PAT], ["a.png"], [0.9]
)
assert hit_ok is not None, "正常情况下 A 出现且 B 未出现应命中"
hit_bad, _ = worker.AutomationWorker._match_rule(
    frame, (0, 0, 400, 300), missing_rule, [PAT], ["a.png"], [0.9], unavailable={"b.png"}
)
assert hit_bad is None, "B 图片缺失时 NOT 不应视为成立"
print("[PASS] 4 声明但加载失败的识别图不会让 NOT 条件成立")

# --- 5. 零模板纯 NOT 规则配置往返 + 流程可用 ---
raw_pure = {
    "name": "纯NOT零模板", "enabled": True, "match_mode": "expr", "templates": [],
    "threshold": 0.9, "action": {"type": "none"},
    "condition": {"op": "AND", "terms": [{"name": "boss.png", "neg": True}]},
}
merged = config._merge_rule(raw_pure)
assert merged["match_mode"] == "expr" and merged["templates"] == [], merged
assert merged["condition"]["terms"][0]["name"] == "boss.png"
gcfg = config.normalize_global_detect({"enabled": True, "cooldown_ms": 0, "rules": [raw_pure]})
gr = gcfg["rules"][0]
assert gr["match_mode"] == "expr" and gr["condition"]["terms"][0]["name"] == "boss.png", gr
wp = worker.AutomationWorker(dict(CFG_BASE), [(merged, [])], {"enabled": False}, dry_run=True)
active, _pos, _stats = wp._prepare_active([(merged, [])], "测试")
assert len(active) == 1, "纯 NOT 零模板规则不应被跳过"
hit_pure, _ = wp._match_rule(blank, (0, 0, 400, 300), merged, [], [], [])
assert hit_pure is not None and hit_pure[-1] == -1, hit_pure
print("[PASS] 5 零模板纯 NOT 规则可持久化并在流程中被加载判定")

# --- 6. 点击被跳过时不触发 jump_to ---
SCREEN = np.zeros((100, 120, 3), dtype=np.uint8)
SCREEN[10:26, 10:26] = PAT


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
orig_cap = worker.ScreenCapture
worker.ScreenCapture = FakeCap
rule_skip = {
    "name": "跳转步", "enabled": True, "templates": ["a220.png"], "threshold": 0.9,
    "repeat_check": True, "repeat_limit": 1, "check_interval_ms": 10, "delay_ms": 0,
    "jump_to": -2,
    "action": {"type": "click", "click_basis": "client", "click_point": [50, 50],
               "offset_x": 0, "offset_y": 0, "offset_range_x": 0, "offset_range_y": 0},
}
rule_next = {**rule_skip, "name": "分流步", "jump_to": -1, "action": {"type": "none"}}
try:
    with patch.object(window, "matches_pid", lambda h, p=0: True), \
         patch.object(window, "client_rect", lambda h: (0, 0, 120, 100)), \
         patch.object(window, "title", lambda h: "FakeGame"), \
         patch.object(window, "target_is_elevated", lambda h: False), \
         patch.object(window, "activate", lambda h: False), \
         patch.object(input_sim, "is_admin", lambda: True), \
         patch.object(input_sim, "click", lambda x, y, hwnd=None, method="sendinput": clicks.append((x, y)) or {"ok": True}):
        wf = worker.AutomationWorker(
            {"hwnd": 123, "hwnd_pid": 0, "interval_ms": 10, "activate_before_action": True,
             "input_method": "sendinput", "loop_enabled": False},
            [(rule_skip, [str(TPL_ROOT / "a220.png")]), (rule_next, [str(TPL_ROOT / "a220.png")])],
            {"enabled": False}, dry_run=False,
        )
        logs_skip = []
        wf.log.connect(logs_skip.append)
        wf.run()
finally:
    worker.ScreenCapture = orig_cap
assert clicks == [], clicks
assert any("已跳过本次点击" in s for s in logs_skip), logs_skip
assert any("分流步" in s and "纯分流" in s for s in logs_skip), "跳过的步骤不应结束运行，应继续后续步骤"
assert not any("立即停止" in s for s in logs_skip), logs_skip
print("[PASS] 6 点击被跳过（置前失败）时不触发 jump_to，流程继续到下一步")

# --- 7. 即时试匹配边角状态 ---
main.add_group("试匹配组")
assert main.add_profile("匹配220", "试匹配组")


def _set_rules(rules):
    prof = config.normalize_profile(config.load_profiles()["匹配220"])
    act = prof.get("active_variant", "")
    bucket = prof["variants"][act] if act in prof["variants"] else prof
    bucket["rules"] = rules
    config.save_profiles({**config.load_profiles(), "匹配220": prof})


def _rule(name, **kw):
    return {
        "name": name, "enabled": True, "templates": ["a220.png"], "threshold": 0.9,
        "repeat_limit": 1, "action": {"type": "none"}, "jump_to": 0, **kw,
    }


_set_rules([_rule("无启用", enabled=False)])
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: (0, 0, 400, 300)), \
     patch.object(ui.MainWindow, "save_profile", lambda self, *a, **k: None):
    main._bound_hwnd, main._bound_pid = 321, 777
    dlg_empty = instant_match.InstantMatchDialog(main, "匹配220")
    assert "没有启用规则" in dlg_empty.lbl_result.text(), dlg_empty.lbl_result.text()
    assert dlg_empty.table.rowCount() == 0, dlg_empty.table.rowCount()

_set_rules([_rule("单规则")])
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: (0, 0, 400, 300)), \
     patch.object(instant_match.screenshot, "grab_client", side_effect=RuntimeError("boom")):
    dlg_fail = instant_match.InstantMatchDialog(main, "匹配220")
    assert "抓取失败" in dlg_fail.lbl_preview.text(), dlg_fail.lbl_preview.text()
    assert "未执行" in dlg_fail.lbl_result.text(), dlg_fail.lbl_result.text()
    assert dlg_fail.table.rowCount() == 0

_set_rules([_rule("规则A"), _rule("规则B")])
frame_a = np.zeros((300, 400, 3), dtype=np.uint8)
frame_a[40:56, 40:56] = PAT
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: (0, 0, 400, 300)), \
     patch.object(ui.MainWindow, "save_profile", lambda self, *a, **k: None), \
     patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (frame_a, (0, 0, 400, 300))):
    dlg_sw = instant_match.InstantMatchDialog(main, "匹配220")
    dlg_sw._neg_states.setdefault(0, {})["a220.png"] = time.monotonic()
    dlg_sw.combo_rule.setCurrentIndex(1)
    dlg_sw.combo_rule.setCurrentIndex(0)
    assert not dlg_sw._neg_states.get(0), f"切换规则后 NOT 状态应清空: {dlg_sw._neg_states}"

# 正向项未满足时，即使 NOT 计时存在也不提示“确认中”
_set_rules([_rule("组合确认", templates=["a220.png", "b220.png"], match_mode="expr", not_confirm_ms=5000,
                  condition={"op": "AND", "terms": [
                      {"name": "a220.png", "neg": False}, {"name": "b220.png", "neg": True}]})])
frame_none = np.zeros((300, 400, 3), dtype=np.uint8)
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: (0, 0, 400, 300)), \
     patch.object(ui.MainWindow, "save_profile", lambda self, *a, **k: None), \
     patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (frame_none, (0, 0, 400, 300))):
    dlg_comb = instant_match.InstantMatchDialog(main, "匹配220")
    assert "NOT 条件确认中" not in dlg_comb.lbl_result.text(), dlg_comb.lbl_result.text()
    with patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (frame_a, (0, 0, 400, 300))):
        dlg_comb.refresh()
    assert "NOT 条件确认中" in dlg_comb.lbl_result.text(), dlg_comb.lbl_result.text()
main._bound_hwnd = main._bound_pid = 0
print("[PASS] 7 即时试匹配清理失效面板、切换规则清 NOT 状态、正向项未满足不误报确认中")

# --- 8. 绑定失效清空并落盘；ui_settings 无重复导入 ---
main._bound_hwnd, main._bound_pid, main._bound_title = 555, 9, "旧窗口"
with patch.object(window, "is_valid", lambda h: False), \
     patch.object(main, "_save_global_quiet") as spy_save:
    main.refresh_bind_status()
    assert spy_save.call_count == 1, "窗口失效清空绑定后应落盘"
assert main._bound_hwnd == 0 and main._bound_pid == 0 and main._bound_title == ""
with patch.object(window, "is_valid", lambda h: False), \
     patch.object(main, "_save_global_quiet") as spy_save2:
    main.refresh_bind_status()
    assert spy_save2.call_count == 0, "已清空后重复刷新不应反复写盘"
src_settings = (ROOT / "app" / "ui_settings.py").read_text(encoding="utf-8")
assert src_settings.count("from . import backup_manager, config, emergency_stop") == 1, "ui_settings 不应有重复导入块"
print("[PASS] 8 绑定失效清空并落盘（不重复写盘）；ui_settings 重复导入已清理")

# --- 9. 导入脚本到分组：归位失败不误报导入失败 ---
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "is_valid", lambda h: False), \
     patch.object(main, "_save_global_quiet", lambda: None):
    main.refresh_bind_status()
main.add_group("导入目标组")
res_bundle = {"profiles": ["导入脚本A"], "templates": 2, "global": False, "skipped": [], "refs_remapped": 0}
warns.clear()


class _FakeStatus:
    def showMessage(self, *_a, **_k):
        pass


with patch.object(nav_pane.QFileDialog, "getOpenFileName", lambda *a, **k: (str(TPL_ROOT / "x.zip"), "")), \
     patch.object(nav_pane.QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes), \
     patch.object(nav_pane.QMessageBox, "warning", lambda *a, **k: warns.append(a)), \
     patch.object(config, "backup_context", lambda *a, **k: contextlib.nullcontext()), \
     patch.object(config, "create_high_risk_snapshot", lambda *a, **k: None), \
     patch.object(config, "import_config_bundle", lambda *a, **k: dict(res_bundle)), \
     patch.object(config, "save_nav", side_effect=OSError("模拟写盘失败")), \
     patch.object(main, "apply_import_result") as spy_apply:
    main.import_bundle_to_group("导入目标组")
assert warns and warns[-1][1] == "分组归位失败", warns
assert "脚本已成功导入" in str(warns[-1][2]), warns
assert spy_apply.call_count == 1, "导入成功但归位失败时仍应把导入结果应用到界面"
print("[PASS] 9 导入脚本到分组：归位失败不再误报导入失败，已导入结果正常应用")


# --- 10. start_worker 旧线程未退出时不替换引用 ---
class _StubWorker:
    def __init__(self):
        self.stopped = False

    def isRunning(self):
        return True

    def stop(self):
        self.stopped = True

    def wait(self, ms):
        return False


class _StubPage:
    def __init__(self):
        self.worker = _StubWorker()
        self.logs = []
        self.updated = 0
        self.msgs = []
        page = self

        class _Status:
            def showMessage(self, msg, *_a):
                page.msgs.append(msg)

        class _AW:
            def statusBar(self):
                return _Status()

        self.app_window = _AW()

    def log(self, text):
        self.logs.append(text)

    def _update_run_buttons(self):
        self.updated += 1


stub = _StubPage()
old_worker = stub.worker
ret = ui.ProfilePage.start_worker(stub, {}, [], None)
assert ret is False and stub.worker is old_worker, "旧线程未退出时不得替换 worker 引用"
assert any("上一次运行仍在收尾" in s for s in stub.logs), stub.logs
print("[PASS] 10 start_worker 等待旧线程超时后拒绝启动，不替换仍在运行的 worker")
print("ALL PASS")
