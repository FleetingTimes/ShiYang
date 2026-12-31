"""本地壁纸：用户目录随机显示 + 可选固定单图 + 轻遮柔和度 + 首页时间问候卡"""
import random
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame, QGraphicsBlurEffect, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

from . import config


def _bundle_wallpaper(name: str) -> Path:
    """兼容源码模式与 PyInstaller 打包模式的只读内置壁纸定位。"""
    candidates = (
        (config.resource_dir() / "wallpapers" / name,
         config.app_dir() / "assets" / "wallpapers" / name)
        if getattr(sys, "frozen", False)
        else (config.app_dir() / "assets" / "wallpapers" / name,
              config.resource_dir() / "wallpapers" / name)
    )
    for path in candidates:
        if path.is_file():
            return path
    return Path()


def softness_params(softness: int) -> tuple[float, float]:
    """柔和度 0~100 -> (白罩不透明度, 模糊半径)。

    0=原图，35=轻遮白罩 35%（默认），70=中遮 55%，100=磨砂模糊 10px + 白罩 60%。
    """
    try:
        s = max(0, min(100, int(softness)))
    except (TypeError, ValueError):
        s = 35
    if s <= 35:
        return (s / 35.0) * 0.35, 0.0
    if s <= 70:
        return 0.35 + ((s - 35) / 35.0) * 0.20, 0.0
    return 0.55 + ((s - 70) / 30.0) * 0.05, ((s - 70) / 30.0) * 10.0


def apply_soft_veil(pix: QPixmap, softness: int) -> QPixmap:
    """在副本上叠加轻遮白罩，返回新 QPixmap，不修改原图。"""
    if pix.isNull():
        return QPixmap()
    veil, _ = softness_params(softness)
    if veil <= 0.001:
        return QPixmap(pix)
    out = QPixmap(pix)
    painter = QPainter(out)
    painter.setOpacity(veil)
    painter.fillRect(out.rect(), QColor(255, 255, 255))
    painter.end()
    return out


def greeting_by_hour(hour: int | None = None) -> str:
    """中性时段问候，不带称呼，适配任意用户。"""
    h = datetime.now().hour if hour is None else hour
    if h < 5:
        return "夜深了，注意休息"
    if h < 9:
        return "早上好"
    if h < 12:
        return "上午好"
    if h < 14:
        return "午间小憩"
    if h < 18:
        return "下午好"
    if h < 20:
        return "傍晚好"
    if h < 23:
        return "晚上好"
    return "夜色渐深"


def pick_wallpaper(settings: dict, exclude=None) -> tuple[bytes, str, Path | None]:
    """返回 (图片字节, 来源描述, 图片路径)。固定单图优先，否则从壁纸目录随机。"""
    fixed = str(settings.get("local_wallpaper", "")).strip()
    if fixed and config.is_wallpaper_image(fixed):
        path = Path(fixed)
        try:
            return path.read_bytes(), "自定义壁纸", path
        except OSError:
            pass
    images = config.list_wallpapers(settings)
    if not images:
        config.ensure_default_wallpapers(settings)
        images = config.list_wallpapers(settings)
    if not images:
        src = _bundle_wallpaper("default.jpg")
        if src.is_file():
            try:
                return src.read_bytes(), "内置壁纸", src
            except OSError:
                pass
        return b"", "无壁纸", None
    pool = images
    if exclude is not None and len(images) > 1:
        pool = [p for p in images if p != Path(exclude)] or images
    chosen = random.choice(pool)
    try:
        return chosen.read_bytes(), f"本地壁纸 · {chosen.name}", chosen
    except OSError:
        return b"", "壁纸读取失败", chosen


def local_wallpaper_bytes(settings: dict) -> bytes:
    """兼容旧接口：返回当前选中的壁纸字节。"""
    return pick_wallpaper(settings)[0]


class ClockCard(QFrame):
    """首页中间偏上的轻玻璃时间问候卡：时间 + 日期星期 + 时段问候"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ClockCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 14, 26, 14)
        lay.setSpacing(2)
        self.lbl_time = QLabel()
        self.lbl_time.setObjectName("ClockTime")
        self.lbl_time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_date = QLabel()
        self.lbl_date.setObjectName("ClockDate")
        self.lbl_date.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_greeting = QLabel()
        self.lbl_greeting.setObjectName("ClockGreeting")
        self.lbl_greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lbl_time)
        lay.addWidget(self.lbl_date)
        lay.addWidget(self.lbl_greeting)
        self.refresh()
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

    def refresh(self):
        now = datetime.now()
        self.lbl_time.setText(f"{now.hour:02d}:{now.minute:02d}")
        week = "一二三四五六日"[now.weekday()]
        self.lbl_date.setText(f"{now.year}年{now.month}月{now.day}日 · 星期{week}")
        self.lbl_greeting.setText(greeting_by_hour(now.hour))


class WallpaperPage(QWidget):
    """右侧默认首页：本地壁纸铺满 + 轻遮柔和度 + 上方时间问候卡"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = None
        self._softness = 35
        self.current_path: Path | None = None
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        self.image_label = QLabel("壁纸加载中...")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.image_label.setMinimumSize(0, 0)
        self._blur = QGraphicsBlurEffect(self.image_label)
        self._blur.setBlurRadius(0)
        self.image_label.setGraphicsEffect(self._blur)
        grid.addWidget(self.image_label, 0, 0)

        overlay = QWidget(self)
        overlay.setObjectName("WallpaperOverlay")
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ov = QVBoxLayout(overlay)
        ov.setContentsMargins(16, 0, 16, 0)
        ov.setSpacing(0)
        ov.addStretch(1)
        self.clock_card = ClockCard(overlay)
        ov.addWidget(self.clock_card, 0, Qt.AlignmentFlag.AlignHCenter)
        ov.addStretch(4)
        self.source_label = QLabel("")
        self.source_label.setObjectName("WallpaperSource")
        self.source_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        ov.addWidget(self.source_label)
        grid.addWidget(overlay, 0, 0)
        self.setMinimumSize(0, 0)

    def set_image(self, data: bytes, source: str = "", path=None):
        """在 GUI 线程构造 QPixmap，避免跨线程操作 GUI 对象。"""
        self.current_path = Path(path) if path else None
        pix = QPixmap()
        if not data or not pix.loadFromData(data):
            pix = QPixmap(16, 9)
            pix.fill(QColor(32, 24, 48))
        self._pixmap = pix
        self.source_label.setText(source)
        self._update_scaled()

    def set_softness(self, value: int):
        try:
            self._softness = max(0, min(100, int(value)))
        except (TypeError, ValueError):
            self._softness = 35
        self._update_scaled()

    def set_clock_visible(self, visible: bool):
        self.clock_card.setVisible(bool(visible))

    def _update_scaled(self):
        if self._pixmap is None:
            return
        w = max(1, self.image_label.width())
        h = max(1, self.image_label.height())
        scaled = self._pixmap.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_label.setPixmap(apply_soft_veil(scaled, self._softness))
        _, blur = softness_params(self._softness)
        self._blur.setBlurRadius(blur)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_scaled()
