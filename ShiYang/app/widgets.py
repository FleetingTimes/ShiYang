"""ShiYang 轻量自制复合控件。

全部继承 Qt 原生控件，保持信号、属性与回归测试断言完全兼容：
- NavItemBtn    : 带简约矢量图标的侧栏导航按钮（右键/拖拽由子类扩展）
- SectionCard   : 统一内边距与间距的分组卡片
- PillTabs      : 参数方案胶囊选择条
- StatusBadge   : 语义状态徽章
- ToggleSwitch  : 胶囊开关按钮
"""

from PyQt6.QtCore import Qt, pyqtSignal, QLineF, QRectF, QSize
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QWidget

from . import theme


def _nav_icon(kind: str) -> QIcon:
    """绘制简约线性图标；只通过 setIcon 设置，不改动按钮文本。"""
    size = 16
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = QColor(theme.PALETTE["primary_dark"])
    p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)

    def line(x1, y1, x2, y2):
        p.drawLine(QLineF(x1, y1, x2, y2))

    if kind == "group":  # 文件夹轮廓
        p.drawRoundedRect(QRectF(2, 3.5, 12, 9), 1.8, 1.8)
        line(2.5, 6.2, 13.5, 6.2)
    elif kind == "global":  # 准星
        p.drawEllipse(QRectF(3.5, 3.5, 9, 9))
        p.drawEllipse(QRectF(6.5, 6.5, 3, 3))
        line(8.0, 1.5, 8.0, 3.2)
        line(8.0, 12.8, 8.0, 14.5)
        line(1.5, 8.0, 3.2, 8.0)
        line(12.8, 8.0, 14.5, 8.0)
    elif kind == "settings":  # 简化齿轮（圆 + 四向齿）
        p.drawEllipse(QRectF(5, 5, 6, 6))
        line(8.0, 1.5, 8.0, 4.0)
        line(8.0, 12.0, 8.0, 14.5)
        line(1.5, 8.0, 4.0, 8.0)
        line(12.0, 8.0, 14.5, 8.0)
        line(3.4, 3.4, 5.1, 5.1)
        line(10.9, 10.9, 12.6, 12.6)
        line(12.6, 3.4, 10.9, 5.1)
        line(5.1, 10.9, 3.4, 12.6)
    else:  # profile：文档轮廓
        p.drawRoundedRect(QRectF(3, 2, 10, 12), 1.5, 1.5)
        line(5.2, 5.5, 10.8, 5.5)
        line(5.2, 8.0, 10.8, 8.0)
        line(5.2, 10.5, 9.0, 10.5)
    p.end()
    return QIcon(pix)


def _menu_icon(kind: str) -> QIcon:
    """右键菜单的简约线性图标；危险项用 danger 色，其余用 text_sub 色。"""
    size = 16
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = QColor(theme.PALETTE["danger"] if kind == "delete" else theme.PALETTE["text_sub"])
    p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)

    def line(x1, y1, x2, y2):
        p.drawLine(QLineF(x1, y1, x2, y2))

    if kind == "rename":  # 铅笔
        line(3.0, 12.8, 5.0, 12.8)
        line(4.4, 12.2, 11.8, 4.8)
        line(11.8, 4.8, 13.2, 3.4)
        line(13.2, 3.4, 12.4, 2.6)
        line(12.4, 2.6, 11.0, 4.0)
        line(11.0, 4.0, 3.8, 11.2)
    elif kind == "add":  # 加号
        line(8.0, 2.8, 8.0, 13.2)
        line(2.8, 8.0, 13.2, 8.0)
    elif kind == "paste":  # 剪贴板
        p.drawRoundedRect(QRectF(3.5, 3.5, 9, 10.5), 1.4, 1.4)
        p.drawRoundedRect(QRectF(6.0, 2.0, 4, 2.4), 0.8, 0.8)
    elif kind == "copy":  # 双矩形
        p.drawRoundedRect(QRectF(2.2, 4.8, 8.0, 8.6), 1.3, 1.3)
        p.drawRoundedRect(QRectF(5.8, 2.2, 8.0, 8.6), 1.3, 1.3)
    elif kind == "export":  # 导出（向上箭头 + 底托）
        line(8.0, 10.6, 8.0, 2.8)
        line(5.4, 5.4, 8.0, 2.8)
        line(10.6, 5.4, 8.0, 2.8)
        line(3.0, 10.0, 3.0, 13.0)
        line(13.0, 10.0, 13.0, 13.0)
        line(3.0, 13.0, 13.0, 13.0)
    elif kind == "import":  # 导入（向下箭头 + 底托）
        line(8.0, 2.8, 8.0, 10.6)
        line(5.4, 8.0, 8.0, 10.6)
        line(10.6, 8.0, 8.0, 10.6)
        line(3.0, 10.0, 3.0, 13.0)
        line(13.0, 10.0, 13.0, 13.0)
        line(3.0, 13.0, 13.0, 13.0)
    elif kind == "delete":  # 垃圾桶（红色危险项）
        line(2.8, 4.6, 13.2, 4.6)
        line(6.0, 2.6, 10.0, 2.6)
        line(6.4, 2.6, 6.4, 4.6)
        line(9.6, 2.6, 9.6, 4.6)
        p.drawRoundedRect(QRectF(4.0, 4.6, 8.0, 9.0), 1.2, 1.2)
        line(6.6, 7.2, 6.6, 11.0)
        line(9.4, 7.2, 9.4, 11.0)
    elif kind == "tidy":  # 整理（对齐条）
        line(3.0, 4.2, 13.0, 4.2)
        line(3.0, 8.0, 10.5, 8.0)
        line(3.0, 11.8, 12.0, 11.8)
        p.drawEllipse(QRectF(11.0, 6.7, 2.6, 2.6))
    elif kind == "clean":  # 清理（扫把）
        line(12.0, 2.6, 6.2, 8.4)
        line(3.2, 9.0, 7.8, 13.6)
        line(3.2, 9.0, 5.0, 13.2)
        line(7.8, 13.6, 4.6, 13.8)
    else:
        p.drawEllipse(QRectF(6.5, 6.5, 3, 3))
    p.end()
    return QIcon(pix)


