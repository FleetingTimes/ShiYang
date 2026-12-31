import os
import sys
import time
import shutil
import zipfile
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(__file__).resolve().parent / "data"
if TMP.exists():
    shutil.rmtree(TMP)
TMP.mkdir(parents=True)
os.environ["APPDATA"] = str(TMP)
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from app import config, worker

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

CLIENT = (0, 0, 200, 100)
rng = np.random.default_rng(20261228)
STEP = rng.integers(30, 230, (20, 20, 3), dtype=np.uint8)
POPUP = rng.integers(30, 230, (20, 20, 3), dtype=np.uint8)
step_path = TMP / "step.png"
popup_path = TMP / "popup.png"
cv2.imwrite(str(step_path), STEP)
cv2.imwrite(str(popup_path), POPUP)

SRC = "回归源副本"
DST = "回归继承副本"
created_dirs = [config.templates_root() / config.template_group_for(n) / n for n in (SRC, DST, "UI继承副本")]
for d in created_dirs:
    if d.exists():
        shutil.rmtree(d)

try:
    # --- 1. 副本继承/复制 ---
    tpl_dir = config.profile_template_dir(SRC)
    shutil.copy2(step_path, tpl_dir / "step.png")
    src_cfg = config.normalize_profile({
        **config.new_profile(),
        "interval_ms": 333,
        "loop_enabled": True,
        "loop_count": 4,
        "global_detect": False,
        "rules": [config._merge_rule({
            "name": "继承步骤", "templates": ["step.png"], "threshold": 0.93,
            "jump_to": -2, "action": {"type": "key", "key": "f2"},
        })],
    })
    src_profiles = config.load_profiles()
    src_profiles[SRC] = src_cfg
    config.save_profiles(src_profiles)

    cloned, copied = config.clone_profile(SRC, DST)
    assert copied == 1, f"应复制 1 张识别图: {copied}"
    assert cloned["interval_ms"] == 333 and cloned["loop_count"] == 4 and cloned["global_detect"] is False
    assert cloned["rules"][0]["threshold"] == 0.93 and cloned["rules"][0]["jump_to"] == -2
    assert cloned["rules"][0]["action"]["key"] == "f2"
    assert (config.profile_template_dir(DST) / "step.png").is_file()
    # 源与副本互不影响
    src_profiles = config.load_profiles()
    src_profiles[SRC]["interval_ms"] = 999
    for v in src_profiles[SRC].get("variants", {}).values():
        v["interval_ms"] = 999
    config.save_profiles(src_profiles)
    assert config.load_profiles()[DST]["interval_ms"] == 333
    assert (config.profile_template_dir(DST) / "step.png").read_bytes() == step_path.read_bytes()
    print("[PASS] 副本继承/复制：步骤参数与识别图完整复制，之后互不影响")

    # --- 2. 配置包导入/导出 ---
    config.save_global_detect({"enabled": False, "cooldown_ms": 1234})
    bundle = TMP / "bundle.zip"
    manifest = config.export_config_bundle(bundle, [SRC, DST], include_global=True)
    assert set(manifest["profiles"]) == {SRC, DST} and manifest["global_detect"] is True
    with zipfile.ZipFile(bundle) as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names and "profiles.json" in names and "global.json" in names
        assert f"templates/{config.template_group_for(SRC)}/{SRC}/step.png" in names
        assert f"templates/{config.template_group_for(DST)}/{DST}/step.png" in names

    # 破坏当前配置与图片后，从包中恢复
    p2 = config.load_profiles()
    p2[SRC]["interval_ms"] = 50
    p2.pop(DST, None)
    config.save_profiles(p2)
    (config.profile_template_dir(SRC) / "step.png").unlink()
    result = config.import_config_bundle(bundle)
    assert set(result["profiles"]) == {SRC, DST}
    assert result["global"] is True and result["templates"] >= 2
    restored = config.load_profiles()
    assert restored[SRC]["interval_ms"] == 999 and DST in restored
    assert config.load_global_detect()["cooldown_ms"] == 1234
    assert (config.profile_template_dir(SRC) / "step.png").is_file()
    print("[PASS] 配置包导出/导入：副本参数、识别图与全局检测完整恢复")

    # 仅导出单副本不含全局
    single = TMP / "single.zip"
    m2 = config.export_config_bundle(single, [DST], include_global=False)
    assert m2["profiles"] == [DST] and m2["global_detect"] is False
    with zipfile.ZipFile(single) as zf:
        assert "global.json" not in zf.namelist()
    print("[PASS] 配置包按范围导出（仅当前副本不含全局）")

    # Zip Slip 防护
    evil = TMP / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "ShiYangConfig", "version": 1}))
        zf.writestr("profiles.json", json.dumps({"profiles": {}}))
        zf.writestr("templates/../escape.png", b"x")
    try:
        config.import_config_bundle(evil)
        raise AssertionError("恶意路径未被拒绝")
    except ValueError:
        pass
    print("[PASS] 配置包非法路径防护")

    # --- 执行器通用替身 ---
    class AlwaysStep:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, region):
            frame = np.zeros((100, 200, 3), dtype=np.uint8)
            frame[10:30, 10:30] = STEP
            return frame

    worker.ScreenCapture = AlwaysStep
    worker.window.is_valid = lambda h: True
    worker.window.client_rect = lambda h: CLIENT
    worker.window.title = lambda h: "FakeGame"
    worker.window.target_is_elevated = lambda h: False
    worker.input_sim.is_admin = lambda: True
    activations = []
    injections = []
    worker.window.activate = lambda h: activations.append(h) or True
    worker.input_sim.click = lambda x, y, hwnd=None, method="sendinput": injections.append(("click", x, y)) or {"ok": True}
    worker.input_sim.press_key = lambda vk, hwnd=None, method="sendinput": injections.append(("key", vk)) or {"ok": True}

    rule = {
        "name": "步骤1", "enabled": True, "templates": ["step.png"], "threshold": 0.85,
        "repeat_check": True, "repeat_limit": 0, "check_interval_ms": 20, "delay_ms": 0,
        "jump_to": -2, "jump_only": False, "template_jumps": {},
        "action": {"type": "click", "click_point": [20, 20], "offset_range_x": 0, "offset_range_y": 0},
    }
    cfg_run = {
        "hwnd": 123, "activate_before_action": True, "input_method": "message",
        "force_window_size": False, "interval_ms": 20, "loop_enabled": True, "loop_count": 3,
    }
    gd = {
        "enabled": True, "cooldown_ms": 0,
        "rules": [{
            "name": "全局", "enabled": True, "templates": ["popup.png"], "threshold": 0.9,
            "region": [0, 0, 0, 0], "delay_ms": 0,
            "action": {"type": "click", "click_point": [90, 50], "offset_range_x": 0, "offset_range_y": 0, "injection": ""},
        }],
        "_template_paths": [str(popup_path)],
    }

    class PopupThenStep:
        def __init__(self):
            self.n = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, region):
            self.n += 1
            frame = np.zeros((100, 200, 3), dtype=np.uint8)
            if self.n <= 2:
                frame[40:60, 80:100] = POPUP
            else:
                frame[10:30, 10:30] = STEP
            return frame

    # --- 3. 试运行：识别/跳转正常，但零置前、零注入 ---
    dry_logs = []
    worker.ScreenCapture = PopupThenStep
    w_dry = worker.AutomationWorker(cfg_run, [(rule, [str(step_path)])], gd, dry_run=True)
    w_dry.log.connect(dry_logs.append, Qt.ConnectionType.DirectConnection)
    w_dry.start()
    w_dry.wait(5000)
    assert not w_dry.isRunning()
    assert activations == [] and injections == [], f"试运行不应置前或注入: {activations}, {injections}"
    assert any("[试运行]" in s and "拟执行" in s and "未注入" in s for s in dry_logs), dry_logs
    assert any("[全局·试运行]" in s and "未注入" in s for s in dry_logs), dry_logs
    assert any("已提前停止：1/3 遍，拟执行 1 次" in s and "用时" in s for s in dry_logs), dry_logs
    assert w_dry.elapsed_seconds() > 0
    print("[PASS] 试运行：照常识别/跳转/记录日志，零置前零注入")

    # 对照：正常模式确实注入
    normal_logs = []
    worker.ScreenCapture = AlwaysStep
    w_norm = worker.AutomationWorker(cfg_run, [(rule, [str(step_path)])], dict(gd, enabled=False))
    w_norm.log.connect(normal_logs.append, Qt.ConnectionType.DirectConnection)
    w_norm.start()
    w_norm.wait(5000)
    assert len(injections) == 1 and len(activations) >= 1, f"正常模式应注入: {injections}"
    assert not any("试运行" in s for s in normal_logs)
    assert any("已提前停止：1/3 遍，执行 1 次" in s and "用时" in s for s in normal_logs), normal_logs
    print("[PASS] 对照：正常模式执行注入并记录运行用时")

    # --- 4. 运行计时（暂停期间冻结） ---
    class EmptyFrame:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, region):
            return np.zeros((100, 200, 3), dtype=np.uint8)

    worker.ScreenCapture = EmptyFrame
    cfg_one = dict(cfg_run, loop_enabled=False, loop_count=1)
    rule_loop = dict(rule, jump_to=0, repeat_check=True, repeat_limit=0, check_interval_ms=20)
    w_time = worker.AutomationWorker(cfg_one, [(rule_loop, [str(step_path)])], dict(gd, enabled=False))
    w_time.start()
    w_time.msleep(250)
    w_time.pause()
    t_before = w_time.elapsed_seconds()
    w_time.msleep(400)
    t_during = w_time.elapsed_seconds()
    assert abs(t_during - t_before) < 0.12, f"暂停期间计时未冻结: {t_before} -> {t_during}"
    w_time.resume()
    w_time.msleep(200)
    assert w_time.elapsed_seconds() > t_before + 0.15
    w_time.stop()
    w_time.wait(3000)
    final = w_time.elapsed_seconds()
    assert 0.4 <= final <= 1.2, f"有效运行时长异常: {final}"
    assert worker.AutomationWorker.format_elapsed(final).count(":") == 1
    print(f"[PASS] 运行计时：暂停冻结、恢复继续，有效用时 {final:.2f}s")

    # --- UI 冒烟 ---
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(sys.argv)
    from app import ui
    mw = ui.MainWindow()
    from app import version
    assert mw.windowTitle() == version.window_title()
    page = mw.pages[SRC]
    assert hasattr(page, "btn_try") and hasattr(mw, "lbl_elapsed") and mw.lbl_run_state.text() == "未运行"
    assert hasattr(mw.settings_page, "combo_export_scope")
    mw.clone_profile(SRC, "UI继承副本")
    created_dirs.append(config.templates_root() / config.template_group_for("UI继承副本") / "UI继承副本")
    assert "UI继承副本" in mw.pages and "UI继承副本" in mw.nav_buttons
    assert mw.pages["UI继承副本"].spin_interval.value() == mw.pages[SRC].spin_interval.value() == 999

    # 导入后刷新已有页面
    res = config.import_config_bundle(bundle)
    mw.apply_import_result(res)
    assert mw.pages[SRC].spin_interval.value() == 999
    assert mw.global_detect_page.spin_cooldown.value() == 1234

    # 试运行按钮状态与窗口标题
    worker.ScreenCapture = EmptyFrame  # 不命中，保持运行以检查按钮/标题状态
    activations.clear(); injections.clear()
    page.start_worker(cfg_run, [(rule, [str(step_path)])], dict(gd, enabled=False), dry_run=True)
    app.processEvents()
    assert page.is_dry_run() and page.btn_try.text() == "试运行中"
    assert "试运行中" in mw.windowTitle(), mw.windowTitle()
    page.stop()
    app.processEvents()
    assert page.btn_try.text() == "试运行"
    mw.close()
    print("[PASS] UI：复制副本入口、导入刷新、试运行按钮/标题状态")
    print("ALL PASS")
finally:
    for d in created_dirs:
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
