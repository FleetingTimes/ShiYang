"""2.0.11 回归：识别图动作目标图引用/重命名同步、备份去重节流里程碑、
高风险标签快照、单脚本粒度回滚。
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v211_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import backup_manager, config, script_version, template_manager  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

try:
    # 1. 动作目标图纳入引用统计，默认不清理
    prof = config.new_profile()
    prof["rules"] = [config.new_rule("步骤1")]
    prof["rules"][0]["templates"] = ["start.png"]
    prof["rules"][0]["action"]["type"] = "click_image"
    prof["rules"][0]["action"]["action_template"] = "点击_boss.png"
    prof["variants"] = {"方案B": config.new_profile()}
    prof["variants"]["方案B"]["rules"] = [config.new_rule("步骤1")]
    prof["variants"]["方案B"]["rules"][0]["action"]["type"] = "click_image"
    prof["variants"]["方案B"]["rules"][0]["action"]["action_template"] = "点击_小宝箱.png"
    config.save_profiles({"探索": prof})

    roles = config.collect_template_roles(config.load_profiles())
    assert roles["探索"]["detect"] == {"start.png"}, roles
    assert roles["探索"]["action"] == {"点击_boss.png", "点击_小宝箱.png"}, roles
    refs = config.collect_referenced_templates(config.load_profiles())
    assert refs["探索"] == {"start.png", "点击_boss.png", "点击_小宝箱.png"}

    tpl_dir = config.profile_template_dir("探索")
    tpl_dir.mkdir(parents=True, exist_ok=True)
    for name in ("start.png", "点击_boss.png", "点击_小宝箱.png", "junk.png"):
        (tpl_dir / name).write_bytes(b"png")
    unused = config.find_unused_template_images()
    assert [p.name for p in unused] == ["junk.png"], unused
    action_only = config.find_action_only_templates()
    assert {p.name for p in action_only} == {"点击_boss.png", "点击_小宝箱.png"}, action_only
    assert config.cleanup_unused_templates() == 1
    assert not (tpl_dir / "junk.png").exists()
    assert (tpl_dir / "点击_boss.png").is_file()
    assert (tpl_dir / "点击_小宝箱.png").is_file()
    assert list((config.backup_dir() / "deleted_templates").glob("*_清理清单.txt"))
    print("[PASS] 动作目标图纳入引用，默认排除清理并归档")

    # 2. 识别图管理状态细分与重命名同步（含方案与全局检测）
    mw = MainWindow()
    dlg = template_manager.TemplateManagerDialog(mw)
    dlg.list_scripts.setCurrentItem(
        dlg.list_scripts.findItems("探索", Qt.MatchFlag.MatchExactly)[0]
    )
    states = {
        dlg.table.item(r, 1).text(): dlg.table.item(r, 2).text()
        for r in range(dlg.table.rowCount())
    }
    assert states["点击_boss.png"].startswith("动作目标图"), states
    assert states["start.png"].startswith("识别图引用"), states
    assert dlg._sync_references("点击_boss.png", "点击_boss_新.png") == 1
    assert dlg._sync_global_references("点击_boss.png", "点击_boss_新.png") is False
    updated = config.load_profiles()["探索"]
    assert updated["rules"][0]["action"]["action_template"] == "点击_boss_新.png"
    assert updated["variants"]["方案B"]["rules"][0]["action"]["action_template"] == "点击_小宝箱.png"
    assert dlg._sync_references("点击_小宝箱.png", None) == 1
    assert config.load_profiles()["探索"]["variants"]["方案B"]["rules"][0]["action"]["action_template"] == ""
    dlg.close()
    print("[PASS] 识别图状态细分与动作目标图重命名/删除引用同步")

    # 3. 备份哈希去重 + 60 秒节流 + 每日里程碑 + 差异摘要
    shutil.rmtree(config.backup_dir(), ignore_errors=True)
    config.save_wallpaper({"wallpaper_softness": 30})
    config.save_wallpaper({"wallpaper_softness": 40})
    baks = list(config.backup_dir().glob("wallpaper.*.bak"))
    assert len(baks) == 1, baks  # 当日首变里程碑
    meta = config._load_backup_meta()
    assert meta[baks[0].name]["kind"] == "milestone", meta
    # A->B->A 哈希去重：写回 30 的内容应与已有快照一致，不新建
    config.save_wallpaper({"wallpaper_softness": 30})
    assert len(list(config.backup_dir().glob("wallpaper.*.bak"))) == 1
    # 60 秒节流：窗口内内容不同也不新建
    config.save_wallpaper({"wallpaper_softness": 55})
    assert len(list(config.backup_dir().glob("wallpaper.*.bak"))) == 1
    # 模拟跨天：昨天的备份不阻止今天的里程碑
    yesterday = time.time() - 86400
    for bak in config.backup_dir().glob("wallpaper.*.bak"):
        os.utime(bak, (yesterday, yesterday))
    config.save_wallpaper({"wallpaper_softness": 66})
    assert len(list(config.backup_dir().glob("wallpaper.*.bak"))) == 2
    items = backup_manager.list_backups()
    assert any(i["kind"] == "milestone" and "柔和度" in i["diff"] for i in items), items
    assert any(i["kind_label"] == "每日基线" for i in items)
    print("[PASS] 哈希去重、60 秒节流、每日里程碑与差异摘要")

    # 4. 高风险操作强制带标签快照 + 单脚本版本
    p_a, p_b = config.new_profile(), config.new_profile()
    p_a["rules"][0]["name"] = "甲脚本步骤"
    p_b["rules"][0]["name"] = "乙脚本步骤"
    config.save_profiles({"甲": p_a, "乙": p_b})
    shutil.rmtree(config.backup_dir(), ignore_errors=True)
    with config.backup_context("删除脚本「甲」", high_risk=True):
        config.create_high_risk_snapshot("删除脚本「甲」前", script_names=("甲",))
        config.save_profiles_merged({}, deletes=("甲",))
    baks = list(config.backup_dir().glob("profiles.*.bak"))
    assert len(baks) == 1, baks
    meta = config._load_backup_meta()
    assert meta[baks[0].name]["kind"] == "high_risk"
    assert "删除脚本" in meta[baks[0].name]["label"]
    assert json.loads(baks[0].read_text(encoding="utf-8"))["profiles"]["甲"]["rules"][0]["name"] == "甲脚本步骤"
    print("[PASS] 高风险操作仅留一份带标签快照")

    # 5. 单脚本粒度回滚：不影响乙脚本、导航与识别图
    assert "甲" in config.script_version_names()
    versions = config.list_script_versions("甲")
    assert versions and versions[0]["label"] == "删除脚本「甲」前"
    keep_dir = config.profile_template_dir("乙")
    keep_dir.mkdir(parents=True, exist_ok=True)
    (keep_dir / "keep.png").write_bytes(b"png")
    nav = config.load_nav()
    ok, msg = config.restore_script_version("甲", versions[0]["path"])
    assert ok, msg
    profiles = config.load_profiles()
    assert set(profiles) == {"甲", "乙"}
    assert profiles["甲"]["rules"][0]["name"] == "甲脚本步骤"
    assert profiles["乙"]["rules"][0]["name"] == "乙脚本步骤"
    assert config.load_nav() == nav
    assert (keep_dir / "keep.png").is_file()
    assert hasattr(mw.settings_page, "btn_script_rollback")
    assert hasattr(script_version, "ScriptVersionDialog")
    print("[PASS] 单脚本粒度回滚不连累其他脚本与识别图")

    # 6. 恢复备份前强制留标签快照与脚本版本
    shutil.rmtree(config.backup_dir(), ignore_errors=True)
    config.save_wallpaper({"wallpaper_softness": 21})
    old = time.time() - config.BACKUP_THROTTLE_SEC - 5
    for bak_file in config.backup_dir().glob("wallpaper.*.bak"):
        os.utime(bak_file, (old, old))
    config.save_wallpaper({"wallpaper_softness": 88})
    bak = next(i for i in backup_manager.list_backups() if i["target"] == "wallpaper.json")
    ok, msg = backup_manager.restore_backup(bak["path"])
    assert ok, msg
    assert config.load_wallpaper()["wallpaper_softness"] == 21
    assert any("恢复备份前" in i["label"] for i in backup_manager.list_backups())
    print("[PASS] 恢复备份前自动留带标签快照")
finally:
    mw.close()
    shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