def menu_action(menu, text: str, icon_kind: str, callback,
                enabled: bool = True, tooltip: str = "") -> QAction:
    """向 QMenu 添加带统一矢量图标的动作；text 保持原样，兼容按文本断言的回归。"""
    act = menu.addAction(text, callback)
    icon = _menu_icon(icon_kind)
    if not icon.isNull():
        act.setIcon(icon)
    act.setEnabled(enabled)
    if tooltip:
        act.setToolTip(tooltip)
    return act


class NavItemBtn(QPushButton):
    """侧栏导航按钮：统一图标与选中胶囊样式，text 保持纯名称。"""

    def __init__(self, text: str, kind: str = "profile", parent=None):
        super().__init__(text, parent)
        self.nav_icon_kind = kind
        self.setIcon(_nav_icon(kind))
        self.setIconSize(QSize(15, 15))
        self.setCheckable(True)

    def set_nav_icon(self, kind: str):
        self.nav_icon_kind = kind
        self.setIcon(_nav_icon(kind))


class SectionCard(QGroupBox):
    """统一内边距与控件间距的分组卡片，接口与 QGroupBox 完全一致。"""

    def __init__(self, title: str = "", parent=None):
        super().__init__(title, parent)

    def set_body_layout(self, layout):
        layout.setContentsMargins(4, 4, 4, 2)
        layout.setSpacing(theme.METRICS["space_md"])
        self.setLayout(layout)
        return layout


class PillTabs(QWidget):
    """参数方案胶囊条：点击发出 selected(data)。"""

    selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._current = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.METRICS["space_sm"])
        self._buttons = []
        self._group = None

    def set_items(self, items, current: str = ""):
        """items: [(label, data), ...]，data 为空字符串表示默认参数。"""
        from PyQt6.QtWidgets import QButtonGroup

        for btn in self._buttons:
            btn.deleteLater()
        self._buttons = []
        self._items = list(items)
        self._current = current
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for label, data in self._items:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setChecked(data == current)
            btn.setToolTip(f"切换到方案「{label}」")
            btn.clicked.connect(lambda _checked=False, d=data: self._on_click(d))
            self._group.addButton(btn)
            self.layout().addWidget(btn)
            self._buttons.append(btn)
        self.setVisible(bool(self._items))

    def setCurrentData(self, data: str):
        self._current = data
        for btn, (_label, item_data) in zip(self._buttons, self._items):
            btn.setChecked(item_data == data)

    def currentData(self) -> str:
        return self._current

    def _on_click(self, data: str):
        if data == self._current:
            return
        self.setCurrentData(data)
        self.selected.emit(data)


class StatusBadge(QLabel):
    """语义状态徽章，text 保持原生文本，样式由 state 属性统一控制。"""

    STATES = ("idle", "running", "paused", "dry", "readonly", "editing", "ok", "warn")

    def __init__(self, text: str = "", state: str = "idle", parent=None):
        super().__init__(text, parent)
        self.set_state(state)

    def set_state(self, state: str):
        if state not in self.STATES:
            state = "idle"
        self.setProperty("state", state)
        self.style().unpolish(self)
        self.style().polish(self)


class ToggleSwitch(QPushButton):
    """胶囊开关，接口兼容 QCheckBox 的 isChecked/setChecked/toggled。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
