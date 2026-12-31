"""按键自动录制：全局轮询物理按键与修饰键，生成单键或组合键名称"""
import ctypes
import time
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QVBoxLayout,
)

from . import input_sim

user32 = ctypes.windll.user32
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

# 键盘映射表 + 左右修饰键独立 VK（GetAsyncKeyState 对左右 Shift/Ctrl/Alt 需单独查询）
VK_CODES = sorted(set(input_sim.VK_MAP.values()) | set(input_sim.VK_TO_MODIFIER))
# 修饰键与常用别名优先展示的顺序
_PRIORITY = {
    0x70: "f1", 0x71: "f2", 0x72: "f3", 0x73: "f4", 0x74: "f5", 0x75: "f6",
    0x76: "f7", 0x77: "f8", 0x78: "f9", 0x79: "f10", 0x7A: "f11", 0x7B: "f12",
}
# 单独按住修饰键时，等待主键的最长时间（秒）；超时后按单修饰键录入
_MODIFIER_GRACE = 0.35


class KeyCaptureDialog(QDialog):
    """弹出后直接按物理按键（可同时按住 Ctrl/Alt/Shift/Win）即可自动录入"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("录制按键")
        self.setMinimumWidth(310)
        self.key_name = None
        # 记录打开瞬间的按住状态，只对之后新按下的主键做边沿识别
        self._prev_down = {vk for vk in VK_CODES if user32.GetAsyncKeyState(vk) & 0x8000}
        self._pending_mod = None
        self._pending_mod_at = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        tip = QLabel(
            "请按下要录制的按键（支持 F1~F24、字母、数字、Esc、回车、空格、方向键等；"
            "按住 Ctrl / Alt / Shift / Win 再按键可录制组合键）\n"
            "注：Esc 与 Enter 在录制时不会取消窗口，请点「取消」关闭；系统级热键无法录制。"
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.lbl_key = QLabel("等待按键…")
        self.lbl_key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_key.setStyleSheet(
            "font-size: 18px; font-weight: 600; color: #b71c1c; "
            "background: #fff5f5; border: 1px solid #f2dada; border-radius: 4px; padding: 10px;"
        )
        layout.addWidget(self.lbl_key)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        btn_cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        btn_cancel.setText("取消")
        # 关键：禁用自动默认按钮，避免 Enter / 空格触发取消
        btn_cancel.setAutoDefault(False)
        btn_cancel.setDefault(False)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(10)

    def keyPressEvent(self, event):
        """全部按键统一走全局物理轮询，不把任何按键交给 QDialog 默认快捷键处理。

        Qt 默认会把 Esc / Enter / 空格 / Tab 解释为「取消」或焦点切换，导致这些键录不进去；
        这里直接吞掉键盘事件，关闭窗口只通过「取消」按钮。
        """
        return

    def _poll(self):
        if self.key_name:
            return
        now = time.monotonic()
        now_down = {vk for vk in VK_CODES if user32.GetAsyncKeyState(vk) & 0x8000}
        pressed = now_down - self._prev_down
        self._prev_down = now_down

        mods_held = {vk for vk in now_down if vk in input_sim.VK_TO_MODIFIER}
        non_mod = [vk for vk in sorted(pressed) if vk not in input_sim.VK_TO_MODIFIER]
        if non_mod:
            # 优先取功能键，避免误抓同时按下的其他普通键
            main_vk = next((v for v in non_mod if v in _PRIORITY), non_mod[0])
            self._pending_mod = None
            self._accept_key(input_sim.combo_from_vks(mods_held, main_vk))
            return

        new_mods = [vk for vk in sorted(pressed) if vk in input_sim.VK_TO_MODIFIER]
        if new_mods:
            self._pending_mod = input_sim.VK_TO_MODIFIER[new_mods[0]]
            self._pending_mod_at = now
        elif self._pending_mod and not mods_held:
            self._pending_mod = None
        elif self._pending_mod and now - self._pending_mod_at >= _MODIFIER_GRACE:
            self._accept_key(self._pending_mod)

    def _accept_key(self, name: str):
        if not name:
            return
        self.key_name = name
        self.lbl_key.setText(f"已录入：{name}")
        self.timer.stop()
        QTimer.singleShot(280, self.accept)


def capture_key(parent=None):
    """弹出录制窗口，返回单键或组合键名称；取消返回 None"""
    dlg = KeyCaptureDialog(parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.key_name
