"""分组纯容器 + 脚本子项 + 侧栏交互回归（全隔离临时目录）"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_groups_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config  # noqa: E402
from app.ui import CloneProfileDialog, MainWindow, nav_target_options  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

# --- 1. 导航配置读写与持久化 ---
user_dir = TMP / "appdata" / config.APP_NAME
user_dir.mkdir(parents=True, exist_ok=True)
saved_nav = {
    "groups": ["日常", "活动", "扩展"],
    "children": {"日常": ["示例1", "示例2"], "活动": [], "扩展": []},
    "expanded": {"日常": True},
}
(user_dir / "profiles.json").write_text(
    json.dumps({"nav": saved_nav}, ensure_ascii=False), encoding="utf-8"
)
nav = config.load_nav()
assert config.nav_groups(nav) == ["日常", "活动", "扩展"]
assert nav["children"]["日常"] == ["示例1", "示例2"]
assert set(nav) == {"groups", "children", "expanded"}
assert nav["expanded"]["日常"] is True
assert config.nav_owner(nav, "示例1") == ("child", "日常")
assert config.nav_owner(nav, "活动") == ("group", "活动")
assert config.nav_owner(nav, "不存在") == ("", "")
config.nav_place(nav, "巡检", "缺失分组")
assert config.nav_owner(nav, "巡检") == ("child", "日常")  # 无效位置回落到首个分组
config.nav_place(nav, "巡检", "活动")
assert config.nav_children(nav, "活动") == ["巡检"]
assert config.nav_owner(nav, "巡检") == ("child", "活动")
config.save_nav(nav)
reloaded = config.load_nav()
assert reloaded["children"]["活动"] == ["巡检"] and reloaded["expanded"]["活动"] is True
config.nav_remove(reloaded, "巡检")
assert config.nav_owner(reloaded, "巡检") == ("", "")
(user_dir / "profiles.json").unlink()
from _seed_fixture import write_seed_profiles  # noqa: E402
write_seed_profiles(user_dir / "profiles.json")
print("[PASS] 导航配置读写、分组/脚本归属与持久化")

# --- 2. 侧栏：纯分组容器，无箭头，点击分组名展开/收起 ---
main = MainWindow()
main.show()
settings = main.settings_page
assert list(main.group_widgets) == ["日常", "活动", "扩展", "归档"]
assert main.group_widgets["日常"][2].count() == 5
for group in ("日常", "活动", "扩展", "归档"):
    btn = main.group_widgets[group][0]
    assert btn.property("class") == "GroupBtn"
    assert "▸" not in btn.text() and "▾" not in btn.text()
    assert group not in main.nav_buttons  # 分组本身不对应脚本页
assert main.group_widgets["活动"][0].isChecked() is False
assert main.group_widgets["活动"][1].isHidden()
main.toggle_group("活动")
assert main.group_widgets["活动"][0].isChecked() is True
assert not main.group_widgets["活动"][1].isHidden()
assert config.load_nav()["expanded"]["活动"] is True
main.toggle_group("日常")
assert main.group_widgets["日常"][0].isChecked()
assert config.load_nav()["expanded"]["日常"] is True
print("[PASS] 分组纯容器、无箭头、点击展开/收起与状态持久化")

# --- 3. 新增脚本到任意分组；分组选项与侧栏同步 ---
options = dict(nav_target_options(main.nav))
assert options["活动"] == "活动" and "扩展" in options and set(options) == set(config.nav_groups(main.nav))
assert all(g in main.group_widgets for g in options)
assert main.add_profile("巡检", "活动")
assert config.nav_children(main.nav, "活动") == ["巡检"]
assert main.nav["expanded"]["活动"] is True
assert "巡检" in main.nav_buttons
main.select_page("巡检")
assert main.stacked.currentWidget() is main.pages["巡检"]
assert main.nav_buttons["巡检"].isChecked()
print("[PASS] 分组脚本新增、展开、页面切换与选中态")

# --- 4. 脚本排序、跨分组移动、从侧栏移出 ---
assert main.add_profile("巡检二", "活动")
assert config.nav_children(main.nav, "活动") == ["巡检", "巡检二"]


main._handle_nav_drop("profile", "巡检二", "profile", "巡检", True)
assert config.nav_children(main.nav, "活动") == ["巡检二", "巡检"]
assert [main.group_widgets["活动"][2].itemAt(i).widget().text()
        for i in range(main.group_widgets["活动"][2].count())] == ["巡检二", "巡检"]
assert config.load_nav()["children"]["活动"] == ["巡检二", "巡检"]
main._handle_nav_drop("profile", "巡检", "group", "扩展", True)
assert config.nav_children(main.nav, "活动") == ["巡检二"]
assert config.nav_children(main.nav, "扩展") == ["巡检"]
main.remove_profile_from_group("巡检")
assert config.nav_owner(main.nav, "巡检") == ("", "")
assert "巡检" in main.profiles and "巡检" in main.pages
print("[PASS] 脚本拖拽组内排序、拖到分组移动与移出侧栏")

# --- 5. 分组管理：新增 / 改名 / 排序 / 删除 ---
assert main.add_group("定期")
assert "定期" in dict(nav_target_options(main.nav))
assert "定期" in main.group_widgets
assert main.add_profile("定期子项", "定期")
dlg = CloneProfileDialog("定期子项", "定期", main, options=nav_target_options(main.nav))
assert dlg.combo_group.currentData() == "定期"
assert main.clone_profile("定期子项", "定期子项副本", "定期")
assert config.nav_children(main.nav, "定期") == ["定期子项", "定期子项副本"]
assert main.nav["expanded"]["定期"] is True
assert main.rename_group("定期", "定期本")
assert config.nav_children(main.nav, "定期本") == ["定期子项", "定期子项副本"]
assert "定期本" in dict(nav_target_options(main.nav))
assert main.move_group("定期本", -1)
assert "定期本" in config.nav_groups(main.nav)
assert main.remove_group("定期本") is False  # 非空不可删
assert main.remove_profile_from_group("定期子项") or True
assert main.remove_profile_from_group("定期子项副本") or True
assert main.remove_group("定期本") is True
assert "定期本" not in config.nav_groups(main.nav)
assert config.nav_owner(main.nav, "定期子项") == ("", "")
print("[PASS] 分组新增/改名/排序/删除与非空保护")

print("ALL PASS")
