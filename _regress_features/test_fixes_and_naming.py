"""同名脚本归属、一次性迁移标记、孤儿图归位/清理与参数方案全命名化回归"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_fixes_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

from app import config, theme, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
BASE = APP_ROOT / "assets" / "templates"
BASE.mkdir(parents=True)
config.app_dir = lambda: APP_ROOT
user_dir = Path(os.environ["APPDATA"]) / "ShiYang"
user_dir.mkdir(parents=True, exist_ok=True)

# --- 1. 同名分组 / 同名脚本：识别图归属优先子项 ---
nav = {
    "groups": ["日常", "巡检"],
    "children": {"日常": ["示例1"], "巡检": ["巡检"]},
    "expanded": {}, "daily": ["示例1"], "top": ["巡检"], "daily_expanded": False,
}
profiles = {
    "示例1": config.new_profile(),
    "巡检": config.normalize_profile({
        "rules": [config._merge_rule({"name": "检查", "templates": ["检查.png"]})]
    }),
}
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": profiles, "nav": nav}, ensure_ascii=False), encoding="utf-8"
)
config.save_nav(nav)
assert config.nav_owner(nav, "巡检") == ("group", "巡检")
assert config.nav_owner(nav, "巡检", prefer_child=True) == ("child", "巡检")
assert config.template_group_for("巡检", nav=nav) == "巡检"
assert config.profile_template_dir("巡检", nav=nav) == BASE / "巡检" / "巡检"
(BASE / "巡检" / "巡检").mkdir(parents=True, exist_ok=True)
(BASE / "巡检" / "巡检" / "检查.png").write_bytes(b"child-img")
assert config.resolve_template("检查.png", "巡检").read_bytes() == b"child-img"
print("[PASS] 分组与脚本同名时按子项归属，识别图不落入 _未分组")

# --- 2. 一次性迁移标记：旧主脚本不会在配置重置后复活 ---
config.reset_migration_state()
assert config.migration_done("legacy_top_scripts") is False
old_profiles = {
    "示例1": config.new_profile(),
    "扩展": config.normalize_profile({
        "rules": [config._merge_rule({"name": "旧步", "templates": ["旧图.png"]})]
    }),
}
old_nav = {
    "groups": ["日常", "扩展"],
    "children": {"日常": ["示例1"]},
    "expanded": {}, "daily": ["示例1"], "top": ["扩展"], "daily_expanded": False,
}
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": old_profiles, "nav": old_nav}, ensure_ascii=False), encoding="utf-8"
)
migrated = config.migrate_legacy_top_scripts(once=True)
assert {a: b for a, b, _c in migrated} == {"扩展": "扩展（主脚本）"}, migrated
assert config.migration_done("legacy_top_scripts") is True
assert config.migrate_legacy_top_scripts(once=True) == []
# 模拟配置被重置回旧格式：标记仍在，旧主脚本不得复活
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": old_profiles, "nav": old_nav}, ensure_ascii=False), encoding="utf-8"
)
assert config.migrate_legacy_top_scripts(once=True) == []
assert "扩展（主脚本）" not in config.load_profiles()
print("[PASS] 旧主脚本迁移带永久标记，配置重置也不会复活")

# --- 3. 孤儿识别图按引用归位；无引用图不被误搬 ---
profiles = {
    "巡检（全量）": config.normalize_profile({
        "rules": [config._merge_rule({"name": "识别", "templates": ["目标1.png", "完成.png"]})]
    }),
    "扩展（每周）": config.normalize_profile({
        "rules": [config._merge_rule({"name": "识别", "templates": ["末步.png"]})]
    }),
    "示例1": config.new_profile(),
}
nav = {
    "groups": ["日常", "巡检", "扩展"],
    "children": {"日常": ["示例1"], "巡检": ["巡检（全量）"], "扩展": ["扩展（每周）"]},
    "expanded": {}, "daily": ["示例1"], "top": ["巡检", "扩展"], "daily_expanded": False,
}
(user_dir / "profiles.json").write_text(
    json.dumps({"profiles": profiles, "nav": nav}, ensure_ascii=False), encoding="utf-8"
)
config.save_nav(nav)
for rel, data in (
    ("_未分组/巡检/目标1.png", b"op1"),
    ("_未分组/巡检/完成.png", b"win"),
    ("_未分组/巡检/首次巡检.png", b"unused"),
    ("扩展/扩展（主脚本）/末步.png", b"last"),
    ("扩展/扩展（主脚本）/就绪.png", b"unused2"),
    ("_global/弹窗.png", b"global"),
):
    p = BASE / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
main = ui.MainWindow()
main.close()
assert (BASE / "巡检" / "巡检（全量）" / "目标1.png").read_bytes() == b"op1"
assert (BASE / "巡检" / "巡检（全量）" / "完成.png").read_bytes() == b"win"
assert (BASE / "扩展" / "扩展（每周）" / "末步.png").read_bytes() == b"last"
assert (BASE / "_未分组" / "巡检" / "首次巡检.png").read_bytes() == b"unused"
assert (BASE / "扩展" / "扩展（主脚本）" / "就绪.png").read_bytes() == b"unused2"
assert (BASE / "_global" / "弹窗.png").read_bytes() == b"global"
print("[PASS] 历史识别图按规则引用归位；无引用图与全局图原位不动")

unused = {p.name for p in config.find_unused_template_images()}
assert unused == {"检查.png", "首次巡检.png", "就绪.png"}, unused
assert config.cleanup_unused_templates() == 3
assert config.find_unused_template_images() == []
assert (BASE / "_global" / "弹窗.png").read_bytes() == b"global"
print("[PASS] 未引用识别图可一键清理，全局检测图不受影响")

# --- 4. 删除脚本清理所有历史目录 ---
extra = BASE / "旧分组" / "巡检（全量）"
extra.mkdir(parents=True, exist_ok=True)
(extra / "目标1.png").write_bytes(b"op1")
main = ui.MainWindow()
ok, removed = config.delete_profile("巡检（全量）", remove_templates=True)
main.close()
assert ok and removed >= 2
assert not extra.exists() and not (BASE / "巡检" / "巡检（全量）").exists()
print("[PASS] 删除脚本同时清理当前与历史目录中的识别图")

# --- 5. 参数方案全命名化 ---
norm = config.normalize_profile({"interval_ms": 250, "rules": []})
assert norm["active_variant"] == config.DEFAULT_VARIANT_NAME
assert list(norm["variants"]) == [config.DEFAULT_VARIANT_NAME]
assert norm["variants"][config.DEFAULT_VARIANT_NAME]["interval_ms"] == 250
assert config.effective_profile(norm)["interval_ms"] == 250
assert config.resolve_sub_profile({"目标": norm}, "目标")[1] == config.DEFAULT_VARIANT_NAME

main = ui.MainWindow()
page = main.pages["示例1"]
main.select_page("示例1")
assert page.active_variant == config.DEFAULT_VARIANT_NAME
assert page.combo_variant.currentData() == config.DEFAULT_VARIANT_NAME
assert [page.combo_variant.itemText(i) for i in range(page.combo_variant.count())] == [config.DEFAULT_VARIANT_NAME]
assert not page.btn_variant_delete.isEnabled()
page.set_edit_mode(True)
assert page.btn_variant_rename.isEnabled()
ui.QInputDialog.getText = staticmethod(lambda *a, **k: ("示例1主方案", True))
page.rename_variant()
assert page.active_variant == "示例1主方案"
assert "示例1主方案" in config.load_profiles()["示例1"]["variants"]
assert config.DEFAULT_VARIANT_NAME not in config.load_profiles()["示例1"]["variants"]
# 跨脚本引用同步改名
caller = config.normalize_profile({
    "rules": [config._merge_rule({
        "name": "调用", "action": {"type": "run_profile", "run_profile": "示例1", "run_variant": config.DEFAULT_VARIANT_NAME}
    })]
})
changed = config.update_run_profile_refs(
    {"示例1": config.load_profiles()["示例1"], "调用者": caller},
    rename_variant=("示例1", config.DEFAULT_VARIANT_NAME, "示例1主方案"),
)
assert changed == 1 and caller["rules"][0]["action"]["run_variant"] == "示例1主方案"
main.close()
print("[PASS] 默认方案升级为可改名真实方案，且跨脚本引用同步")

# --- 6. 勾选框中性配色 ---
qss = theme.qss()
assert theme.PALETTE["checkbox_on"] == "#475569"
assert "QCheckBox::indicator:checked { background: #475569;" in qss
assert "QCheckBox::indicator:checked { background: #e53935;" not in qss
print("[PASS] 勾选框改用中性深灰蓝，红色仅保留给主操作与危险项")

print("ALL PASS")
