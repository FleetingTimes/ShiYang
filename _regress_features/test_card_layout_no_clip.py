"""卡片布局防裁剪回归：窄卡片下左右两卡在各动作模式下都不应被裁剪。

覆盖问题：右侧「识别条件与限制区域」卡片宽度固定（860 宽窗口、两卡并排）时：
1. 「检查间隔」与「检查上限」同排会把整行撑宽，右侧被裁掉看不见；
2. 识别图工具按钮一行 5 个、图命中后与单图阈值同排也会撑宽；
3. 左侧动作选「点击图片 / 执行脚本方案」时，动作行/子流程行过宽会把左卡撑宽，
   进一步挤窄右卡，导致右卡大量内容被裁；
4. 全局页存在同样的右卡结构。

本套件按真实运行环境（Fusion + theme.qss() + 微软雅黑 10pt）构建窗口，
逐一验证所有动作模式下左右卡片内容不超出可视区域。
"""
import sys
from pathlib import Path

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_card_layout_no_clip")

with isolated_appdata("shiyang_layout_") as _TMP:
    sys.path.insert(0, str(PROJECT_ROOT))
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QFont, QFontDatabase
    from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

    app = QApplication.instance() or QApplication([])
    from app import config, theme
    # 与 main.py 保持一致的真实渲染环境（字号/字体直接决定行宽）
    app.setStyle("Fusion")
    app.setStyleSheet(theme.qss())
    try:
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        app.setFont(QFont("Microsoft YaHei", 10))
    except Exception:
        pass

    APP_ROOT = _TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT
    from _seed_fixture import write_seed_profiles  # noqa: E402
    write_seed_profiles(APP_ROOT / "profiles.json")

    from app.ui import MainWindow  # noqa: E402

    mw = MainWindow()
    mw.show()
    page = mw.pages["示例1"]
    mw.select_page("示例1")
    page.set_edit_mode(True)
    app.processEvents()

    suite.eq(mw.height(), 560, "主窗口高度提升，容纳左卡新增独立行")

    def in_nested_scroll(w: QWidget, card: QWidget) -> bool:
        x = w.parentWidget()
        while x is not None and x is not card:
            if isinstance(x, QScrollArea):
                return True
            x = x.parentWidget()
        return False

    def card_overflow(card: QWidget) -> list:
        """卡片内（不含内部滚动区）超出卡片右/下边界的可见控件。"""
        bad = []
        for w in card.findChildren(QWidget):
            if not w.isVisible() or w.width() == 0 or w.height() == 0:
                continue
            if in_nested_scroll(w, card):
                continue
            pt = w.mapTo(card, QPoint(0, 0))
            if pt.x() + w.width() > card.width() + 1 or pt.y() + w.height() > card.height() + 1:
                bad.append((type(w).__name__, getattr(w, "text", lambda: "")(), w.width(), w.height()))
        return bad

    def form_scroll(card: QWidget) -> QScrollArea:
        for s in card.findChildren(QScrollArea):
            host = s.widget()
            if host is not None and host.layout() is not None and type(host.layout()).__name__ == "QFormLayout":
                return s
        raise AssertionError("未找到表单滚动区")

    def assert_right_form_fits(card: QWidget, tag: str):
        s = form_scroll(card)
        host, vp = s.widget(), s.viewport()
        # 表单最小宽度必须 ≤ 可视宽度，否则右侧行会被裁剪（滚动条策略为横向关闭）
        suite.check(host.minimumSizeHint().width() <= vp.width(),
                    f"{tag}: 右卡表单最小宽 {host.minimumSizeHint().width()} ≤ 可视宽 {vp.width()}")
        # 卡片最小高度不得超过实际高度，否则纵向会被压缩裁掉底部行
        suite.check(card.minimumSizeHint().height() <= card.height(),
                    f"{tag}: 左/右卡最小高 {card.minimumSizeHint().height()} ≤ 实际高 {card.height()}")

    def assert_widgets_inside(card: QWidget, widgets, tag: str):
        s = form_scroll(card)
        vp = s.viewport()
        for w in widgets:
            suite.check(w.isVisible(), f"{tag}: 控件 {type(w).__name__} 可见")
            pt = w.mapTo(vp, QPoint(0, 0))
            suite.check(pt.x() >= 0 and pt.x() + w.width() <= vp.width(),
                        f"{tag}: 控件 {type(w).__name__} 水平方向完整可见"
                        f"（x={pt.x()} w={w.width()} vp={vp.width()}）")

    # --- 1. 脚本页：各动作模式左右卡片均无裁剪 ---
    for atype in ("click", "key", "click_image", "run_profile", "none"):
        idx = page.combo_action.findData(atype)
        if idx < 0:
            continue
        page.combo_action.setCurrentIndex(idx)
        app.processEvents()
        assert_right_form_fits(page.card_recognize, f"脚本页/{atype}/右卡")
        suite.eq(card_overflow(page.card_action), [], f"脚本页/{atype}/左卡内容不超出卡片")
        suite.check(page.card_action.minimumSizeHint().width() <= page.card_action.width(),
                    f"脚本页/{atype}/左卡最小宽 {page.card_action.minimumSizeHint().width()}"
                    f" ≤ 实际 {page.card_action.width()}")
        suite.check(page.card_action.minimumSizeHint().height() <= page.card_action.height(),
                    f"脚本页/{atype}/左卡最小高 {page.card_action.minimumSizeHint().height()}"
                    f" ≤ 实际 {page.card_action.height()}")

    # --- 2. 脚本页 click 模式：关键识别控件（含原来被裁的检查间隔）完整可见 ---
    page.combo_action.setCurrentIndex(page.combo_action.findData("click"))
    app.processEvents()
    assert_widgets_inside(
        page.card_recognize,
        [
            page.spin_pre_wait, page.chk_repeat, page.spin_repeat, page.spin_check_interval,
            page.combo_match_mode,
            page.combo_tpl_jump, page.spin_tpl_threshold,
            page.btn_cap_region, page.btn_clear_region, page.btn_apply_region_all,
            *page.region_inputs,
        ],
        "脚本页/click/右卡",
    )
    interval_labels = [lb for lb in page.card_recognize.findChildren(QLabel) if lb.text() == "检查间隔"]
    suite.eq(len(interval_labels), 1, "右卡存在唯一的「检查间隔」标签")
    assert_widgets_inside(page.card_recognize, interval_labels, "脚本页/click/检查间隔")

    # --- 3. 「点击图片」工具行与「子流程」两行均在左卡内可见 ---
    page.combo_action.setCurrentIndex(page.combo_action.findData("click_image"))
    app.processEvents()
    suite.check(page.click_image_tools_box.isVisible(), "点击图片：目标图工具行可见")
    pt = page.click_image_tools_box.mapTo(page.card_action, QPoint(0, 0))
    suite.check(pt.x() + page.click_image_tools_box.width() <= page.card_action.width()
                and pt.y() + page.click_image_tools_box.height() <= page.card_action.height(),
                "点击图片：目标图工具行位于左卡范围内")
    suite.check(page.action_image_box.isVisible(), "点击图片：目标图配置行可见")

    page.combo_action.setCurrentIndex(page.combo_action.findData("run_profile"))
    app.processEvents()
    suite.check(page.run_profile_box.isVisible() and page.run_profile_opt_box.isVisible(),
                "执行脚本方案：目标/方案与遍数/超时均可见")
    suite.check(page.spin_run_loops.height() > 0 and page.spin_run_timeout.height() > 0,
                "执行脚本方案：遍数与超时输入框有正常高度（两行未被压扁）")
    suite.check(page.spin_run_timeout.mapTo(page.card_action, QPoint(0, 0)).y()
                >= page.combo_run_profile.mapTo(page.card_action, QPoint(0, 0)).y() + 10,
                "执行脚本方案：遍数/超时位于目标/方案下方独立一行")

    # --- 4. 全局页：各动作模式左右卡片同样无裁剪 ---
    mw.select_page("全局")
    gp = mw.global_detect_page
    gp.set_edit_mode(True)
    app.processEvents()
    for atype in ("click", "key", "click_image"):
        idx = gp.combo_action.findData(atype)
        if idx < 0:
            continue
        gp.combo_action.setCurrentIndex(idx)
        app.processEvents()
        assert_right_form_fits(gp.card_recognize, f"全局页/{atype}/右卡")
        suite.eq(card_overflow(gp.card_action), [], f"全局页/{atype}/左卡内容不超出卡片")
        suite.check(gp.card_action.minimumSizeHint().width() <= gp.card_action.width(),
                    f"全局页/{atype}/左卡最小宽 {gp.card_action.minimumSizeHint().width()}"
                    f" ≤ 实际 {gp.card_action.width()}")

    gp.combo_action.setCurrentIndex(gp.combo_action.findData("click"))
    app.processEvents()
    assert_widgets_inside(
        gp.card_recognize,
        [
            gp.combo_match_mode, gp.spin_tpl_threshold,
            gp.btn_cap_region, gp.btn_clear_region, gp.btn_apply_region_all,
            *gp.region_inputs,
        ],
        "全局页/click/右卡",
    )

    # --- 5. 静态检查：窄卡片内不再存在过宽的合并行 ---
    src_profile = (PROJECT_ROOT / "app" / "ui_profile.py").read_text(encoding="utf-8")
    src_global = (PROJECT_ROOT / "app" / "ui_global.py").read_text(encoding="utf-8")
    suite.check(src_profile.count("form2.addRow(\"单图阈值:\"") == 1, "脚本页单图阈值独立成行")
    suite.check(src_global.count("form2.addRow(\"单图阈值:\"") == 1, "全局页单图阈值独立成行")
    suite.check(src_global.count("self._add_action_image_row(form)") == 1,
                "全局页不再重复添加目标图行")

    mw.close()
    suite.finish()
