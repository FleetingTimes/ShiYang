"""从文件选择识别图 / 动作目标图：复制进模板目录与同名冲突处理回归"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_import_"))
os.environ["APPDATA"] = str(TMP / "appdata")
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, ui, ui_common  # noqa: E402

APP_ROOT = TMP / "app_root"
SRC_DIR = TMP / "external_pics"
APP_ROOT.mkdir(parents=True, exist_ok=True)
SRC_DIR.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _seed_fixture import write_seed_profiles  # noqa: E402
write_seed_profiles(APP_ROOT / "profiles.json")  # 基础分组/脚本夹具

rng = np.random.default_rng(20261228)


def save_png(path: Path, tag: int):
    img = rng.integers(10 + tag, 200 + tag, (16, 16, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    buf.tofile(str(path))


def digest(path: Path) -> bytes:
    return path.read_bytes()


tpl_dir = config.profile_template_dir("测试副本")
tpl_dir.mkdir(parents=True, exist_ok=True)
SAME_DIR = TMP / "same_pics"
SAME_DIR.mkdir(parents=True, exist_ok=True)
save_png(tpl_dir / "a.png", 1)
import shutil  # noqa: E402
shutil.copyfile(tpl_dir / "a.png", SAME_DIR / "a.png")  # 同名同内容（字节一致）
save_png(SRC_DIR / "new.png", 3)
save_png(SRC_DIR / "act.png", 4)
save_png(SRC_DIR / "a.png", 9)        # 同名不同内容

selected: list[str] = []
choice = "new"
confirm_over = True
ui.QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: (list(selected), ""))
ui.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (selected[0] if selected else "", ""))
ui_common._ask_duplicate_action = lambda parent, name: choice
ui_common._confirm_overwrite = lambda parent, name: confirm_over

main = ui.MainWindow()
main.show()
assert main.add_profile("测试副本", "日常")
tpl_dir = config.profile_template_dir("测试副本")
page = main.pages["测试副本"]
main.select_page("测试副本")
page.set_edit_mode(True)
app.processEvents()

# --- 1. 图标按钮存在 ---
import_btns = [
    b for b in page.findChildren(type(page.btn_clear_action_template))
    if b.toolTip().startswith("从文件选择识别图")
]
assert len(import_btns) == 1, import_btns
assert not import_btns[0].icon().isNull()
choose_btns = [
    b for b in page.findChildren(type(page.btn_clear_action_template))
    if b.toolTip().startswith("从任意文件夹选择动作目标图片")
]
assert len(choose_btns) == 1 and not choose_btns[0].icon().isNull()
print("[PASS] 识别图行新增文件夹图标按钮，动作目标图「选图」带图标")

# --- 2. 新增图（不冲突）：复制进副本目录并加入当前规则 ---
selected = [str(SRC_DIR / "new.png")]
page.import_templates_from_files()
assert (tpl_dir / "new.png").is_file()
assert "new.png" in page.template_names
assert "new.png" in page.rules[page._current_index]["templates"]
print("[PASS] 外部图片复制进副本目录并加入当前步骤")

# --- 3. 同名同内容：直接复用，不覆盖 ---
before = digest(tpl_dir / "a.png")
selected = [str(SAME_DIR / "a.png")]
page.import_templates_from_files()
assert digest(tpl_dir / "a.png") == before
assert any("已直接复用" in line for line in page.log_view.toPlainText().splitlines())
print("[PASS] 同名同内容复用已有图，不重复写入")

# --- 4. 同名不同内容：另存为新图 ---
selected = [str(SRC_DIR / "a.png")]
choice = "new"
page.import_templates_from_files()
assert (tpl_dir / "a_2.png").is_file()
assert digest(tpl_dir / "a.png") == before
assert digest(tpl_dir / "a_2.png") == digest(SRC_DIR / "a.png")
assert "a_2.png" in page.template_names
print("[PASS] 同名不同内容默认另存为 a_2.png，原图与设置不受影响")

# --- 5. 同名不同内容：覆盖原图 / 取消 ---
choice = "overwrite"
confirm_over = False
selected = [str(SRC_DIR / "a.png")]
page.import_templates_from_files()
assert digest(tpl_dir / "a.png") == before

confirm_over = True
page.import_templates_from_files()
assert digest(tpl_dir / "a.png") == digest(SRC_DIR / "a.png")

choice = "cancel"
count_before = len(page.template_names)
page.import_templates_from_files()
assert len(page.template_names) == count_before
print("[PASS] 覆盖需二次确认；取消不改动")

# --- 6. 动作目标图「选图」也支持从任意文件夹复制 ---
page.combo_action.setCurrentIndex(page.combo_action.findData("click_image"))
selected = [str(SRC_DIR / "act.png")]
page.choose_action_template()
assert (tpl_dir / "act.png").is_file()
assert page.action_template_name == "act.png"
assert page.rules[page._current_index]["action"]["action_template"] == "act.png"
print("[PASS] 动作目标图从文件选择并复制进模板目录")

# --- 7. 全局页同样支持 ---
gpage = main.global_detect_page
gpage.set_edit_mode(True)  # 全局页默认只读，确认编辑态下同样支持从文件选择
gdir = APP_ROOT / "assets" / "templates" / config.GLOBAL_TEMPLATE_DIR
gdir.mkdir(parents=True, exist_ok=True)
g_import_btns = [
    b for b in gpage.findChildren(type(page.btn_clear_action_template))
    if b.toolTip().startswith("从文件选择识别图")
]
assert len(g_import_btns) == 1 and not g_import_btns[0].icon().isNull()
selected = [str(SRC_DIR / "new.png")]
gpage.import_templates_from_files()
assert (gdir / "new.png").is_file()
assert "new.png" in gpage.template_names
selected = [str(SRC_DIR / "act.png")]
gpage.combo_action.setCurrentIndex(gpage.combo_action.findData("click_image"))
gpage.choose_action_template()
assert (gdir / "act.png").is_file()
assert gpage.action_template_name == "act.png"
print("[PASS] 全局页识别图与动作目标图均支持从文件选择")

print("ALL PASS")
