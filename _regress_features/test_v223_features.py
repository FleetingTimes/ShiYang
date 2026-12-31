"""2.0.23 回归：识别图管理按目录归属同步引用；截图保存不静默覆盖同名识别图。

1. TemplateManagerDialog 重命名/删除识别图只影响当前目录归属的脚本
   （含该脚本的参数方案与条件树/点击点等字典），不会误改其他脚本或全局规则的引用；
2. 在 _global 目录重命名/删除只同步全局检测规则，不影响脚本引用；
3. save_template 对已存在同名文件抛 FileExistsError 且不改动原文件；
   overwrite=True 时先归档旧图再原子覆盖；
4. capture_template 遇到同名文件先询问用户：选否不覆盖不归档，选是覆盖并归档旧图。
"""
import sys
from types import SimpleNamespace

from _harness import PROJECT_ROOT, Suite, isolated_appdata

suite = Suite("test_v223_features")

with isolated_appdata("shiyang_v223_") as TMP:
    sys.path.insert(0, str(PROJECT_ROOT))

    import numpy as np
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

    app = QApplication.instance() or QApplication([])

    from app import config, screenshot, template_manager
    from app.ui import MainWindow

    APP_ROOT = TMP / "app_root"
    APP_ROOT.mkdir(parents=True, exist_ok=True)
    config.app_dir = lambda: APP_ROOT

    def rule_for(tpl: str):
        rule = config.new_rule("步骤1")
        rule["templates"] = [tpl]
        rule["template"] = tpl
        rule["match_mode"] = "expr"
        rule["condition"] = {"op": "AND", "terms": [{"type": "tpl", "name": tpl, "neg": False}]}
        rule["template_regions"] = {tpl: [0, 0, 50, 50]}
        rule["template_thresholds"] = {tpl: 0.9}
        rule["action"]["template_click_points"] = {tpl: [5, 5]}
        rule["action"]["type"] = "click_image"
        rule["action"]["action_template"] = tpl
        rule["action"]["template_click_points"] = {tpl: [5, 5]}
        return rule

    def profile_for(tpl: str):
        prof = config.new_profile()
        prof["rules"] = [rule_for(tpl)]
        return prof

    def global_rule_for(tpl: str):
        rule = config.new_global_rule("全局处理")
        rule["templates"] = [tpl]
        rule["template"] = tpl
        rule["match_mode"] = "expr"
        rule["condition"] = {"op": "AND", "terms": [{"type": "tpl", "name": tpl, "neg": False}]}
        rule["template_regions"] = {tpl: [0, 0, 60, 60]}
        rule["template_thresholds"] = {tpl: 0.88}
        rule["action"]["type"] = "click_image"
        rule["action"]["action_template"] = tpl
        rule["action"]["template_click_points"] = {tpl: [5, 5]}
        return rule

    # 两个脚本在同一文件名 a.png 上各有自己的引用；全局规则也引用同名 a.png
    config.save_profiles_merged({"甲": profile_for("a.png"), "乙": profile_for("a.png")})
    config.save_global_detect({**config.GLOBAL_DEFAULT, "enabled": True, "rules": [global_rule_for("a.png")]})
    dir_a = config.profile_template_dir("甲")
    dir_b = config.profile_template_dir("乙")
    dir_g = config.profile_template_dir(config.GLOBAL_TEMPLATE_DIR)
    for d in (dir_a, dir_b, dir_g):
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.png").write_bytes(b"PNG-" + d.name.encode("utf-8"))

    mw = MainWindow()
    orig_get_text = template_manager.QInputDialog.getText
    orig_warning = template_manager.QMessageBox.warning
    orig_question = template_manager.QMessageBox.question
    orig_grab = screenshot.grab_client
    orig_dialog = screenshot.RegionCaptureDialog
    orig_q = screenshot.QMessageBox.question
    orig_warn = screenshot.QMessageBox.warning
    try:
        template_manager.QMessageBox.warning = staticmethod(lambda *a, **k: None)

        dlg = template_manager.TemplateManagerDialog(mw)

        def select_script(which, name: str):
            item = which.list_scripts.findItems(name, Qt.MatchFlag.MatchExactly)[0]
            which.list_scripts.setCurrentItem(item)

        def select_file(which, name: str):
            for r in range(which.table.rowCount()):
                if which.table.item(r, 1).text() == name:
                    which.table.setCurrentCell(r, 1)
                    return
            raise AssertionError(f"表格中找不到 {name}")

        # --- 1. 脚本甲内重命名 a.png → b.png：只影响甲，不动乙与全局 ---
        select_script(dlg, "甲")
        select_file(dlg, "a.png")
        template_manager.QInputDialog.getText = staticmethod(lambda *a, **k: ("b", True))
        dlg.rename_selected()
        assert (dir_a / "b.png").is_file() and not (dir_a / "a.png").exists()
        data = config.load_profiles()
        ra = data["甲"]["rules"][0]
        suite.eq(ra["templates"], ["b.png"], "甲脚本引用改名为 b.png")
        suite.eq(ra["template"], "b.png", "甲脚本兼容单图字段改名为 b.png")
        suite.eq(ra["condition"]["terms"][0]["name"], "b.png", "甲脚本条件树图片名同步为 b.png")
        suite.check("b.png" in ra["template_regions"] and "a.png" not in ra["template_regions"],
                    "甲脚本模板限制区域键同步改名")
        suite.check("b.png" in ra["template_thresholds"] and "a.png" not in ra["template_thresholds"],
                    "甲脚本模板阈值键同步改名")
        suite.check("b.png" in ra["action"]["template_click_points"]
                    and "a.png" not in ra["action"]["template_click_points"],
                    "甲脚本动作内逐图点击点键同步改名")
        suite.eq(ra["action"]["action_template"], "b.png", "甲脚本动作目标图同步为 b.png")
        rb = data["乙"]["rules"][0]
        suite.eq(rb["templates"], ["a.png"], "乙脚本同名引用未被误改")
        suite.eq(rb["template"], "a.png", "乙脚本单图字段未被误改")
        suite.eq(rb["condition"]["terms"][0]["name"], "a.png", "乙脚本条件树引用未被误改")
        suite.eq(rb["action"]["action_template"], "a.png", "乙脚本动作目标图未被误改")
        suite.check((dir_b / "a.png").is_file(), "乙脚本目录中的 a.png 文件仍在")
        gr = config.load_global_detect()["rules"][0]
        suite.eq(gr["templates"], ["a.png"], "全局规则同名引用未被脚本目录重命名误改")
        suite.eq(gr["action"]["action_template"], "a.png", "全局动作目标图未被脚本目录重命名误改")

        # --- 2. 全局目录内重命名 a.png → g2.png：只影响全局规则 ---
        select_script(dlg, config.GLOBAL_TEMPLATE_DIR)
        select_file(dlg, "a.png")
        template_manager.QInputDialog.getText = staticmethod(lambda *a, **k: ("g2", True))
        dlg.rename_selected()
        assert (dir_g / "g2.png").is_file() and not (dir_g / "a.png").exists()
        gr = config.load_global_detect()["rules"][0]
        suite.eq(gr["templates"], ["g2.png"], "全局规则识别图同步改名为 g2.png")
        suite.eq(gr["template"], "g2.png", "全局规则单图字段同步改名为 g2.png")
        suite.eq(gr["condition"]["terms"][0]["name"], "g2.png", "全局规则条件树同步改名为 g2.png")
        suite.eq(gr["action"]["action_template"], "g2.png", "全局动作目标图同步改名为 g2.png")
        suite.check("g2.png" in gr["action"]["template_click_points"]
                    and "a.png" not in gr["action"]["template_click_points"],
                    "全局动作内逐图点击点键同步改名")
        suite.check("g2.png" in gr["template_regions"] and "a.png" not in gr["template_regions"],
                    "全局规则逐图限制区域键同步改名")
        suite.eq(gr["template_regions"].get("g2.png"), [0, 0, 60, 60], "全局规则逐图限制区域值保留")
        suite.check("g2.png" in gr["template_thresholds"] and "a.png" not in gr["template_thresholds"],
                    "全局规则逐图阈值键同步改名")
        suite.eq(gr["template_thresholds"].get("g2.png"), 0.88, "全局规则逐图阈值保留")
        data = config.load_profiles()
        suite.eq(data["乙"]["rules"][0]["templates"], ["a.png"], "全局目录重命名不影响脚本引用")

        # --- 3. 删除甲目录中的同名图：只清空甲的引用，乙与全局不受影响 ---
        config.save_profiles_merged({"甲": profile_for("c.png"), "乙": profile_for("c.png")})
        (dir_a / "c.png").write_bytes(b"C-A")
        (dir_b / "c.png").write_bytes(b"C-B")
        dlg2 = template_manager.TemplateManagerDialog(mw)
        select_script(dlg2, "甲")
        select_file(dlg2, "c.png")
        template_manager.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        dlg2.delete_selected()
        data = config.load_profiles()
        suite.eq(data["甲"]["rules"][0]["templates"], [], "甲脚本删除后引用清空")
        suite.eq(data["甲"]["rules"][0]["action"]["action_template"], "", "甲脚本动作目标图删除后清空")
        suite.eq(data["乙"]["rules"][0]["templates"], ["c.png"], "乙脚本同名引用未被删除连带清空")
        suite.eq(data["乙"]["rules"][0]["action"]["action_template"], "c.png", "乙脚本动作目标图未被删除连带清空")
        suite.check((dir_b / "c.png").is_file(), "乙脚本目录中的 c.png 文件仍在")
        suite.eq(config.load_global_detect()["rules"][0]["templates"], ["g2.png"], "删除脚本目录图片不影响全局规则")
        dlg.close()
        dlg2.close()

        # --- 4. save_template 不静默覆盖 ---
        img1 = np.zeros((6, 8, 3), dtype=np.uint8)
        img1[:] = (10, 20, 30)
        img2 = np.zeros((6, 8, 3), dtype=np.uint8)
        img2[:] = (200, 100, 50)
        p = screenshot.save_template(img1, "甲", "direct")
        suite.eq(p.name, "direct.png", "save_template 缺扩展名自动补 .png")
        first_bytes = p.read_bytes()
        raised = False
        try:
            screenshot.save_template(img2, "甲", "direct.png")
        except FileExistsError:
            raised = True
        suite.check(raised, "同名识别图默认抛 FileExistsError 而不静默覆盖")
        suite.eq(p.read_bytes(), first_bytes, "抛 FileExistsError 后原图字节未被改动")
        p2 = screenshot.save_template(img2, "甲", "direct.png", overwrite=True)
        suite.eq(p2, p, "overwrite=True 写回同一路径")
        suite.check(p.read_bytes() != first_bytes, "overwrite=True 后内容已更新")
        archived = list((config.backup_dir() / "deleted_templates").glob("*_direct.png"))
        suite.check(bool(archived), "overwrite=True 覆盖前已归档旧图")
        suite.check(any(a.read_bytes() == first_bytes for a in archived), "归档内容为被覆盖前的旧图字节")

        # --- 5. capture_template 同名先询问：选否不覆盖，选是覆盖并归档 ---
        target = dir_a / "shotdup.png"
        target.write_bytes(b"OLD-SHOT")

        class FakeCaptureDialog:
            def __init__(self, *a, **k):
                self.selected = (0, 0, 4, 4)
                self.edit_name = SimpleNamespace(text=lambda: "shotdup.png")

            def exec(self):
                return QDialog.DialogCode.Accepted

        screenshot.grab_client = lambda hwnd, region=None, activate=True: (
            np.zeros((12, 12, 3), dtype=np.uint8), (0, 0, 12, 12)
        )
        screenshot.RegionCaptureDialog = FakeCaptureDialog

        asked = []
        screenshot.QMessageBox.question = staticmethod(
            lambda *a, **k: (asked.append(a), QMessageBox.StandardButton.No)[1]
        )
        res = screenshot.capture_template(1, "甲")
        suite.check(res is None, "同名确认选否时 capture_template 返回 None")
        suite.eq(target.read_bytes(), b"OLD-SHOT", "选否时原图未被改动")
        suite.check(bool(asked), "遇到同名文件确实弹出了覆盖询问")

        screenshot.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        res = screenshot.capture_template(1, "甲")
        suite.check(res is not None, "同名确认选是时保存成功")
        if res is not None:
            path, rect = res
            suite.eq(path.name, "shotdup.png", "覆盖保存到同名文件")
            suite.eq(rect, (0, 0, 4, 4), "返回框选区域不变")
        suite.check(target.read_bytes() != b"OLD-SHOT", "选是后文件内容已更新为新截图")
        archived2 = list((config.backup_dir() / "deleted_templates").glob("*_shotdup.png"))
        suite.check(any(a.read_bytes() == b"OLD-SHOT" for a in archived2), "选是覆盖前已归档旧截图")
    finally:
        template_manager.QInputDialog.getText = orig_get_text
        template_manager.QMessageBox.warning = orig_warning
        template_manager.QMessageBox.question = orig_question
        screenshot.grab_client = orig_grab
        screenshot.RegionCaptureDialog = orig_dialog
        screenshot.QMessageBox.question = orig_q
        screenshot.QMessageBox.warning = orig_warn
        mw.close()

suite.finish()
