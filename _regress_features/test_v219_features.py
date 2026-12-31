"""2.0.19 回归：2.0.18 排查出的 8 项问题修复。

1. config_backup 与 config 循环导入：直接先导入 config_backup 不再失败；
2. 即时试匹配预览：按客户区局部坐标裁剪/画框，窗口原点非 (0,0) 时命中框与置信度正确；
3. 即时试匹配：NOT 确认计时中提示“确认中”，未绑定窗口内联提示不弹模态框；
4. 全局接管命中延时后窗口失效：进入冷却并记录，不重复立即命中；
5. 旧配置 pid=0 且标题缺失视为失效并落盘；标题不符清空绑定后同步落盘；
6. 窗口消息点击按住移动消息失败不影响已完成的按下/抬起判定；
7. 关闭窗口超时保留窗口时急停监控仍在运行；收尾成功后才停止监控且无超时噪音日志。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v219_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from PyQt6.QtGui import QCloseEvent  # noqa: E402
import numpy as np  # noqa: E402
import cv2  # noqa: E402

app = QApplication.instance() or QApplication([])
warns = []
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: warns.append(a))

from app import config, config_backup, input_sim, instant_match, ui, window, worker  # noqa: E402

# --- 1. 直接先导入 config_backup（反向导入顺序）不再循环导入失败 ---
res = subprocess.run(
    [sys.executable, "-c", "import app.config_backup as cb; import app.config as c; print(cb.BACKUP_KEEP, cb.config.__name__, c.BACKUP_KEEP)"],
    cwd=str(ROOT), capture_output=True, text=True,
    env={**os.environ, "PYTHONPATH": str(ROOT)},
)
assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
assert res.stdout.strip() == "6 app.config 6", res.stdout
print("[PASS] 1 先导入 config_backup 再导入 config 不再触发循环导入")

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
CLIENT = (120, 80, 400, 300)


# --- 2/3. 即时试匹配坐标、NOT 确认提示、未绑定内联提示 ---
main.add_group("试匹配组")
assert main.add_profile("坐标测试", "试匹配组")
tpl = np.zeros((16, 16, 3), dtype=np.uint8)
tpl[:, :] = (30, 200, 30)
tpl[0:8, 0:8] = (240, 240, 240)
TPL_ROOT = TMP / "tpl_root"
TPL_ROOT.mkdir(parents=True, exist_ok=True)
config.templates_root = lambda: TPL_ROOT  # 隔离识别图目录，避免写入项目 assets
TNAME = "tpl219.png"
cv2.imwrite(str(TPL_ROOT / TNAME), tpl)


def _update_first_rule(**kw):
    prof = config.normalize_profile(config.load_profiles()["坐标测试"])
    act = prof.get("active_variant", "")
    bucket = prof["variants"][act] if act in prof["variants"] else prof
    rule = bucket["rules"][0]
    rule.update({
        "name": "坐标步骤", "enabled": True, "threshold": 0.8,
        "templates": [TNAME], "template_regions": {TNAME: [20, 30, 120, 120]},
        "action": {"type": "none"}, "jump_to": 0, **kw,
    })
    config.save_profiles({**config.load_profiles(), "坐标测试": prof})


_update_first_rule(match_mode="any")
# 模板位于客户区局部 (30,40)，限制区域局部 (20,30,120,120)，窗口原点 (120,80)
frame = np.zeros((300, 400, 3), dtype=np.uint8)
frame[40:56, 30:46] = tpl
with patch.object(window, "matches_pid", lambda h, p=0: True), \
     patch.object(window, "client_rect", lambda h: CLIENT), \
     patch.object(ui.MainWindow, "save_profile", lambda self, *a, **k: None), \
     patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (frame, CLIENT)):
    main._bound_hwnd, main._bound_pid = 321, 777
    dlg = instant_match.InstantMatchDialog(main, "坐标测试")
    box = dlg._boxes[0]
    assert box[3] is True and box[2] > 0.9, box
    x0, y0 = box[0][0], box[0][1]
    assert abs(x0 - 30) <= 1 and abs(y0 - 40) <= 1, box
    assert "✓" in dlg.table.item(0, 2).text() and "0.0" not in dlg.table.item(0, 2).text(), dlg.table.item(0, 2).text()
    assert "命中" in dlg.lbl_result.text(), dlg.lbl_result.text()
    dlg.close()

    # NOT 确认计时中：提示确认中而不是直接未命中
    _update_first_rule(
        match_mode="expr", not_confirm_ms=300,
        condition={"op": "AND", "terms": [{"name": TNAME, "neg": True}]},
    )
    blank = np.zeros((300, 400, 3), dtype=np.uint8)
    with patch.object(instant_match.screenshot, "grab_client", lambda hwnd, activate=False: (blank, CLIENT)):
        dlg_not = instant_match.InstantMatchDialog(main, "坐标测试")
        assert "NOT 条件确认中" in dlg_not.lbl_result.text(), dlg_not.lbl_result.text()
        dlg_not._neg_states[0][TNAME] = time.monotonic() - 1.0
        dlg_not.refresh()
        assert "综合判定：命中" in dlg_not.lbl_result.text(), dlg_not.lbl_result.text()
        dlg_not.close()

    # 未绑定窗口：内联提示、不弹模态警告框
    warns.clear()
    with patch.object(window, "matches_pid", lambda h, p=0: False):
        main._bound_hwnd = 0
        dlg_un = instant_match.InstantMatchDialog(main, "坐标测试")
        assert not warns, warns
        assert "尚未绑定窗口" in dlg_un.lbl_preview.text(), dlg_un.lbl_preview.text()
        assert "未执行" in dlg_un.lbl_result.text(), dlg_un.lbl_result.text()
        dlg_un.close()
main._bound_hwnd = main._bound_pid = 0
print("[PASS] 2/3 即时试匹配：局部坐标画框与置信度正确；NOT 确认中提示；未绑定内联提示不弹窗")

# --- 4. 全局接管命中延时后窗口失效进入冷却 ---
w = worker.AutomationWorker(dict(CFG_BASE), [], {}, dry_run=False)
w._running = True
w._cooldown_ms = 800
w._cooldown_until = 0.0
w._active_mono = lambda: 10.0
rule_delay = {"name": "延时规则", "delay_ms": 1,
              "action": {"type": "click", "click_basis": "client", "click_point": [5, 5]}}
w._global_rules = [(rule_delay, [None], ["a.png"], [0.9], None, "")]
w._match_rule = lambda *a, **k: ((0.95, 0, 0, 0, 0, 0), (100, 100, 800, 600))
w.resolve_target = lambda: None
w._sleep_interruptible = lambda ms, deadline=None: True
w._execute = lambda *a, **k: (_ for _ in ()).throw(AssertionError("窗口失效后不应执行动作"))
glogs = []
w.log.connect(glogs.append)
assert w._try_global(np.zeros((600, 800, 3), dtype=np.uint8), (100, 100, 800, 600), 1234, 3) is True
assert abs(w._cooldown_until - 10.8) < 1e-6, w._cooldown_until
assert w.global_stats["takeovers"] == 0, w.global_stats
assert any("跳过本次全局动作" in s for s in glogs) and any("冷却" in s for s in glogs), glogs
print("[PASS] 4 全局接管命中延时后目标失效：跳过动作并进入冷却")

# --- 5. 旧配置 pid=0 且标题缺失/不符：清空绑定并落盘 ---
main._bound_hwnd, main._bound_pid, main._bound_title = 999, 0, ""
with patch.object(window, "is_valid", lambda h: h == 999), \
     patch.object(window, "pid", lambda h: 4321), \
     patch.object(window, "title", lambda h: "任意新窗口"):
    main.refresh_bind_status()
assert main._bound_hwnd == 0 and main._bound_pid == 0, (main._bound_hwnd, main._bound_pid)
assert config.load_global()["hwnd"] == 0, "标题缺失的旧配置视为失效后应落盘清空"

main._bound_hwnd, main._bound_pid, main._bound_title = 888, 0, "旧游戏"
with patch.object(window, "is_valid", lambda h: h == 888), \
     patch.object(window, "pid", lambda h: 4321), \
     patch.object(window, "title", lambda h: "别的新程序"):
    main.refresh_bind_status()
assert main._bound_hwnd == 0 and config.load_global()["hwnd"] == 0, "标题不符清空绑定后应落盘"
main._bound_hwnd = main._bound_pid = 0
main._bound_title = ""
print("[PASS] 5 旧配置标题缺失或变化视为失效，清空绑定并同步落盘")

# --- 6. 窗口消息点击：按住移动消息失败不影响点击成功判定 ---
class FlakyU32:
    def __init__(self):
        self.calls = []

    def ScreenToClient(self, hwnd, point_ref):
        return 0

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.calls.append((msg, wp))
        if msg == input_sim.WM_MOUSEMOVE and wp == input_sim.MK_LBUTTON:
            return 0
        return 1


fu = FlakyU32()
orig_u32, orig_sleep = input_sim.user32, input_sim.time.sleep
input_sim.user32, input_sim.time.sleep = fu, (lambda s: None)
try:
    info = input_sim.click(50, 60, hwnd=1, method="message")
finally:
    input_sim.user32, input_sim.time.sleep = orig_u32, orig_sleep
assert info["ok"] is True, info
assert fu.calls == [
    (input_sim.WM_MOUSEMOVE, 0),
    (input_sim.WM_LBUTTONDOWN, input_sim.MK_LBUTTON),
    (input_sim.WM_MOUSEMOVE, input_sim.MK_LBUTTON),
    (input_sim.WM_LBUTTONUP, 0),
], fu.calls
print("[PASS] 6 窗口消息点击按住移动消息失败不判整次点击失败")


# --- 7. 关闭窗口：超时保留时急停仍在运行；正常收尾才停监控 ---
class FakeWorker:
    def __init__(self, stop_after_wait=None):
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
        self.stub = True

    def stop(self, timeout_ms=3000):
        self.stop_calls.append(timeout_ms)
        return not self.worker.isRunning()


class FakeEvent:
    def __init__(self):
        self.ignored = False

    def ignore(self):
        self.ignored = True

    def accept(self):
        pass


m2 = ui.MainWindow()
assert m2._emergency_stop._running is True
stuck = FakePage("卡住", FakeWorker(None))
m2.pages["卡住"] = stuck
ev = FakeEvent()
real_time = ui.time
ticks = iter([1000.0, 2000.0, 2000.0, 2000.0])
ui.time = types.SimpleNamespace(monotonic=lambda: next(ticks, 2000.0))
try:
    warns.clear()
    m2.closeEvent(ev)
finally:
    ui.time = real_time
assert ev.ignored is True, "线程未结束时必须忽略关闭事件"
assert any("仍有任务在收尾" in str(a[1]) for a in warns), warns
assert m2._emergency_stop._running is True, "窗口保留时急停监控必须仍在运行"
assert not stuck.stop_calls, "忽略关闭时不应调用页面 stop(0) 产生超时噪音日志"

okpage = FakePage("正常", FakeWorker(3))
m2.pages.clear()
m2.pages["正常"] = okpage
ui.time = types.SimpleNamespace(monotonic=lambda: 1000.0)
ev2 = QCloseEvent()
try:
    m2.closeEvent(ev2)
finally:
    ui.time = real_time
assert ev2.isAccepted() is True, "线程收尾完成后应允许关闭"
assert m2._emergency_stop._running is False, "正常关闭后才停止急停监控"
assert okpage.stop_calls == [0], okpage.stop_calls
print("[PASS] 7 关闭超时保留窗口时急停监控仍在运行；收尾完成后才停止监控")

shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
