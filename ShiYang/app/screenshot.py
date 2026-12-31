"""从游戏窗口截图：①截取识别图（模板）②截取限制识别范围 ③点选点击位置"""
import re
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap, QImage
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QRubberBand, QVBoxLayout, QWidget,
)

from . import config, template_meta, window
from .capture import ScreenCapture


def grab_client(hwnd: int, region=None, activate: bool = True):
    """抓取已绑定窗口的客户区（或相对客户区的指定区域），返回 BGR 数组与相对客户区坐标"""
    if not window.is_valid(hwnd):
        raise RuntimeError("游戏窗口已失效，请先在「设置」页重新绑定。")
    if activate:
        window.activate(hwnd)
    cx, cy, cw, ch = window.client_rect(hwnd)
    if region and len(region) == 4:
        rx, ry, rw, rh = (max(0, int(v)) for v in region)
        rx, ry = min(rx, cw - 1), min(ry, ch - 1)
        rw = (cw - rx) if rw <= 0 else min(rw, cw - rx)
        rh = (ch - ry) if rh <= 0 else min(rh, ch - ry)
        rect = (cx + rx, cy + ry, max(1, rw), max(1, rh))
    else:
        rect = (cx, cy, cw, ch)
    with ScreenCapture() as cap:
        image = cap.grab(rect)
    return image, (rect[0] - cx, rect[1] - cy, rect[2], rect[3])


