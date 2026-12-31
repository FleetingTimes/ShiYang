"""真实 exe 端到端冒烟：隔离 APPDATA 启动打包版、核对窗口标题、首启空态与用户目录、正常关闭。"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ShiYang"
EXE = ROOT / "dist" / "ShiYang" / "ShiYang.exe"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_exe_smoke_"))
user32 = ctypes.windll.user32
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def windows_of_pid(pid: int) -> list[tuple[int, str]]:
    found = []

    def cb(hwnd, _lparam):
        wpid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return found


def main():
    assert EXE.is_file(), f"缺少成品 exe: {EXE}"
    env = dict(os.environ)
    env["APPDATA"] = str(TMP / "appdata")
    proc = subprocess.Popen([str(EXE)], env=env, cwd=str(EXE.parent))
    try:
        deadline = time.time() + 30
        hwnd = None
        title = ""
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"exe 启动后提前退出，退出码 {proc.returncode}")
            wins = windows_of_pid(proc.pid)
            if wins:
                hwnd, title = wins[0]
                break
            time.sleep(0.3)
        assert hwnd, "30 秒内未出现可见窗口"
        assert "ShiYang 2.0.25" in title, f"窗口标题版本异常: {title}"
        userdata = Path(env["APPDATA"]) / "ShiYang"
        for name in ("profiles.json", "migration_done.json"):
            assert (userdata / name).is_file(), f"首次启动未生成 {name}"
        # 2.0.16 首启空态：0 分组 / 0 脚本 / 0 识别图 / 0 全局规则
        fresh = json.loads((userdata / "profiles.json").read_text(encoding="utf-8"))
        assert fresh.get("profiles") == {}, f"首启不应预置脚本: {list(fresh.get('profiles', {}))}"
        assert fresh.get("nav", {}).get("groups") == [], f"首启不应预置分组: {fresh.get('nav')}"
        imgs = [p for p in (userdata / "templates").rglob("*")
                if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp")] \
            if (userdata / "templates").is_dir() else []
        assert not imgs, f"首启不应带入识别图: {imgs[:5]}"
        bundled_global = json.loads((EXE.parent / "global.json").read_text(encoding="utf-8"))
        assert bundled_global.get("rules") == [], f"随包全局规则应为空: {bundled_global}"
        assert (userdata / "wallpapers" / "default.jpg").is_file(), "首次启动未迁移默认壁纸"
        internal = EXE.parent / "_internal"
        assert not list(internal.rglob("opencv_videoio_ffmpeg*.dll")), "瘦身未生效：ffmpeg DLL 仍在"
        assert (internal / "assets" / "app_icon.ico").is_file(), "缺少「拾」图标资源"
        print(f"[PASS] 真实 exe 启动成功：{title}；用户目录初始化完整；瘦身生效")
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        try:
            code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.terminate()
            code = proc.wait(timeout=10)
            raise RuntimeError("exe 未响应 WM_CLOSE，已强制终止")
        assert code == 0, f"退出码异常: {code}"
        print("[PASS] 正常关闭，退出码 0")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
