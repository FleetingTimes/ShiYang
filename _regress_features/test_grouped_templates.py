"""「分组 / 脚本」两级识别图目录：自动迁移、兼容读取、归属联动与配置包回归"""
import json
import os
import shutil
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

# --- 1. 构造旧平铺目录与真实配置 ---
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
    "daily": ["示例1"], "top": ["活动", "扩展"], "daily_expanded": False,
}
user_dir = Path(os.environ["APPDATA"]) / "ShiYang"
user_dir.mkdir(parents=True)
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": profiles, "nav": nav}, ensure_ascii=False), encoding="utf-8"
)

pictures = {
    "示例1": ("示例1/主图.png", b"sample-10"),
    "活动A": ("活动A/完成.png", b"act-win"),
    "扩展A": ("扩展A/就绪.png", b"ext-ready"),
    "隐藏脚本": ("隐藏脚本/旧图.png", b"hidden-img"),
    config.GLOBAL_TEMPLATE_DIR: ("_global/公告.png", b"global-img"),
}
for name, (rel, data) in pictures.items():
    p = BASE / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)

# 启动时 MainWindow 自动迁移
main = MainWindow()
migrated = {name: (grp, cnt) for name, grp, cnt in main.migrated_templates}
assert set(migrated) == {"示例1", "活动A", "扩展A", "隐藏脚本"}, migrated
assert migrated["示例1"] == ("日常", 1)
assert migrated["活动A"] == ("活动", 1)
assert migrated["扩展A"] == ("扩展", 1)
assert migrated["隐藏脚本"] == (config.UNGROUPED_GROUP, 1)
assert config.migrate_grouped_templates() == [], "迁移应幂等"
print("[PASS] 旧平铺识别图自动迁入 <分组>/<脚本>/，未显示脚本进 _未分组，幂等")

for name, (rel, data) in pictures.items():
    target = (BASE / rel) if name == config.GLOBAL_TEMPLATE_DIR else (config.profile_template_dir(name) / Path(rel).name)
    assert target.is_file() and target.read_bytes() == data, (name, target)
    assert not (BASE / name).exists() or not (BASE / name).is_file()
assert not any((BASE / n).is_dir() and list((BASE / n).glob("*.png")) for n in ("示例1", "活动A", "扩展A", "隐藏脚本"))
print("[PASS] 迁移后图片内容完整、原平铺目录无残留图片、_global 保持根目录")

# --- 2. 兼容读取：旧平铺残留图片仍能被 resolve_template 找到 ---
(BASE / "示例1").mkdir(parents=True, exist_ok=True)
(BASE / "示例1" / "旧版兼容.png").write_bytes(b"legacy")
assert config.resolve_template("旧版兼容.png", "示例1").read_bytes() == b"legacy"
assert config.resolve_template("主图.png", "示例1").read_bytes() == b"sample-10"
shutil.rmtree(BASE / "示例1")
print("[PASS] 旧平铺残留图片兼容读取，两级目录优先")

# --- 3. 归属联动：跨分组移动 / 移出侧栏 / 分组改名 / 删除 ---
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

main.remove_daily_item("示例1")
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

# --- 4. 配置包导出/导入路径与恢复 ---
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