def to_pixmap(image: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    qimg = QImage(np.ascontiguousarray(rgb).data, w, h, w * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimg.copy())


def _template_filename(filename: str = "") -> str:
    """识别图文件名归一化：去首尾空白、非法字符替换、缺扩展名补 .png。"""
    name = (filename or "").strip()
    if not name:
        name = f"截图_{datetime.now():%Y%m%d_%H%M%S}.png"
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    if not name.lower().endswith((".png", ".jpg", ".jpeg", ".bmp")):
        name += ".png"
    return name


def save_template(image: np.ndarray, profile: str, filename: str = "", overwrite: bool = False) -> Path:
    """把识别图存进该副本自己的模板目录（imencode 保证中文目录可写）。

    已存在同名文件且未指定 overwrite 时抛 FileExistsError，绝不静默覆盖；
    overwrite=True 时先归档旧图到 backups/deleted_templates/ 再原子写入新图。
    """
    name = _template_filename(filename)
    folder = config.profile_template_dir(profile)
    target = folder / name
    if target.exists() and not overwrite:
        raise FileExistsError(f"同名识别图已存在：{name}")
    ext = target.suffix.lstrip(".").lower()
    ok, buf = cv2.imencode("." + ext, image)
    if not ok:
        raise OSError("截图编码失败")
    data = buf.tobytes()
    if target.exists():
        archived = config.archive_template_image(target)
        if archived is None:
            raise OSError(f"无法归档已存在的识别图：{target}")
    config._atomic_write_bytes(target, data)
    return target


class RegionCaptureDialog(QDialog):
    """在游戏窗口客户区截图上拖拽框选

    mode="template"：截取要被识别的小图，保存为模板 PNG；
    mode="region"  ：截取本次识别的限制范围，不生成图片文件；
    mode="point"   ：单击选择点击位置，返回相对客户区 (x, y)。
    """

    MAX_SIZE = (560, 260)

    def __init__(self, image: np.ndarray, profile: str, mode: str = "template",
                 hint_rect=None, min_size=None, initial_point=None, parent=None,
                 coord_label: str = "相对客户区"):
        super().__init__(parent)
        self.image = image
        self.mode = mode
        self.hint_rect = hint_rect
        self.min_size = min_size  # (模板宽, 模板高)，仅 region 模式校验
        self.initial_point = initial_point
        self.coord_label = coord_label
        self.selected = None      # 相对客户区 (x, y, w, h)
        self.selected_point = None  # 相对客户区 (x, y)，仅 point 模式
        self._base_pixmap = None
        self._scale_x = 1.0
        self._scale_y = 1.0
        self._origin = QPoint()
        self._rubber = None
        self._build_ui(profile)

    def _build_ui(self, profile: str):
        titles = {"template": "截取识别图", "region": "截取限制识别区域", "point": "选取点击位置"}
        self.setWindowTitle(titles.get(self.mode, "截取识别图") + " · " + profile)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        prompts = {
            "template": "框选需要被识别的按钮/图标本身（尽量小，且不要包含会变化的内容）",
            "region": "框选本次识别的搜索范围（应比识别图大，给按钮位置留出浮动空间）",
            "point": (
                "在这张识别图中单击要点击的位置（坐标相对识别图左上角，图片移动时点击点一起移动）"
                if self.coord_label == "相对识别图"
                else "在游戏画面中单击要点击的位置（红框为识别图位置，可再次单击调整）"
            ),
        }
        layout.addWidget(QLabel(prompts.get(self.mode, "")))

        scaled = to_pixmap(self.image).scaled(
            self.MAX_SIZE[0], self.MAX_SIZE[1],
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._scale_x = self.image.shape[1] / max(1, scaled.width())
        self._scale_y = self.image.shape[0] / max(1, scaled.height())

        if self.mode in ("region", "point") and self.hint_rect and len(self.hint_rect) == 4:
            hx, hy, hw, hh = (int(v) for v in self.hint_rect)
            if hw > 0 and hh > 0:
                painter = QPainter(scaled)
                pen = QPen(QColor("#e53935"))
                pen.setStyle(Qt.PenStyle.DashLine)
                pen.setWidth(2)
                painter.setPen(pen)
                painter.drawRect(
                    int(hx / self._scale_x), int(hy / self._scale_y),
                    int(hw / self._scale_x), int(hh / self._scale_y),
                )
                painter.end()

        self._base_pixmap = scaled
        self.image_label = QLabel()
        self.image_label.setFixedSize(scaled.size())
        self.image_label.setStyleSheet("border: 1px solid #e53935; background: #111;")
        self.image_label.setPixmap(scaled)  # 三种模式都必须先显示游戏画面，否则弹窗只剩黑底
        if self.mode == "point":
            if self.initial_point and len(self.initial_point) == 2:
                try:
                    self.selected_point = (int(self.initial_point[0]), int(self.initial_point[1]))
                except (TypeError, ValueError):
                    pass
            self._draw_point_marker()
            self.image_label.mousePressEvent = self._on_press_point
        else:
            self.image_label.mousePressEvent = self._on_press
            self.image_label.mouseMoveEvent = self._on_move
            self.image_label.mouseReleaseEvent = self._on_release
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        holder_layout.addWidget(self.image_label)
        layout.addWidget(holder, 1)

        self.lbl_rect = QLabel("尚未选择点击位置" if self.mode == "point" else "尚未框选")
        self.lbl_rect.setStyleSheet("color: #666; font-size: 11px;")
        if self.selected_point:
            self.lbl_rect.setText(
                f"已选择点击位置（{self.coord_label}）: X {self.selected_point[0]} · Y {self.selected_point[1]}"
            )
            self.lbl_rect.setStyleSheet("color: #b71c1c; font-size: 11px;")
        layout.addWidget(self.lbl_rect)

        self.edit_name = None
        if self.mode == "template":
            row = QHBoxLayout()
            self.edit_name = QLineEdit(f"截图_{datetime.now():%H%M%S}.png")
            self.edit_name.setPlaceholderText("识别图文件名（自动保存在本副本目录）")
            row.addWidget(QLabel("文件名:"))
            row.addWidget(self.edit_name, 1)
            layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_text = {"template": "保存为识别图", "region": "设为限制区域", "point": "设为点击位置"}
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text.get(self.mode, "确定"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _clamp(self, pos: QPoint) -> QPoint:
        return QPoint(max(0, min(pos.x(), self.image_label.width())),
                      max(0, min(pos.y(), self.image_label.height())))

    def _draw_point_marker(self):
        """在截图上用红十字标出当前选中的点击位置"""
        if not self.selected_point:
            return
        pix = QPixmap(self._base_pixmap)
        painter = QPainter(pix)
        pen = QPen(QColor("#e53935"))
        pen.setWidth(2)
        painter.setPen(pen)
        sx = int(self.selected_point[0] / self._scale_x)
        sy = int(self.selected_point[1] / self._scale_y)
        painter.drawEllipse(QPoint(sx, sy), 7, 7)
        painter.drawLine(sx - 13, sy, sx + 13, sy)
        painter.drawLine(sx, sy - 13, sx, sy + 13)
        painter.end()
        self.image_label.setPixmap(pix)

    def _on_press_point(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = self._clamp(event.position().toPoint())
        x = max(0, min(self.image.shape[1] - 1, int(pos.x() * self._scale_x)))
        y = max(0, min(self.image.shape[0] - 1, int(pos.y() * self._scale_y)))
        self.selected_point = (x, y)
        self._draw_point_marker()
        self.lbl_rect.setText(f"已选择点击位置（{self.coord_label}）: X {x} · Y {y}")
        self.lbl_rect.setStyleSheet("color: #b71c1c; font-size: 11px;")

    def _on_press(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._origin = self._clamp(event.position().toPoint())
        self._rubber = QRubberBand(QRubberBand.Shape.Rectangle, self.image_label)
        self._rubber.setGeometry(QRect(self._origin, self._origin))
        self._rubber.show()

    def _on_move(self, event):
        if self._rubber is None:
            return
        self._rubber.setGeometry(QRect(self._origin, self._clamp(event.position().toPoint())).normalized())

    def _on_release(self, event):
        if self._rubber is None:
            return
        rect = QRect(self._origin, self._clamp(event.position().toPoint())).normalized()
        self._rubber.hide()
        self._rubber = None
        if rect.width() < 4 or rect.height() < 4:
            return
        x = max(0, int(rect.x() * self._scale_x))
        y = max(0, int(rect.y() * self._scale_y))
        w = min(self.image.shape[1] - x, max(1, int(rect.width() * self._scale_x)))
        h = min(self.image.shape[0] - y, max(1, int(rect.height() * self._scale_y)))
        self.selected = (x, y, w, h)
        self.lbl_rect.setText(f"已框选（相对客户区）: 左 {x} · 上 {y} · 宽 {w} · 高 {h}")
        self.lbl_rect.setStyleSheet("color: #b71c1c; font-size: 11px;")

    def accept(self):
        if self.mode == "point":
            if not self.selected_point:
                QMessageBox.warning(self, "请先选择位置", "在画面上单击要点击的位置后再确认。")
                return
            super().accept()
            return
        if not self.selected:
            QMessageBox.warning(self, "请先框选", "在画面上按住左键拖拽出一个矩形后再确认。")
            return
        if self.mode == "region" and self.min_size:
            min_w, min_h = self.min_size
            if self.selected[2] < min_w or self.selected[3] < min_h:
                QMessageBox.warning(
                    self, "限制区域太小",
                    f"限制区域需不小于识别图（{min_w}x{min_h}），否则按钮位置稍变就匹配不到，请重新框大一些。",
                )
                return
        super().accept()


def capture_template(hwnd: int, profile: str, parent=None):
    """截取识别图：返回保存后的模板路径；取消返回 None"""
    image, _ = grab_client(hwnd, None, activate=True)
    dlg = RegionCaptureDialog(image, profile, mode="template", parent=parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    x, y, w, h = dlg.selected
    crop = image[y:y + h, x:x + w]
    try:
        path = save_template(crop, profile, dlg.edit_name.text())
    except FileExistsError:
        target_name = _template_filename(dlg.edit_name.text())
        answer = QMessageBox.question(
            parent, "覆盖识别图",
            f"目标目录已存在同名识别图「{target_name}」。\n是否覆盖？旧图会先归档到 backups/deleted_templates/。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
        try:
            path = save_template(crop, profile, dlg.edit_name.text(), overwrite=True)
        except OSError as e:
            QMessageBox.warning(parent, "保存识别图失败", str(e))
            return None
    template_meta.record_template_size(path, (image.shape[1], image.shape[0]))
    return path, (x, y, w, h)


def capture_limit_region(hwnd: int, profile: str, hint_rect=None,
                         min_size=None, parent=None):
    """截取某条规则的限制识别区域：返回相对客户区 (x, y, w, h)；取消返回 None"""
    image, _ = grab_client(hwnd, None, activate=True)
    dlg = RegionCaptureDialog(
        image, profile, mode="region",
        hint_rect=hint_rect, min_size=min_size, parent=parent,
    )
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.selected


def capture_click_point(hwnd: int, profile: str, hint_rect=None,
                        initial_point=None, parent=None):
    """在游戏窗口画面上单击选取点击位置：返回相对客户区 (x, y)；取消返回 None"""
    image, _ = grab_client(hwnd, None, activate=True)
    dlg = RegionCaptureDialog(
        image, profile, mode="point", hint_rect=hint_rect,
        initial_point=initial_point, parent=parent,
    )
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.selected_point


def capture_template_click_point(image: np.ndarray, profile: str, template_name: str,
                                 initial_point=None, parent=None):
    """在单张识别图上单击选取点击位置：返回相对该识别图左上角 (x, y)；取消返回 None"""
    dlg = RegionCaptureDialog(
        image, f"{profile} / {template_name}", mode="point",
        initial_point=initial_point, parent=parent, coord_label="相对识别图",
    )
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.selected_point
