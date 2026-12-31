; Inno Setup 6 安装包脚本：生成标准安装向导 + 桌面快捷方式 + 卸载入口
#define MyAppName "ShiYang"
; 版本唯一来源 app\version.py -> PyInstaller --version-file 写入 exe -> 此处读取 exe 文件版本
#define MyAppVersion GetFileVersion("dist\ShiYang\ShiYang.exe")
#define MyAppPublisher "LinAA"

[Setup]
AppId={{E06D7614-626A-4936-9E22-E585C03E887F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=output
OutputBaseFilename=ShiYang_Setup_{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
SetupIconFile=assets\app_icon.ico
UninstallDisplayIcon={app}\ShiYang.exe

[Languages]
; 简体中文语言文件随仓库携带（来自 Inno Setup 官方 Unofficial 翻译），不依赖本机安装 Languages 目录
Name: "chinese"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标:"

[Files]
; 直接递归打包 PyInstaller 目录版的全部内容（含 assets 与 DLL，避免资源丢失）
Source: "dist\ShiYang\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\ShiYang.exe"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\ShiYang.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ShiYang.exe"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent
