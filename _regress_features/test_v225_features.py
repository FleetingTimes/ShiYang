"""2.0.25 回归：侧栏右键菜单统一 QSS + Fusion 应用级样式 + 危险项语义图标。

1. theme.qss() 提供完整 QMenu 样式段（容器、item、selected、disabled、separator、indicator）
   且全部复用设计令牌，不硬编码新色值；
2. main.py 启用 Fusion 并在 QApplication 级设置 theme.qss()，保证弹出层继承样式；
3. 三类侧栏菜单项的文本与顺序完全不变（兼容 test_context_menu.py 断言），
   每项带统一矢量图标，删除项图标使用 danger 色、其余使用 text_sub 色；
4. 禁用「粘贴脚本」的 tooltip 保持不变。
"""
import ast
import sys

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_v225_features")

with isolated_appdata("shiyang_v225_") as _TMP:
    sys.path.insert(0, str(PROJECT_ROOT))

    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QApplication, QMenu

    app = QApplication.instance() or QApplication([])

    from app import theme, widgets
    from app.ui import MainWindow
    from app import config

    APP_ROOT = _TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT
    from _legacy_fixture import write_legacy_profiles  # noqa: E402
    write_legacy_profiles(APP_ROOT / "profiles.json")

    # --- 1. 主题 QSS 包含完整 QMenu 规则并复用色板 ---
    qs = theme.qss()
    menu_section = qs.split("/* ===== 右键菜单")[1]
    for selector in ("QMenu {", "QMenu::item {", "QMenu::item:selected {",
                     "QMenu::item:disabled {", "QMenu::separator {", "QMenu::indicator {"):
        suite.check(selector in menu_section, f"QSS 包含 {selector}")
    for token in (theme.PALETTE["surface"], theme.PALETTE["primary_border_strong"],
                  theme.PALETTE["primary_hover"], theme.PALETTE["border_light"],
                  theme.PALETTE["text_faint"], f"{theme.METRICS['fs_sm']}px"):
        suite.check(token in menu_section, f"菜单 QSS 复用设计令牌 {token}")
    suite.eq(qs.count("{"), qs.count("}"), "QSS 花括号配对平衡")

    # --- 2. main.py 启用 Fusion 与应用级 QSS ---
    main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(main_src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    has_fusion = any(
        isinstance(n.func, ast.Attribute) and n.func.attr == "setStyle"
        and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "Fusion"
        for n in calls
    )
    has_app_qss = any(
        isinstance(n.func, ast.Attribute) and n.func.attr == "setStyleSheet"
        and n.args and isinstance(n.args[0], ast.Call)
        and isinstance(n.args[0].func, ast.Attribute) and n.args[0].func.attr == "qss"
        for n in calls
    )
    suite.check(has_fusion, "main.py 启用 Fusion 风格")
    suite.check(has_app_qss, "main.py 在 QApplication 级应用 theme.qss()")
    app.setStyle("Fusion")
    app.setStyleSheet(qs)

    # --- 3. 矢量图标全部可绘制，危险项使用 danger 色 ---
    kinds = ("rename", "add", "paste", "copy", "export", "import", "delete", "tidy", "clean")
    for kind in kinds:
        suite.check(not widgets._menu_icon(kind).isNull(), f"_menu_icon({kind}) 非空")

    def has_color(icon, hex_color, tol=12):
        target = QColor(hex_color)
        img = icon.pixmap(16, 16).toImage()
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() >= 120 and all(
                    abs(a - b) <= tol for a, b in (
                        (c.red(), target.red()),
                        (c.green(), target.green()),
                        (c.blue(), target.blue()),
                    )
                ):
                    return True
        return False

    suite.check(has_color(widgets._menu_icon("delete"), theme.PALETTE["danger"]),
                "删除图标使用 danger 语义色")
    suite.check(not has_color(widgets._menu_icon("delete"), theme.PALETTE["text_sub"]),
                "删除图标不使用普通项灰色")
    suite.check(has_color(widgets._menu_icon("rename"), theme.PALETTE["text_sub"]),
                "普通项图标使用 text_sub 语义色")
    suite.check(not has_color(widgets._menu_icon("rename"), theme.PALETTE["danger"]),
                "普通项图标不使用危险色")

    # --- 4. 三类侧栏菜单文本不变、全部带图标、禁用项 tooltip 保留 ---
    main = MainWindow()
    captured = []

    def fake_exec(self, *args, **kwargs):
        captured.append(list(self.actions()))
        return None

    orig_exec = QMenu.exec
    QMenu.exec = fake_exec
    try:
        main._show_group_menu("日常", main.group_widgets["日常"][0], QPoint(0, 0))
        group_acts = captured[-1]
        suite.eq(
            [a.text() for a in group_acts if not a.isSeparator()],
            ["重命名分组", "在此新增脚本", "粘贴脚本", "导出本组脚本...", "导入脚本到本组...", "删除分组"],
            "分组菜单项文本与顺序不变",
        )
        suite.check(all(not a.icon().isNull() for a in group_acts if not a.isSeparator()),
                    "分组菜单全部动作带矢量图标")
        paste = next(a for a in group_acts if a.text() == "粘贴脚本")
        suite.check(not paste.isEnabled() and paste.toolTip() == "请先右键某个脚本选择「复制脚本」",
                    "未复制脚本时「粘贴脚本」禁用并保留 tooltip")
        delete_group = next(a for a in group_acts if a.text() == "删除分组")
        suite.check(has_color(delete_group.icon(), theme.PALETTE["danger"]),
                    "「删除分组」带 danger 图标")

        main._show_profile_menu("示例1", main.nav_buttons["示例1"], QPoint(0, 0))
        profile_acts = captured[-1]
        suite.eq([a.text() for a in profile_acts if not a.isSeparator()],
                 ["重命名脚本", "复制脚本", "删除脚本"],
                 "脚本菜单项文本与顺序不变")
        suite.check(all(not a.icon().isNull() for a in profile_acts if not a.isSeparator()),
                    "脚本菜单全部动作带矢量图标")
        delete_profile = next(a for a in profile_acts if a.text() == "删除脚本")
        suite.check(has_color(delete_profile.icon(), theme.PALETTE["danger"]),
                    "「删除脚本」带 danger 图标")

        main._show_sidebar_blank_menu(QPoint(0, 0))
        blank_acts = captured[-1]
        suite.eq([a.text() for a in blank_acts if not a.isSeparator()],
                 ["新增分组", "新增脚本", "整理识别图", "清理未引用识别图"],
                 "侧栏空白菜单项文本与顺序不变")
        suite.check(all(not a.icon().isNull() for a in blank_acts if not a.isSeparator()),
                    "侧栏空白菜单全部动作带矢量图标")
        suite.check(all(not has_color(a.icon(), theme.PALETTE["danger"]) for a in blank_acts),
                    "侧栏空白菜单无危险项")
    finally:
        QMenu.exec = orig_exec
        main.close()

suite.finish()
