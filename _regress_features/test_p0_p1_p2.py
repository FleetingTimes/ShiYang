"""P0 数据安全（原子写/备份/恢复/导入事务/nav 归属）+ P1 同名图去重 + P2 导航拆分"""
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_p0_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)

from app import config, nav_pane, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
from _legacy_fixture import write_legacy_profiles  # noqa: E402
write_legacy_profiles(APP_ROOT / "profiles.json")  # 旧版默认脚本/分组夹具
TEMPLATES = APP_ROOT / "assets" / "templates"


def reset_state():
    config.user_profiles_path().unlink(missing_ok=True)
    config.user_global_detect_path().unlink(missing_ok=True)
    shutil.rmtree(TEMPLATES, ignore_errors=True)
    shutil.rmtree(config.backup_dir(), ignore_errors=True)
    config.consume_recovery_notices()


# --- 1. P0-1：原子写 + 自动备份 + 损坏恢复 + 不复活 ---
reset_state()
p1 = config.new_profile()
p1["rules"][0]["name"] = "第一版"
config.save_profiles({"甲": p1})
snap1 = config.user_profiles_path().read_bytes()
p2 = config.new_profile()
p2["rules"][0]["name"] = "第二版"
config.save_profiles({"甲": p2})
snap2 = config.user_profiles_path().read_bytes()
baks = sorted(config.backup_dir().glob("profiles.*.bak"))
assert len(baks) == 1 and baks[0].read_bytes() == snap1, baks
config.save_profiles({"甲": p2})
assert len(list(config.backup_dir().glob("profiles.*.bak"))) == 1  # 内容未变不重复备份
p3 = config.new_profile()
p3["rules"][0]["name"] = "第三版"
config.save_profiles({"甲": p3})
# 60 秒节流：窗口内连续保存合并为一份，仅保留修改开始前的首份
assert len(list(config.backup_dir().glob("profiles.*.bak"))) == 1
# 模拟节流窗口已过，之后的新变更应正常留档（仍保留「第二版」作为可恢复快照）
config._atomic_write_bytes(config.user_profiles_path(), snap2)
old = time.time() - config.BACKUP_THROTTLE_SEC - 5
for bak in config.backup_dir().glob("profiles.*.bak"):
    os.utime(bak, (old, old))
config.save_profiles({"甲": p3})
assert len(list(config.backup_dir().glob("profiles.*.bak"))) == 2

config.user_profiles_path().write_text('{"profiles": { "甲":', encoding="utf-8")
recovered = config.load_profiles()
assert "甲" in recovered and recovered["甲"]["rules"][0]["name"] == "第二版"
notices = config.consume_recovery_notices()
assert any("自动从备份" in n for n in notices), notices
assert list(config.backup_dir().glob("profiles.*.corrupt"))
assert config.user_profiles_path().read_bytes().endswith(b"\n")

config.user_profiles_path().unlink()
assert "甲" not in config.load_profiles()  # 主动重置不从备份复活
assert config.consume_recovery_notices() == []
assert not list(config.user_dir().glob("*.tmp"))
assert not list(config.backup_dir().glob("*.tmp"))
print("[PASS] 原子写、自动备份、损坏恢复与主动重置不复活")


# --- 2. P0-3 导出导航归属 + P1-5 同名图哈希去重 ---
reset_state()
nav = {"groups": ["日常", "扩展本"], "children": {"日常": [], "扩展本": ["扩展A"]}, "expanded": {}}
cfg_a = config.new_profile()
cfg_a["rules"][0]["name"] = "步骤A"
config.save_profiles({"扩展A": cfg_a})
config.save_nav(nav)
primary = config.profile_template_dir("扩展A", nav=config.load_nav())
legacy = config.legacy_profile_template_dir("扩展A")
primary.mkdir(parents=True, exist_ok=True)
legacy.mkdir(parents=True, exist_ok=True)
(primary / "x.png").write_bytes(b"new-x")
(primary / "same.png").write_bytes(b"same")
(legacy / "x.png").write_bytes(b"old-x")
(legacy / "same.png").write_bytes(b"same")

bundle = TMP / "nav_bundle.zip"
manifest = config.export_config_bundle(bundle, ["扩展A"], include_global=False)
assert manifest["nav"] == {"groups": ["扩展本"], "children": {"扩展本": ["扩展A"]}}, manifest["nav"]
with zipfile.ZipFile(bundle) as zf:
    names = set(zf.namelist())
    base = "templates/扩展本/扩展A"
    assert {f"{base}/x.png", f"{base}/x_legacy.png", f"{base}/same.png"} <= names, names
    assert not any(n.endswith("same_legacy.png") for n in names)
    assert zf.read(f"{base}/x.png") == b"new-x"
    assert zf.read(f"{base}/x_legacy.png") == b"old-x"
print("[PASS] 导出包带导航归属，同名不同内容识别图按哈希保留别名")


