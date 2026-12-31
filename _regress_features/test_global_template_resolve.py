"""2.0.26 回归：全局（_global）识别图目录解析。

打包后识别图写入 %APPDATA%/ShiYang/templates/_global，而内置资源目录只读且不含用户图；
resolve_template 必须能回读用户目录下的 _global，否则缩略图显示「缺图」、全局规则运行时跳过该图。
本套同时验证该修复对任意图片名生效、普通分组/未分组脚本解析不受影响。
"""
import json
import sys

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_global_template_resolve")

with isolated_appdata("shiyang_global_tpl_") as TMP:
    sys.path.insert(0, str(PROJECT_ROOT))

    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication, QLabel

    app = QApplication.instance() or QApplication([])

    from app import config, config_templates
    from app.ui_common import _TemplateCard

    APP_ROOT = TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT

    # 模拟打包布局：用户模板根 templates_root() 与只读内置资源 resource_dir() 分离，
    # 且内置 _global 里没有任何识别图（只有占位文件）。
    user_tpl = TMP / "appdata" / "ShiYang" / "templates"
    builtin_assets = TMP / "meipass_assets"
    builtin_global = builtin_assets / "templates" / "_global"
    builtin_global.mkdir(parents=True, exist_ok=True)
    (builtin_global / ".gitkeep").write_bytes(b"")
    orig_root, orig_res = config.templates_root, config.resource_dir
    config.templates_root = lambda: user_tpl
    config.resource_dir = lambda: builtin_assets

    def make_png(path, color="#ff0000"):
        img = QImage(16, 10, QImage.Format.Format_RGB32)
        img.fill(QColor(color))
        assert img.save(str(path), "PNG")

    try:
        # --- 1. 写入位置与解析位置一致：全局识别图放在 templates_root()/_global ---
        gdir = config.profile_template_dir(config.GLOBAL_TEMPLATE_DIR)
        suite.eq(gdir.resolve(), (user_tpl / "_global").resolve(),
                 "全局识别图写入用户模板根下的 _global 目录")

        # --- 2. 任意图片名都能从用户 _global 解析（不是针对某张图硬编码） ---
        names = ["悬赏.png", "另一个弹窗.png", "任意名字_03.png"]
        for i, fname in enumerate(names):
            make_png(gdir / fname, "#%02x%02x%02x" % (40 * i, 120, 200))
            hit = config.resolve_template(fname, config.GLOBAL_TEMPLATE_DIR)
            suite.eq(hit.resolve(), (gdir / fname).resolve(),
                     f"全局识别图 {fname} 从用户模板目录解析成功")

        # --- 3. 全局页缩略图卡片不再显示「缺图」 ---
        card = _TemplateCard(0, "悬赏.png", config.GLOBAL_TEMPLATE_DIR)
        thumb = card.findChildren(QLabel)[0]
        suite.check(thumb.text() != "缺图", "全局识别图卡片不显示缺图")
        suite.check(thumb.pixmap() is not None and not thumb.pixmap().isNull(),
                    "全局识别图卡片渲染出缩略图")

        # --- 4. 用户目录与内置目录同名时优先用户目录；用户缺图时仍回退内置 ---
        make_png(builtin_global / "悬赏.png", "#00ff00")
        hit = config.resolve_template("悬赏.png", config.GLOBAL_TEMPLATE_DIR)
        suite.eq(hit.resolve(), (gdir / "悬赏.png").resolve(),
                 "同名图优先使用用户 _global 而非内置 _global")
        make_png(builtin_global / "内置图.png", "#0000ff")
        hit = config.resolve_template("内置图.png", config.GLOBAL_TEMPLATE_DIR)
        suite.eq(hit.resolve(), (builtin_global / "内置图.png").resolve(),
                 "用户 _global 缺失时回退到内置 _global")

        # --- 5. 缺图报错给出用户目录实际路径 ---
        msg = ""
        try:
            config.resolve_template("根本不存在.png", config.GLOBAL_TEMPLATE_DIR)
        except FileNotFoundError as e:
            msg = str(e)
        suite.check("根本不存在.png" in msg and (str(gdir.resolve()) in msg or str(gdir) in msg),
                    "缺图提示包含用户 _global 实际路径")

        # --- 6. 普通分组脚本、未分组脚本的解析不受影响 ---
        (APP_ROOT / "profiles.json").write_text(json.dumps({
            "nav": {"groups": ["日常"], "children": {"日常": ["甲"]}, "expanded": {"日常": True}},
            "profiles": {},
        }, ensure_ascii=False), encoding="utf-8")
        grouped_dir = user_tpl / "日常" / "甲"
        grouped_dir.mkdir(parents=True, exist_ok=True)
        make_png(grouped_dir / "组内.png")
        suite.eq(config.resolve_template("组内.png", "甲").resolve(),
                 (grouped_dir / "组内.png").resolve(),
                 "分组脚本识别图仍从 templates_root()/分组/脚本 解析")
        ungrouped_dir = user_tpl / config.UNGROUPED_GROUP / "乙"
        ungrouped_dir.mkdir(parents=True, exist_ok=True)
        make_png(ungrouped_dir / "未分组.png")
        suite.eq(config.resolve_template("未分组.png", "乙").resolve(),
                 (ungrouped_dir / "未分组.png").resolve(),
                 "未分组脚本识别图仍从 templates_root()/_未分组/脚本 解析")
        # 全局目录不会被误判为普通脚本目录
        suite.eq(config.template_group_for(config.GLOBAL_TEMPLATE_DIR), "",
                 "template_group_for(_global) 仍返回空串")

        # --- 7. 函数定义未被复制回 config.py（拆分结构保持） ---
        suite.check(config.resolve_template is config_templates.resolve_template,
                    "config.resolve_template 仍指向 config_templates 实现")
    finally:
        config.templates_root, config.resource_dir = orig_root, orig_res

suite.finish()
