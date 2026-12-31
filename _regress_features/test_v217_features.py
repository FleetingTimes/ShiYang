"""2.0.17 回归：内部问题 1-9 修复。

1. 设置页「识别图」路径与实际可写目录一致（不再是 app_dir/assets/templates）；
2. 删除最后一个脚本可回到 0 脚本空态；
3. 注入方式默认 sendinput，文案与默认值一致；
4. 窗口绑定记录进程 ID：句柄被复用给其他进程后判定为未绑定；
5. 关闭「动作前置」时 sendinput 仅在前台才注入，窗口消息模式不受限；
6. 命中延时后窗口缩放：限制区域与命中框同比缩放并夹在新客户区内；
7. 纯 NOT 步骤点击：无固定点击点时跳过并提示，配置固定点后按客户区点点击；
8. 备份淘汰同时清理过量的 *.corrupt 损坏原件；
9. 导入配置包选项（同名另存副本 / 是否恢复分组），且 restore_nav=False 时脚本仍可见落盘。
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v217_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox  # noqa: E402
import numpy as np  # noqa: E402

app = QApplication.instance() or QApplication([])
warns = []
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: warns.append(a))

from app import config, ui, ui_settings, window, worker  # noqa: E402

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


def wipe_user():
    shutil.rmtree(Path(os.environ["APPDATA"]) / config.APP_NAME, ignore_errors=True)
    shutil.rmtree(APP_ROOT / "assets", ignore_errors=True)


class FakeScreenCapture:
    def __init__(self, frame):
        self.frame = frame

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def grab(self, _rect):
        return self.frame


# --- 1. 设置页识别图路径 ---
main = ui.MainWindow()
real_root = str(config.templates_root())
label_texts = [w.text() for w in main.settings_page.findChildren(QLabel)]
assert real_root in label_texts, "设置页未显示实际识别图目录"
fake_tpl_root = TMP / "fake_user_templates"
orig_tpl_fn = config.templates_root
config.templates_root = lambda: fake_tpl_root
try:
    fresh_settings = ui_settings.SettingsPage(main, None)
    fresh_texts = [w.text() for w in fresh_settings.findChildren(QLabel)]
finally:
    config.templates_root = orig_tpl_fn
assert str(fake_tpl_root) in fresh_texts, fresh_texts
assert not any(t.replace("/", "\\").endswith("assets\\templates") for t in fresh_texts), fresh_texts
print("[PASS] 1 设置页识别图路径使用 templates_root()（随包与用户目录一致）")

# --- 2. 删除最后一个脚本回到 0 脚本 ---
assert main.pages == {}
main.add_group("G1")
assert main.add_profile("唯一", "G1")
assert main.profiles and main.pages
assert main.delete_profile("唯一", confirm=False) is True
assert main.profiles == {} and main.pages == {}, (main.profiles, list(main.pages))
assert config.load_profiles() == {}
assert config.nav_children(config.load_nav(), "G1") == []
assert main.stacked.currentWidget() is main.settings_page
print("[PASS] 2 删除最后一个脚本后可回到 0 脚本空态")

# --- 3. 注入方式文案与默认值一致 ---
assert config.load_global()["input_method"] == "sendinput"
combo = main.settings_page.combo_input_method
assert combo.currentIndex() == 0
item0, item1 = combo.itemText(0), combo.itemText(1)
assert "默认" in item0 and "推荐" not in item0 and "推荐" not in item1, (item0, item1)
print("[PASS] 3 注入方式默认 SendInput 与文案一致")

# --- 4. 窗口进程身份校验 ---
orig_valid, orig_pid = window.is_valid, window.pid
window.is_valid = lambda h: int(h) == 777
window.pid = lambda h: 4242
try:
    assert window.matches_pid(777, 4242) is True
    assert window.matches_pid(777, 9999) is False, "进程不一致应判无效"
    assert window.matches_pid(777, 0) is True, "旧配置无 pid 时保持兼容"
    assert window.matches_pid(778, 4242) is False
finally:
    window.is_valid, window.pid = orig_valid, orig_pid

w_pid = worker.AutomationWorker({**config.load_global(), "hwnd": 777, "hwnd_pid": 4242}, [], {}, dry_run=True)
with patch.object(window, "is_valid", lambda h: int(h) == 777), \
     patch.object(window, "pid", lambda h: 4242), \
     patch.object(window, "client_rect", lambda h: (0, 0, 100, 80)), \
     patch.object(window, "title", lambda h: "Game"):
    t = w_pid.resolve_target()
    assert t is not None and t[0] == 777 and t[2] == (0, 0, 100, 80), t
with patch.object(window, "is_valid", lambda h: int(h) == 777), \
     patch.object(window, "pid", lambda h: 5555), \
     patch.object(window, "client_rect", lambda h: (0, 0, 100, 80)), \
     patch.object(window, "title", lambda h: "OtherApp"):
    assert w_pid.resolve_target() is None, "句柄被复用给其他进程后不得继续截图/注入"

with patch.object(window, "is_valid", lambda h: int(h) == 888), \
     patch.object(window, "pid", lambda h: 5151), \
     patch.object(window, "client_rect", lambda h: (0, 0, 320, 200)), \
     patch.object(window, "title", lambda h: "FakeGame"), \
     patch.object(window, "target_is_elevated", lambda h: False):
    main.bind_window(888)
    assert main._bound_hwnd == 888 and main._bound_pid == 5151
    saved = config.load_global()
    assert saved["hwnd"] == 888 and saved["hwnd_pid"] == 5151, saved
with patch.object(window, "is_valid", lambda h: int(h) == 888), \
     patch.object(window, "pid", lambda h: 6161), \
     patch.object(window, "client_rect", lambda h: (0, 0, 320, 200)), \
     patch.object(window, "title", lambda h: "OtherApp"), \
     patch.object(window, "target_is_elevated", lambda h: False):
    main.refresh_bind_status()
    assert main._bound_hwnd == 0 and main._bound_pid == 0, "进程变化后界面应判定为未绑定"
main.save_global()
print("[PASS] 4 绑定记录进程 ID，句柄被复用后 worker 与界面均判定失效")

# --- 5. 关闭动作前置时 sendinput 前台校验 ---
def make_ctx(cfg, action, atype="click", hit=(0.9, 10, 10, 12, 12, 0), names=("a.png",)):
    client = (0, 0, 400, 300)
    return worker._ActionContext(
        cfg=cfg, rule={"name": "步骤"}, action=action, atype=atype, hit_text="命中「a.png」",
        cap=None, hwnd=4242, client=client, region=client, hit=hit, names=list(names),
        thresholds=[0.5] * len(names), action_tpl=None, action_tpl_name="",
        orig_pos=0, depth=0, deadline=None,
    )

cfg_no_act = {**config.load_global(), "activate_before_action": False, "input_method": "sendinput"}
w5 = worker.AutomationWorker(cfg_no_act, [], {}, dry_run=False)
w5._last_act_warn = 0.0
calls, logs = [], []
w5._execute = lambda action, x, y, hwnd=None, method="sendinput": calls.append((x, y, method)) or {"ok": True}
w5.log.connect(logs.append)
ctx_click = make_ctx(cfg_no_act, {"type": "click"})
with patch.object(window, "is_foreground", lambda h: False):
    w5._act_input(ctx_click, {"total_executed": 0, "stat": {"executed": 0}})
assert calls == [], "非前台时 sendinput 不应注入"
assert any("不在前台" in line and "已跳过本次点击" in line for line in logs), logs
w5._last_act_warn = 0.0
with patch.object(window, "is_foreground", lambda h: True):
    w5._act_input(ctx_click, {"total_executed": 0, "stat": {"executed": 0}})
assert len(calls) == 1 and calls[0][2] == "sendinput", calls

cfg_msg = {**config.load_global(), "activate_before_action": False, "input_method": "message"}
w5b = worker.AutomationWorker(cfg_msg, [], {}, dry_run=False)
w5b._last_act_warn = 0.0
calls_b = []
w5b._execute = lambda action, x, y, hwnd=None, method="sendinput": calls_b.append((x, y, method)) or {"ok": True}
ctx_msg = make_ctx(cfg_msg, {"type": "click"})
with patch.object(window, "is_foreground", lambda h: False):
    w5b._act_input(ctx_msg, {"total_executed": 0, "stat": {"executed": 0}})
assert len(calls_b) == 1 and calls_b[0][2] == "message", calls_b
print("[PASS] 5 关闭前置时 sendinput 非前台跳过；前台与窗口消息模式正常注入")

# --- 6. 命中延时后窗口缩放重映射 ---
old_client = (100, 100, 800, 600)
old_region = (300, 200, 200, 100)
hit0 = (0.9, 20, 10, 40, 20, 0)
region, nhit = worker.AutomationWorker._remap_after_delay(old_client, old_region, hit0, (150, 120, 800, 600))
assert region == (350, 220, 200, 100) and nhit == hit0, (region, nhit)
p_old = worker.AutomationWorker.resolve_action_point(old_client, old_region, *hit0[1:5], {"type": "click"}, "a.png")
p_new = worker.AutomationWorker.resolve_action_point((150, 120, 800, 600), region, *nhit[1:5], {"type": "click"}, "a.png")
assert (p_new[0] - p_old[0], p_new[1] - p_old[1]) == (50, 20), (p_old, p_new)

region2, nhit2 = worker.AutomationWorker._remap_after_delay(old_client, old_region, hit0, (100, 100, 400, 300))
assert region2 == (200, 150, 100, 50), region2
assert nhit2 == (0.9, 10, 5, 20, 10, 0), nhit2
p_half = worker.AutomationWorker.resolve_action_point((100, 100, 400, 300), region2, *nhit2[1:5], {"type": "click"}, "a.png")
assert p_half == (220, 160), p_half

region3, nhit3 = worker.AutomationWorker._remap_after_delay(
    (0, 0, 800, 600), (600, 500, 200, 100), (1.0, 10, 10, 20, 20, 0), (0, 0, 100, 100)
)
assert region3[0] >= 0 and region3[1] >= 0 and region3[0] + region3[2] <= 100 and region3[1] + region3[3] <= 100, region3
p_tiny = worker.AutomationWorker.resolve_action_point((0, 0, 100, 100), region3, *nhit3[1:5], {"type": "click"}, "a.png")
assert 0 <= p_tiny[0] < 100 and 0 <= p_tiny[1] < 100, p_tiny

# 端到端：命中延时期间窗口从 800x600 缩到 400x300，点击点应同比映射到窗口内
import cv2  # noqa: E402

frame = np.zeros((600, 800, 3), dtype=np.uint8)
tpl = np.zeros((20, 20, 3), dtype=np.uint8)
tpl[:, :] = (40, 80, 120)
tpl[0:10, 0:10] = (230, 200, 180)
tpl[10:20, 10:20] = (20, 240, 60)
frame[220:240, 340:360] = tpl  # 限制区域 [300,200,200,100] 内偏移 (40,20)
tpl_path = TMP / "resize_target.png"
cv2.imwrite(str(tpl_path), tpl)
rule = {
    "name": "延时缩放", "enabled": True, "threshold": 0.8,
    "template_regions": {"resize_target.png": [300, 200, 200, 100]},
    "delay_ms": 30, "repeat_limit": 1, "jump_to": -2,
    "action": {"type": "click"},
}
cfg6 = {**config.load_global(), "hwnd": 12345, "interval_ms": 50}
cfg6["activate_before_action"] = False
cfg6["input_method"] = "sendinput"
w6 = worker.AutomationWorker(cfg6, [(rule, [str(tpl_path)])])
target_calls = {"n": 0}


def _target_seq():
    target_calls["n"] += 1
    if target_calls["n"] == 1:
        return 12345, "Fake", (100, 100, 800, 600)
    return 12345, "Fake", (100, 100, 400, 300)


captured = []
w6.resolve_target = _target_seq
w6._sleep_with_global = lambda *a, **k: None
w6._sleep_interruptible = lambda *a, **k: True
w6._execute = lambda action, x, y, hwnd=None, method="sendinput": captured.append((x, y)) or {"ok": True}
orig_cap = worker.ScreenCapture
worker.ScreenCapture = lambda: FakeScreenCapture(frame)
try:
    with patch.object(window, "is_foreground", lambda h: True):
        w6.run()
finally:
    worker.ScreenCapture = orig_cap
assert captured == [(275, 215)], f"延时后窗口缩放点击坐标异常: {captured}"
print("[PASS] 6 命中延时后窗口平移/缩放，限制区域与点击点正确重映射")

# --- 7. 纯 NOT 步骤点击 ---
cfg7 = {**config.load_global(), "activate_before_action": False, "input_method": "sendinput"}
w7 = worker.AutomationWorker(cfg7, [], {}, dry_run=True)
logs7 = []
w7.log.connect(logs7.append)
pure_hit = (1.0, 0, 0, 0, 0, -1)
ctx_no_point = make_ctx(cfg7, {"type": "click"}, hit=pure_hit, names=())
w7._act_input(ctx_no_point, {"total_executed": 0, "stat": {"executed": 0}})
assert any("已跳过本次点击" in line and "固定点击点" in line for line in logs7), logs7
assert not any("拟执行" in line for line in logs7), logs7
logs7.clear()
ctx_fixed = make_ctx(cfg7, {"type": "click", "click_point": [100, 50], "offset_x": 5, "offset_y": 6},
                     hit=pure_hit, names=())
w7._act_input(ctx_fixed, {"total_executed": 0, "stat": {"executed": 0}})
assert any("拟执行" in line and "@ (105, 56)" in line for line in logs7), logs7
logs7.clear()
ctx_template_basis = make_ctx(cfg7, {"type": "click", "click_basis": "template", "click_point": [100, 50]},
                             hit=pure_hit, names=())
w7._act_input(ctx_template_basis, {"total_executed": 0, "stat": {"executed": 0}})
assert any("@ (100, 50)" in line for line in logs7), logs7
print("[PASS] 7 纯 NOT 点击：无固定点跳过并提示，配置固定点后按客户区坐标点击")

# --- 8. .corrupt 备份淘汰 ---
folder = TMP / "prune_bak"
folder.mkdir(exist_ok=True)
for i in range(config.BACKUP_KEEP + 3):
    (folder / f"profiles.2026123{i}-000000.corrupt").write_bytes(b"corrupt")
for i in range(2):
    (folder / f"profiles.20261230-00000{i}.bak").write_bytes(b"{}")
meta = {p.name: {"kind": "auto"} for p in folder.iterdir()}
all_corrupts = sorted(p.name for p in folder.glob("profiles.*.corrupt"))
expected_removed = set(all_corrupts[:3])
config._prune_backups("profiles", folder, meta=meta)
kept_corrupts = sorted(p.name for p in folder.glob("profiles.*.corrupt"))
assert kept_corrupts == all_corrupts[3:], kept_corrupts
assert len(list(folder.glob("profiles.*.bak"))) == 2
saved_meta = config._load_backup_meta()
assert expected_removed.isdisjoint(set(saved_meta)), "被淘汰的损坏原件元数据未清理"
print("[PASS] 8 *.corrupt 只保留最近若干份并同步清理元数据")

# --- 9. 导入配置包选项 ---
dlg = ui_settings.ImportBundleDialog(main)
assert dlg.chk_rename.isChecked() is False and dlg.chk_restore_nav.isChecked() is True


def make_bundle(path: Path, script: str, group: str):
    manifest = {
        "format": config.BUNDLE_FORMAT, "version": config.BUNDLE_VERSION,
        "profiles": [script], "nav": {"groups": [group], "children": {group: [script]}},
        "global_detect": False,
    }
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("profiles.json", json.dumps({"profiles": {script: config.new_profile()}}, ensure_ascii=False))
        zf.writestr(f"templates/{group}/{script}/pic.png", b"img")


def run_import(window_obj, pkg: Path, rename: bool, restore_nav: bool):
    def _fake_exec(self):
        self.chk_rename.setChecked(rename)
        self.chk_restore_nav.setChecked(restore_nav)
        return QDialog.DialogCode.Accepted

    with patch.object(ui_settings.QFileDialog, "getOpenFileName",
                      staticmethod(lambda *a, **k: (str(pkg), ""))), \
         patch.object(ui_settings.ImportBundleDialog, "exec", _fake_exec):
        window_obj.settings_page.import_bundle()


# 9a 空态 + 不恢复包内导航：脚本仍应可见并落盘到「导入脚本」
wipe_user()
pkg_a = TMP / "bundle_opt_a.zip"
make_bundle(pkg_a, "包脚本", "包分组")
main_a = ui.MainWindow()
run_import(main_a, pkg_a, rename=False, restore_nav=False)
nav_a = config.load_nav()
assert nav_a["groups"] == ["导入脚本"], nav_a
assert nav_a["children"]["导入脚本"] == ["包脚本"], nav_a
assert "包脚本" in config.load_profiles() and "包脚本" in main_a.profiles
assert (config.profile_template_dir("包脚本", nav=nav_a) / "pic.png").read_bytes() == b"img"
# 9b 已有分组 + 同名另存副本 + 不恢复包内导航
wipe_user()
pkg_b = TMP / "bundle_opt_b.zip"
make_bundle(pkg_b, "同名", "包分组")
main_b = ui.MainWindow()
main_b.add_group("老分组")
assert main_b.add_profile("同名", "老分组")
run_import(main_b, pkg_b, rename=True, restore_nav=False)
nav_b = config.load_nav()
assert "包分组" not in nav_b["groups"], "restore_nav=False 不应引入包内分组"
assert "同名" in main_b.profiles and "同名 副本" in main_b.profiles, list(main_b.profiles)
assert nav_b["children"]["老分组"] == ["同名", "同名 副本"], nav_b["children"]
# 9c 默认恢复包内导航（rename=False 时同名覆盖）
wipe_user()
pkg_c = TMP / "bundle_opt_c.zip"
make_bundle(pkg_c, "丙", "丙分组")
main_c = ui.MainWindow()
run_import(main_c, pkg_c, rename=False, restore_nav=True)
nav_c = config.load_nav()
assert nav_c["groups"] == ["丙分组"] and nav_c["children"]["丙分组"] == ["丙"], nav_c
print("[PASS] 9 导入对话框选项生效：同名另存副本 / 不恢复导航仍落盘可见 / 默认恢复导航")
print("ALL PASS")
shutil.rmtree(TMP, ignore_errors=True)
