"""副本管理排序、新增副本绑定状态、固定窗口隐藏「应用到全部」回归"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_mgmt_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QAbstractSpinBox, QApplication  # noqa: E402

app = QApplication([])

from app import config, window  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _seed_fixture import write_seed_profiles  # noqa: E402
write_seed_profiles(APP_ROOT / "profiles.json")  # 基础分组/脚本夹具
window.is_valid = lambda h: bool(h)
window.client_rect = lambda h: (0, 0, 1280, 720)
window.title = lambda h: "FakeGame"
window.target_is_elevated = lambda h: False

main = MainWindow()
main.show()
main._bound_hwnd = 12345
main._bound_title = "FakeGame"  # 旧配置需有绑定时标题，标题一致才补记 PID
main.refresh_bind_status()

# --- 1. 新增副本继承当前全局绑定状态（不再显示未绑定） ---
assert main.add_profile("新日常A", "日常")
assert main.add_profile("新日常B", "日常")
page_a = main.pages["新日常A"]
assert "已绑定" in page_a.lbl_bind.text(), page_a.lbl_bind.text()
assert "1280x720" in page_a.lbl_bind.text(), page_a.lbl_bind.text()
assert main.pages["新日常B"].lbl_bind.text() == page_a.lbl_bind.text()
assert main.add_group("新顶级")
assert main.add_profile("新顶级脚本", "新顶级")
assert "已绑定" in main.pages["新顶级脚本"].lbl_bind.text()
print("[PASS] 新增脚本同步已绑定状态")

# --- 1b. 新增 / 复制 / 导入页面所有数字框均无上下箭头 ---
def assert_no_spin_buttons(widget, label):
    spins = widget.findChildren(QAbstractSpinBox)
    assert spins, label
    for sp in spins:
        assert sp.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons, (
            label, sp.objectName(), sp.value(), sp.buttonSymbols()
        )


for p in list(main.pages.values()) + [main.global_detect_page, main.settings_page]:
    assert_no_spin_buttons(p, "初始页面")
assert main.clone_profile("新日常A", "复制出的副本", "日常")
assert_no_spin_buttons(main.pages["复制出的副本"], "复制副本")
assert main.add_profile("设置中新增", "日常")
assert_no_spin_buttons(main.pages["设置中新增"], "设置新增副本")
print("[PASS] 新增 / 复制 / 全局 / 设置页数字框统一隐藏上下箭头")

# --- 2. 拖拽排序：脚本上移 / 下移，分组拖动排序，同步侧栏与配置 ---
daily = list(main.nav["children"]["日常"])
assert "新日常A" in daily and "新日常B" in daily
idx_a = daily.index("新日常A")
idx_b = daily.index("新日常B")
assert abs(idx_a - idx_b) == 1
first, second = ("新日常A", "新日常B") if idx_a < idx_b else ("新日常B", "新日常A")

main._handle_nav_drop("profile", second, "profile", first, True)
assert main.nav["children"]["日常"].index(second) == main.nav["children"]["日常"].index(first) - 1
# 侧栏按钮顺序同步
sub_names = [main.group_widgets["日常"][2].itemAt(i).widget().text()
             for i in range(main.group_widgets["日常"][2].count())
             if main.group_widgets["日常"][2].itemAt(i).widget()]
assert sub_names.index(second) < sub_names.index(first), sub_names
# 持久化后仍然保持
assert config.load_nav()["children"]["日常"] == main.nav["children"]["日常"]
# 下移还原
main._handle_nav_drop("profile", second, "profile", first, False)
assert main.nav["children"]["日常"].index(second) == main.nav["children"]["日常"].index(first) + 1
assert config.load_nav()["children"]["日常"] == main.nav["children"]["日常"]
# 分组容器拖动排序
groups_before = list(config.nav_groups(main.nav))
if groups_before.index("新顶级") > 0:
    target = groups_before[groups_before.index("新顶级") - 1]
    main._handle_nav_drop("group", "新顶级", "group", target, True)
    assert config.nav_groups(main.nav).index("新顶级") == groups_before.index("新顶级") - 1
    groups_before = list(config.nav_groups(main.nav))
if groups_before.index("新顶级") < len(groups_before) - 1:
    target = groups_before[groups_before.index("新顶级") + 1]
    main._handle_nav_drop("group", "新顶级", "group", target, False)
    assert config.nav_groups(main.nav).index("新顶级") == groups_before.index("新顶级") + 1
print("[PASS] 脚本拖拽排序 / 分组拖动排序、侧栏同步与持久化")

# --- 3. 固定窗口时隐藏「应用到全部」，跟随识别图时显示 ---
page_a.set_edit_mode(True)
for p in (page_a, main.global_detect_page):
    p.combo_action.setCurrentIndex(p.combo_action.findData("click"))
    p.combo_click_basis.setCurrentIndex(p.combo_click_basis.findData("template"))
    assert not p.btn_apply_click_all.isHidden()
    p.combo_click_basis.setCurrentIndex(p.combo_click_basis.findData("client"))
    assert p.btn_apply_click_all.isHidden(), "固定窗口应隐藏应用到全部"
    p.combo_click_basis.setCurrentIndex(p.combo_click_basis.findData("template"))
    assert not p.btn_apply_click_all.isHidden()
    p.combo_action.setCurrentIndex(p.combo_action.findData("click_image"))
    assert p.btn_apply_click_all.isHidden()
print("[PASS] 固定窗口 / 点击图片隐藏应用到全部，跟随识别图显示")

# 切换规则往返：加载固定窗口配置后仍隐藏
page_a.combo_action.setCurrentIndex(page_a.combo_action.findData("click"))
page_a.combo_click_basis.setCurrentIndex(page_a.combo_click_basis.findData("client"))
page_a._commit_current_rule()
page_a.add_rule()
page_a.on_rule_selected(0)
assert page_a.combo_click_basis.currentData() == "client"
assert page_a.btn_apply_click_all.isHidden()
print("[PASS] 规则切换往返保持隐藏")
print("ALL PASS")
