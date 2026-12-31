"""「分组 / 脚本」两级识别图目录：归属联动、跨组移动与配置包回归"""
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_grouped_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
BASE = APP_ROOT / "assets" / "templates"
BASE.mkdir(parents=True)
config.app_dir = lambda: APP_ROOT

# --- 1. 构造当前两级目录与真实配置 ---
profiles = {
    "示例1": config.new_profile(),
    "活动A": config.new_profile(),
    "扩展A": config.new_profile(),
    "隐藏脚本": config.new_profile(),
}
nav = {
    "groups": ["日常", "活动", "扩展"],
    "children": {"日常": ["示例1"], "活动": ["活动A"], "扩展": ["扩展A"]},
    "expanded": {},
}
user_dir = Path(os.environ["APPDATA"]) / "ShiYang"
user_dir.mkdir(parents=True)
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": profiles, "nav": nav}, ensure_ascii=False), encoding="utf-8"
)

pictures = {
    "示例1": ("日常/示例1/主图.png", b"sample-10"),
    "活动A": ("活动/活动A/完成.png", b"act-win"),
    "扩展A": ("扩展/扩展A/就绪.png", b"ext-ready"),
    "隐藏脚本": ("_未分组/隐藏脚本/旧图.png", b"hidden-img"),
    config.GLOBAL_TEMPLATE_DIR: ("_global/公告.png", b"global-img"),
}
for name, (rel, data) in pictures.items():
    p = BASE / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)

main = MainWindow()
assert not hasattr(main, "migrated_templates")
for name, (rel, data) in pictures.items():
    target = BASE / rel
    assert target.is_file() and target.read_bytes() == data, (name, target)
assert config.profile_template_dir("示例1", nav=main.nav).resolve() == (BASE / "日常" / "示例1").resolve()
assert config.profile_template_dir("隐藏脚本", nav=main.nav).resolve() == (
    BASE / config.UNGROUPED_GROUP / "隐藏脚本"
).resolve()
print("[PASS] 两级识别图目录启动即用，各脚本归属路径与内容完整")

# --- 2. 归属联动：跨分组移动 / 移出侧栏 / 分组改名 / 删除 ---
assert main.add_group("新分组")
config.move_profile_template_dir("示例1", "新分组", nav=main.nav)
assert (BASE / "新分组" / "示例1" / "主图.png").read_bytes() == b"sample-10"
assert not (BASE / "日常" / "示例1").exists()

config.nav_place(main.nav, "示例1", "扩展")
config.save_nav(main.nav)
config.move_profile_template_dir("示例1", "扩展", nav=main.nav)
assert (BASE / "扩展" / "示例1" / "主图.png").read_bytes() == b"sample-10"
assert not (BASE / "新分组" / "示例1").exists()

config.nav_rename_group(main.nav, "扩展", "扩展本")
config.save_nav(main.nav)
for child in config.nav_children(main.nav, "扩展本"):
    config.move_profile_template_dir(child, "扩展本", nav=main.nav)
assert (BASE / "扩展本" / "示例1" / "主图.png").is_file()
assert (BASE / "扩展本" / "扩展A" / "就绪.png").is_file()
assert not (BASE / "扩展" / "扩展A").exists() and not (BASE / "扩展" / "示例1").exists()

main.remove_profile_from_group("示例1")
assert (BASE / config.UNGROUPED_GROUP / "示例1" / "主图.png").is_file()

config.nav_place(main.nav, "示例1", "日常")
config.save_nav(main.nav)
config.move_profile_template_dir("示例1", "日常", nav=main.nav)
assert (BASE / "日常" / "示例1" / "主图.png").read_bytes() == b"sample-10"
assert not (BASE / config.UNGROUPED_GROUP / "示例1").exists()
print("[PASS] 分组改名、跨组移动、移出侧栏与重新归组均同步迁移图片")

ok, removed = config.delete_profile("隐藏脚本", remove_templates=True)
assert ok and removed == 1
assert not (BASE / config.UNGROUPED_GROUP / "隐藏脚本").exists()
print("[PASS] 删除脚本同步清理两级目录")

# --- 3. 配置包导出/导入路径与恢复 ---
bundle = TMP / "bundle.zip"
manifest = config.export_config_bundle(bundle, ["示例1", "活动A"], include_global=True)
with zipfile.ZipFile(bundle) as zf:
    names = set(zf.namelist())
    assert "templates/日常/示例1/主图.png" in names, names
    assert "templates/活动/活动A/完成.png" in names, names
    assert "templates/_global/公告.png" in names, names
(config.profile_template_dir("示例1") / "主图.png").unlink()
result = config.import_config_bundle(bundle)
assert result["templates"] >= 3
assert (config.profile_template_dir("示例1") / "主图.png").read_bytes() == b"sample-10"
print("[PASS] 配置包使用两级路径导出并完整恢复")

print("ALL PASS")
