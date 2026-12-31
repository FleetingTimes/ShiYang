"""2.0.18 回归：全局接管路径补齐 + 遗留体验/工程项修复。

1. 全局接管：关闭动作前置 + SendInput 时校验前台；窗口消息模式不受限；抢占次数只统计实际执行；
2. 全局接管：纯 NOT 规则点击缺固定点时跳过并提示，配置固定点后按客户区基准点击；
3. 全局接管：纯 NOT + 点击图片找不到目标时仅记录跳过，不再因 names[-1] 抛 IndexError；
4. 全局接管：命中延时后窗口平移/缩放，限制区域与命中点按新客户区重映射；
5. 置前 Alt 轻触改为显式开启（默认关闭），旧单参数 window.activate 替身保持兼容；
6. 急停键空闲按下静默忽略，运行中才停止并记录；
7. 关闭窗口时等待工作线程收尾，超时则忽略关闭并提示；
8. 旧配置补记 hwnd_pid 前核对窗口标题，标题变化视为句柄复用；
9. 即时试匹配：PID 校验 + NOT 确认时长口径一致；
10. 窗口消息点击补按住移动消息；截图单次拷贝；大屏多图性能提示；config 备份子系统拆分。
"""
import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v218_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QMessageBox, QTableWidget  # noqa: E402
import numpy as np  # noqa: E402
import cv2  # noqa: E402

app = QApplication.instance() or QApplication([])
warns = []
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: warns.append(a))

from app import capture, config, config_backup, input_sim, instant_match, ui, ui_settings, window, worker  # noqa: E402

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

main = ui.MainWindow()
CFG_BASE = {**config.load_global(), "hwnd": 1234, "hwnd_pid": 99, "interval_ms": 50,
            "activate_before_action": False, "input_method": "sendinput"}
CLIENT = (100, 100, 800, 600)


def make_global_worker(rule, names, thresholds, action_tpl=None, action_tpl_name="", hit=None, g_region=CLIENT):
    w = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=False)
    w._running = True
    w._last_act_warn = 0.0
    w._global_rules = [(rule, [None] * len(names), list(names), list(thresholds), action_tpl, action_tpl_name)]
    w._match_rule = lambda *a, **k: (hit, g_region)
    return w


# --- 1. 全局接管前台校验与抢占计数 ---
rule1 = {"name": "全局弹窗", "action": {"type": "click", "click_basis": "client", "click_point": [10, 20]}}
hit_norm = (0.95, 50, 40, 20, 20, 0)


def run_global(w, expect_logs):
    logs = []
    w.log.connect(logs.append)
    calls = []
    w._execute = lambda action, x, y, hwnd=None, method="sendinput": calls.append((x, y, method)) or {"ok": True}
    w._try_global(np.zeros((600, 800, 3), dtype=np.uint8), CLIENT, 1234, 1)
    expect_logs.extend(logs)
    return calls


w1 = make_global_worker(rule1, ["popup.png"], [0.9], hit=hit_norm)
logs1 = []
with patch.object(window, "is_foreground", lambda h: False):
    calls = run_global(w1, logs1)
assert calls == [], "关闭置前时 SendInput 非前台不得执行全局动作"
assert w1.global_stats["takeovers"] == 0, "被跳过的全局动作不应计入抢占次数"
assert any("[全局]" in s and "不在前台" in s and "已跳过本次全局动作" in s for s in logs1), logs1
w1._cooldown_until = 0.0
w1._last_act_warn = 0.0
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w1, logs1)
assert len(calls) == 1 and w1.global_stats["takeovers"] == 1 and w1.global_stats["rules"]["全局弹窗"] == 1, (calls, w1.global_stats)
# 窗口消息模式：不要求前台
w1m = make_global_worker(rule1, ["popup.png"], [0.9], hit=hit_norm)
w1m.cfg = {**CFG_BASE, "input_method": "message"}
logs1m = []
with patch.object(window, "is_foreground", lambda h: False):
    calls = run_global(w1m, logs1m)
