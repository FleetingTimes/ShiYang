"""按键录制与组合键：Esc/Enter/空格等修复、组合键录制与执行"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_keycombo_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEvent, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config, input_sim, keycapture, ui, worker  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

# --- 1. 按键名解析与规范化 ---
assert input_sim.parse_key_combo("f1") == ([], 0x70)
assert input_sim.parse_key_combo("esc") == ([], 0x1B)
assert input_sim.parse_key_combo("ctrl+shift+f1") == ([0x11, 0x10], 0x70)
assert input_sim.parse_key_combo("Shift + Ctrl + A") == ([0x11, 0x10], ord("A"))
assert input_sim.parse_key_combo("alt+f4") == ([0x12], 0x73)
assert input_sim.parse_key_combo("ctrl+win+enter") == ([0x11, 0x5B], 0x0D)
assert input_sim.combo_from_vks([0xA2, 0xA1], 0x70) == "ctrl+shift+f1"
assert input_sim.combo_from_vks([], 0x1B) == "esc"
assert input_sim.parse_key_combo("ctrl+unknown") is None
assert input_sim.parse_key_combo("f1+ctrl") is None  # 修饰键不能放在主键之后
assert input_sim.parse_key_combo("") is None
for key in ("esc", "enter", "space", "tab", "backspace", "printscreen", "pause", "apps"):
    assert input_sim.vk_from_name(key) is not None, key

# --- 2. Qt 键事件不再触发 QDialog 取消 ---
dlg = keycapture.KeyCaptureDialog()
rejected = []
dlg.rejected.connect(lambda: rejected.append(True))
btn = dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
assert not btn.autoDefault() and not btn.isDefault()
for qt_key, text in (
    (Qt.Key.Key_Escape, "\x1b"), (Qt.Key.Key_Return, "\r"),
    (Qt.Key.Key_Space, " "), (Qt.Key.Key_Tab, "\t"),
    (Qt.Key.Key_Backspace, "\x08"),
):
    ev = QKeyEvent(QEvent.Type.KeyPress, qt_key, Qt.KeyboardModifier.NoModifier, text)
    app.sendEvent(dlg, ev)
    app.processEvents()
    assert not rejected, qt_key
    assert dlg.key_name is None, qt_key
dlg.close()

# --- 3. 物理轮询：单键、特殊键与组合键 ---
def poll_with(held_vks, new_vks, initial=None):
    state = {"down": set(initial or [])}
    orig = keycapture.user32.GetAsyncKeyState
    keycapture.user32.GetAsyncKeyState = lambda vk: -32768 if vk in state["down"] else 0
    try:
        probe = keycapture.KeyCaptureDialog()  # 此时基线含 initial
        state["down"] = set(initial or []) | set(held_vks) | set(new_vks)
        probe._poll()
        name = probe.key_name
        probe.timer.stop()
        probe.close()
        return name
    finally:
        keycapture.user32.GetAsyncKeyState = orig

assert poll_with([], [0x1B]) == "esc"
assert poll_with([], [0x0D]) == "enter"
assert poll_with([], [0x20]) == "space"
assert poll_with([], [0x09]) == "tab"
assert poll_with([], [0x70]) == "f1"
assert poll_with([0x11, 0x10], [0x70]) == "ctrl+shift+f1"
assert poll_with([0x12], [0x73]) == "alt+f4"
assert poll_with([0xA2, 0xA1], [ord("A")]) == "ctrl+shift+a"
assert poll_with([0x11, 0x10], [0x70], initial=[0x11]) == "ctrl+shift+f1"  # 先按住 Ctrl 再开录制框

# 单独按住修饰键超过宽限期后按单修饰键录入
state = {"down": set()}
orig = keycapture.user32.GetAsyncKeyState
keycapture.user32.GetAsyncKeyState = lambda vk: -32768 if vk in state["down"] else 0
try:
    dlg = keycapture.KeyCaptureDialog()
    state["down"] = {0x10}
    dlg._poll()
    assert dlg.key_name is None and dlg._pending_mod == "shift"
    dlg._pending_mod_at -= 1.0
    dlg._poll()
    assert dlg.key_name == "shift"
    dlg.timer.stop()
    dlg.close()
finally:
    keycapture.user32.GetAsyncKeyState = orig

# --- 4. 执行端：sendinput 与 message 的组合键顺序 ---
sent = []
orig_send = input_sim._send
input_sim._send = lambda *inputs: sent.append([(i.union.ki.wVk, i.union.ki.dwFlags) for i in inputs]) or (True, 0)
try:
    res = input_sim.press_key("ctrl+shift+f1")
    assert res["ok"] and res["name"] == "ctrl+shift+f1"
    assert [vk for vk, _ in sent[0]] == [0x11, 0x10, 0x70]
    assert [vk for vk, _ in sent[1]] == [0x70, 0x10, 0x11]
    assert all(flags & input_sim.KEYEVENTF_KEYUP for _, flags in sent[1])
    sent.clear()
    res = input_sim.press_key(0x1B)
    assert res["ok"] and sent[0] == [(0x1B, 0)] and sent[1] == [(0x1B, input_sim.KEYEVENTF_KEYUP)]
finally:
    input_sim._send = orig_send

posted = []
orig_post = input_sim.user32.PostMessageW
input_sim.user32.PostMessageW = lambda hwnd, msg, wparam, lparam: posted.append((msg, wparam, lparam)) or True
try:
    res = input_sim.press_key("alt+f4", hwnd=123, method="message")
    assert res["ok"]
    assert [p[0] for p in posted] == [
        input_sim.WM_KEYDOWN, input_sim.WM_KEYDOWN,
        input_sim.WM_KEYUP, input_sim.WM_KEYUP,
    ]
    assert [p[1] for p in posted] == [0x12, 0x73, 0x73, 0x12]
    assert posted[1][2] & (1 << 31) == 0 and posted[2][2] & (1 << 31)
finally:
    input_sim.user32.PostMessageW = orig_post

# --- 5. worker 动作分派 ---
inj = []
orig_press = worker.input_sim.press_key
worker.input_sim.press_key = lambda vk, hwnd=None, method="sendinput": inj.append(vk) or {"ok": True}
try:
    assert worker.AutomationWorker._execute(None, {"type": "key", "key": "ctrl+shift+f1"}, 0, 0) == {"ok": True}
    assert inj[-1] == [0x11, 0x10, 0x70]
    assert worker.AutomationWorker._execute(None, {"type": "key", "key": "esc"}, 0, 0) == {"ok": True}
    assert inj[-1] == 0x1B  # 单键仍传 int，兼容旧调用
    try:
        worker.AutomationWorker._execute(None, {"type": "key", "key": "ctrl+nope"}, 0, 0)
        raise AssertionError("非法按键应抛错")
    except ValueError:
        pass
finally:
    worker.input_sim.press_key = orig_press

# --- 6. 界面：录制按钮与输入框支持组合键 ---
mw = ui.MainWindow()
try:
    pg = next(mw.stacked.widget(i) for i in range(mw.stacked.count())
              if isinstance(mw.stacked.widget(i), ui.ProfilePage))
    assert pg.edit_key.width() >= 100
    assert "组合键" in pg.edit_key.toolTip()
    pg.set_edit_mode(True, notify=False)
    pg.combo_action.setCurrentIndex(pg.combo_action.findData("key"))
    keycapture.capture_key = lambda parent=None: "ctrl+shift+f1"
    pg.record_key()
    assert pg.edit_key.text() == "ctrl+shift+f1"
    assert pg.rules[pg._current_index]["action"]["key"] == "ctrl+shift+f1"
finally:
    mw.close()
    shutil.rmtree(TMP, ignore_errors=True)

print("ALL PASS (按键录制修复 + 组合键)")
