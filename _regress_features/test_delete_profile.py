"""副本彻底删除、复制源同步与历史残留清理回归测试（全隔离临时目录）"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="shiyang_delete_"))
os.environ["APPDATA"] = str(TMP / "appdata")

from PyQt6.QtWidgets import QApplication  # noqa: E402
from app import config  # noqa: E402
from app.ui import MainWindow  # noqa: E402
from _seed_fixture import SEED_PROFILE_NAMES  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT

app = QApplication.instance() or QApplication([])


class TestDeleteProfile(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(APP_ROOT, ignore_errors=True)
        APP_ROOT.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(TMP / "appdata", ignore_errors=True)
        (TMP / "appdata").mkdir(parents=True, exist_ok=True)
        # 生成内置 profiles.json，提供含默认分组与脚本的基础数据
        (APP_ROOT / "profiles.json").write_text(
            json.dumps({
                "profiles": {n: config.new_profile() for n in SEED_PROFILE_NAMES},
                "nav": {
                    "groups": ["日常"],
                    "children": {"日常": list(SEED_PROFILE_NAMES)},
                    "expanded": {},
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )

    def tearDown(self):
        pass

    def _make_window(self):
        return MainWindow()

    def test_delete_not_revived_and_clone_name_reusable(self):
        w = self._make_window()
        self.assertIn("示例2", w.profiles)
        tpl = config.profile_template_dir("示例2")
        (tpl / "a.png").write_bytes(b"fake-image")
        self.assertTrue(w.delete_profile("示例2", confirm=False, remove_templates=True))
        self.assertNotIn("示例2", w.profiles)
        self.assertNotIn("示例2", config.load_profiles())
        self.assertNotIn("示例2", config.load_profiles())  # 多次加载也不复活
        self.assertFalse(tpl.exists())
        self.assertNotIn("示例2", w.nav_buttons)
        rows = [btn.text() for btn in w.nav_buttons.values()]
        self.assertFalse(any(r.startswith("示例2") for r in rows))
        # 删除后可重新以同名从示例1复制
        self.assertTrue(w.clone_profile("示例1", "示例2", "日常"))
        self.assertIn("示例2", w.profiles)
        w.close()

    def test_delete_keep_templates(self):
        w = self._make_window()
        tpl = config.profile_template_dir("示例2")
        (tpl / "keep.png").write_bytes(b"keep")
        self.assertTrue(w.delete_profile("示例2", confirm=False, remove_templates=False))
        self.assertTrue((tpl / "keep.png").is_file())
        w.close()

    def test_cleanup_hidden_legacy_profiles(self):
        w = self._make_window()
        # 模拟旧版：仅从导航移出，配置仍在
        hidden = ["示例2", "示例3", "示例5"]
        for name in hidden:
            if name in w.nav["children"]["日常"]:
                w.nav["children"]["日常"].remove(name)
        config.save_nav(w.nav)
        w._rebuild_nav()
        for name in hidden:
            self.assertIn(name, w.profiles)
            self.assertNotIn(name, w.nav_buttons)  # 清理前确实未显示在侧栏
        # 模拟用户点击确认对话框中的「全部删除」
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox
        with patch.object(QMessageBox, "exec", return_value=None), \
             patch.object(QMessageBox, "clickedButton", lambda self: self.buttons()[0]):
            removed = w.remove_hidden_profiles()
        self.assertEqual(removed, len(hidden))
        for name in hidden:
            self.assertNotIn(name, w.profiles)
            self.assertNotIn(name, config.load_profiles())
        w.close()

    def test_delete_top_level_and_keep_at_least_one(self):
        w = self._make_window()
        self.assertIn("示例5", w.nav_buttons)
        self.assertTrue(w.delete_profile("示例5", confirm=False, remove_templates=True))
        self.assertNotIn("示例5", w.nav_buttons)
        self.assertNotIn("示例5", w.profiles)
        for name in list(w.profiles):
            if name == "示例1":
                continue
            self.assertTrue(w.delete_profile(name, confirm=False, remove_templates=False))
        self.assertEqual(list(w.profiles), ["示例1"])
        # 2.0.17：允许删除最后一个脚本，回到 0 脚本空态（与首启空态一致）
        self.assertTrue(w.delete_profile("示例1", confirm=False, remove_templates=False))
        self.assertEqual(list(w.profiles), [])
        self.assertNotIn("示例1", w.pages)
        self.assertNotIn("示例1", w.nav_buttons)
        w.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
