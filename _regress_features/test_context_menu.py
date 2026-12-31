"""侧栏右键菜单、剪贴板复制粘贴、分组导入导出与鼠标拖拽回归（全隔离临时目录）"""
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_ctx_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config, ui  # noqa: E402
from app.ui import MainWindow, _NavItemButton  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

main = MainWindow()
main.show()

# --- 1. 设置页只保留「常规」「导入/导出」「关于」，侧栏按钮支持右键与拖放 ---
tabs = [main.settings_page.settings_tabs.tabText(i)
        for i in range(main.settings_page.settings_tabs.count())]
assert tabs == ["常规", "导入/导出", "关于"], tabs
assert not hasattr(main.settings_page, "list_daily")
assert not hasattr(main.settings_page, "list_groups")
for group, (btn, box, _layout) in main.group_widgets.items():
    assert isinstance(btn, _NavItemButton) and btn.nav_kind == "group" and btn.nav_name == group
    assert btn.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    assert btn.acceptDrops()
for name, btn in main.nav_buttons.items():
    if name in ("全局", "设置"):
        continue
    assert isinstance(btn, _NavItemButton) and btn.nav_kind == "profile" and btn.nav_name == name
    assert btn.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    assert btn.acceptDrops()
print("[PASS] 设置页精简与侧栏按钮右键/拖放能力")


# --- 2. 三类右键菜单项集合 ---
captured = []


def fake_exec(self, *args, **kwargs):
    captured.append([a.text() for a in self.actions() if not a.isSeparator()])
    return None


with patch.object(QMenu, "exec", fake_exec):
    main._show_group_menu("日常", main.group_widgets["日常"][0], QPoint(0, 0))
    group_items = captured[-1]
    for item in ("重命名分组", "在此新增脚本", "粘贴脚本", "导出本组脚本...", "导入脚本到本组...", "删除分组"):
        assert item in group_items, (item, group_items)
    main._show_profile_menu("示例1", main.nav_buttons["示例1"], QPoint(0, 0))
    profile_items = captured[-1]
    assert profile_items == ["重命名脚本", "复制脚本", "删除脚本"], profile_items
    main._show_sidebar_blank_menu(QPoint(0, 0))
    assert captured[-1] == ["新增分组", "新增脚本", "整理识别图", "清理未引用识别图"], captured[-1]
print("[PASS] 分组 / 脚本 / 侧栏空白右键菜单项")

# --- 3. 分组删除：空组直接删除，非空组提示列出脚本名 ---
assert main.add_group("空分组")
assert main.remove_group("空分组")
assert "空分组" not in config.nav_groups(main.nav)
warns = []
with patch.object(QMessageBox, "warning", lambda *a, **k: warns.append((a, k))):
    assert main.remove_group("日常") is False
assert warns, "非空分组删除应弹出提示"
text = str(warns[-1][0][2])
assert "分组「日常」中还有" in text
for name in config.nav_children(main.nav, "日常"):
    assert name in text, (name, text)
assert "日常" in config.nav_groups(main.nav)
print("[PASS] 空分组直接删除，非空分组拒绝并列出子脚本名")

# --- 4. 脚本复制（剪贴板）→ 分组右键粘贴，生成独立副本并复制识别图 ---
src = "示例1"
img = config.profile_template_dir(src) / "a.png"
img.parent.mkdir(parents=True, exist_ok=True)
img.write_bytes(b"fake-png")
main._copy_profile_to_clipboard(src)
assert main._script_clipboard == src
assert main.add_group("活动组")
main._paste_profile_to_group("活动组")
assert "示例1 副本" in main.profiles
assert config.nav_children(main.nav, "活动组") == ["示例1 副本"]
assert (config.profile_template_dir("示例1 副本", group="活动组") / "a.png").is_file()
main._paste_profile_to_group("活动组")
assert "示例1 副本2" in main.profiles
assert config.nav_children(main.nav, "活动组") == ["示例1 副本", "示例1 副本2"]
print("[PASS] 复制脚本入剪贴板、跨组粘贴与副本识别图继承")

# --- 5. 分组右键导出 / 导入脚本包 ---
bundle = TMP / "group_export.zip"
with patch.object(ui.QFileDialog, "getSaveFileName", return_value=(str(bundle), "")):
    main.export_group_profiles("活动组")
assert bundle.is_file()
with zipfile.ZipFile(bundle) as zf:
    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    assert set(manifest["profiles"]) == {"示例1 副本", "示例1 副本2"}, manifest
    assert manifest["global_detect"] is False
    assert any(n.startswith("templates/活动组/示例1 副本/") for n in zf.namelist())

assert main.add_group("导入组")
with patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(bundle), "")), \
     patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
    main.import_bundle_to_group("导入组")
assert set(config.nav_children(main.nav, "导入组")) == {"示例1 副本 副本", "示例1 副本2 副本"}
assert (config.profile_template_dir("示例1 副本 副本", group="导入组") / "a.png").is_file()
assert config.nav_children(main.nav, "活动组") == ["示例1 副本", "示例1 副本2"]
print("[PASS] 分组脚本导出 / 导入到指定分组（重名另存副本）并同步识别图目录")

# --- 6. 鼠标拖拽：分组排序、脚本同组重排与跨组移动 ---
groups_before = list(config.nav_groups(main.nav))
target = groups_before[0] if groups_before[0] != "导入组" else groups_before[1]
main._handle_nav_drop("group", "导入组", "group", target, True)
assert config.nav_groups(main.nav).index("导入组") == config.nav_groups(main.nav).index(target) - 1
main._handle_nav_drop("profile", "示例1 副本2", "profile", "示例1 副本", True)
assert config.nav_children(main.nav, "活动组") == ["示例1 副本2", "示例1 副本"]
main._handle_nav_drop("profile", "示例1 副本", "group", "导入组", True)
assert "示例1 副本" in config.nav_children(main.nav, "导入组")
assert config.nav_children(main.nav, "活动组") == ["示例1 副本2"]
assert not (config.profile_template_dir("示例1 副本", group="活动组") / "a.png").exists()
assert (config.profile_template_dir("示例1 副本", group="导入组") / "a.png").is_file()
loaded_nav = config.load_nav()
for k in sorted(set(loaded_nav) | set(main.nav)):
    assert loaded_nav.get(k) == main.nav.get(k), (k, loaded_nav.get(k), main.nav.get(k))
print("[PASS] 拖拽分组排序、脚本同组重排、跨组移动与识别图目录迁移")
print("ALL PASS")
