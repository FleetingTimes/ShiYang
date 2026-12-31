"""同一副本多套参数（参数方案）回归测试"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_variants_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具

rng = np.random.default_rng(20261229)
img = rng.integers(20, 235, (16, 16, 3), dtype=np.uint8)
tpl_dir = config.profile_template_dir("测试副本")
tpl_dir.mkdir(parents=True, exist_ok=True)
ok, buf = cv2.imencode(".png", img)
assert ok
buf.tofile(str(tpl_dir / "a.png"))

# --- 1. 配置清洗与生效参数 ---
legacy = config._normalize_profile_core({"interval_ms": 300, "rules": []})
assert "variants" not in legacy and "active_variant" not in legacy
cfg = config.normalize_profile({
    "interval_ms": 200,
    "rules": [config._merge_rule({"name": "默认步", "templates": ["a.png"]})],
    "variants": {
        "快速": {
            "interval_ms": 80,
            "loop_enabled": True,
            "loop_count": 3,
            "rules": [config._merge_rule({"name": "快速步", "templates": ["a.png"]})],
        },
        "非法/名": {"interval_ms": 50, "rules": []},
    },
    "active_variant": "快速",
})
assert list(cfg["variants"]) == ["快速"]
assert cfg["active_variant"] == "快速"
eff = config.effective_profile(cfg)
assert eff["interval_ms"] == 80 and eff["loop_enabled"] is True
assert eff["rules"][0]["name"] == "快速步"
assert config.effective_profile({**cfg, "active_variant": "不存在"})["interval_ms"] == 200
assert config.valid_variant_name("方案 A") and not config.valid_variant_name("a/b")
print("[PASS] variants / active_variant 清洗、非法名过滤与生效参数解析")

# --- 2. UI：另存、切换、隔离、重命名、删除 ---
answers = []
ui.QInputDialog.getText = staticmethod(lambda *a, **k: (answers.pop(0), True) if answers else ("", False))
ui.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
ui.QMessageBox.warning = staticmethod(lambda *a, **k: None)

main = ui.MainWindow()
main.show()
assert main.add_profile("测试副本", "daily")
page = main.pages["测试副本"]
main.select_page("测试副本")
app.processEvents()
assert page.combo_variant.currentData() == config.DEFAULT_VARIANT_NAME
assert not page.btn_variant_rename.isEnabled() and not page.btn_variant_delete.isEnabled()
assert page.spin_interval.value() == 200
page.set_edit_mode(True)
assert page.btn_variant_rename.isEnabled() and not page.btn_variant_delete.isEnabled()

# 默认方案也是真实方案，可直接改名并改回
answers.append("主方案")
page.rename_variant()
assert page.active_variant == "主方案" and config.DEFAULT_VARIANT_NAME not in page.variants
answers.append(config.DEFAULT_VARIANT_NAME)
page.rename_variant()
assert page.active_variant == config.DEFAULT_VARIANT_NAME

# 默认方案间隔设为 300
page.spin_interval.setValue(300)
answers.append("高速方案")
page.save_variant_as()
assert page.active_variant == "高速方案"
assert "高速方案" in page.variants
assert page.variants["高速方案"]["interval_ms"] == 300
assert page.btn_variant_rename.isEnabled() and page.btn_variant_delete.isEnabled()
saved = config.load_profiles()["测试副本"]
assert saved["active_variant"] == "高速方案" and "高速方案" in saved["variants"]

# 在高速方案下改成 90ms，再切回默认方案，应恢复 200ms
page.spin_interval.setValue(90)
page.combo_variant.setCurrentIndex(page.combo_variant.findData(config.DEFAULT_VARIANT_NAME))
assert page.spin_interval.value() == 200
assert page.variants["高速方案"]["interval_ms"] == 90
# 再切回高速方案，应恢复 90ms
page.combo_variant.setCurrentIndex(page.combo_variant.findData("高速方案"))
assert page.spin_interval.value() == 90
print("[PASS] 另存方案、来回切换、各方案参数相互隔离且落盘")

# 重命名
answers.append("极速方案")
page.rename_variant()
assert page.active_variant == "极速方案" and "极速方案" in page.variants
assert "高速方案" not in page.variants
# 删除后切回默认方案（至少保留一个方案）
page.delete_variant()
assert page.active_variant == config.DEFAULT_VARIANT_NAME and list(page.variants) == [config.DEFAULT_VARIANT_NAME]
assert page.spin_interval.value() == 200
assert not page.btn_variant_delete.isEnabled()
print("[PASS] 方案重命名、默认方案可改名与删除后保留一个命名方案")

# --- 3. 配置包导出导入 + 副本复制携带方案，识别图共用不重复 ---
page.spin_interval.setValue(150)
answers.append("导出方案")
page.save_variant_as()
bundle = TMP / "bundle.zip"
config.export_config_bundle(bundle)
config.save_profiles({})
config.import_config_bundle(bundle)
restored = config.load_profiles()["测试副本"]
assert restored["active_variant"] == "导出方案"
assert restored["variants"]["导出方案"]["interval_ms"] == 150

cfg_clone, copied = config.clone_profile("测试副本", "测试副本A")
assert copied == 1
assert "导出方案" in cfg_clone["variants"]
assert cfg_clone["active_variant"] == "导出方案"
assert len(list(config.profile_template_dir("测试副本A").glob("*.png"))) == 1
print("[PASS] 配置包往返、副本继承复制携带方案，识别图随副本目录独立")

# --- 4. 自动运行开关与运行中切换确认 ---
started = []
main.request_start = lambda p, dry_run=False: started.append((p.name, p.active_variant))
page = main.pages["测试副本"]
main.select_page("测试副本")
answers.append("自动跑")
page.save_variant_as()
assert not main.settings_page.chk_variant_autorun.isChecked()
page.combo_variant.setCurrentIndex(page.combo_variant.findData(config.DEFAULT_VARIANT_NAME))
assert started == []
main.settings_page.chk_variant_autorun.setChecked(True)
assert main.current_global()["auto_run_on_variant_switch"] is True
config.save_global(main.current_global())
page.combo_variant.setCurrentIndex(page.combo_variant.findData("自动跑"))
assert started == [("测试副本", "自动跑")], started

# 运行中切换：拒绝时不切换
page.is_running = lambda: True
ui.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)
page.combo_variant.setCurrentIndex(page.combo_variant.findData(config.DEFAULT_VARIANT_NAME))
assert page.active_variant == "自动跑"
assert started == [("测试副本", "自动跑")]
print("[PASS] 切换方案自动运行开关与运行中切换确认")

print("ALL PASS")