assert len(calls) == 1 and calls[0][2] == "message" and w1m.global_stats["takeovers"] == 1, (calls, logs1m)
print("[PASS] 1 全局接管：置前关闭时 SendInput 校验前台，窗口消息不受限，抢占次数按实际执行统计")


# --- 2. 全局接管纯 NOT 点击基准 ---
w2 = make_global_worker(
    {"name": "全局 NOT 点击", "action": {"type": "click"}}, [], [], hit=(1.0, 0, 0, 0, 0, -1), g_region=CLIENT
)
logs2 = []
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w2, logs2)
assert calls == [], "纯 NOT 全局点击未配置固定点时应跳过"
assert any("纯 NOT" in s and "固定点击点" in s and "已跳过本次点击" in s for s in logs2), logs2
assert w2.global_stats["takeovers"] == 0
w2._cooldown_until = 0.0
w2._last_act_warn = 0.0
w2._global_rules = [({"name": "全局 NOT 点击", "action": {"type": "click", "click_point": [100, 50], "offset_x": 5, "offset_y": 6}},
                     [None], [], [], None, "")]
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w2, logs2)
assert calls == [(205, 156, "sendinput")], calls
w2._cooldown_until = 0.0
w2._last_act_warn = 0.0
w2._global_rules = [({"name": "全局 NOT 点击", "action": {"type": "click", "click_basis": "template", "click_point": [100, 50]}},
                     [None], [], [], None, "")]
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w2, logs2)
assert calls == [(200, 150, "sendinput")], calls
print("[PASS] 2 全局接管纯 NOT 点击：无固定点跳过并提示，有固定点强制客户区基准")


# --- 3. 全局接管纯 NOT + 点击图片找不到目标不越界 ---
rule3 = {"name": "NOT 点图", "action": {"type": "click_image", "action_template": "missing.png"}}
w3 = make_global_worker(rule3, [], [], action_tpl=None, hit=(1.0, 0, 0, 0, 0, -1))
logs3 = []
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w3, logs3)  # cap=None 也无妨：action_tpl 为 None 时直接返回
assert calls == []
assert any("未找到动作目标图片" in s and "missing.png" in s for s in logs3), logs3
print("[PASS] 3 全局接管纯 NOT+点击图片缺目标仅记录跳过，不再抛 IndexError")


# --- 4. 全局接管命中延时后窗口缩放重映射 ---
rule4 = {"name": "延时全局", "delay_ms": 30, "action": {"type": "click"}}
w4 = make_global_worker(rule4, ["popup.png"], [0.9], hit=(0.9, 20, 10, 40, 20, 0), g_region=(300, 200, 200, 100))
w4._sleep_interruptible = lambda ms, deadline=None: True
w4.resolve_target = lambda: (1234, "Fake", (100, 100, 400, 300))
logs4 = []
with patch.object(window, "is_foreground", lambda h: True):
    calls = run_global(w4, logs4)
assert calls == [(220, 160, "sendinput")], f"全局延时缩放后点击坐标异常: {calls}"
print("[PASS] 4 全局接管命中延时后窗口缩放，限制区域与点击点正确重映射")


# --- 5. Alt 轻触默认关闭 ---
class FakeUser32:
    def __init__(self):
        self.key_calls = []

    def IsIconic(self, hwnd):
        return False

    def BringWindowToTop(self, hwnd):
        return 1

    def SetForegroundWindow(self, hwnd):
        return 0

    def GetForegroundWindow(self):
        return 0

    def GetWindowThreadProcessId(self, hwnd, out):
        return 0

    def AttachThreadInput(self, a, b, flag):
        return 0

    def SetFocus(self, hwnd):
        return 0

    def AllowSetForegroundWindow(self, v):
        return 1

    def SwitchToThisWindow(self, hwnd, alt):
        return None

    def keybd_event(self, vk, scan, flags, extra):
        self.key_calls.append((vk, flags))


