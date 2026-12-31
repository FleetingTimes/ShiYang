"""设计令牌、统一 QSS 与 5 个自制复合控件回归（全隔离临时目录）"""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_theme_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QGroupBox, QLabel, QPushButton, QVBoxLayout  # noqa: E402

app = QApplication([])

from app import config, theme, widgets  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

# --- 1. 设计令牌与生成式 QSS 完整 ---
assert theme.PALETTE["primary"] == "#e53935"
assert theme.METRICS["fs_xs"] == 10 and theme.METRICS["fs_sm"] == 11
qs = theme.qss()
for selector in ("QFrame#Sidebar", "QGroupBox", "#EditModeBtn", "#PrimaryBtn",
                 "StatusBadge[state=", "PillTabs", "ToggleSwitch", '[role="hint_box"]',
                 "QPushButton.SubBtn", "QTabWidget#SettingsTabs"):
    assert selector in qs, selector
assert "font-size: 9px" not in qs
sidebar_qss = qs.split("QFrame#Sidebar {")[1].split("}")[0]
assert "border-right: none" in sidebar_qss, sidebar_qss
assert "QFrame#SidebarDivider { background: #efe3e3" in qs
assert "QFrame#ClockCard" in qs
print("[PASS] 设计令牌与统一 QSS")

# --- 2. UI 层不再散落内联样式（仅保留全局 QSS 入口）---
ui_srcs = {name: (ROOT / "app" / name).read_text(encoding="utf-8")
           for name in ("ui.py", "ui_profile.py", "ui_common.py")}
inline = [(name, ln.strip()) for name, src in ui_srcs.items() for ln in src.splitlines()
          if "setStyleSheet(" in ln and "COMPACT_QSS" not in ln]
assert not inline, inline
assert any("theme.apply_role(" in src for src in ui_srcs.values())
assert "theme.apply_role(" in ui_srcs["ui_common.py"]
print("[PASS] ui/ui_profile/ui_common 无残留内联样式且保留主题角色调用")

# --- 3. 5 个自制控件均为原生控件子类且行为正确 ---
nav = widgets.NavItemBtn("日常", "group")
assert isinstance(nav, QPushButton) and nav.text() == "日常" and nav.isCheckable()
assert not nav.icon().isNull()
for kind in ("group", "profile", "global", "settings"):
    assert not widgets._nav_icon(kind).isNull()

card = widgets.SectionCard("分组")
assert isinstance(card, QGroupBox)
card.set_body_layout(QVBoxLayout())

pills = widgets.PillTabs()
seen = []
pills.selected.connect(seen.append)
pills.set_items([("默认", ""), ("高速方案", "高速方案"), ("省时方案", "省时方案")], "")
assert pills.isVisible()
pills._buttons[1].click()
assert seen == ["高速方案"] and pills.currentData() == "高速方案"
assert pills._buttons[1].isChecked() and not pills._buttons[0].isChecked()
pills.setCurrentData("")
assert pills.currentData() == "" and pills._buttons[0].isChecked()
pills.set_items([])
assert not pills.isVisible()

badge = widgets.StatusBadge("只读", "readonly")
assert isinstance(badge, QLabel) and badge.text() == "只读"
for state in ("idle", "running", "paused", "dry", "editing", "readonly", "ok", "warn"):
    badge.set_state(state)
    assert badge.property("state") == state
badge.set_state("invalid")
assert badge.property("state") == "idle"

switch = widgets.ToggleSwitch("自动运行")
assert isinstance(switch, QPushButton) and switch.isCheckable()
toggled = []
switch.toggled.connect(toggled.append)
switch.setChecked(True)
assert switch.isChecked() and toggled == [True]
print("[PASS] NavItemBtn / SectionCard / PillTabs / StatusBadge / ToggleSwitch")

# --- 4. 主窗口接线：状态徽章、开关、胶囊与方案切换同步 ---
main = MainWindow()
main.show()
assert isinstance(main.lbl_run_state, widgets.StatusBadge)
assert main.lbl_run_state.text() == "未运行" and main.lbl_run_state.property("state") == "idle"
assert isinstance(main.settings_page.chk_variant_autorun, widgets.ToggleSwitch)
assert isinstance(main.global_detect_page.lbl_state, widgets.StatusBadge)
assert all(isinstance(b, widgets.NavItemBtn) and not b.icon().isNull()
           for b in main.nav_buttons.values())

main.add_profile("主题测试脚本", "日常")
page = main.pages["主题测试脚本"]
assert isinstance(page.lbl_readonly_badge, widgets.StatusBadge)
assert page.lbl_readonly_badge.property("state") == "readonly"
assert isinstance(page.pill_variants, widgets.PillTabs)
assert page.pill_variants.isVisible() and len(page.pill_variants._buttons) == 1  # 同名默认方案

page.set_edit_mode(True)
assert page.lbl_readonly_badge.text() == "编辑中"
assert page.lbl_readonly_badge.property("state") == "editing"
page.set_edit_mode(False)

page.variants["方案A"] = config.effective_profile(page.current_config())
page.variants["方案B"] = config.effective_profile(page.current_config())
page._refresh_variant_bar()
assert page.pill_variants.isVisible() and len(page.pill_variants._buttons) == 3
page.pill_variants._buttons[2].click()
assert page.combo_variant.currentData() == "方案B"
assert page.active_variant == "方案B"
assert page.pill_variants.currentData() == "方案B"

main.update_run_status()
assert main.lbl_run_state.property("state") == "idle"
main.close()
print("[PASS] 主窗口接线与方案胶囊联动")
print("ALL PASS")
