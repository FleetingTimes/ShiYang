"""2.0.10 新增能力回归：全局急停、备份恢复、日志统计、尺寸漂移、瘦身与 UI 入口。"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v210_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import (  # noqa: E402
    backup_manager, config, emergency_stop, log_stats, slim_dist, template_meta,
)
from app.ui import MainWindow  # noqa: E402

try:
    from _legacy_fixture import write_legacy_profiles  # noqa: E402
    write_legacy_profiles(Path(os.environ["APPDATA"]) / config.APP_NAME / "profiles.json")
    # 1. 全局急停默认键与设置入口
    assert emergency_stop.DEFAULT_STOP_KEY == "f12"
    assert emergency_stop.input_sim.parse_key_combo("f12")[1] == 0x7B
    mw = MainWindow()
    assert mw.global_cfg.get("emergency_stop_key", "f12") == "f12"
    assert mw.settings_page.lbl_stop_key.text() == "f12"
    mw.set_emergency_stop_key("ctrl+alt+s")
    assert mw.global_cfg["emergency_stop_key"] == "ctrl+alt+s"
    mw.settings_page.disable_stop_key()
    assert mw.global_cfg["emergency_stop_key"] == ""
    assert "禁用" in mw.settings_page.lbl_stop_key.text()
    mw.set_emergency_stop_key("f12")
    mw.settings_page._update_stop_key_label("f12")
    assert hasattr(mw, "_emergency_stop")
    print("[PASS] 全局急停配置与设置页入口")

    # 2. 备份列表与一键恢复（恢复前自动备份当前）
    config.save_wallpaper({"wallpaper_softness": 35})
    config.save_wallpaper({"wallpaper_softness": 77})
    assert config.load_wallpaper()["wallpaper_softness"] == 77
    baks = backup_manager.list_backups()
    assert baks and any(b["target"] == "wallpaper.json" for b in baks), baks
    target = next(b for b in baks if b["target"] == "wallpaper.json" and b["summary"].startswith("壁纸"))
    ok, msg = backup_manager.restore_backup(target["path"])
    assert ok, msg
    assert config.load_wallpaper()["wallpaper_softness"] == 35
    assert len(backup_manager.list_backups()) > len(baks)  # 恢复前又留了一份
    print("[PASS] 备份列表与一键恢复")

    # 3. 日志统计与 CSV 导出
    logs = config.log_dir()
    logs.mkdir(parents=True, exist_ok=True)
    sample = logs / "ShiYang_2026-12-30.log"
    sample.write_text(
        "2026-12-30 10:00:00 [测试] ===== 开始运行（测试） =====\n"
        "2026-12-30 10:00:05 [测试] 第 1 次执行：[步骤1] 命中 @ (10,10)\n"
        "2026-12-30 10:00:06 [测试] 流程已完成：1/1 遍，执行 1 次，跳过 0 步，用时 00:06（不含暂停）\n"
        "2026-12-30 10:01:00 [测试] ===== 开始试运行（测试） =====\n"
        "2026-12-30 10:01:02 [测试] 错误：模板图无法读取\n",
        encoding="utf-8",
    )
    stats = log_stats.collect_stats()
    day = next(s for s in stats if s.date == "2026-12-30")
    assert day.runs == 1 and day.dry_runs == 1 and day.completed == 1
    assert day.executions == 1 and day.seconds == 6 and day.errors == 1
    csv_path = TMP / "stats.csv"
    log_stats.export_csv(stats, csv_path)
    assert "成功率" in csv_path.read_text(encoding="utf-8-sig")
    assert hasattr(mw.settings_page, "open_log_stats")
    print("[PASS] 日志统计与 CSV 导出")

    # 4. 识别图尺寸记录与漂移检测
    tpl = TMP / "a.png"
    tpl.write_bytes(b"dummy")
    template_meta.record_template_size(tpl, (1920, 1080))
    # 以绝对路径作为 key（不在 templates_root 下）也能取回
    assert template_meta.get_template_size(tpl) == (1920, 1080)
    # 用函数覆盖 templates_root 以验证正常路径
    test_tpl = config.profile_template_dir("测试副本") / "a.png"
    test_tpl.write_bytes(b"dummy")
    template_meta.record_template_size(test_tpl, (1280, 720))
    rules = [{"name": "步骤1", "enabled": True, "templates": ["a.png"]}]
    assert template_meta.detect_drift("测试副本", (1920, 1080), rules) == [("步骤1", (1280, 720))]
    assert template_meta.detect_drift("测试副本", (1280, 720), rules) == []
    test_tpl.unlink(missing_ok=True)
    assert hasattr(mw.settings_page, "open_template_manager")
    print("[PASS] 识别图采集尺寸记录与漂移检测")

    # 5. 瘦身工具
    fake = TMP / "fake_dist"
    (fake / "cv2").mkdir(parents=True)
    (fake / "PyQt6" / "Qt6" / "translations").mkdir(parents=True)
    (fake / "cv2" / "opencv_videoio_ffmpeg510_64.dll").write_bytes(b"0" * 100)
    (fake / "PyQt6" / "Qt6" / "translations" / "qt_en.qm").write_bytes(b"1" * 50)
    (fake / "cv2" / "cv2.pyd").write_bytes(b"keep")
    n, freed = slim_dist.slim(fake)
    assert n == 2 and freed == 150 and (fake / "cv2" / "cv2.pyd").is_file()
    print("[PASS] 打包瘦身工具")

    # 6. 设置页新控件
    assert hasattr(mw.settings_page, "list_backups")
    assert hasattr(mw.settings_page, "btn_restore_bak")
    assert hasattr(mw, "restart_application")
    assert mw.pages and hasattr(next(iter(mw.pages.values())), "lbl_size_drift")
    print("[PASS] 备份与尺寸提醒 UI 控件")
finally:
    mw.close()
    shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