fake_u32 = FakeUser32()
orig_u32 = window.user32
window.user32 = fake_u32
try:
    with patch.object(window, "is_valid", lambda h: True), \
         patch.object(window, "is_foreground", lambda h: False):
        assert window.activate(1) is False
        assert fake_u32.key_calls == [], "默认不应发送 Alt 轻触按键"
        assert window.activate(1, allow_alt_tap=True) is False
        assert fake_u32.key_calls == [(0x12, 0), (0x12, 2)], fake_u32.key_calls
finally:
    window.user32 = orig_u32

main.settings_page.check_alt_tap.setChecked(True)
assert main.current_global()["activate_alt_tap"] is True
main.settings_page.check_alt_tap.setChecked(False)
assert main.current_global()["activate_alt_tap"] is False
assert "hwnd_title" in main.current_global()
print("[PASS] 5 置前 Alt 轻触默认关闭，设置项可显式开启并持久化")


# --- 6. 急停键空闲静默 ---
logged = []
orig_log_stop = ui.MainWindow._log_emergency_stop
ui.MainWindow._log_emergency_stop = staticmethod(lambda msg: logged.append(msg))
try:
    main.statusBar().clearMessage()
    main._on_emergency_stop("f12")
    assert logged == [] and main.statusBar().currentMessage() == "", (logged, main.statusBar().currentMessage())

    class FakeRunPage:
        name = "运行中"

        def is_running(self):
            return True

        def stop(self):
            pass

    main.pages["运行中"] = FakeRunPage()
    main._on_emergency_stop("f12")
    assert len(logged) == 1 and "停止 1 个运行任务" in logged[0], logged
    del main.pages["运行中"]
finally:
    ui.MainWindow._log_emergency_stop = orig_log_stop
print("[PASS] 6 急停键空闲按下静默忽略，运行中才停止并记录")


# --- 7. 关闭时等待工作线程；超时则忽略关闭并提示 ---
class FakeWorker:
    def __init__(self, stop_after_wait=1):
        self.running = True
        self.stop_after_wait = stop_after_wait

    def isRunning(self):
        return self.running

    def stop(self):
        pass

    def wait(self, ms=0):
        if self.stop_after_wait is None:
            return False
        self.stop_after_wait -= 1
        if self.stop_after_wait <= 0:
            self.running = False
        return not self.running


class FakePage:
    def __init__(self, name, wk):
        self.name = name
        self.worker = wk
        self.stop_calls = []

    def stop(self, timeout_ms=3000):
        self.stop_calls.append(timeout_ms)
        return not self.worker.isRunning()


class FakeEvent:
    def __init__(self):
        self.ignored = False
        self.accepted = False

    def ignore(self):
        self.ignored = True

    def accept(self):
        self.accepted = True


fake_stuck = FakePage("卡住", FakeWorker(stop_after_wait=None))
main.pages["卡住"] = fake_stuck
ev = FakeEvent()
real_time = ui.time
_ticks = iter([1000.0, 2000.0, 2000.0, 2000.0])
ui.time = types.SimpleNamespace(monotonic=lambda: next(_ticks, 2000.0))
try:
    warns.clear()
    main.closeEvent(ev)
finally:
    ui.time = real_time
assert ev.ignored is True and ev.accepted is False, "线程未结束时必须忽略关闭事件"
assert any("仍有任务在收尾" in str(a[1]) for a in warns), warns
assert not fake_stuck.stop_calls, "忽略关闭时不应把仍在运行的页面标记为已停止"
assert main._emergency_stop._running is True, "保留窗口时急停监控必须仍在运行"
del main.pages["卡住"]

fake_ok = FakePage("正常", FakeWorker(stop_after_wait=3))
main.pages["正常"] = fake_ok
from PyQt6.QtGui import QCloseEvent  # noqa: E402
ev2 = QCloseEvent()
main.closeEvent(ev2)
assert ev2.isAccepted() is True and fake_ok.worker.isRunning() is False, "线程正常收尾后应允许关闭"
del main.pages["正常"]
print("[PASS] 7 关闭窗口等待工作线程收尾；超时忽略关闭并提示，收尾完成才真正关闭")


