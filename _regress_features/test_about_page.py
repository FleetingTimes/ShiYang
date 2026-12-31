"""设置页「关于」标签：版本、目录入口、运行状态与恢复提示"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_about_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config, ui, version, widgets  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

mw = ui.MainWindow()
try:
    tabs = mw.settings_page.settings_tabs
    assert tabs.count() == 3, tabs.count()
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["常规", "导入/导出", "关于"]

    sp = mw.settings_page
    assert isinstance(sp.badge_about_admin, widgets.StatusBadge)
    assert sp.lbl_about_bind.text() == "未绑定"
    assert "SendInput" in sp.lbl_about_input.text()

    about_scroll = tabs.widget(2)
    labels = [w.text() for w in about_scroll.findChildren(QLabel)]
    assert any(version.window_title() in t for t in labels), labels
    assert any(version.APP_INTRO in t for t in labels), labels
    assert any(f"作者：{version.APP_AUTHOR}" in t for t in labels), labels
    assert any(f"更新时间：{version.APP_BUILD_DATE}" in t for t in labels), labels
    assert any(version.APP_ENVIRONMENT in t for t in labels), labels
    assert any(version.APP_DISCLAIMER in t for t in labels), labels
    assert len(about_scroll.findChildren(widgets.SectionCard)) == 3

    # 作者/更新时间/环境 必须排在软件介绍之前
    info_card = next(c for c in about_scroll.findChildren(widgets.SectionCard)
                     if c.title() == "应用信息")
    lay = info_card.layout()
    card_texts = [lay.itemAt(i).widget().text()
                  for i in range(lay.count())
                  if lay.itemAt(i).widget() is not None
                  and isinstance(lay.itemAt(i).widget(), QLabel)]
    meta_idx = next(i for i, t in enumerate(card_texts) if f"作者：{version.APP_AUTHOR}" in t)
    intro_idx = next(i for i, t in enumerate(card_texts) if version.APP_INTRO in t)
    assert meta_idx < intro_idx, card_texts
    assert str(config.user_dir()) in labels
    assert str(config.backup_dir()) in labels
    assert str(config.wallpaper_dir()) in labels

    # 统计与运行状态
    n_images = len(config._iter_template_images(config.templates_root()))
    sp.refresh_about()
    assert f"脚本 {len(mw.profiles)} 个" in sp.lbl_about_counts.text()
    assert f"识别图 {n_images} 张" in sp.lbl_about_counts.text()
    assert "无（配置正常）" in sp.lbl_about_recovery.text()
    assert sp.lbl_about_recovery.property("role") == "muted"

    # 恢复提示复查入口
    msg = "配置文件 profiles.json 损坏，已自动从备份「profiles.20261229.bak」恢复。"
    mw.recovery_notices = [msg]
    sp.refresh_about()
    assert msg in sp.lbl_about_recovery.text()
    assert sp.lbl_about_recovery.property("role") == "danger"
    mw.recovery_notices = []
    sp.refresh_about()

    # 诊断信息
    diag = sp._about_diagnostics()
    assert version.window_title() in diag
    assert version.APP_AUTHOR in diag and version.APP_BUILD_DATE in diag
    assert str(config.user_dir()) in diag
    assert f"脚本: {len(mw.profiles)} 个" in diag
    sp.copy_diagnostics()
    assert "已复制" in sp.lbl_about_status.text() or "复制失败" in sp.lbl_about_status.text()

    # 目录按钮点击不抛异常（offscreen 由信息弹窗兜底）
    mw.goto_settings()
    tabs.setCurrentIndex(2)
    for btn in about_scroll.findChildren(QPushButton):
        btn.click()

    # 打包版图标资源定位：_MEIPASS/assets 本身即 assets 目录，不可再多拼一层
    import struct
    from app import nav_pane
    internal = ROOT / "dist" / "ShiYang" / "_internal"
    if (internal / "assets").is_dir():
        old_frozen = getattr(sys, "frozen", None)
        old_meipass = getattr(sys, "_MEIPASS", None)
        try:
            sys.frozen = True
            sys._MEIPASS = str(internal)
            for name in ("logo.png", "app_icon.png", "app_icon.ico"):
                path = nav_pane._asset_path(name)
                assert path is not None and path.is_file(), name
                assert path.parent == internal / "assets", (name, path)
            assert not nav_pane._logo_pixmap().isNull()
            assert not nav_pane._app_icon_pixmap().isNull()
            from app import wallpaper
            assert wallpaper._bundle_wallpaper("default.jpg") == internal / "assets" / "wallpapers" / "default.jpg"
            ico = internal / "assets" / "app_icon.ico"
            assert struct.unpack_from("<H", ico.read_bytes(), 4)[0] == 6
        finally:
            if old_frozen is None:
                delattr(sys, "frozen")
            else:
                sys.frozen = old_frozen
            if old_meipass is None:
                delattr(sys, "_MEIPASS")
            else:
                sys._MEIPASS = old_meipass
    # 2.0.7：取消在线 API、默认轻遮 35%、时间问候卡、点击 Logo 回首页换壁纸
    from app import wallpaper
    assert config.WALLPAPER_DEFAULT["wallpaper_softness"] == 35
    assert "wallpaper_mode" not in config.WALLPAPER_DEFAULT
    assert "wallpaper_api" not in config.WALLPAPER_DEFAULT
    assert abs(wallpaper.softness_params(0)[0]) < 1e-6
    assert abs(wallpaper.softness_params(35)[0] - 0.35) < 1e-6
    assert wallpaper.softness_params(100)[1] > 0
    assert wallpaper.greeting_by_hour(10) == "上午好"
    assert len(mw.wallpaper_page.clock_card.lbl_time.text()) == 5
    assert mw.wallpaper_page.clock_card.lbl_date.text().startswith("20")
    assert mw.wallpaper_page.clock_card.lbl_greeting.text()
    assert config.list_wallpapers(), "用户壁纸目录应至少有一张保底图"
    mw.logo_label.clicked.emit()
    assert mw.stacked.currentWidget() is mw.wallpaper_page
    assert mw.wallpaper_page.source_label.text()
    # 2.0.8：取消独立内容区背景，内容区跟随首页壁纸且柔和度兜底 55%
    assert "content_bg_mode" not in config.WALLPAPER_DEFAULT
    assert "content_bg_image" not in config.WALLPAPER_DEFAULT
    assert "content_bg_opacity" not in config.WALLPAPER_DEFAULT
    assert not hasattr(mw.settings_page, "combo_bg_mode")
    assert not hasattr(mw.settings_page, "slider_bg_opacity")
    from PyQt6.QtGui import QPixmap
    assert not mw.stacked._bg.isNull()
    assert mw.stacked._bg.toImage().pixelColor(10, 10) == QPixmap(
        str(mw.wallpaper_page.current_path)
    ).toImage().pixelColor(10, 10)
    assert mw.stacked._opacity <= 0.45 + 1e-6, mw.stacked._opacity
    # 时间卡上移：位置不超过内容区高度的三分之一
    mw.resize(1280, 720)
    mw.show()
    app.processEvents()
    assert mw.wallpaper_page.clock_card.y() < mw.wallpaper_page.height() / 3, (
        mw.wallpaper_page.clock_card.y(), mw.wallpaper_page.height()
    )
    # 2.0.9：失效固定单图启动时自愈（整份保存，不重置其他设置），UI 只显示文件名
    sp = mw.settings_page
    assert not hasattr(sp, "edit_local")
    assert hasattr(sp, "lbl_fixed_wp")
    broken = TMP / "not_exists.jpg"
    cfg = config.load_wallpaper()
    cfg["local_wallpaper"] = str(broken)
    cfg["wallpaper_softness"] = 62
    config.save_wallpaper(cfg)
    mw.reload_wallpaper()
    healed = config.load_wallpaper()
    assert healed["local_wallpaper"] == "", healed
    assert healed["wallpaper_softness"] == 62, healed
    assert sp.lbl_fixed_wp.text() == "未设置（从壁纸目录随机）"
    valid = config.list_wallpapers()[0]
    sp._set_fixed_wallpaper(str(valid))
    assert sp.lbl_fixed_wp.text() == valid.name
    assert sp._current_wp_cfg()["local_wallpaper"] == str(valid)
    sp.clear_local_wallpaper()
    assert sp._current_wp_cfg()["local_wallpaper"] == ""
    assert sp.lbl_fixed_wp.text() == "未设置（从壁纸目录随机）"
finally:
    mw.close()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"ALL PASS (关于页 tab={tabs.count()}, version={version.APP_VERSION})")
