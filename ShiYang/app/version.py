"""ShiYang 唯一版本源。

主窗口标题栏、Windows exe 文件版本资源、Inno Setup 安装包版本均由此派生。
发布新版本时只需要修改 APP_VERSION 一处。
"""
from pathlib import Path

APP_NAME = "ShiYang"
APP_VERSION = "2.0.27"
APP_AUTHOR = "LinAA"
APP_BUILD_DATE = "2027-01-01"
APP_PUBLISHER = APP_AUTHOR
APP_DESCRIPTION = "ShiYang 免安装便携版 · 本地图像识别自动化工具"
APP_INTRO = (
    "本地离线运行的图像识别自动化工具。显式绑定游戏窗口后，按步骤对指定区域截图与模板匹配，"
    "执行点击、按键及跨脚本调用；支持多图组合条件、参数方案与全局检测，识别图与规则全部保存在本机。"
)
APP_ENVIRONMENT = "Windows 10/11 x64 · 建议以管理员身份运行 · 本机离线，无需联网"
APP_DISCLAIMER = (
    "免责声明：仅供个人学习与辅助使用；自动化操作可能违反游戏规则或带来账号风险，请自行评估并承担全部责任。"
)


def window_title() -> str:
    """主窗口标题栏文本（含版本号）。"""
    return f"{APP_NAME} {APP_VERSION}"


def version_tuple() -> tuple[int, int, int]:
    """将 APP_VERSION 解析为 (major, minor, patch)。"""
    parts = [int(x) for x in APP_VERSION.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def version_resource_text() -> str:
    """生成 PyInstaller --version-file 所需的 VSVersionInfo 文本。"""
    major, minor, patch = version_tuple()
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({major}, {minor}, {patch}, 0),
    prodvers=({major}, {minor}, {patch}, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404b0',
        [StringStruct('CompanyName', '{APP_PUBLISHER}'),
         StringStruct('FileDescription', '{APP_DESCRIPTION}'),
         StringStruct('FileVersion', '{APP_VERSION}'),
         StringStruct('InternalName', '{APP_NAME}'),
         StringStruct('LegalCopyright', 'Copyright (C) {APP_PUBLISHER}'),
         StringStruct('OriginalFilename', '{APP_NAME}.exe'),
         StringStruct('ProductName', '{APP_NAME}'),
         StringStruct('ProductVersion', '{APP_VERSION}')])
    ]),
    VarFileInfo([VarStruct('Translation', [0x804, 1200])])
  ]
)
"""


def write_version_resource(path) -> Path:
    """把版本资源写到指定文本文件，供 PyInstaller 嵌入 exe。"""
    target = Path(path)
    target.write_text(version_resource_text(), encoding="utf-8")
    return target