# --- 8. 旧配置补记 PID 前核对窗口标题 ---
main._bound_hwnd, main._bound_pid, main._bound_title = 999, 0, "旧游戏"
with patch.object(window, "is_valid", lambda h: h == 999), \
     patch.object(window, "pid", lambda h: 4321), \
     patch.object(window, "title", lambda h: "别的新程序"), \
     patch.object(main, "_save_global_quiet") as spy_save:
    main.refresh_bind_status()
    assert spy_save.call_count == 1, "标题不符清空绑定后应落盘，避免下次启动重复检测"
assert main._bound_hwnd == 0 and main._bound_pid == 0, (main._bound_hwnd, main._bound_pid)

main._bound_hwnd, main._bound_pid, main._bound_title = 999, 0, "旧游戏"
with patch.object(window, "is_valid", lambda h: h == 999), \
     patch.object(window, "pid", lambda h: 4321), \
     patch.object(window, "title", lambda h: "旧游戏"), \
     patch.object(window, "matches_pid", lambda h, p: True):
    main.refresh_bind_status()
assert main._bound_hwnd == 999 and main._bound_pid == 4321, (main._bound_hwnd, main._bound_pid)
assert config.load_global().get("hwnd_pid") == 4321
main._bound_hwnd = main._bound_pid = 0
main._bound_title = ""
print("[PASS] 8 旧配置补记 hwnd_pid 前核对窗口标题，标题不符视为句柄复用")


# --- 9. 即时试匹配：PID 校验 + NOT 确认时长 ---
main.add_group("匹配组")
assert main.add_profile("匹配测试", "匹配组")
tpl = np.zeros((16, 16, 3), dtype=np.uint8)
tpl[:, :] = (30, 200, 30)
tpl[0:8, 0:8] = (240, 240, 240)
tpl_file = TMP / "t.png"
cv2.imwrite(str(tpl_file), tpl)
prof = config.normalize_profile(config.load_profiles()["匹配测试"])
_active = prof.get("active_variant", "")
_bucket = prof["variants"][_active] if _active in prof["variants"] else prof
rule_match = _bucket["rules"][0]
rule_match.update({
    "name": "纯NOT确认", "enabled": True, "match_mode": "expr", "threshold": 0.8,
    "templates": [str(tpl_file)], "not_confirm_ms": 300, "repeat_limit": 1,
    "condition": {"op": "AND", "terms": [{"name": "t.png", "neg": True}]},
    "action": {"type": "none"}, "jump_to": 0,
})
config.save_profiles({**config.load_profiles(), "匹配测试": prof})

frame = np.zeros((300, 400, 3), dtype=np.uint8)
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: (0, 0, 400, 300)), \
     patch.object(ui.MainWindow, "save_profile", lambda self, *a, **k: None), \
     patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (frame, (0, 0, 400, 300))):
    main._bound_hwnd, main._bound_pid = 123, 777
    dlg = instant_match.InstantMatchDialog(main, "匹配测试")
    assert "未命中" in dlg.lbl_result.text(), (dlg.lbl_result.text(), dlg.lbl_preview.text())
    dlg._neg_states[0]["t.png"] = time.monotonic() - 1.0
    dlg.refresh()
    assert "命中" in dlg.lbl_result.text(), dlg.lbl_result.text()
    dlg.close()
    warns.clear()
    with patch.object(window, "matches_pid", lambda h, p=0: False):
        dlg2 = instant_match.InstantMatchDialog.__new__(instant_match.InstantMatchDialog)
        dlg2.app_window = main
        dlg2.lbl_preview, dlg2.lbl_result, dlg2.lbl_hint = QLabel(), QLabel(), QLabel()
        dlg2.table, dlg2.combo_rule = QTableWidget(0, 3), QComboBox()
        instant_match.InstantMatchDialog._match(dlg2)
    assert not warns, "窗口内应内联提示未绑定，不再弹模态警告框"
    assert "尚未绑定窗口" in dlg2.lbl_preview.text(), dlg2.lbl_preview.text()
