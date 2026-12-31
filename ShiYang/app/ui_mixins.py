"""规则编辑与动作图片公共 Mixin（供 ProfilePage / GlobalDetectPage 复用）。"""
import copy
import hashlib
import os
import random
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from PyQt6.QtCore import QEvent, QMimeData, QPoint, QProcess, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QDrag, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QStyle,
    QTabWidget, QVBoxLayout, QWidget,
)
from . import backup_manager, config, emergency_stop, input_sim, keycapture, screenshot, template_meta, window
from .detector import load_template
from .wallpaper import (
    WallpaperPage, apply_soft_veil, pick_wallpaper, softness_params,
)
from . import theme
from .nav_pane import NAV_MIME, NavPaneMixin, _NavItemButton, _app_icon_pixmap, _logo_pixmap
from .widgets import NavItemBtn, PillTabs, SectionCard, StatusBadge, ToggleSwitch
from .version import (
    APP_AUTHOR, APP_BUILD_DATE, APP_DISCLAIMER, APP_ENVIRONMENT, APP_INTRO, window_title,
)
from .worker import AutomationWorker

# 主窗口标题栏统一由 app/version.py 派生，避免版本号分散硬编码
APP_TITLE = window_title()
SIDEBAR_QSS = COMPACT_QSS = theme.qss()

from . import config, input_sim, keycapture, screenshot, theme
from .ui_common import (
    _folder_open_icon, _file_sha256, _small_spin, _template_threshold_spin,
    _build_match_logic_row, _hide_spin_buttons, _TemplateCard, _condition_summary,
)
from .widgets import SectionCard


def _ui_runtime():
    """运行时取 app.ui，保持测试对 ui._MatchConditionDialog 等符号的补丁生效。"""
    from . import ui
    return ui


