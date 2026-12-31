@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo [1/4] 检查旧版程序是否正在运行...
tasklist /FI "IMAGENAME eq ShiYang.exe" /NH | find /I "ShiYang.exe" >nul
if not errorlevel 1 (
  echo 检测到 ShiYang.exe 正在运行，会锁住旧文件导致构建失败。
  echo 请先关闭正在运行的程序，再重新运行本脚本。
  pause
  exit /b 1
)

echo [2/4] 从 app\version.py 生成 exe 版本资源...
python -c "from app.version import write_version_resource; write_version_resource('file_version.txt')"
if errorlevel 1 (
  echo 版本资源生成失败，请检查 app\version.py。
  pause
  exit /b 1
)

echo [3/4] 清理旧构建...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [4/4] 生成目录版（onedir）...
python -m PyInstaller -D -n ShiYang --clean --noconfirm --windowed ^
  --version-file "file_version.txt" ^
  --icon "assets\app_icon.ico" ^
  --add-data "assets;assets" ^
  --add-data "config.json;." ^
  --add-data "profiles.json;." ^
  --add-data "global.json;." ^
  main.py

if errorlevel 1 (
  echo 构建失败，请检查上方报错。
  pause
  exit /b 1
)

echo [补充] 同步默认配置（识别图已内置只读基线，用户图保存在 %%APPDATA%%\ShiYang\templates）...
copy /Y "config.json" "dist\ShiYang\config.json" >nul
copy /Y "profiles.json" "dist\ShiYang\profiles.json" >nul
copy /Y "global.json" "dist\ShiYang\global.json" >nul

echo [补充] 剔除未使用的 ffmpeg DLL 与 Qt 多语言翻译文件...
python -m app.slim_dist "dist\ShiYang"

if exist file_version.txt del /q file_version.txt

echo.
echo 构建完成：dist\ShiYang\ 整个文件夹即为便携目录版。
echo 各脚本识别图存放在 %%APPDATA%%\ShiYang\templates\分组名\脚本名\（更新程序不再影响图片），
echo 首次启动会自动无损并入旧便携目录 assets\templates 中的识别图。
pause
