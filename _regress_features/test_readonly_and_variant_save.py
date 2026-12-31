"""回归：方案重命名保留修改 + 只读守卫 + 全局页编辑/只读限制（全隔离临时目录）。

覆盖四个用户反馈：
1. 编辑保存后重命名当前参数方案，内容不得回退到修改前（含复制脚本后粘贴的副本）；
2. 只读态下切换识别图/刷新表单不得把「图命中后」阈值、限制区域坐标与按钮重新启用；
3. 只读态程序化调用清空/删除/阈值修改等写操作必须被拒绝，不能改动内存或磁盘配置；
4. 全局页默认只读，需点「编辑」解锁；切页自动上锁并落盘；只读下动态刷新同样不得解锁控件。
"""
import sys

from _harness import PROJECT_ROOT, isolated_appdata

with isolated_appdata("shiyang_readonly_") as _TMP:
    sys.path.insert(0, str(PROJECT_ROOT))

    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

    app = QApplication.instance() or QApplication([])

    from app import config
    from app.ui import MainWindow

    APP_ROOT = _TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT

    answers: list[str] = []
    QInputDialog.getText = staticmethod(
        lambda *a, **k: (answers.pop(0), True) if answers else ("", False)
    )
    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

    main = MainWindow()
    main.show()
    assert main.add_group("日常")
    assert main.add_profile("流程甲", "日常")
    page = main.pages["流程甲"]
    main.select_page("流程甲")
    app.processEvents()

    # 准备一张可解析的识别图（副本复制时会被带到副本目录）
    tpl_dir = config.profile_template_dir("流程甲")
    tpl_dir.mkdir(parents=True, exist_ok=True)
    img = QImage(16, 10, QImage.Format.Format_RGB32)
    img.fill(QColor("#336699"))
    assert img.save(str(tpl_dir / "a.png"), "PNG")

    # ===== A. 保存后重命名当前方案：修改不得回退 =====
    page.set_edit_mode(True)
    base_rule_count = len(page.rules)
    page.on_rule_selected(0)
    page.spin_threshold.setValue(0.93)
    page.add_rule()
    assert len(page.rules) == base_rule_count + 1
    page.save_profile()  # 只走保存路径；修复前内存 variants 未同步
    answers.append("改名方案")
    page.rename_variant()
    assert page.active_variant == "改名方案"
    assert len(page.rules) == base_rule_count + 1, "重命名方案后新增的规则被旧快照覆盖"
    saved = config.load_profiles()["流程甲"]
    assert saved["active_variant"] == "改名方案"
    assert len(saved["rules"]) == base_rule_count + 1, saved["rules"]
    assert saved["variants"]["改名方案"]["rules"][0]["threshold"] == 0.93
    print("[PASS] 编辑保存后重命名当前方案，规则与阈值保留")

    # 点「完成编辑」保存后再重命名方案：同样保留修改
    page.set_edit_mode(True)
    page.on_rule_selected(0)
    page.spin_threshold.setValue(0.92)
    page.set_edit_mode(False)  # 完成编辑 → 落盘
    page.set_edit_mode(True)
    answers.append("完成编辑后改名")
    page.rename_variant()
    assert page.active_variant == "完成编辑后改名"
    assert page.rules[0]["threshold"] == 0.92, page.rules[0]["threshold"]
    assert config.load_profiles()["流程甲"]["variants"]["完成编辑后改名"]["rules"][0][
        "threshold"
    ] == 0.92
    # 改回「改名方案」供后续复制场景使用（副本将继承当前方案名）
    answers.append("改名方案")
    page.rename_variant()
    assert page.active_variant == "改名方案" and page.rules[0]["threshold"] == 0.92
    print("[PASS] 完成编辑保存后重命名方案，修改保留")

    # 复制脚本并粘贴到分组：同样先编辑保存、再重命名方案
    assert main.clone_profile("流程甲", "流程甲 副本", "日常")
    copy_page = main.pages["流程甲 副本"]
    main.select_page("流程甲 副本")
    copy_page.set_edit_mode(True)
    copy_page.on_rule_selected(0)
    copy_page.spin_threshold.setValue(0.91)
    copy_page.save_profile()
    answers.append("副本方案新名")
    copy_page.rename_variant()
    saved_copy = config.load_profiles()["流程甲 副本"]
    assert saved_copy["active_variant"] == "副本方案新名"
    assert "改名方案" not in copy_page.variants
    assert saved_copy["variants"]["副本方案新名"]["rules"][0]["threshold"] == 0.91, (
        saved_copy["variants"]["副本方案新名"]["rules"][0]
    )
    assert len(saved_copy["rules"]) == base_rule_count + 1
    print("[PASS] 复制脚本→粘贴→修改保存→重命名方案，修改保留")

    # ===== B. 脚本页只读守卫与刷新联动 =====
    cp = copy_page
    cp.set_edit_mode(True)
    cp.template_names = ["a.png"]
    cp.template_thresholds = {}
    cp.template_regions = {"a.png": [10, 20, 30, 40]}
    cp._refresh_template_cards(0)
    cp._commit_current_rule()
    cp.set_edit_mode(False)  # 保存并上锁
    assert not cp.is_edit_mode()
    stored = config.load_profiles()["流程甲 副本"]["rules"][0]
    assert stored["templates"] == ["a.png"], stored.get("templates")
    assert stored["template_regions"].get("a.png") == [10, 20, 30, 40]

    guarded = [
        cp.combo_tpl_jump, cp.spin_tpl_threshold, cp.btn_cap_region, cp.btn_clear_region,
        cp.btn_apply_region_all, cp.btn_clear_action_template, cp.spin_click_x, cp.spin_click_y,
        cp.combo_action, cp.combo_jump, cp.spin_interval, cp.combo_click_basis,
        *cp.region_inputs,
    ]
    assert all(not w.isEnabled() for w in guarded), [
        type(w).__name__ for w in guarded if w.isEnabled()
    ]

    # 逐条触发会重新计算可用性的刷新路径（修复前这些 setEnabled 会无视只读直接启用）
    for label, refresh in (
        ("选中识别图卡片", lambda: cp._select_template(0)),
        ("刷新每图跳转/阈值", lambda: cp._refresh_tpl_jump_combo()),
        ("刷新限制区域", lambda: cp._refresh_tpl_region()),
        ("刷新图阈值", lambda: cp._refresh_tpl_threshold()),
        ("刷新点击点", lambda: cp._refresh_tpl_click()),
        ("刷新选中图扩展", lambda: cp._refresh_selected_template_extras()),
        ("重应用编辑态", lambda: cp._apply_edit_mode()),
        ("重新载入规则表单", lambda: cp._load_rule_to_form(cp.rules[0])),
        ("刷新动作字段", lambda: cp._update_action_fields(skip_commit=True)),
    ):
        refresh()
        assert all(not w.isEnabled() for w in guarded), (
            label, [type(w).__name__ for w in guarded if w.isEnabled()]
        )
    print("[PASS] 只读态下切换识别图/刷新表单不会重新启用「图命中后」与限制区域控件")

    # 只读下程序化调用写操作必须被拒绝
    cp.clear_limit_region()
    assert cp.template_regions.get("a.png") == [10, 20, 30, 40], (
        "只读下清空限制区域被错误执行", cp.template_regions
    )
    cp.remove_template_at(0)
    assert cp.template_names == ["a.png"], cp.template_names
    cp.apply_region_to_all()
    assert cp.template_regions == {"a.png": [10, 20, 30, 40]}
    cp.spin_tpl_threshold.setValue(0.55)
    assert cp.current_config()["rules"][0]["template_thresholds"] == {}
    assert config.load_profiles()["流程甲 副本"]["rules"][0]["template_regions"]["a.png"] == [
        10, 20, 30, 40
    ]
    print("[PASS] 只读态写操作（清空/删除/应用到全部/阈值）被守卫拒绝")

    # 点击图片动作：只读下动作目标图相关按钮同样保持禁用，清空被拒绝
    cp.set_edit_mode(True)
    cp.action_template_name = "a.png"
    cp.action_region = [1, 2, 3, 4]
    cp.combo_action.setCurrentIndex(cp.combo_action.findData("click_image"))
    cp._refresh_action_image()
    cp.set_edit_mode(False)
    for refresh in (cp._refresh_action_image, lambda: cp._update_action_fields(skip_commit=True)):
        refresh()
        assert not cp.btn_cap_action_region.isEnabled()
        assert not cp.btn_clear_action_region.isEnabled()
        assert not cp.btn_clear_action_template.isEnabled()
    cp.clear_action_template()
    cp.clear_action_region()
    cp.capture_action_region()
    assert cp.action_template_name == "a.png", cp.action_template_name
    assert cp.action_region == [1, 2, 3, 4], cp.action_region
    print("[PASS] 只读态下动作目标图区域/目标图清空与框选被拒绝且按钮保持禁用")

    # ===== C. 全局页编辑/只读限制 =====
    gp = main.global_detect_page
    main.select_page("全局")
    app.processEvents()
    assert not gp.is_edit_mode()
    assert gp.btn_edit_mode.text() == "编辑" and not gp.btn_edit_mode.isChecked()
    assert gp.lbl_readonly_badge.text() == "只读"
    assert not gp.chk_enabled.isEnabled() and not gp.spin_cooldown.isEnabled()
    assert all(not b.isEnabled() for b in gp._rule_edit_buttons)
    assert not gp.combo_action.isEnabled() and not gp.edit_rule_name.isEnabled()
    assert not gp.btn_cap_region.isEnabled() and not gp.btn_clear_region.isEnabled()

    rules_before = len(gp.rules)
    gp.add_rule()
    assert len(gp.rules) == rules_before, "只读下全局页新增规则应被拒绝"
    gp.remove_rule()
    assert len(gp.rules) == rules_before

    # 只读下动态刷新与写操作同样受限
    gp.template_names = ["g.png"]
    gp.template_thresholds = {}
    gp.template_regions = {"g.png": [5, 6, 7, 8]}
    gp._selected_template = 0
    gp._refresh_selected_template_extras()
    assert not gp.spin_tpl_threshold.isEnabled()
    assert not gp.btn_cap_region.isEnabled() and not gp.btn_clear_region.isEnabled()
    assert not gp.btn_apply_region_all.isEnabled()
    assert all(not s.isEnabled() for s in gp.region_inputs)
    assert not gp.spin_click_x.isEnabled() and not gp.spin_click_y.isEnabled()
    gp.clear_limit_region()
    assert gp.template_regions.get("g.png") == [5, 6, 7, 8]
    gp.remove_template_at(0)
    assert gp.template_names == ["g.png"]
    gp.apply_region_to_all()
    assert gp.template_regions == {"g.png": [5, 6, 7, 8]}
    gp.spin_tpl_threshold.setValue(0.77)
    assert gp.template_thresholds == {}
    print("[PASS] 全局页默认只读：控件禁用、刷新不解锁、写操作与新增/删除规则被拒绝")

    # 进入编辑后解锁并可修改；切页自动上锁并落盘到 global.json
    gp.set_edit_mode(True)
    assert gp.is_edit_mode() and gp.btn_edit_mode.text() == "完成编辑"
    assert gp.btn_edit_mode.isChecked() and gp.lbl_readonly_badge.text() == "编辑中"
    assert gp.chk_enabled.isEnabled() and gp.spin_cooldown.isEnabled()
    assert all(b.isEnabled() for b in gp._rule_edit_buttons)
    assert gp.combo_action.isEnabled() and gp.edit_rule_name.isEnabled()
    gp.spin_cooldown.setValue(777)
    before_rules = len(gp.rules)
    gp.add_rule()
    assert len(gp.rules) == before_rules + 1
    gp.edit_rule_name.setText("全局新规则")
    main.select_page("设置")  # 离开全局页 → 自动上锁并保存
    assert not gp.is_edit_mode(), "离开全局页应自动上锁"
    assert gp.btn_edit_mode.text() == "编辑" and gp.lbl_readonly_badge.text() == "只读"
    saved_g = config.load_global_detect()
    assert saved_g["cooldown_ms"] == 777, saved_g.get("cooldown_ms")
    assert len(saved_g["rules"]) == before_rules + 1, len(saved_g["rules"])
    assert "全局新规则" in [r.get("name") for r in saved_g["rules"]], [
        r.get("name") for r in saved_g["rules"]
    ]
    print("[PASS] 全局页进入编辑解锁、切页自动上锁并写入 global.json")

    # 编辑态直接关窗：应提交并保存（与脚本页一致）
    gp.set_edit_mode(True)
    gp.spin_cooldown.setValue(888)
    main.close()
    assert not gp.is_edit_mode()
    assert config.load_global_detect()["cooldown_ms"] == 888
    print("[PASS] 全局页编辑态关闭窗口前自动提交并保存")

print("ALL PASS")
