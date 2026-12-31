"""分组纯容器 + 脚本子项 + 旧顶级脚本迁移回归（全隔离临时目录）"""
import json
import os
import shutil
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

# --- 1. 旧导航配置兼容与持久化 ---
user_dir = TMP / "appdata" / config.APP_NAME
user_dir.mkdir(parents=True, exist_ok=True)
legacy = {"daily": ["示例1", "示例2"], "top": ["活动", "扩展"], "daily_expanded": True}
(user_dir / "profiles.json").write_text(
    json.dumps({"nav": legacy}, ensure_ascii=False), encoding="utf-8"
)
nav = config.load_nav()
assert config.nav_groups(nav) == ["日常", "活动", "扩展"]
assert nav["children"]["日常"] == ["示例1", "示例2"]
assert nav["daily"] == ["示例1", "示例2"] and nav["top"] == ["活动", "扩展"]
assert nav["expanded"]["日常"] is True
assert config.nav_owner(nav, "示例1") == ("child", "日常")
assert config.nav_owner(nav, "活动") == ("group", "活动")
assert config.nav_owner(nav, "不存在") == ("", "")
config.nav_place(nav, "巡检", "activity_missing_fallback")
assert config.nav_owner(nav, "巡检") == ("child", "日常")
config.nav_place(nav, "巡检", "child:活动")
assert config.nav_children(nav, "活动") == ["巡检"]
assert config.nav_owner(nav, "巡检") == ("child", "活动")
config.save_nav(nav)
reloaded = config.load_nav()
assert reloaded["children"]["活动"] == ["巡检"] and reloaded["expanded"]["活动"] is True
config.nav_remove(reloaded, "巡检")
assert config.nav_owner(reloaded, "巡检") == ("", "")
(user_dir / "profiles.json").unlink()
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(user_dir / "profiles.json")  # 旧版默认脚本/分组夹具
print("[PASS] 旧导航配置兼容、分组/脚本归属与持久化")

# --- 2. 侧栏：纯分组容器，无箭头，点击分组名展开/收起 ---
main = MainWindow()
main.show()
settings = main.settings_page
assert list(main.group_widgets) == ["日常", "活动", "扩展", "归档"]
assert main.daily_layout.count() == 5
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
main.toggle_daily()
assert main.btn_daily.isChecked()
assert config.load_nav()["daily_expanded"] is True
print("[PASS] 分组纯容器、无箭头、点击展开/收起与状态持久化")

# --- 3. 新增脚本到任意分组；分组选项与侧栏同步 ---
options = dict(nav_target_options(main.nav))
assert options["活动"] == "活动" and "扩展" in options and "top" not in options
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
main.remove_daily_item("巡检")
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
assert main.remove_daily_item("定期子项") or True
assert main.remove_daily_item("定期子项副本") or True
assert main.remove_group("定期本") is True
assert "定期本" not in config.nav_groups(main.nav)
assert config.nav_owner(main.nav, "定期子项") == ("", "")
print("[PASS] 分组新增/改名/排序/删除与非空保护")

# --- 6. 旧版「与分组同名的脚本」一次性迁移为主脚本子项 ---
shutil.rmtree(APP_ROOT, ignore_errors=True)
(APP_ROOT / "assets" / "templates").mkdir(parents=True)
for name in ("巡检", "扩展"):
    folder = APP_ROOT / "assets" / "templates" / name
    folder.mkdir(parents=True)
    (folder / f"{name}.png").write_bytes(b"fake")
old_profiles = {
    "示例1": config.new_profile(),
    "巡检": config.normalize_profile({
        "rules": [config._merge_rule({
            "name": "攻", "templates": ["巡检.png"],
            "action": {"type": "run_profile", "run_profile": "扩展"},
        })]
    }),
    "扩展": config.new_profile(),
    "巡检-失败5次": config.new_profile(),
}
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": old_profiles, "nav": {
        "daily": ["示例1"], "top": ["巡检", "扩展"],
        "children": {"巡检": ["巡检-失败5次"]}, "daily_expanded": False,
    }}, ensure_ascii=False), encoding="utf-8",
)
migrated = config.migrate_legacy_top_scripts()
assert {a: b for a, b, _c in migrated} == {"巡检": "巡检（主脚本）", "扩展": "扩展（主脚本）"}, migrated
assert config.migrate_legacy_top_scripts() == []  # 幂等
moved = config.load_profiles()
assert "巡检" not in moved and "扩展" not in moved
assert "巡检（主脚本）" in moved and "扩展（主脚本）" in moved
assert (APP_ROOT / "assets" / "templates" / "巡检" / "巡检（主脚本）" / "巡检.png").is_file()
assert (APP_ROOT / "assets" / "templates" / "扩展" / "扩展（主脚本）" / "扩展.png").is_file()
assert not (APP_ROOT / "assets" / "templates" / "巡检" / "巡检.png").exists()
mnav = config.load_nav()
assert config.nav_children(mnav, "巡检") == ["巡检（主脚本）", "巡检-失败5次"]
assert config.nav_children(mnav, "扩展") == ["扩展（主脚本）"]
assert moved["巡检（主脚本）"]["rules"][0]["action"]["run_profile"] == "扩展（主脚本）"
print("[PASS] 旧顶级同名脚本迁移（配置/识别图/跨脚本引用同步且幂等）")
print("ALL PASS")
