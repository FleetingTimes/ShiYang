"""全局紧急停止热键监控。

自动化运行期间游戏窗口会独占焦点，用户无法快速切回主窗口点「停止」。
本模块在后台守护线程轮询物理按键（GetAsyncKeyState），命中后通过 Qt 信号
回到主线程停止所有正在运行的脚本。使用 daemon 线程保证测试或异常退出时
不会阻塞进程结束。
"""
import ctypes
import threading
import time
from PyQt6.QtCore import QObject, pyqtSignal

from . import input_sim

user32 = ctypes.windll.user32
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

DEFAULT_STOP_KEY = "f12"


def key_is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def combo_is_down(key_name: str) -> bool:
    """组合键名（如 f12 / ctrl+alt+s）当前是否全部处于按下状态。"""
    parsed = input_sim.parse_key_combo(key_name)
    if parsed is None:
        return False
    mods, main_vk = parsed
    return all(key_is_down(vk) for vk in (*mods, main_vk))


class _SignalBridge(QObject):
    triggered = pyqtSignal(str)


class EmergencyStopMonitor:
    """后台轮询急停键；触发后进入冷却，避免按住不放时重复触发。"""

    def __init__(self, key_name: str = DEFAULT_STOP_KEY, parent=None):
        self.key_name = str(key_name or "")
        self._bridge = _SignalBridge(parent)
        self.triggered = self._bridge.triggered
        self._running = False
        self._armed = True
        self._cooldown = 0.0
        self._thread = None

    def set_key(self, key_name: str):
        self.key_name = str(key_name or "")
        self._armed = True

    def start(self):
        if self._running:
            return
        self._running = True
        self._armed = True
        self._thread = threading.Thread(target=self._loop, name="ShiYangEmergencyStop", daemon=True)
        self._thread.start()

    def stop_monitor(self):
        self._running = False

    def wait(self, ms: int = 1000):
        if self._thread and self._thread.is_alive():
            self._thread.join(max(0, ms) / 1000.0)

    def _loop(self):
        while self._running:
            now = time.monotonic()
            down = bool(self.key_name) and combo_is_down(self.key_name)
            if down and self._armed and now >= self._cooldown:
                self._armed = False
                self._cooldown = now + 1.0
                self.triggered.emit(self.key_name)
            elif not down:
                self._armed = True
            time.sleep(0.03)