class _ActionImageMixin:
    """「点击图片」动作的公共界面与操作：单独截目标图、目标图限制范围、阈值/等待/图内点击点"""

    def _action_image_dir(self) -> str:
        return self.name

    def _action_log_prefix(self) -> str:
        return "[全局] " if bool(getattr(self, "is_global_page", False)) else ""

    def _build_action_image_widgets(self, form):
        """构建动作行内的目标图工具与目标图配置行（仅 click_image 可见）"""
        self.click_image_tools_box = QWidget()
        tools = QHBoxLayout(self.click_image_tools_box)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        btn_cap = QPushButton("截取目标图")
        btn_cap.setToolTip("单独截取一张图片：命中本步识别图后，再识别这张图片并点击它")
        btn_cap.clicked.connect(self.capture_action_template)
        btn_choose = QPushButton("选图")
        btn_choose.setIcon(_folder_open_icon())
        btn_choose.setToolTip("从任意文件夹选择动作目标图片（将复制进本脚本/全局模板目录）")
        btn_choose.clicked.connect(self.choose_action_template)
        btn_clear = QPushButton("清空")
        btn_clear.setToolTip("清空动作目标图片")
        btn_clear.clicked.connect(self.clear_action_template)
        self.btn_clear_action_template = btn_clear
        for b in (btn_cap, btn_choose, btn_clear):
            tools.addWidget(b)

        self.action_image_box = QWidget()
        img_row = QHBoxLayout(self.action_image_box)
        img_row.setContentsMargins(0, 0, 0, 0)
        img_row.setSpacing(4)
        self.lbl_action_image = QLabel("未设置")
        self.lbl_action_image.setMaximumWidth(96)
        theme.apply_role(self.lbl_action_image, "accent")
        self.btn_cap_action_region = QPushButton("框选范围")
        self.btn_cap_action_region.setToolTip("框选查找动作目标图片的限制范围（相对游戏客户区）")
        self.btn_cap_action_region.clicked.connect(self.capture_action_region)
        self.btn_clear_action_region = QPushButton("清空范围")
        self.btn_clear_action_region.setToolTip("清空动作目标图的限制范围，在整个客户区查找")
        self.btn_clear_action_region.clicked.connect(self.clear_action_region)
        self.spin_action_threshold = QDoubleSpinBox()
        self.spin_action_threshold.setRange(0.50, 1.00)
        self.spin_action_threshold.setSingleStep(0.01)
        self.spin_action_threshold.setValue(0.85)
        self.spin_action_threshold.setFixedWidth(44)
        self.spin_action_threshold.setToolTip("动作目标图片的匹配阈值；略低可容忍轻微变化")
        self.spin_action_threshold.valueChanged.connect(self._commit_current_rule)
        self.spin_action_wait = QSpinBox()
        self.spin_action_wait.setRange(0, 60000)
        self.spin_action_wait.setValue(3000)
        self.spin_action_wait.setFixedWidth(50)
        self.spin_action_wait.setSuffix("ms")
        self.spin_action_wait.setToolTip("命中本步识别图后等待目标图出现的最长时长；0=只查一次")
        self.spin_action_wait.valueChanged.connect(self._commit_current_rule)
        img_row.addWidget(self.lbl_action_image)
        img_row.addWidget(self.btn_cap_action_region)
        img_row.addWidget(self.btn_clear_action_region)
        img_row.addWidget(self.spin_action_threshold)
        img_row.addWidget(self.spin_action_wait)
        img_row.addStretch(1)

    def _add_action_image_row(self, form):
        form.addRow("目标图:", self.action_image_box)
        self.lbl_action_image_row = form.labelForField(self.action_image_box)

    def _refresh_action_image(self):
        name = getattr(self, "action_template_name", "")
        self.lbl_action_image.setText(name or "未设置")
        self.lbl_action_image.setToolTip(name or "请点「截取目标图」新增一张要点击的图片")
        editable = self._require_edit()
        has = bool(name)
        self.btn_cap_action_region.setEnabled(editable and has)
        self.btn_clear_action_region.setEnabled(
            editable and has and any(getattr(self, "action_region", [0, 0, 0, 0]))
        )
        self.btn_clear_action_template.setEnabled(editable and has)

    def capture_action_template(self):
        """截取「点击图片」动作的目标图片：独立存图，不加入步骤识别图"""
        if not self._require_edit():
            return
        hwnd = self._bound_hwnd()
        if not hwnd:
            return
        try:
            result = screenshot.capture_template(hwnd, self._action_image_dir(), self)
            if not result:
                return
            path, rect = result
            self.action_template_name = path.name
            self.action_region = [0, 0, 0, 0]
            self._action_click_point = []
            self._current_action_rect = list(rect)
            self.spin_click_x.setValue(0)
            self.spin_click_y.setValue(0)
            self._refresh_action_image()
            self._commit_current_rule()
            self.log(
                f"{self._action_log_prefix()}动作目标图片已保存：{path.name}"
                "（可点「框选范围」限制查找区域，运行时找到后即点击这张图）"
            )
        except Exception as e:
            self.log(f"{self._action_log_prefix()}截取动作目标图片失败: {e}")

    def choose_action_template(self):
        """从任意文件夹选择已有图片作为动作目标图（复制进本脚本/全局模板目录）"""
        if not self._require_edit():
            return
        folder = config.profile_template_dir(self._action_image_dir())
        names, notes = _ui_runtime()._choose_and_import_images(
            self, folder, multi=False, title=f"选择动作目标图片（{self._action_image_dir()}）"
        )
        if not names:
            return
        name = names[0]
        self.action_template_name = name
        self.action_region = [0, 0, 0, 0]
        self._action_click_point = []
        self._current_action_rect = [0, 0, 0, 0]
        self.spin_click_x.setValue(0)
        self.spin_click_y.setValue(0)
        self._refresh_action_image()
        self._commit_current_rule()
        for note in notes:
            self.log(f"{self._action_log_prefix()}{note}")
        self.log(f"{self._action_log_prefix()}动作目标图片已选为：{name}")

    def clear_action_template(self):
        if not self._require_edit():
            return
        self.action_template_name = ""
        self.action_region = [0, 0, 0, 0]
        self._action_click_point = []
        self._current_action_rect = [0, 0, 0, 0]
        self.spin_click_x.setValue(0)
        self.spin_click_y.setValue(0)
        self._refresh_action_image()
        self._commit_current_rule()
        self.log(f"{self._action_log_prefix()}已清空动作目标图片")

    def capture_action_region(self):
        """框选查找动作目标图片的限制范围"""
        if not self._require_edit():
            return
        hwnd = self._bound_hwnd()
        if not hwnd:
            return
        if not self.action_template_name:
            QMessageBox.warning(self, "请先设置目标图片", "请先截取或选择动作目标图片，再框选它的搜索范围。")
            return
        try:
            tpl_h, tpl_w = load_template(
                config.resolve_template(self.action_template_name, self._action_image_dir())
            ).shape[:2]
        except (FileNotFoundError, OSError):
            QMessageBox.warning(
                self, "找不到目标图片",
                f"动作目标图片「{self.action_template_name}」不存在，请重新截取或选择。",
            )
            return
        hint = list(self.action_region) if any(self.action_region) else (
            list(self._current_action_rect) if any(getattr(self, "_current_action_rect", [0, 0, 0, 0])) else None
        )
        try:
            region = screenshot.capture_limit_region(
                hwnd, self._action_image_dir(), hint_rect=hint,
                min_size=(tpl_w, tpl_h), parent=self,
            )
            if region:
                self.action_region = list(region)
                self._refresh_action_image()
                self._commit_current_rule()
                self.log(
                    f"{self._action_log_prefix()}动作目标图「{self.action_template_name}」"
                    f"限制区域已设为 {list(region)}"
                )
        except Exception as e:
            self.log(f"{self._action_log_prefix()}截取动作目标图限制范围失败: {e}")

    def clear_action_region(self):
        if not self._require_edit():
            return
        self.action_region = [0, 0, 0, 0]
        self._refresh_action_image()
        self._commit_current_rule()
        self.log(f"{self._action_log_prefix()}已清空动作目标图限制区域（将在整个客户区查找）")

    def _capture_action_click_point(self):
        """在动作目标图片上单击选取点击点（相对该图左上角）"""
        if not self._require_edit():
            return
        if not self.action_template_name:
            QMessageBox.warning(self, "请先设置目标图片", "请先截取或选择动作目标图片，再在图上点选点击位置。")
            return
        try:
            image = load_template(
                config.resolve_template(self.action_template_name, self._action_image_dir())
            )
        except (FileNotFoundError, OSError):
            QMessageBox.warning(
                self, "找不到目标图片",
                f"动作目标图片「{self.action_template_name}」不存在，请重新截取或选择。",
            )
            return
        point = screenshot.capture_template_click_point(
            image, self._action_image_dir(), self.action_template_name,
            initial_point=self._action_click_point or None, parent=self,
        )
        if point:
            self._action_click_point = [int(point[0]), int(point[1])]
            self.spin_click_x.setValue(int(point[0]))
            self.spin_click_y.setValue(int(point[1]))
            self._commit_current_rule()
            self.log(
                f"{self._action_log_prefix()}动作目标图「{self.action_template_name}」点击点"
                f"已设为相对图左上角 ({point[0]}, {point[1]})，0/0=图中心"
            )


