"""2.0.21 回归（公共夹具 _harness 写法示例）。

1. 编辑模式下修改规则后直接关窗，修改必须提交并落盘（不再静默丢失）；
2. ui.py 拆分：ProfilePage 位于 ui_profile，通用对话框位于 ui_common，ui.* 重导出保持同一对象；
3. config.py 拆分：配置包与识别图目录职责迁至 config_bundle / config_templates，config.* 重导出不变；
4. ui.py 不再保留重复的辅助函数与条件对话框定义。
"""
import inspect
import json
import sys

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_v221_features")

with isolated_appdata("shiyang_v221_") as TMP:
    sys.path.insert(0, str(PROJECT_ROOT))

    from PyQt6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication([])
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    QMessageBox.information = staticmethod(lambda *a, **k: None)

    from app import config, config_bundle, config_templates, ui, ui_common, ui_profile

    APP_ROOT = TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT
    profile = {
        "interval_ms": 200, "loop_enabled": False, "loop_count": 1, "global_detect": True,
        "rules": [{"name": "步骤1", "enabled": True, "templates": ["t.png"], "template": "t.png"}],
        "active_variant": "默认方案", "variants": {},
    }
    # 注意：layouts 键位于 profiles.json 顶层，由 save_profiles 维护；初始只需 profiles
    (APP_ROOT / "profiles.json").write_text(json.dumps({
        "nav": {"groups": ["日常"], "children": {"日常": ["甲"]}, "expanded": {"日常": True}},
        "profiles": {"甲": profile},
    }, ensure_ascii=False), encoding="utf-8")
    (APP_ROOT / "global.json").write_text(
        json.dumps({"enabled": True, "cooldown_ms": 800, "rules": []}), encoding="utf-8"
    )

    win = ui.MainWindow()
    page = win.pages["甲"]
    win.select_page("甲")

    # --- 1. 编辑模式直接关窗：未点「完成编辑」也必须保存 ---
    suite.check(page.set_edit_mode(True, notify=False), "可进入脚本编辑模式")
    page.edit_rule_name.setText("改名已保存")
    page._commit_current_rule()
    suite.eq(page.rules[0]["name"], "改名已保存", "编辑内容已提交到页面内存配置")
    win.close()
    for _ in range(5):
        app.processEvents()
    disk = json.loads(config.user_profiles_path().read_text(encoding="utf-8"))
    suite.eq(disk["profiles"]["甲"]["rules"][0]["name"], "改名已保存",
             "编辑模式下直接关闭窗口，修改已落盘不丢失")

    # --- 2. ui.py 拆分与重导出 ---
    suite.check(ui.ProfilePage is ui_profile.ProfilePage, "ui.ProfilePage 重导出指向 ui_profile.ProfilePage")
    suite.check(ui._MatchConditionDialog is ui_common._MatchConditionDialog,
                "ui._MatchConditionDialog 重导出指向 ui_common 实现")
    suite.check(ui._choose_and_import_images is ui_common._choose_and_import_images,
                "选图导入实现位于 ui_common 且补丁点仍在 ui")
    ui_src = inspect.getsource(ui)
    suite.check("def _hide_spin_buttons" not in ui_src and "def _MatchConditionDialog" not in ui_src,
                "ui.py 已移除重复的辅助函数与条件对话框定义")
    suite.check("class ProfilePage" not in ui_src, "ui.py 不再内联 ProfilePage 类")

    # --- 3. config.py 拆分与重导出 ---
    suite.check(config.import_config_bundle is config_bundle.import_config_bundle,
                "config.import_config_bundle 重导出保持同一函数对象")
    suite.check(config.export_config_bundle is config_bundle.export_config_bundle,
                "config.export_config_bundle 重导出保持同一函数对象")
    suite.check(config.templates_root is config_templates.templates_root,
                "config.templates_root 重导出保持同一函数对象")
    suite.check(config.archive_template_image is config_templates.archive_template_image,
                "config.archive_template_image 重导出保持同一函数对象")
    cfg_src = inspect.getsource(config)
    suite.check(
        all(name not in cfg_src for name in (
            "def import_config_bundle", "def export_config_bundle", "def resolve_template",
            "def cleanup_unused_templates", "def reconcile_orphan_templates",
        )),
        "config.py 不再内联配置包与识别图目录实现",
    )

    # --- 4. 拆分后 monkeypatch 仍动态生效：替换 config.templates_root 影响 resolve_template ---
    fake_root = TMP / "fake_templates"
    (fake_root / "日常" / "甲").mkdir(parents=True, exist_ok=True)
    (fake_root / "日常" / "甲" / "only.png").write_bytes(b"x")
    orig_root = config.templates_root
    config.templates_root = lambda: fake_root
    try:
        hit = config.resolve_template("only.png", "甲")
        suite.eq(hit, fake_root / "日常" / "甲" / "only.png",
                 "替换 config.templates_root 后 resolve_template 走新根目录")
    finally:
        config.templates_root = orig_root

suite.finish()
