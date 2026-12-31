"""脚本只读/编辑模式与改名事务回归（全隔离临时目录）"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_editmode_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
(APP_ROOT / "assets" / "templates").mkdir(parents=True)
config.app_dir = lambda: APP_ROOT

main = MainWindow()
main.show()
assert main.add_group("业务组")
assert main.add_profile("流程甲", "业务组")
assert main.add_profile("流程乙", "业务组")
p = main.pages["流程甲"]
main.select_page("流程甲")

# --- 1. 默认只读：编辑控件禁用、只读标识、程序化调用被守卫 ---
assert not p.is_edit_mode()
assert p.lbl_readonly_badge.isVisible()
assert p.btn_edit_mode.text() == "编辑" and not p.btn_edit_mode.isChecked()
assert not p.chk_enabled.isEnabled() and not p.spin_threshold.isEnabled()
assert not p.btn_variant_save.isEnabled() and not p.btn_match_condition.isEnabled()
assert not p.chk_loop.isEnabled() and not p.spin_interval.isEnabled()
assert all(not b.isEnabled() for b in p._rule_edit_buttons)
assert len(p._edit_controls) > 20
before = len(p.rules)
p.add_rule()
assert len(p.rules) == before
p.spin_threshold.setValue(0.99)
assert p.current_config()["rules"][0]["threshold"] < 0.99  # 只读态不提交表单改动
print("[PASS] 默认只读：控件禁用与配置守卫生效")

# --- 2. 点击编辑解锁，修改即时保存；退出编辑自动落盘并上锁 ---
p.set_edit_mode(True)
assert p.is_edit_mode() and p.lbl_readonly_badge.text() == "编辑中"
assert p.btn_edit_mode.text() == "完成编辑" and p.btn_edit_mode.isChecked()
assert p.chk_enabled.isEnabled() and p.spin_threshold.isEnabled()
assert p.btn_variant_save.isEnabled() and p.chk_loop.isEnabled()
p.add_rule()
assert len(p.rules) == before + 1
p.on_rule_selected(0)
p.spin_threshold.setValue(0.93)
p._commit_current_rule()
assert p.rules[0]["threshold"] == 0.93
p.set_edit_mode(False)
assert not p.is_edit_mode() and p.lbl_readonly_badge.text() == "只读"
assert config.load_profiles()["流程甲"]["rules"][0]["threshold"] == 0.93
assert not p.btn_variant_save.isEnabled()  # 方案操作重新锁住
print("[PASS] 编辑解锁、即时保存与退出落盘上锁")

# --- 3. 离开页面自动上锁 ---
p.set_edit_mode(True)
main.select_page("设置")
assert not p.is_edit_mode()
print("[PASS] 离开脚本页自动上锁")

# --- 4. 运行中禁止编辑 ---
p.worker = type("W", (), {"isRunning": lambda self: True, "is_paused": lambda self: False})()
assert p.set_edit_mode(True) is False
assert not p.is_edit_mode()
p.worker = None
print("[PASS] 运行中禁止进入编辑模式")

# --- 5. 脚本改名：配置/导航/模板目录/跨脚本引用同步 ---
tpl = config.profile_template_dir("流程甲")
(tpl / "a.png").write_bytes(b"fake")
caller = main.pages["流程乙"]
caller.set_edit_mode(True)
caller.rules[0]["action"] = config._merge_rule({
    "name": "调用流程甲", "templates": ["a.png"],
    "action": {"type": "run_profile", "run_profile": "流程甲", "run_variant": "快速"},
})["action"]
caller._load_rule_to_form(caller.rules[0])
caller._commit_current_rule()
caller.variants["快速"] = config.effective_profile(caller.current_config())
main.save_profile("流程乙", caller.current_config())

assert main.rename_profile("流程甲", "流程-甲")
assert "流程-甲" in main.pages and "流程-甲" in main.nav_buttons
assert main.pages["流程-甲"].name == "流程-甲"
assert main.pages["流程-甲"].lbl_title.text() == "流程-甲"
assert config.nav_children(main.nav, "业务组") == ["流程-甲", "流程乙"]
assert (config.profile_template_dir("流程-甲") / "a.png").is_file()
assert not (APP_ROOT / "assets" / "templates" / "业务组" / "流程甲").exists()
assert config.load_profiles()["流程乙"]["rules"][0]["action"]["run_profile"] == "流程-甲"
assert caller.rules[0]["action"]["run_profile"] == "流程-甲"  # 已打开页面的引用同步
assert main.nav_buttons["流程-甲"].text() == "流程-甲"
print("[PASS] 脚本改名同步配置、模板目录、导航、已打开页面与跨脚本引用")

# --- 6. 改名失败校验与回滚 ---
# 目标目录已存在 → 拒绝且不改任何配置
config.profile_template_dir("冲突名", group="业务组")
before_profiles = config.load_profiles()
ok, err, _ = config.rename_profile("流程-甲", "冲突名")
assert not ok and "已存在" in err
assert config.load_profiles() == before_profiles
# 与分组重名 / 大小写重名 / 系统保留名 → 拒绝
assert config.rename_profile("流程-甲", "业务组")[0] is False
assert config.rename_profile("流程-甲", "流程乙")[0] is False
assert config.rename_profile("流程-甲", "设置")[0] is False
assert config.rename_profile("不存在", "新名字")[0] is False
print("[PASS] 改名冲突校验与失败回滚")
print("ALL PASS")