class _RuleEditorMixin:
    """脚本页与全局页共用的规则编辑逻辑；页面差异通过下划线钩子提供。"""

    # --- 页面差异钩子 ---
    def _log_tag(self) -> str:
        return ("[全局] " if bool(getattr(self, "is_global_page", False))
                else f"[{getattr(self, 'name', '')}] ")

    def _bind_elide_width(self) -> int:
        return 170 if bool(getattr(self, "is_global_page", False)) else 190

    def _rule_default_name(self, index: int) -> str:
        return (f"全局处理{index + 1}" if bool(getattr(self, "is_global_page", False))
                else f"步骤{index + 1}")

    def _default_threshold(self) -> float:
        return 0.90 if bool(getattr(self, "is_global_page", False)) else 0.85

    def _require_edit(self) -> bool:
        return True

    def _can_commit_rule(self) -> bool:
        return bool(self._form_ready and 0 <= self._current_index < len(self.rules))

    def _empty_template_text(self):
        return None

    def _on_template_removed(self, name: str):
        pass

    def _refresh_template_card_extras(self, card, name: str):
        pass

    def _refresh_selected_template_extras(self):
        pass

    def _update_extra_action_fields(self, atype: str):
        pass

    def _load_extra_rule_fields(self, rule: dict):
        pass

    def _commit_extra_rule_fields(self, rule: dict, action: dict, templates: list):
        pass

    def _after_commit_rule(self):
        pass

    def _pick_point_tooltip(self, is_action_image: bool, is_template: bool) -> str:
        if is_action_image:
            return "在动作目标图片上单击要点击的位置（0/0=图中心）"
        if not is_template:
            return ("在游戏窗口画面中点选全局动作的点击位置"
                    if bool(getattr(self, "is_global_page", False))
                    else "在游戏窗口画面中点选点击位置")
        return "在当前选中的识别图上单击要点击的位置（图片移动时跟随）"

    def _click_point_log_suffix(self) -> str:
        return ""

    # --- 公共界面与交互 ---
    def _build_click_coord_row(self, form):
        self.click_coord_box = QWidget()
        click_row = QHBoxLayout(self.click_coord_box)
        click_row.setContentsMargins(0, 0, 0, 0)
        click_row.setSpacing(4)
        self.combo_click_basis = QComboBox()
        self.combo_click_basis.addItem("跟随识别图", "template")
        self.combo_click_basis.addItem("固定窗口", "client")
        self.combo_click_basis.setFixedWidth(82)
        self.combo_click_basis.setToolTip(
            "跟随识别图：坐标相对命中的识别图，图片移动时点击点一起移动；"
            "固定窗口：坐标相对游戏窗口客户区（旧版固定点击点）"
        )
        self.combo_click_basis.currentIndexChanged.connect(self._on_click_basis_changed)
        self.spin_click_x = QSpinBox()
        self.spin_click_x.setRange(0, 8192)
        self.spin_click_x.setFixedWidth(52)
        self.spin_click_y = QSpinBox()
        self.spin_click_y.setRange(0, 8192)
        self.spin_click_y.setFixedWidth(52)
        self.spin_click_x.valueChanged.connect(self._on_click_pos_changed)
        self.spin_click_y.valueChanged.connect(self._on_click_pos_changed)
        self.btn_apply_click_all = QPushButton("应用到全部")
        self.btn_apply_click_all.setToolTip("把当前识别图的点击点复制到本步骤全部识别图")
        self.btn_apply_click_all.clicked.connect(self.apply_click_to_all_templates)
        click_row.addWidget(self.combo_click_basis)
        click_row.addWidget(QLabel("X"))
        click_row.addWidget(self.spin_click_x)
        click_row.addWidget(QLabel("Y"))
        click_row.addWidget(self.spin_click_y)
        click_row.addWidget(self.btn_apply_click_all)
        click_row.addStretch(1)
        form.addRow("坐标:", self.click_coord_box)
        self.lbl_click_coord = form.labelForField(self.click_coord_box)

    def log(self, text: str):
        self.log_view.appendPlainText(f"{self._log_tag()}{text}")

    def refresh_bind(self, text: str, bound: bool):
        short = text
        if bound and " | " in text:
            tail = text.split(" | ", 1)[1]
            size = tail.split("（", 1)[0].strip()
            if size:
                short = f"已绑定 {size}" + (" · 需管理员" if "管理员" in text else "")
        fm = QFontMetrics(self.lbl_bind.font())
        self.lbl_bind.setText(
            fm.elidedText(short, Qt.TextElideMode.ElideRight, self._bind_elide_width())
        )
        self.lbl_bind.setToolTip(text)
        theme.apply_role(self.lbl_bind, "ok" if bound else "muted")
        self.btn_goto_bind.setVisible(not bound)

    def _bound_hwnd(self):
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            QMessageBox.warning(self, "未绑定窗口", "请先在「设置」页绑定游戏窗口。")
            return None
        return hwnd

    def _toggle_offsets_expanded(self):
        self._offsets_expanded = not self._offsets_expanded
        self.btn_expand_offsets.setText("−" if self._offsets_expanded else "+")
        self.btn_expand_offsets.setToolTip(
            "收起随机偏移与固定偏移" if self._offsets_expanded else "展开随机偏移与固定偏移"
        )
        self._update_action_fields()

    def _update_action_fields(self, *_args, skip_commit=False):
        """click 显示坐标；点击图片显示目标图与图内点击点；其余动作由子类钩子控制"""
        atype = self.combo_action.currentData() or "click"
        is_click = atype == "click"
        is_click_image = atype == "click_image"
        need_point = is_click or is_click_image
        self.click_tools_box.setVisible(need_point)
        self.click_coord_box.setVisible(need_point)
        if self.lbl_click_coord is not None:
            self.lbl_click_coord.setText("点击点:" if is_click_image else "坐标:")
            self.lbl_click_coord.setVisible(need_point)
        self.combo_click_basis.setVisible(is_click)
        self.btn_apply_click_all.setVisible(
            is_click and (self.combo_click_basis.currentData() or "template") == "template"
        )
        self.click_image_tools_box.setVisible(is_click_image)
        self.action_image_box.setVisible(is_click_image)
        if self.lbl_action_image_row is not None:
            self.lbl_action_image_row.setVisible(is_click_image)
        show_offsets = need_point and self._offsets_expanded
        for widget, label in (
            (self.offset_box, self.lbl_offset),
            (self.fixed_offset_box, self.lbl_fixed_offset),
        ):
            widget.setVisible(show_offsets)
            if label is not None:
                label.setVisible(show_offsets)
        self.key_box.setVisible(atype == "key")
        self._update_extra_action_fields(atype)
        if is_click_image:
            self._refresh_action_image()
            self._refresh_tpl_click()
        if not skip_commit:
            self._commit_current_rule()
            if self._form_ready:
                self._refresh_rule_list(self._current_index)

    def _on_click_basis_changed(self, *_args):
        """切换点击基准：跟随识别图（逐图相对点）/ 固定窗口（客户区固定点）"""
        if not self._form_ready:
            return
        is_template = (self.combo_click_basis.currentData() or "template") == "template"
        self.btn_apply_click_all.setVisible(
            (self.combo_action.currentData() or "click") == "click" and is_template
        )
        self._refresh_tpl_click()
        self._commit_current_rule()
        self._refresh_rule_list(self._current_index)

    def _refresh_tpl_click(self):
        """把点击点反映到坐标行；点击图片时显示目标图内相对点，未设置显示 0/0（即图中心）"""
        is_action_image = (self.combo_action.currentData() or "click") == "click_image"
        is_template = False
        if is_action_image:
            point = list(self._action_click_point) if self._action_click_point else [0, 0]
            has_name = bool(self.action_template_name)
        else:
            basis = self.combo_click_basis.currentData() or "template"
            is_template = basis == "template"
            idx = self._selected_template
            name = self.template_names[idx] if 0 <= idx < len(self.template_names) else ""
            if is_template:
                point = self.template_click_points.get(name, [0, 0]) if name else [0, 0]
            else:
                point = list(self._client_click_point) if self._has_click_point else [0, 0]
            has_name = bool(name)
        self.spin_click_x.blockSignals(True)
        self.spin_click_y.blockSignals(True)
        self.spin_click_x.setValue(max(0, int(point[0])))
        self.spin_click_y.setValue(max(0, int(point[1])))
        self.spin_click_x.blockSignals(False)
        self.spin_click_y.blockSignals(False)
        editable = self._require_edit()
        for spin in (self.spin_click_x, self.spin_click_y):
            spin.setEnabled(editable and (has_name if (is_action_image or is_template) else True))
        self.btn_apply_click_all.setEnabled(
            editable and (False if is_action_image
                          else (is_template and has_name and len(self.template_names) > 1))
        )
        btn = getattr(self, "_btn_pick_point", None)
        if btn is not None:
            btn.setToolTip(self._pick_point_tooltip(is_action_image, is_template))

    def _on_click_pos_changed(self, *_args):
        if not self._form_ready or not self._require_edit():
            return
        if (self.combo_action.currentData() or "click") == "click_image":
            self._action_click_point = [self.spin_click_x.value(), self.spin_click_y.value()]
            self._commit_current_rule()
            return
        if (self.combo_click_basis.currentData() or "template") == "template":
            idx = self._selected_template
            if 0 <= idx < len(self.template_names):
                self.template_click_points[self.template_names[idx]] = [
                    self.spin_click_x.value(), self.spin_click_y.value()
                ]
        else:
            self._has_click_point = True
            self._client_click_point = [self.spin_click_x.value(), self.spin_click_y.value()]
        self._commit_current_rule()

    def apply_click_to_all_templates(self):
        """把当前识别图的相对点击点复制到本规则全部识别图"""
        if not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        point = [self.spin_click_x.value(), self.spin_click_y.value()]
        for name in self.template_names:
            self.template_click_points[name] = list(point)
        self._commit_current_rule()
        self.log(f"点击点 ({point[0]}, {point[1]}) 已应用到全部 {len(self.template_names)} 张识别图")

    def _refresh_tpl_region(self):
        """把当前选中识别图的独立限制区域反映到坐标行；无独立设置显示全 0"""
        idx = self._selected_template
        name = self.template_names[idx] if 0 <= idx < len(self.template_names) else ""
        reg = self.template_regions.get(name, [0, 0, 0, 0]) if name else [0, 0, 0, 0]
        for spin, val in zip(self.region_inputs, reg):
            spin.blockSignals(True)
            spin.setValue(int(val))
            spin.blockSignals(False)
        has_name = bool(name)
        editable = self._require_edit()
        for spin in self.region_inputs:
            spin.setEnabled(editable and has_name)
        self.btn_cap_region.setEnabled(editable and has_name)
        self.btn_clear_region.setEnabled(editable and has_name)
        self.btn_apply_region_all.setEnabled(editable and has_name and len(self.template_names) > 1)

    def _on_tpl_region_changed(self):
        if not self._form_ready or not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        name = self.template_names[idx]
        reg = [spin.value() for spin in self.region_inputs]
        if any(reg):
            self.template_regions[name] = reg
        else:
            self.template_regions.pop(name, None)
        self._commit_current_rule()

    def apply_region_to_all(self):
        """把当前选中图的限制区域一键复制到本规则全部识别图"""
        if not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        reg = [spin.value() for spin in self.region_inputs]
        if any(reg):
            for name in self.template_names:
                self.template_regions[name] = list(reg)
        else:
            self.template_regions.clear()
        self._commit_current_rule()
        if hasattr(self, "rule_list"):
            self._refresh_rule_list(self._current_index)
        self.log(f"已将限制区域 {reg} 应用到全部 {len(self.template_names)} 张识别图")

    def _refresh_tpl_threshold(self):
        idx = self._selected_template
        name = self.template_names[idx] if 0 <= idx < len(self.template_names) else ""
        val = float(self.template_thresholds.get(name, 0.0)) if name else 0.0
        self.spin_tpl_threshold.blockSignals(True)
        self.spin_tpl_threshold.setValue(val)
        self.spin_tpl_threshold.setEnabled(self._require_edit() and bool(name))
        self.spin_tpl_threshold.blockSignals(False)

    def _on_tpl_threshold_changed(self, value: float):
        if not self._form_ready or not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        name = self.template_names[idx]
        if value <= 0.0:
            self.template_thresholds.pop(name, None)
        else:
            self.template_thresholds[name] = round(max(0.50, min(1.00, float(value))), 2)
        self._commit_current_rule()

    def _refresh_match_logic(self):
        mode = self.combo_match_mode.currentData() or "any"
        self.btn_match_condition.setVisible(mode == "expr")
        if mode == "expr":
            self.lbl_match_summary.setText(_condition_summary(self.condition) or "尚未设置条件")
        elif mode == "all":
            self.lbl_match_summary.setText("全部识别图同时命中")
        else:
            self.lbl_match_summary.setText("")

    def _on_match_mode_changed(self, *_args):
        if not self._require_edit():
            return
        mode = self.combo_match_mode.currentData() or "any"
        if mode == "expr" and not self.condition and self._form_ready:
            dlg = _ui_runtime()._MatchConditionDialog(self.template_names, None, self.not_confirm_ms, self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                cond, confirm = dlg.result()
                if not cond.get("terms"):
                    QMessageBox.information(
                        self, "条件为空", "请至少勾选一个「必须出现」或「必须不出现」的识别图。"
                    )
                    self.combo_match_mode.blockSignals(True)
                    self.combo_match_mode.setCurrentIndex(0)
                    self.combo_match_mode.blockSignals(False)
                    self._refresh_match_logic()
                    return
                self.condition = cond
                self.not_confirm_ms = confirm
            else:
                self.combo_match_mode.blockSignals(True)
                self.combo_match_mode.setCurrentIndex(0)
                self.combo_match_mode.blockSignals(False)
                self._refresh_match_logic()
                return
        self._refresh_match_logic()
        self._commit_current_rule()
        if self._form_ready:
            self._refresh_rule_list(self._current_index)

    def edit_match_condition(self):
        if not self._require_edit():
            return
        dlg = _ui_runtime()._MatchConditionDialog(self.template_names, self.condition, self.not_confirm_ms, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cond, confirm = dlg.result()
        if not cond.get("terms"):
            QMessageBox.information(
                self, "条件为空", "请至少勾选一个「必须出现」或「必须不出现」的识别图。"
            )
            return
        self.condition = cond
        self.not_confirm_ms = confirm
        self._refresh_match_logic()
        self._commit_current_rule()
        if self._form_ready:
            self._refresh_rule_list(self._current_index)

    def on_rule_selected(self, row: int):
        if not self._form_ready or row < 0 or row >= len(self.rules):
            return
        self._commit_current_rule()
        self._current_index = row
        self._load_rule_to_form(self.rules[row])

    def _select_template(self, index: int):
        self._selected_template = index
        for i in range(self.tpl_cards_layout.count()):
            widget = self.tpl_cards_layout.itemAt(i).widget()
            if isinstance(widget, _TemplateCard):
                widget.set_selected(widget.index == index)
        self._refresh_selected_template_extras()

    def _refresh_template_cards(self, selected=None):
        """用缩略图卡片条展示本规则的多张识别图"""
        layout = self.tpl_cards_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if selected is None:
            if self.template_names:
                self._selected_template = (
                    0 if self._selected_template < 0
                    else min(self._selected_template, len(self.template_names) - 1)
                )
            else:
                self._selected_template = -1
        else:
            self._selected_template = selected
        empty_text = self._empty_template_text()
        if not self.template_names:
            if empty_text:
                empty = QLabel(empty_text)
                theme.apply_role(empty, "empty")
                layout.addWidget(empty)
            layout.addStretch(1)
            self._refresh_selected_template_extras()
            return
        for i, name in enumerate(self.template_names):
            card = _TemplateCard(i, name, self._action_image_dir(), self)
            self._refresh_template_card_extras(card, name)
            card.set_selected(i == self._selected_template)
            card.clicked.connect(self._select_template)
            card.remove_requested.connect(self.remove_template_at)
            layout.addWidget(card)
        layout.addStretch(1)
        self._refresh_selected_template_extras()

    def remove_template(self):
        self.remove_template_at(self._selected_template)

    def remove_template_at(self, index: int):
        if not self._require_edit() or not (0 <= index < len(self.template_names)):
            return
        removed = self.template_names.pop(index)
        self._on_template_removed(removed)
        self.template_thresholds.pop(removed, None)
        self.template_regions.pop(removed, None)
        self.template_click_points.pop(removed, None)
        self._commit_current_rule()
        self._refresh_rule_list(self._current_index)
        next_sel = min(index, len(self.template_names) - 1) if self.template_names else None
        self._refresh_template_cards(next_sel)
        self.log(f"已删除识别图：{removed}")

    def capture_template(self):
        """从游戏窗口框选要被识别的图，追加到本规则的识别图列表"""
        if not self._require_edit():
            return
        hwnd = self._bound_hwnd()
        if not hwnd:
            return
        try:
            result = screenshot.capture_template(hwnd, self._action_image_dir(), self)
            if result:
                path, rect = result
                if path.name in self.template_names:
                    idx = self.template_names.index(path.name)
                else:
                    self.template_names.append(path.name)
                    idx = len(self.template_names) - 1
                self._current_template_rect = list(rect)
                self._commit_current_rule()
                self._refresh_rule_list(self._current_index)
                self._refresh_template_cards(idx)
                self.log(f"识别图已保存：{path.name}，当前共 {len(self.template_names)} 张；可继续截取限制区域")
        except Exception as e:
            self.log("截取识别图失败: " + str(e))

    def import_templates_from_files(self):
        """从任意文件夹多选图片，复制进本规则模板目录并加入当前规则的识别图"""
        if not self._require_edit():
            return
        folder = config.profile_template_dir(self._action_image_dir())
        names, notes = _ui_runtime()._choose_and_import_images(
            self, folder, multi=True, title="从文件选择识别图"
        )
        if not names:
            return
        first_idx = None
        for name in names:
            if name in self.template_names:
                idx = self.template_names.index(name)
            else:
                self.template_names.append(name)
                idx = len(self.template_names) - 1
            if first_idx is None:
                first_idx = idx
        self._current_template_rect = [0, 0, 0, 0]
        self._commit_current_rule()
        self._refresh_rule_list(self._current_index)
        self._refresh_template_cards(first_idx)
        for note in notes:
            self.log(note)
        self.log(f"已从文件加入 {len(names)} 张识别图，当前共 {len(self.template_names)} 张")

    def capture_limit_region(self):
        """可选：框选当前选中识别图自己的搜索范围，不改动识别图"""
        if not self._require_edit():
            return
        hwnd = self._bound_hwnd()
        if not hwnd:
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            QMessageBox.warning(self, "请先截取识别图", "请先选中一张识别图，再设定它的限制区域。")
            return
        name = self.template_names[idx]
        try:
            try:
                tpl_h, tpl_w = load_template(
                    config.resolve_template(name, self._action_image_dir())
                ).shape[:2]
            except (FileNotFoundError, OSError):
                QMessageBox.warning(
                    self, "找不到识别图", f"识别图「{name}」文件不存在，请重新截取或删除对应卡片。"
                )
                return
            reg = self.template_regions.get(name)
            hint = list(reg) if reg and any(reg) else (
                list(self._current_template_rect)
                if len(self.template_names) == 1 and any(self._current_template_rect) else None
            )
            region = screenshot.capture_limit_region(
                hwnd, self._action_image_dir(), hint_rect=hint,
                min_size=(tpl_w, tpl_h), parent=self,
            )
            if region:
                self.template_regions[name] = list(region)
                self._refresh_tpl_region()
                self._commit_current_rule()
                self.log(f"识别图「{name}」限制区域已设为 {list(region)}（仅此图在此范围内查找）")
        except Exception as e:
            self.log("截取限制区域失败: " + str(e))

    def clear_limit_region(self):
        if not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        name = self.template_names[idx]
        self.template_regions.pop(name, None)
        self._refresh_tpl_region()
        self._commit_current_rule()
        self.log(f"已清空识别图「{name}」的限制区域（将在整个游戏客户区识别）")

    def capture_click_point(self):
        """点击图片：在目标图上点选；跟随识别图：在该图上点选；固定窗口：在游戏画面上点选"""
        if not self._require_edit():
            return
        if (self.combo_action.currentData() or "click") == "click_image":
            self._capture_action_click_point()
            return
        if (self.combo_click_basis.currentData() or "template") == "template":
            idx = self._selected_template
            if not (0 <= idx < len(self.template_names)):
                QMessageBox.warning(self, "请先选中识别图", "请先选中一张识别图，再在识别图上点选点击位置。")
                return
            name = self.template_names[idx]
            try:
                image = load_template(config.resolve_template(name, self._action_image_dir()))
            except (FileNotFoundError, OSError):
                QMessageBox.warning(
                    self, "找不到识别图", f"识别图「{name}」文件不存在，请重新截取或删除对应卡片。"
                )
                return
            point = screenshot.capture_template_click_point(
                image, self._action_image_dir(), name,
                initial_point=self.template_click_points.get(name), parent=self,
            )
            if point:
                self.template_click_points[name] = [int(point[0]), int(point[1])]
                self.spin_click_x.setValue(int(point[0]))
                self.spin_click_y.setValue(int(point[1]))
                self._commit_current_rule()
                self.log(
                    f"识别图「{name}」点击点已设为相对图左上角 ({point[0]}, {point[1]})，"
                    "运行时会跟随识别图移动"
                )
            return
        hwnd = self._bound_hwnd()
        if not hwnd:
            return
        try:
            hint = (
                self._current_template_rect
                if len(self.template_names) == 1 and any(self._current_template_rect) else None
            )
            initial = list(self._client_click_point) if self._has_click_point else None
            point = screenshot.capture_click_point(
                hwnd, self._action_image_dir(), hint_rect=hint,
                initial_point=initial, parent=self,
            )
            if point:
                self._has_click_point = True
                self._client_click_point = [int(point[0]), int(point[1])]
                self.spin_click_x.setValue(point[0])
                self.spin_click_y.setValue(point[1])
                self._commit_current_rule()
                self.log(
                    f"点击位置已设为相对客户区 ({point[0]}, {point[1]}){self._click_point_log_suffix()}"
                )
        except Exception as e:
            self.log("选取点击位置失败: " + str(e))

    def record_key(self):
        """弹出录制窗口，直接按物理按键自动填入按键名"""
        name = keycapture.capture_key(self)
        if name:
            self.edit_key.setText(name)
            self._commit_current_rule()
            self.log(f"按键已录制：{name}（可直接执行）")

    def open_template_folder(self):
        folder = config.profile_template_dir(self._action_image_dir())
        try:
            os.startfile(str(folder))
        except OSError as e:
            QMessageBox.information(self, "模板目录", f"{folder}\n（无法自动打开：{e}）")

    def open_instant_match(self):
        from .instant_match import InstantMatchDialog
        profile = getattr(self, "name", config.GLOBAL_TEMPLATE_DIR)
        InstantMatchDialog(self.app_window, profile, self).exec()

    def _load_rule_to_form(self, rule: dict):
        self._form_ready = False
        self.chk_enabled_rule.setChecked(bool(rule.get("enabled", True)))
        self.edit_rule_name.setText(str(rule.get("name", "")))
        self._current_template_rect = list(rule.get("template_rect", [0, 0, 0, 0]))
        self.spin_threshold.setValue(float(rule.get("threshold", self._default_threshold())))
        mode = str(rule.get("match_mode", "any") or "any").strip().lower()
        self.condition = rule.get("condition") if mode == "expr" else None
        try:
            self.not_confirm_ms = max(0, int(rule.get("not_confirm_ms", 0) or 0))
        except (TypeError, ValueError):
            self.not_confirm_ms = 0
        midx = self.combo_match_mode.findData(mode if mode in ("any", "all", "expr") else "any")
        self.combo_match_mode.blockSignals(True)
        self.combo_match_mode.setCurrentIndex(max(0, midx))
        self.combo_match_mode.blockSignals(False)
        self._refresh_match_logic()
        self.spin_delay_ms.setValue(int(rule.get("delay_ms", 0) or 0))

        templates = rule.get("templates") or ([rule["template"]] if rule.get("template") else [])
        self.template_names = [str(t).strip() for t in templates if str(t).strip()]
        action = rule.get("action", {})
        tts = rule.get("template_thresholds")
        self.template_thresholds = (
            {str(k): float(v) for k, v in tts.items() if str(k) in self.template_names}
            if isinstance(tts, dict) else {}
        )
        regs = rule.get("template_regions")
        self.template_regions = (
            {str(k): [int(v) for v in val]
             for k, val in regs.items()
             if str(k) in self.template_names and isinstance(val, (list, tuple)) and len(val) == 4}
            if isinstance(regs, dict) else {}
        )
        tcp = action.get("template_click_points")
        self.template_click_points = (
            {str(k): [int(v[0]), int(v[1])]
             for k, v in tcp.items()
             if str(k) in self.template_names and isinstance(v, (list, tuple)) and len(v) == 2}
            if isinstance(tcp, dict) else {}
        )
        basis = action.get("click_basis", "template")
        basis_idx = self.combo_click_basis.findData(basis if basis in ("template", "client") else "template")
        self.combo_click_basis.setCurrentIndex(max(0, basis_idx))

        atype = action.get("type", "click")
        idx = self.combo_action.findData(atype)
        self.combo_action.setCurrentIndex(idx if idx >= 0 else 0)
        self.edit_key.setText(str(action.get("key", "f1") or "f1"))
        point = action.get("click_point")
        has_point = isinstance(point, (list, tuple)) and len(point) == 2
        try:
            cx = max(0, int(point[0])) if has_point else 0
            cy = max(0, int(point[1])) if has_point else 0
        except (TypeError, ValueError):
            cx = cy = 0
            has_point = False
        self._has_click_point = has_point
        self._client_click_point = [cx, cy]
        self.spin_click_x.setValue(cx)
        self.spin_click_y.setValue(cy)
        self.spin_ox.setValue(int(action.get("offset_x", 0) or 0))
        self.spin_oy.setValue(int(action.get("offset_y", 0) or 0))
        self.spin_rx.setValue(max(0, int(action.get("offset_range_x", 0) or 0)))
        self.spin_ry.setValue(max(0, int(action.get("offset_range_y", 0) or 0)))
        self.action_template_name = str(action.get("action_template") or "").strip()
        reg = action.get("action_region")
        self.action_region = (
            [max(0, int(v)) for v in reg]
            if isinstance(reg, (list, tuple)) and len(reg) == 4 else [0, 0, 0, 0]
        )
        acp = action.get("action_click_point")
        self._action_click_point = (
            [max(0, int(acp[0])), max(0, int(acp[1]))]
            if isinstance(acp, (list, tuple)) and len(acp) == 2 else []
        )
        try:
            self.spin_action_threshold.setValue(
                max(0.50, min(1.00, float(action.get("action_threshold", 0.85) or 0.85)))
            )
        except (TypeError, ValueError):
            self.spin_action_threshold.setValue(0.85)
        try:
            self.spin_action_wait.setValue(
                max(0, min(60000, int(action.get("action_wait_ms", 3000) or 0)))
            )
        except (TypeError, ValueError):
            self.spin_action_wait.setValue(3000)
        self._refresh_action_image()

        self._load_extra_rule_fields(rule)
        self._refresh_template_cards(0)
        self._refresh_tpl_click()
        self._update_action_fields(skip_commit=True)
        self._form_ready = True
        if hasattr(self, "lbl_size_drift"):
            self.refresh_size_drift()

    def _commit_current_rule(self):
        if not self._can_commit_rule():
            return
        rule = self.rules[self._current_index]
        templates = [name.strip() for name in self.template_names if name.strip()]
        action = {
            "type": self.combo_action.currentData() or "click",
            "key": self.edit_key.text().strip().lower(),
            "click_point": list(self._client_click_point) if self._has_click_point else [],
            "click_basis": self.combo_click_basis.currentData() or "template",
            "template_click_points": {
                k: [int(v[0]), int(v[1])]
                for k, v in self.template_click_points.items()
                if k in templates and isinstance(v, (list, tuple)) and len(v) == 2
            },
            "offset_x": self.spin_ox.value(),
            "offset_y": self.spin_oy.value(),
            "offset_range_x": self.spin_rx.value(),
            "offset_range_y": self.spin_ry.value(),
            "action_template": self.action_template_name,
            "action_region": [int(v) for v in self.action_region],
            "action_threshold": self.spin_action_threshold.value(),
            "action_wait_ms": self.spin_action_wait.value(),
            "action_click_point": (
                [int(v) for v in self._action_click_point] if self._action_click_point else []
            ),
        }
        mode = self.combo_match_mode.currentData() or "any"
        rule.update({
            "name": self.edit_rule_name.text().strip() or self._rule_default_name(self._current_index),
            "enabled": self.chk_enabled_rule.isChecked(),
            "templates": templates,
            "template": templates[0] if templates else "",
            "template_rect": [int(v) for v in self._current_template_rect],
            "template_regions": {
                k: [int(v) for v in val]
                for k, val in self.template_regions.items()
                if k in templates and isinstance(val, (list, tuple)) and len(val) == 4 and any(val)
            },
            "threshold": self.spin_threshold.value(),
            "match_mode": mode,
            "condition": self.condition if mode == "expr" else None,
            "not_confirm_ms": self.not_confirm_ms,
            "delay_ms": self.spin_delay_ms.value(),
            "template_thresholds": {
                k: round(max(0.50, min(1.00, float(v))), 2)
                for k, v in self.template_thresholds.items()
                if k in templates and 0.50 <= float(v) <= 1.00
                and abs(float(v) - self.spin_threshold.value()) > 1e-6
            },
            "action": action,
        })
        self._commit_extra_rule_fields(rule, action, templates)
        self._after_commit_rule()


