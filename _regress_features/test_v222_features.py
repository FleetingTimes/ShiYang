"""2.0.22 回归：清理拆分后新模块的无用导入与 ui_common 反向依赖。

1. ui_common.py / ui_profile.py 不再有顶层导入但未使用的名称；
   ui.py 仅保留被外部引用的重导出符号；
2. 单独导入 app.ui_common 不会连带加载 app.ui / app.nav_pane / app.wallpaper / app.worker；
3. ui_common 内部不再反向 from . import ui；选图导入的同名询问直接调用本模块函数，
   补丁 ui_common._ask_duplicate_action 生效；
4. ui_common 不再重复做 APP_TITLE / 主题 QSS 顶层初始化。
"""
import ast
import subprocess
import sys

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_v222_features")

# 允许 ui.py 保留的对外重导出（回归脚本、nav_pane 延迟加载与外部调用方使用）
UI_REEXPORTS = {
    "CloneProfileDialog", "NAV_MIME", "QFileDialog", "QInputDialog", "_MatchConditionDialog",
    "_NavItemButton", "_ask_duplicate_action", "_choose_and_import_images",
    "_confirm_overwrite", "nav_target_options",
}


def unused_imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = {}
    for n in tree.body:
        if isinstance(n, ast.Import):
            for a in n.names:
                imported[(a.asname or a.name).split(".")[0]] = 1
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                imported[a.asname or a.name] = 1
    used = {x.id for x in ast.walk(tree) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}
    return sorted(k for k in imported if k not in used)


with isolated_appdata("shiyang_v222_") as TMP:
    # --- 1. 顶层导入零冗余（ui.py 只允许白名单重导出） ---
    app_dir = PROJECT_ROOT / "app"
    suite.eq(unused_imports(app_dir / "ui_common.py"), [], "ui_common.py 无未使用的顶层导入")
    suite.eq(unused_imports(app_dir / "ui_profile.py"), [], "ui_profile.py 无未使用的顶层导入")
    ui_unused = set(unused_imports(app_dir / "ui.py"))
    suite.check(ui_unused <= UI_REEXPORTS,
                f"ui.py 未使用导入仅限对外重导出白名单（多余：{sorted(ui_unused - UI_REEXPORTS)}）")

    common_src = (app_dir / "ui_common.py").read_text(encoding="utf-8")
    suite.check("from . import ui" not in common_src, "ui_common.py 不再反向导入 app.ui")
    suite.check("_ui_module" not in common_src, "ui_common.py 已移除 _ui_module 代理函数")
    suite.check("APP_TITLE" not in common_src and "SIDEBAR_QSS" not in common_src,
                "ui_common.py 不再重复初始化 APP_TITLE / 侧栏样式")
    profile_src = (app_dir / "ui_profile.py").read_text(encoding="utf-8")
    suite.check("APP_TITLE" not in profile_src and "theme.qss()" not in profile_src,
                "ui_profile.py 不做主窗口级顶层初始化")

    # --- 2. 子进程只导入 ui_common：不连带加载 ui / nav_pane / wallpaper / worker ---
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "from app import ui_common;"
        "mods = [m for m in ('app.ui', 'app.nav_pane', 'app.wallpaper', 'app.worker')"
        " if m in sys.modules];"
        "print(','.join(mods))" % str(PROJECT_ROOT)
    )
    env = dict(__import__("os").environ, QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         encoding="utf-8", env=env, timeout=60)
    suite.eq(out.stdout.strip(), "", "只导入 ui_common 不会连带加载 ui/nav_pane/wallpaper/worker")
    suite.check(out.returncode == 0, "子进程隔离导入退出码为 0")

    # --- 3. 选图同名询问直接走 ui_common 补丁点 ---
    sys.path.insert(0, str(PROJECT_ROOT))
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from app import ui, ui_common, ui_profile

    suite.check(ui.ProfilePage is ui_profile.ProfilePage, "ui.ProfilePage 重导出保持")
    suite.check(ui.CloneProfileDialog is ui_common.CloneProfileDialog, "ui.CloneProfileDialog 重导出保持")
    suite.check(ui.nav_target_options is ui_common.nav_target_options, "ui.nav_target_options 重导出保持")
    suite.check(ui._MatchConditionDialog is ui_common._MatchConditionDialog,
                "ui._MatchConditionDialog 重导出保持")
    suite.check(ui._ask_duplicate_action is ui_common._ask_duplicate_action,
                "ui._ask_duplicate_action 重导出同一对象")
    suite.check(ui._confirm_overwrite is ui_common._confirm_overwrite,
                "ui._confirm_overwrite 重导出同一对象")

    target = TMP / "tpl"
    target.mkdir(parents=True, exist_ok=True)
    src_dir = TMP / "picked"
    src_dir.mkdir(parents=True, exist_ok=True)
    src = src_dir / "dup.png"
    src.write_bytes(b"new-content")
    (target / "dup.png").write_bytes(b"old-content")

    asked = []
    orig_open = ui_common.QFileDialog.getOpenFileName
    orig_ask = ui_common._ask_duplicate_action
    orig_confirm = ui_common._confirm_overwrite
    try:
        ui_common.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(src), ""))
        ui_common._ask_duplicate_action = lambda parent, name: (asked.append(name), "cancel")[1]
        ui_common._confirm_overwrite = lambda parent, name: False
        names, notes = ui_common._choose_and_import_images(None, target, multi=False)
    finally:
        ui_common.QFileDialog.getOpenFileName = orig_open
        ui_common._ask_duplicate_action = orig_ask
        ui_common._confirm_overwrite = orig_confirm

    suite.eq(asked, ["dup.png"], "同名不同内容时调用 ui_common._ask_duplicate_action 补丁点")
    suite.eq(names, [], "询问返回取消时不导入")
    suite.eq((target / "dup.png").read_bytes(), b"old-content", "取消后不覆盖已有识别图")

suite.finish()
