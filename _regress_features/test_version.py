"""统一版本源：标题栏、exe 版本资源、安装脚本与便携版成品一致性"""
import ctypes
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_version_"))
os.environ["APPDATA"] = str(TMP / "appdata")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

import PyInstaller.utils.win32.versioninfo as vi  # noqa: E402
from app import ui, version  # noqa: E402

# --- 1. 唯一版本源与标题栏 ---
assert re.fullmatch(r"\d+\.\d+\.\d+", version.APP_VERSION), version.APP_VERSION
assert version.window_title() == f"{version.APP_NAME} {version.APP_VERSION}"
assert ui.APP_TITLE == version.window_title()
assert version.APP_VERSION == "2.0.27", version.APP_VERSION
assert version.APP_AUTHOR == "LinAA" and version.APP_PUBLISHER == version.APP_AUTHOR
assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", version.APP_BUILD_DATE), version.APP_BUILD_DATE
assert all(getattr(version, k) for k in ("APP_INTRO", "APP_ENVIRONMENT", "APP_DISCLAIMER"))

win = ui.MainWindow()
assert win.windowTitle() == version.window_title(), win.windowTitle()
win.update_window_title()
assert version.APP_VERSION in win.windowTitle()
win.close()

# --- 2. PyInstaller 版本资源可解析并含版本号 ---
res = version.write_version_resource(TMP / "file_version.txt")
ns = {n: getattr(vi, n) for n in dir(vi) if n[0].isupper()}
obj = eval(res.read_text(encoding="utf-8"), ns)
raw = obj.toRaw()
assert version.APP_VERSION.encode("utf-16-le") in raw
assert version.APP_NAME.encode("utf-16-le") in raw

# --- 3. 打包配置同步：不再硬编码版本 ---
iss = (ROOT / "installer.iss").read_text(encoding="utf-8")
assert "#define MyAppVersion GetFileVersion(" in iss
assert not re.search(r'#define MyAppVersion\s+"', iss)
assert '#define MyAppPublisher "LinAA"' in iss
assert "SetupIconFile=assets\\app_icon.ico" in iss
bat = (ROOT / "build_portable.bat").read_text(encoding="utf-8")
assert "from app.version import write_version_resource" in bat
assert "--version-file" in bat
spec = (ROOT / "ShiYang.spec").read_text(encoding="utf-8")
assert "version='file_version.txt'" in spec or 'version="file_version.txt"' in spec
assert re.search(r"version\s*=\s*['\"]\d+\.\d+\.\d+", spec) is None

# --- 4. 便携版 exe 文件属性版本（成品存在时） ---
exe = ROOT / "dist" / "ShiYang" / "ShiYang.exe"
if exe.is_file() and os.name == "nt":
    ver = ctypes.windll.version
    size = ver.GetFileVersionInfoSizeW(str(exe), None)
    assert size > 0, "exe 缺少版本资源"
    buf = ctypes.create_string_buffer(size)
    assert ver.GetFileVersionInfoW(str(exe), 0, size, ctypes.c_void_p(ctypes.addressof(buf)))
    rva, length = ctypes.c_void_p(), ctypes.c_uint()
    assert ver.VerQueryValueW(
        ctypes.c_void_p(ctypes.addressof(buf)),
        r"\StringFileInfo\080404b0\FileVersion",
        ctypes.byref(rva), ctypes.byref(length),
    )
    file_version = ctypes.wstring_at(rva.value)
    assert file_version == version.APP_VERSION, f"exe 版本 {file_version} != {version.APP_VERSION}"
    assert ver.VerQueryValueW(
        ctypes.c_void_p(ctypes.addressof(buf)),
        r"\StringFileInfo\080404b0\CompanyName",
        ctypes.byref(rva), ctypes.byref(length),
    )
    assert ctypes.wstring_at(rva.value) == version.APP_AUTHOR

print(f"ALL PASS (APP_VERSION={version.APP_VERSION}, title={version.window_title()})")
