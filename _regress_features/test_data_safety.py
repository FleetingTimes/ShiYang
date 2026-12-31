"""配置增量写盘与识别图无损迁移回归（全隔离临时目录）"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="shiyang_datasafety_"))
os.environ["APPDATA"] = str(TMP / "appdata")

from PyQt6.QtWidgets import QApplication  # noqa: E402
from app import config  # noqa: E402
from app.ui import MainWindow  # noqa: E402

APP_ROOT = TMP / "app_root"
config.app_dir = lambda: APP_ROOT

app = QApplication.instance() or QApplication([])


class TestDataSafety(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(APP_ROOT, ignore_errors=True)
        APP_ROOT.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(TMP / "appdata", ignore_errors=True)
        (TMP / "appdata").mkdir(parents=True, exist_ok=True)
        (APP_ROOT / "profiles.json").write_text(
            json.dumps({
                "profiles": {n: config.new_profile() for n in config.DEFAULT_SCRIPT_NAMES},
                "nav": {
                    "groups": ["日常"],
                    "children": {"日常": list(config.DEFAULT_SCRIPT_NAMES)},
                    "expanded": {},
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_incremental_save_does_not_clobber_other_profiles(self):
        w = MainWindow()
        disk = config.load_profiles()
        disk["示例2"]["interval_ms"] = 999
        config.save_profiles_merged({"示例2": disk["示例2"]})
        self.assertNotEqual(w.profiles["示例2"]["interval_ms"], 999)
        w.save_profile("示例1", w.pages["示例1"].current_config())
        self.assertEqual(config.load_profiles()["示例2"]["interval_ms"], 999)
        w.close()

    def test_delete_profile_archives_templates(self):
        w = MainWindow()
        tpl = config.profile_template_dir("示例2")
        tpl.mkdir(parents=True, exist_ok=True)
        (tpl / "a.png").write_bytes(b"img")
        self.assertTrue(w.delete_profile("示例2", confirm=False, remove_templates=True))
        self.assertFalse(tpl.exists())
        archived = list((config.backup_dir() / "deleted_templates").rglob("a.png"))
        self.assertTrue(archived, "删除脚本前应归档识别图")
        self.assertEqual(archived[0].read_bytes(), b"img")
        w.close()

    def test_migrate_templates_from_program_dir_keeps_conflicts(self):
        from unittest.mock import patch
        legacy = config.legacy_templates_root() / "日常" / "示例1"
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / "x.png").write_bytes(b"new-content")
        target = Path(os.environ["APPDATA"]) / "ShiYang" / "templates" / "日常" / "示例1"
        target.mkdir(parents=True, exist_ok=True)
        (target / "x.png").write_bytes(b"old-content")
        with patch.object(config.sys, "frozen", True, create=True):
            moved = config.migrate_templates_to_user_dir()
            self.assertIn(str(Path("日常") / "示例1" / "x.png"), moved)
            self.assertEqual((target / "x.png").read_bytes(), b"old-content")
            self.assertEqual((target / "x_旧1.png").read_bytes(), b"new-content")
            self.assertEqual(config.migrate_templates_to_user_dir(), [])

    def test_reconcile_conflict_keeps_both_contents(self):
        w = MainWindow()
        orphan = config.templates_root() / config.UNGROUPED_GROUP / "临时"
        orphan.mkdir(parents=True, exist_ok=True)
        (orphan / "win.png").write_bytes(b"new")
        target = config.profile_template_dir("示例1")
        target.mkdir(parents=True, exist_ok=True)
        (target / "win.png").write_bytes(b"old")
        cfg = config.load_profiles()
        cfg["示例1"]["rules"][0]["templates"] = ["win.png"]
        config.save_profiles_merged({"示例1": cfg["示例1"]})
        config.reconcile_orphan_templates()
        self.assertEqual((target / "win.png").read_bytes(), b"old")
        self.assertEqual((target / "win_旧1.png").read_bytes(), b"new")
        w.close()

    def test_clone_copies_scattered_templates(self):
        w = MainWindow()
        scatter = config.templates_root() / config.UNGROUPED_GROUP / "示例1"
        scatter.mkdir(parents=True, exist_ok=True)
        (scatter / "scatter.png").write_bytes(b"scatter")
        self.assertTrue(w.clone_profile("示例1", "示例1副本", "日常"))
        self.assertEqual(
            (config.profile_template_dir("示例1副本") / "scatter.png").read_bytes(), b"scatter"
        )
        w.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
