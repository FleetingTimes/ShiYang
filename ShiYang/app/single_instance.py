"""单实例文件锁：防止同时运行两份程序导致旧内存互相覆盖配置。

重启程序时由界面主动调用 release()，先释放锁再拉起新进程，
避免新旧进程交替期间新实例误弹「ShiYang 已在运行」。
"""
import ctypes
import os
from pathlib import Path

_lock_handle = None


def acquire() -> bool:
    """获取单实例锁；已被占用时提示并返回 False。"""
    global _lock_handle
    if _lock_handle is not None:
        return False  # 本进程已持有锁（无需再弹「已在运行」窗口）
    try:
        import msvcrt
    except ImportError:
        return True
    try:
        folder = Path(os.environ.get("APPDATA", str(Path.home()))) / "ShiYang"
        folder.mkdir(parents=True, exist_ok=True)
        handle = open(folder / ".instance.lock", "a+b")
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        _lock_handle = handle
        return True
    except OSError:
        try:
            ctypes.windll.user32.MessageBoxW(
                0, "ShiYang 已在运行，请先关闭已有窗口再启动。", "ShiYang", 0x10
            )
        except Exception:
            pass
        return False


def release():
    """主动释放锁（仅用于重启流程；正常退出时操作系统也会回收）。"""
    global _lock_handle
    handle = _lock_handle
    _lock_handle = None
    if handle is None:
        return
    try:
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except (ImportError, OSError):
        pass
    try:
        handle.close()
    except OSError:
        pass
