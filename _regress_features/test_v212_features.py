"""2.0.12 回归：急停热键持久化、基线迁移过滤、归档失败保护、
备份恢复补回归档图、尺寸元数据联动、清理口径统一、试匹配缺图保护、
备份摘要忽略展开状态、导出前保存与导入回滚恢复同名图片。
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v212_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QTableWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import backup_manager, config, instant_match, template_manager, template_meta  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(Path(os.environ["APPDATA"]) / config.APP_NAME / "profiles.json")

mw = None
try:
    # 1. 急停热键持久化（含禁用状态）
    config.save_global({"emergency_stop_key": "ctrl+alt+q"})
    assert config.load_global()["emergency_stop_key"] == "ctrl+alt+q"
    config.save_global({"emergency_stop_key": ""})
    assert config.load_global()["emergency_stop_key"] == ""
    mw = MainWindow()
    mw.set_emergency_stop_key("f9")
    assert config.load_global()["emergency_stop_key"] == "f9"
    assert mw._emergency_stop.key_name == "f9"
    print("[PASS] 急停热键录制/禁用均可持久化")

    # 2. 基线迁移只搬现存脚本/全局，不复活已删脚本与测试残留
    nav = {
        "groups": ["日常"], "children": {"日常": ["甲"]}, "expanded": {},
        "daily": ["甲"], "top": [], "daily_expanded": False,
    }
    profiles = {"甲": config.new_profile()}
    assert config._baseline_rel_allowed(Path("日常/甲/a.png"), profiles, nav)
    assert config._baseline_rel_allowed(Path("_global/弹窗.png"), profiles, nav)
    assert not config._baseline_rel_allowed(Path("扩展/扩展（主脚本）/就绪.png"), profiles, nav)
    assert not config._baseline_rel_allowed(Path("_未分组/_v210_drift/测试副本/a.png"), profiles, nav)
    legacy = TMP / "legacy"
    orig_legacy = config.legacy_templates_root
    config.legacy_templates_root = lambda: legacy
    sys.frozen = True
    try:
        config.save_profiles(profiles)
        config.save_nav(nav)
        (legacy / "日常" / "甲").mkdir(parents=True, exist_ok=True)
        (legacy / "日常" / "甲" / "a.png").write_bytes(b"ok")
        (legacy / "扩展" / "扩展（主脚本）").mkdir(parents=True, exist_ok=True)
        (legacy / "扩展" / "扩展（主脚本）" / "就绪.png").write_bytes(b"ghost")
        (legacy / "_未分组" / "_v210_drift" / "测试副本").mkdir(parents=True, exist_ok=True)
        (legacy / "_未分组" / "_v210_drift" / "测试副本" / "a.png").write_bytes(b"fake")
        moved = config.migrate_templates_to_user_dir()
        assert len(moved) == 1 and "a.png" in moved[0], moved
        root = config.templates_root()
        assert (root / "日常" / "甲" / "a.png").is_file()
        assert not (root / "扩展" / "扩展（主脚本）").exists()
        assert not (root / "_未分组" / "_v210_drift").exists()
    finally:
        sys.frozen = False
        config.legacy_templates_root = orig_legacy
    print("[PASS] 基线迁移不复活已删脚本与测试残留目录")

    # 3. 归档失败时绝不删图
    p = config.new_profile()
    p["rules"][0]["templates"] = ["start.png"]
    config.save_profiles({"甲": p})
    d = config.profile_template_dir("甲")
    d.mkdir(parents=True, exist_ok=True)
    (d / "start.png").write_bytes(b"png")
    (d / "junk.png").write_bytes(b"junk")
    orig_archive = config.archive_template_image
    config.archive_template_image = lambda path: None
    try:
        assert config.cleanup_unused_templates() == 0
        assert (d / "junk.png").is_file()
    finally:
        config.archive_template_image = orig_archive
    assert config.cleanup_unused_templates() == 1
    assert not (d / "junk.png").exists()
    print("[PASS] 归档失败跳过删除，归档成功才清理")

    # 4. 恢复备份时补回归档识别图
    (d / "start.png").write_bytes(b"ORIGINAL")
    before_raw = config.user_profiles_path().read_bytes()
    bak = config.backup_dir() / "profiles.20260101-000000-000001.bak"
    bak.write_bytes(before_raw)
    ok, removed = config.delete_profile("甲", remove_templates=True)
    assert ok and removed == 1
    assert not (d / "start.png").exists()
    ok, msg = backup_manager.restore_backup(bak)
    assert ok and "补回 1 张识别图" in msg, msg
    assert (d / "start.png").read_bytes() == b"ORIGINAL"
    print("[PASS] 恢复整份备份时同步补回归档识别图")

    # 5. 尺寸元数据随重命名/删除/目录迁移联动
    tpl = d / "start.png"
    template_meta.record_template_size(tpl, (1920, 1080))
    renamed = d / "start2.png"
    assert template_meta.rename_template_size(tpl, renamed)
    assert template_meta.get_template_size(renamed) == (1920, 1080)
    assert template_meta.get_template_size(tpl) is None
    assert template_meta.remove_template_size(renamed)
    assert template_meta.get_template_size(renamed) is None
    template_meta.record_template_size(d / "a.png", (800, 600))
    old_dir = config.templates_root() / "日常" / "甲"
    new_dir = config.templates_root() / "日常" / "乙"
    assert template_meta.rename_prefix(old_dir, new_dir) == 1
    assert template_meta.get_template_size(new_dir / "a.png") == (800, 600)
    assert template_meta.remove_prefix(new_dir) == 1
    print("[PASS] 尺寸元数据随重命名/删除/目录迁移同步")

    # 6. 清理口径与识别图管理面板一致（按目录归属判定）
    pa, pb = config.new_profile(), config.new_profile()
    pa["rules"][0]["templates"] = []
    pb["rules"][0]["templates"] = ["start.png"]
    config.save_profiles({"甲": pa, "乙": pb})
    nav = config.load_nav()
    nav["children"]["日常"] = ["甲", "乙"]
    config.save_nav(nav)
    da, db = config.profile_template_dir("甲"), config.profile_template_dir("乙")
    da.mkdir(parents=True, exist_ok=True)
    db.mkdir(parents=True, exist_ok=True)
    (da / "start.png").write_bytes(b"A")
    (db / "start.png").write_bytes(b"B")
    unused = config.find_unused_template_images()
    assert da / "start.png" in unused and db / "start.png" not in unused, unused
    dlg = template_manager.TemplateManagerDialog(mw)
    dlg.list_scripts.setCurrentItem(
        dlg.list_scripts.findItems("甲", Qt.MatchFlag.MatchExactly)[0]
    )
    states = {
        dlg.table.item(r, 1).text(): dlg.table.item(r, 2).text()
        for r in range(dlg.table.rowCount())
    }
    assert states["start.png"].startswith("未引用"), states
    dlg.close()
    print("[PASS] 清理清单与识别图管理面板口径一致")

    # 7. 即时试匹配遇到空名/缺失图不抛异常
    class _FakeApp:
        pages = {}
        def bound_hwnd(self):
            return 12345
        def save_profile(self, *args, **kwargs):
            pass

    pm = config.new_profile()
    pm["rules"][0]["templates"] = ["不存在.png", "也不存在.png"]
    config.save_profiles({"试匹配": pm})
    d = instant_match.InstantMatchDialog.__new__(instant_match.InstantMatchDialog)
    d.app_window = _FakeApp()
    d.profile_name = "试匹配"
    d.lbl_preview, d.lbl_result, d.lbl_hint = QLabel(), QLabel(), QLabel()
    d.table, d.combo_rule = QTableWidget(0, 3), QComboBox()
    d.combo_rule.addItem("步骤1", 0)
    orig_grab, orig_rect, orig_valid = (
        instant_match.screenshot.grab_client, instant_match.window.client_rect,
        instant_match.window.is_valid,
    )
    instant_match.screenshot.grab_client = lambda hwnd, activate=False: (
        np.zeros((10, 10, 3), dtype=np.uint8), (0, 0, 10, 10)
    )
    instant_match.window.client_rect = lambda hwnd: (0, 0, 10, 10)
    instant_match.window.is_valid = lambda hwnd: True
    try:
        d._match()
        assert "没有可用识别图" in d.lbl_preview.text(), d.lbl_preview.text()
        assert "已跳过 2 张" in d.lbl_hint.text(), d.lbl_hint.text()
    finally:
        instant_match.screenshot.grab_client = orig_grab
        instant_match.window.client_rect = orig_rect
        instant_match.window.is_valid = orig_valid
    print("[PASS] 即时试匹配跳过空名/缺失图而不崩溃")

    # 8. 备份差异摘要忽略分组展开状态，仅报告导航结构变化
    config.save_profiles({"甲": config.new_profile()})
    current = json.loads(config.user_profiles_path().read_text(encoding="utf-8"))
    expanded = json.loads(json.dumps(current))
    expanded["nav"]["expanded"]["日常"] = not expanded["nav"]["expanded"].get("日常", False)
    bak = config.backup_dir() / "profiles.20260101-000000-000002.bak"
    bak.write_text(json.dumps(expanded, ensure_ascii=False), encoding="utf-8")
    assert "导航结构有变化" not in backup_manager._diff_summary(bak, "profiles", current)
    changed = json.loads(json.dumps(current))
    changed["nav"]["children"]["日常"] = ["甲"]
    bak.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
    assert "导航结构有变化" in backup_manager._diff_summary(bak, "profiles", current)
    print("[PASS] 备份摘要不再因展开/收起分组刷屏")

    # 9. 导入事务失败时恢复被覆盖同名图片的旧字节
    db.mkdir(parents=True, exist_ok=True)
    (db / "start.png").write_bytes(b"ORIGINAL")
    pkg = TMP / "pkg.zip"
    with zipfile.ZipFile(pkg, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": config.BUNDLE_FORMAT, "version": config.BUNDLE_VERSION,
            "profiles": ["乙"], "nav": {"groups": [], "children": {}},
        }, ensure_ascii=False))
        zf.writestr("profiles.json", json.dumps({"profiles": {"乙": pb}}, ensure_ascii=False))
        zf.writestr("templates/日常/乙/start.png", b"NEW")
        zf.writestr("templates/日常/乙/second.png", b"SECOND")
    orig_atomic = config._atomic_write_bytes
    state = {"failed": False}
    def flaky(path, data):
        if Path(path).name == "second.png" and not state["failed"]:
            state["failed"] = True
            raise OSError("模拟写入失败")
        return orig_atomic(path, data)
    config._atomic_write_bytes = flaky
    try:
        try:
            config.import_config_bundle(pkg)
            raise AssertionError("导入应当失败并回滚")
        except ValueError as e:
            assert "回滚" in str(e)
        assert (db / "start.png").read_bytes() == b"ORIGINAL"
        assert not (db / "second.png").exists()
    finally:
        config._atomic_write_bytes = orig_atomic
    print("[PASS] 导入失败回滚恢复被覆盖的同名图片")

    # 10. 导出全部前保存已打开页面的未保存修改
    from app import ui_settings
    page = mw.settings_page
    page.combo_export_scope.setCurrentIndex(0)
    saved = []
    captured = {}
    orig_save = mw.save_profile
    orig_export = config.export_config_bundle
    orig_dialog = ui_settings.QFileDialog.getSaveFileName
    mw.save_profile = lambda name, cfg: saved.append(name)
    config.export_config_bundle = lambda dest, names, inc_global: (
        captured.update({"names": names, "global": inc_global}) or {
            "profiles": names or list(config.load_profiles())
        }
    )
    ui_settings.QFileDialog.getSaveFileName = lambda *a, **k: (str(TMP / "out.zip"), "")
    try:
        page.export_bundle()
        assert saved and set(saved) == set(mw.pages), (saved, list(mw.pages))
        assert captured["names"] is None and captured["global"] is True
    finally:
        mw.save_profile = orig_save
        config.export_config_bundle = orig_export
        ui_settings.QFileDialog.getSaveFileName = orig_dialog
    print("[PASS] 导出全部前保存已打开页面的未保存修改")
finally:
    if mw is not None:
        mw.close()
    shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