main._bound_hwnd = main._bound_pid = 0
main.delete_profile("匹配测试", confirm=False)
print("[PASS] 9 即时试匹配：PID 不符拒绝抓取，NOT 确认时长与真实运行口径一致")


# --- 10. 窗口消息点击补按住移动；截图单次拷贝；大屏多图性能提示；备份子系统拆分 ---
class FakeMsgU32:
    def __init__(self):
        self.calls = []

    def ScreenToClient(self, hwnd, point_ref):
        return 0

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.calls.append((msg, wp))
        return 1


fm = FakeMsgU32()
orig_is_u32 = input_sim.user32
orig_sleep = input_sim.time.sleep
input_sim.user32 = fm
input_sim.time.sleep = lambda s: None
try:
    info = input_sim.click(50, 60, hwnd=1, method="message")
finally:
    input_sim.user32 = orig_is_u32
    input_sim.time.sleep = orig_sleep
assert info["ok"] is True
assert fm.calls == [
    (input_sim.WM_MOUSEMOVE, 0),
    (input_sim.WM_LBUTTONDOWN, input_sim.MK_LBUTTON),
    (input_sim.WM_MOUSEMOVE, input_sim.MK_LBUTTON),
    (input_sim.WM_LBUTTONUP, 0),
], fm.calls


class RawShot:
    width, height = 3, 2
    bgra = bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24])


cap_obj = capture.ScreenCapture.__new__(capture.ScreenCapture)
cap_obj._sct = types.SimpleNamespace(grab=lambda mon: RawShot())
img = cap_obj.grab((0, 0, 3, 2))
assert img.shape == (2, 3, 3) and img.flags["C_CONTIGUOUS"], img.shape
assert img[0, 0].tolist() == [1, 2, 3] and img[1, 2].tolist() == [21, 22, 23], img.tolist()

wp = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=True)
wlogs = []
wp.log.connect(wlogs.append)
wp._maybe_log_perf_hint((0, 0, 3840, 2160), [(0, {"name": "a", "template_regions": {}}, [None] * 4, ["a", "b", "c", "d"], [0.8] * 4, None, "")])
assert any("性能提示" in s and "4/4" in s for s in wlogs), wlogs
wp._maybe_log_perf_hint((0, 0, 3840, 2160), [(0, {"name": "a"}, [None] * 4, ["a", "b", "c", "d"], [0.8] * 4, None, "")])
assert sum("性能提示" in s for s in wlogs) == 1, "性能提示每次运行只应输出一次"
wq = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=True)
wq_logs = []
wq.log.connect(wq_logs.append)
wq._maybe_log_perf_hint((0, 0, 800, 600), [(0, {"name": "a"}, [None] * 4, ["a", "b", "c", "d"], [0.8] * 4, None, "")])
assert not any("性能提示" in s for s in wq_logs), wq_logs
wr = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=True)
wr_logs = []
wr.log.connect(wr_logs.append)
regions = {"a": [0, 0, 100, 100], "b": [0, 0, 100, 100], "c": [0, 0, 100, 100], "d": [0, 0, 100, 100]}
wr._maybe_log_perf_hint((0, 0, 3840, 2160), [(0, {"name": "a", "template_regions": regions}, [None] * 4, ["a", "b", "c", "d"], [0.8] * 4, None, "")])
assert not any("性能提示" in s for s in wr_logs), wr_logs
assert config.BACKUP_KEEP == config_backup.BACKUP_KEEP
assert config._prune_backups is config_backup._prune_backups
assert config.backup_dir is config_backup.backup_dir
assert config._atomic_write_bytes is config_backup._atomic_write_bytes
assert config.save_global.__module__ == "app.config"
assert config_backup.__file__.endswith("config_backup.py")
print("[PASS] 10 窗口消息点击序列补全、截图单次拷贝、大屏性能提示、config 备份子系统拆分")
print("ALL PASS")
shutil.rmtree(TMP, ignore_errors=True)
