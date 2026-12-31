"""成品便携版冒烟：启动 exe、确认主窗口出现且无崩溃，然后关闭"""
import ctypes
import os
import subprocess
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

EXE = Path(__file__).resolve().parent.parent / "ShiYang" / "dist" / "ShiYang" / "ShiYang.exe"
TMP = Path(tempfile.mkdtemp(prefix="shiyang_smoke_"))
env = dict(os.environ, APPDATA=str(TMP / "appdata"))

user32 = ctypes.windll.user32
CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def list_titles():
    titles = []

    def cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                titles.append(buf.value)
        return True

    user32.EnumWindows(CB(cb), 0)
    return titles


p = subprocess.Popen([str(EXE)], env=env, cwd=str(EXE.parent))
try:
    found = None
    deadline = time.time() + 25
    while time.time() < deadline:
        if p.poll() is not None:
            raise RuntimeError(f"exe 提前退出，返回码 {p.returncode}")
        titles = list_titles()
        for t in titles:
            if "ShiYang" in t:
                found = t
                break
        if found:
            break
        time.sleep(0.4)
    assert found, f"未看到 ShiYang 窗口，当前可见标题：{list_titles()}"
    print(f"[PASS] 成品启动成功，窗口标题：{found}")
    time.sleep(1.0)
    assert p.poll() is None, "窗口出现后进程崩溃"
    print("[PASS] 进程稳定运行")
finally:
    subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