# --- 3. P0-3：换机导入按包内分组恢复导航与识别图 ---
reset_state()
assert "扩展本" not in config.nav_groups(config.load_nav())
res = config.import_config_bundle(bundle)
assert res["profiles"] == ["扩展A"] and res["templates"] == 3, res
nav2 = config.load_nav()
assert "扩展本" in config.nav_groups(nav2) and nav2["children"]["扩展本"] == ["扩展A"]
folder = config.profile_template_dir("扩展A", nav=nav2)
assert (folder / "x.png").read_bytes() == b"new-x"
assert (folder / "x_legacy.png").read_bytes() == b"old-x"
print("[PASS] 导入按包内导航恢复分组归属与识别图")


# --- 4. P0-2：同名冲突导入同步重写 run_profile 引用 ---
reset_state()
cfg_a = config.new_profile()
cfg_a["rules"][0]["action"] = {
    "type": "run_profile", "run_profile": "B", "run_variant": "默认方案"
}
cfg_b = config.new_profile()
config.save_profiles({"A": cfg_a, "B": cfg_b})
nav3 = config.load_nav()
if "日常" not in config.nav_groups(nav3):
    config.nav_add_group(nav3, "日常")  # 首启为空态，先建分组再放置脚本
config.nav_place(nav3, "A", "日常")
config.nav_place(nav3, "B", "日常")
config.save_nav(nav3)
for n, fn, content in (("A", "a.png", b"A1"), ("B", "b.png", b"B1")):
    d = config.profile_template_dir(n)
    (d / fn).write_bytes(content)
bundle2 = TMP / "pair.zip"
config.export_config_bundle(bundle2, ["A", "B"], include_global=False)
res2 = config.import_config_bundle(bundle2, rename_conflicts=True)
assert set(res2["profiles"]) == {"A 副本", "B 副本"}, res2["profiles"]
assert res2["refs_remapped"] >= 1, res2
profiles2 = config.load_profiles()
top_actions = [r["action"] for r in profiles2["A 副本"]["rules"]
               if isinstance(r.get("action"), dict)]
variant_actions = [r["action"] for v in profiles2["A 副本"].get("variants", {}).values()
                   for r in v.get("rules", []) if isinstance(r.get("action"), dict)]
assert any(a.get("run_profile") == "B 副本" for a in top_actions), top_actions
assert any(a.get("run_profile") == "B 副本" for a in variant_actions), variant_actions
assert (config.profile_template_dir("A 副本") / "a.png").read_bytes() == b"A1"
print("[PASS] 冲突改名导入同步重写 run_profile 引用与识别图")


# --- 5. P0-2：写盘失败事务回滚 ---
reset_state()
cfg_c = config.new_profile()
config.save_profiles({"已有": config.new_profile()})
(config.profile_template_dir("已有") / "keep.png").write_bytes(b"KEEP")
bundle3 = TMP / "new_c.zip"
src_cfg = config.load_profiles()
src_cfg["C"] = cfg_c
config.save_profiles(src_cfg)
(config.profile_template_dir("C") / "c.png").write_bytes(b"CCC")
config.export_config_bundle(bundle3, ["C"], include_global=False)
config.save_profiles({"已有": config.new_profile()})
shutil.rmtree(config.profile_template_dir("C"), ignore_errors=True)
before_bytes = config.user_profiles_path().read_bytes()

orig_write = config._atomic_write_bytes
def flaky(path, data):
    if Path(path).name == "c.png":
        raise OSError("模拟磁盘写入失败")
    return orig_write(path, data)
config._atomic_write_bytes = flaky
try:
    config.import_config_bundle(bundle3)
except ValueError as e:
    assert "已回滚" in str(e), e
else:
    raise AssertionError("未触发预期回滚")
finally:
    config._atomic_write_bytes = orig_write
assert "C" not in config.load_profiles()
assert not (config.profile_template_dir("C") / "c.png").exists()
assert config.user_profiles_path().read_bytes() == before_bytes
print("[PASS] 导入中途写盘失败完整回滚")


# --- 6. P2-10：侧栏导航控制器拆分 ---
import ast
import builtins
tree = ast.parse((ROOT / "app" / "nav_pane.py").read_text(encoding="utf-8"))
defined = set(dir(builtins))
for node in ast.walk(tree):
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            defined.add(alias.asname or alias.name.split(".")[0])
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        defined.add(node.name)
    elif isinstance(node, ast.arg):
        defined.add(node.arg)
    elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        defined.add(node.id)
    elif isinstance(node, ast.ExceptHandler) and node.name:
        defined.add(node.name)
used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
assert not (used - defined), f"nav_pane.py 存在未定义名字: {sorted(used - defined)}"
assert issubclass(ui.MainWindow, nav_pane.NavPaneMixin)
assert ui._NavItemButton is nav_pane._NavItemButton
assert ui.NAV_MIME == nav_pane.NAV_MIME
main = ui.MainWindow()
main.show()
assert isinstance(main.group_widgets["日常"][0], nav_pane._NavItemButton)
assert callable(main._rebuild_nav) and callable(main.import_bundle_to_group)
main.close()
print("[PASS] NavPaneMixin 拆分后行为与测试接口一致")

print("ALL PASS")
