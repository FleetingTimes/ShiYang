"""2.0.16 回归：首启空态（0 分组 / 0 脚本 / 0 全局规则）与取消内置分组「日常」。

1. 全新用户首次启动：没有任何脚本与分组，侧栏只有全局与设置，并显示空态引导；
2. 「日常」可作为普通分组自由改名、删除，改名后重启不复活；
3. 旧版残留的 daily/top 镜像字段读取时忽略，保存后自动清除且不生成内置「日常」；
4. 空态下导入配置包：按包内导航恢复分组；包内无导航时自动归档到「导入脚本」；
5. 全局检测允许保存 0 条规则并往返持久化。
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_v216_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

app = QApplication.instance() or QApplication([])
warns = []
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: warns.append(a))

from app import config, ui  # noqa: E402

APP_ROOT = TMP / "app_root"
APP_ROOT.mkdir(parents=True, exist_ok=True)
config.app_dir = lambda: APP_ROOT
# 模拟随包默认文件：空导航 + 空脚本 + 0 条全局规则
(APP_ROOT / "profiles.json").write_text(
    json.dumps({"nav": {"groups": [], "children": {}, "expanded": {}}, "profiles": {}}),
    encoding="utf-8",
)
(APP_ROOT / "global.json").write_text(
    json.dumps({"enabled": True, "cooldown_ms": 800, "rules": []}), encoding="utf-8"
)

# --- 1. 首启空态 ---
assert config.load_profiles() == {}, config.load_profiles()
nav = config.load_nav()
assert nav == {"groups": [], "children": {}, "expanded": {}}
assert config.load_global_detect()["rules"] == []

main = ui.MainWindow()
main.show()
assert main.pages == {} and main.group_widgets == {}
assert set(main.nav_buttons) == {"全局", "设置"}, list(main.nav_buttons)
empty_hints = [w for w in main.findChildren(QLabel) if w.property("role") == "empty"]
assert empty_hints and "还没有分组" in empty_hints[0].text(), [w.text() for w in empty_hints]
assert main.stacked.currentWidget() is main.wallpaper_page

# 空态下直接新增脚本/复制脚本：应提示先建分组而不是崩溃或建出幽灵分组
assert main.add_profile("无组脚本") is False and "无组脚本" not in main.profiles
assert main.clone_profile("无组脚本", "副本") is False
assert config.load_nav()["groups"] == []
main.add_group("我的分组")
assert main.group_widgets and not [w for w in main.findChildren(QLabel) if w.property("role") == "empty"]
assert main.add_profile("脚本甲", "我的分组")
assert config.nav_children(main.nav, "我的分组") == ["脚本甲"]
print("[PASS] 首启空态：0 分组 / 0 脚本 / 0 全局规则，侧栏仅全局与设置并显示引导")

# --- 2. 「日常」是普通分组：可改名、可删除、重启不复活 ---
assert main.add_group("日常")
assert main.add_profile("脚本乙", "日常")
assert main.rename_group("日常", "新分组名")
assert "日常" not in config.nav_groups(main.nav) and "新分组名" in config.nav_groups(main.nav)
assert config.nav_children(main.nav, "新分组名") == ["脚本乙"]
reloaded = config.load_nav()
assert reloaded["groups"] == ["我的分组", "新分组名"], reloaded["groups"]
assert "日常" not in reloaded["groups"]
assert "我的分组" in reloaded["groups"] and set(reloaded) == {"groups", "children", "expanded"}
assert config.nav_owner(reloaded, "脚本乙", prefer_child=True) == ("child", "新分组名")
# 非空分组仍不可删；移出脚本后空分组可删，且删除后不再复活
assert main.remove_group("新分组名") is False
assert main.remove_profile_from_group("脚本乙") or True
assert main.remove_group("新分组名") is True
assert config.nav_groups(config.load_nav()) == ["我的分组"]
# 直接操作配置层也放开改名/删除
nav2 = config.load_nav()
config.nav_add_group(nav2, "日常")
config.nav_rename_group(nav2, "日常", "改名后")
assert config.nav_groups(nav2)[-1] == "改名后" and "日常" not in config.nav_groups(nav2)
config.nav_remove_group(nav2, "改名后")
assert "改名后" not in config.nav_groups(nav2)
print("[PASS] 「日常」不再是内置分组：可改名/删除，重载不复活，非空保护仍在")

# --- 3. 旧镜像字段自动清理：读取忽略、保存不再写出 ---
user_dir = Path(os.environ["APPDATA"]) / config.APP_NAME
user_dir.mkdir(parents=True, exist_ok=True)
(user_dir / "profiles.json").write_text(json.dumps({
    "profiles": {"甲": config.new_profile(), "乙": config.new_profile()},
    "nav": {
        "groups": ["日常", "活动", "扩展"],
        "children": {"日常": ["甲", "乙"], "活动": [], "扩展": []},
        "expanded": {"日常": True},
        "daily": ["甲", "乙"], "top": ["活动", "扩展"], "daily_expanded": True,
    },
}, ensure_ascii=False), encoding="utf-8")
nav = config.load_nav()
assert nav["groups"] == ["日常", "活动", "扩展"], nav["groups"]
assert nav["children"]["日常"] == ["甲", "乙"]
assert nav["expanded"]["日常"] is True
assert set(nav) == {"groups", "children", "expanded"}
config.nav_rename_group(nav, "日常", "示例1日常")
config.save_nav(nav)
after = config.load_nav()
assert after["groups"] == ["示例1日常", "活动", "扩展"], after["groups"]
assert after["children"]["示例1日常"] == ["甲", "乙"]
assert "日常" not in after["groups"], "旧镜像字段不应再生成内置「日常」"
saved_nav = json.loads((user_dir / "profiles.json").read_text(encoding="utf-8"))["nav"]
assert set(saved_nav) == {"groups", "children", "expanded"}, saved_nav
assert not any(k in saved_nav for k in ("daily", "top", "daily_expanded"))
print("[PASS] 旧镜像字段读取时忽略、保存后清除，改名「日常」不复活")

# --- 4. 空态导入配置包：按包内导航建组并恢复脚本 ---
def wipe_user():
    shutil.rmtree(user_dir, ignore_errors=True)
    shutil.rmtree(APP_ROOT / "assets" / "templates", ignore_errors=True)

wipe_user()
# 构造带导航的配置包（分组 副本组 / 脚本 甲 + 一张识别图）
pkg = TMP / "bundle_nav.zip"
manifest = {
    "format": config.BUNDLE_FORMAT, "version": config.BUNDLE_VERSION,
    "profiles": ["甲"], "nav": {"groups": ["副本组"], "children": {"副本组": ["甲"]}},
    "global_detect": False,
}
with zipfile.ZipFile(pkg, "w") as zf:
    zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    zf.writestr("profiles.json", json.dumps({"profiles": {"甲": config.new_profile()}}, ensure_ascii=False))
    zf.writestr("templates/副本组/甲/pic.png", b"fake")
assert config.load_nav()["groups"] == []
res = config.import_config_bundle(pkg, import_global=False)
assert res["profiles"] == ["甲"]
nav_after = config.load_nav()
assert nav_after["groups"] == ["副本组"] and nav_after["children"]["副本组"] == ["甲"], nav_after
assert (config.profile_template_dir("甲", nav=nav_after) / "pic.png").read_bytes() == b"fake"

# 包内没有导航信息：空态导入也应让脚本可见（归入「导入脚本」）
wipe_user()
pkg2 = TMP / "bundle_nonav.zip"
with zipfile.ZipFile(pkg2, "w") as zf:
    zf.writestr("manifest.json", json.dumps({
        "format": config.BUNDLE_FORMAT, "version": config.BUNDLE_VERSION,
        "profiles": ["乙"], "nav": {"groups": [], "children": {}}, "global_detect": False,
    }, ensure_ascii=False))
    zf.writestr("profiles.json", json.dumps({"profiles": {"乙": config.new_profile()}}, ensure_ascii=False))
config.import_config_bundle(pkg2, import_global=False)
nav2 = config.load_nav()
assert nav2["groups"] == ["导入脚本"] and nav2["children"]["导入脚本"] == ["乙"], nav2
print("[PASS] 空态导入配置包：按包内导航恢复；无导航包自动归入「导入脚本」")

# --- 5. 全局检测允许 0 条规则并可持久化 ---
wipe_user()
empty_gd = config.load_global_detect()
assert empty_gd["rules"] == []
config.save_global_detect({"enabled": True, "cooldown_ms": 500, "rules": []})
roundtrip = config.load_global_detect()
assert roundtrip["rules"] == [] and roundtrip["cooldown_ms"] == 500, roundtrip
# 全局页在 0 条规则下可正常创建并新增规则
main.global_detect_page.load_config(roundtrip)
gp = main.global_detect_page
assert gp.rules == [] and gp._current_index == -1, (gp.rules, gp._current_index)
gp.set_edit_mode(True)  # 全局页默认只读，新增规则需先进入编辑态
gp.add_rule()
assert len(gp.rules) == 1
print("[PASS] 全局检测 0 条规则可保存/加载，页面可正常新增规则")

main.close()
shutil.rmtree(TMP, ignore_errors=True)
print("ALL PASS")
