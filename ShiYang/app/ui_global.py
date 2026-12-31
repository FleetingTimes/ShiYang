"""全局抢占检测页面。"""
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

from . import config, screenshot, theme
from .ui_common import (
    _build_match_logic_row, _folder_open_icon, _small_spin, _template_threshold_spin,
    _hide_spin_buttons, _StepStrip, _TemplateCard,
)
from .ui_mixins import _ActionImageMixin, _RuleEditorMixin
from .widgets import SectionCard

class GlobalDetectPage(_RuleEditorMixin, _ActionImageMixin, QWidget):
    """全局抢占检测：独立于脚本流程，所有脚本运行时优先检测弹窗等内容，命中后返回原位继续"""

    is_global_page = True

    def _action_image_dir(self) -> str:
        return config.GLOBAL_TEMPLATE_DIR

    def __init__(self, cfg: dict, app_window, parent=None):
        super().__init__(parent)
        self._editable = False  # 默认只读，防误触；点「编辑」后解锁全局规则修改
        self._edit_controls = []
        self.cfg = config.normalize_global_detect(cfg)
        self.rules = copy.deepcopy(self.cfg["rules"])
        self.app_window = app_window
        self._current_index = 0 if self.rules else -1
        self._current_template_rect = list(self.rules[0].get("template_rect", [0, 0, 0, 0])) if self.rules else [0, 0, 0, 0]
        self._has_click_point = False
        self._client_click_point = [0, 0]
        self.action_template_name = ""
        self.action_region = [0, 0, 0, 0]
        self._action_click_point = []
        self._current_action_rect = [0, 0, 0, 0]
        self.condition = None
        self.not_confirm_ms = 0
        self._form_ready = False
        self.template_names = []
        self.template_thresholds = {}
        self.template_regions = {}
        self.template_click_points = {}
        self._selected_template = -1
        self._build_ui()
        self._form_ready = True
        self._refresh_rule_list()
        if self.rules:
            self._load_rule_to_form(self.rules[0])

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(5)

        row = QHBoxLayout()
        row.setSpacing(6)
        title = QLabel("全局")
        theme.apply_role(title, "page_title")
        row.addWidget(title)
        self.lbl_readonly_badge = StatusBadge("只读", "readonly")
        row.addWidget(self.lbl_readonly_badge)
        self.lbl_bind = QLabel("窗口：未绑定")
        self.lbl_bind.setMaximumWidth(170)
        theme.apply_role(self.lbl_bind, "muted")
        self.btn_goto_bind = QPushButton("去绑定")
        self.btn_goto_bind.clicked.connect(self.app_window.goto_settings)
        row.addWidget(self.lbl_bind)
        row.addWidget(self.btn_goto_bind)
        row.addStretch(1)
        self.chk_enabled = QCheckBox("启用全局检测")
        self.chk_enabled.setChecked(bool(self.cfg.get("enabled", True)))
        self.chk_enabled.setToolTip("总开关：关闭后所有脚本均不进行全局抢占检测")
        row.addWidget(self.chk_enabled)
        row.addWidget(QLabel("冷却"))
        self.spin_cooldown = QSpinBox()
        self.spin_cooldown.setRange(0, 60000)
        self.spin_cooldown.setValue(int(self.cfg.get("cooldown_ms", 800)))
        self.spin_cooldown.setFixedWidth(62)
        self.spin_cooldown.setSuffix("ms")
        self.spin_cooldown.setToolTip("全局动作执行完成后的冷却时间，期间不检测全局，防同一次弹窗连续触发")
        row.addWidget(self.spin_cooldown)
        self.btn_edit_mode = QPushButton("编辑")
        self.btn_edit_mode.setObjectName("EditModeBtn")
        self.btn_edit_mode.setCheckable(True)
        self.btn_edit_mode.setToolTip(
            "默认只读防误触；点「编辑」后解锁全局规则与参数修改，离开页面或关闭程序时自动上锁并保存"
        )
        self.btn_edit_mode.clicked.connect(self.toggle_edit_mode)
        row.addWidget(self.btn_edit_mode)
        layout.addLayout(row)

        bar = QFrame()
        bar.setObjectName("FlowBar")
        bar.setFixedHeight(44)
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(5, 4, 5, 4)
        bar_lay.setSpacing(4)
        strip_scroll = QScrollArea()
        strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        strip_scroll.setWidgetResizable(True)
        strip_scroll.setMaximumHeight(34)
        strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        strip_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        strip_host = QWidget()
        strip_lay = QHBoxLayout(strip_host)
        strip_lay.setContentsMargins(0, 0, 0, 0)
        self.rule_list = _StepStrip(strip_host)
        strip_lay.addWidget(self.rule_list)
        strip_scroll.setWidget(strip_host)
        self.rule_list.currentRowChanged.connect(self.on_rule_selected)
        bar_lay.addWidget(strip_scroll, 1)
        self._rule_edit_buttons = []
        for text, fn, tip in (
            ("＋", self.add_rule, "新增全局规则（按顺序匹配，第一条命中即执行）"),
            ("－", self.remove_rule, "删除选中全局规则"),
        ):
            btn = QPushButton(text)
            btn.setFixedWidth(26)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            bar_lay.addWidget(btn)
            self._rule_edit_buttons.append(btn)
        layout.addWidget(bar)

        mid = QHBoxLayout()
        mid.setSpacing(8)

        card_action = QFrame()
        card_action.setObjectName("EditCard")
        left = QVBoxLayout(card_action)
        left.setContentsMargins(8, 6, 8, 6)
        left.setSpacing(3)
        cap_title = QLabel("全局规则与执行动作")
        cap_title.setObjectName("CardTitle")
        left.addWidget(cap_title)

        form = QFormLayout()
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.chk_enabled_rule = QCheckBox("启用")
        self.edit_rule_name = QLineEdit()
        self.edit_rule_name.setPlaceholderText("规则名：弹窗关闭 …")
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(self.chk_enabled_rule)
        row.addWidget(self.edit_rule_name, 1)
        form.addRow("规则:", row)

        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.50, 1.00)
        self.spin_threshold.setSingleStep(0.01)
        self.spin_threshold.setValue(0.90)
        self.spin_threshold.setFixedWidth(60)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel("置信度"))
        row.addWidget(self.spin_threshold)
        row.addStretch(1)
        row.addWidget(QLabel("默认 0.90，降低误报"))
        form.addRow("检查:", row)

        self.combo_action = QComboBox()
        self.combo_action.addItem("click", "click")
        self.combo_action.addItem("key", "key")
        self.combo_action.addItem("点击图片", "click_image")
        self.combo_action.setFixedWidth(72)
        self.combo_action.setToolTip(
            "命中后动作：click 点固定位置/识别图点 / key 键盘按键或组合键（如 ctrl+shift+f1） / "
            "点击图片：再识别另一张单独设置的目标图片并点击它（可设限制范围）"
        )
        self.combo_action.currentIndexChanged.connect(self._update_action_fields)
        self._build_action_image_widgets(form)

        self._offsets_expanded = False
        self.click_tools_box = QWidget()
        tools_row = QHBoxLayout(self.click_tools_box)
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(4)
        btn_pick_point = QPushButton("选取")
        btn_pick_point.setToolTip("在游戏窗口画面中点选全局动作的点击位置")
        btn_pick_point.clicked.connect(self.capture_click_point)
        self._btn_pick_point = btn_pick_point
        self.btn_expand_offsets = QPushButton("+")
        self.btn_expand_offsets.setFixedWidth(22)
        self.btn_expand_offsets.setToolTip("展开随机偏移与固定偏移")
        self.btn_expand_offsets.clicked.connect(self._toggle_offsets_expanded)
        tools_row.addWidget(btn_pick_point)
        tools_row.addWidget(self.btn_expand_offsets)

        self.key_box = QWidget()
        key_row = QHBoxLayout(self.key_box)
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(4)
        self.edit_key = QLineEdit("f1")
        self.edit_key.setFixedWidth(112)
        self.edit_key.setToolTip("单键或组合键，如 f1、esc、ctrl+shift+f1；也可点「录制按键」直接按物理键")
        self.edit_key.textChanged.connect(self._commit_current_rule)
        btn_record_key = QPushButton("录制按键")
        btn_record_key.clicked.connect(self.record_key)
        key_row.addWidget(self.edit_key)
        key_row.addWidget(btn_record_key)

        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.combo_action)
        row.addWidget(self.click_tools_box)
        row.addWidget(self.key_box)
        row.addStretch(1)
        form.addRow("动作:", row)
        # 「点击图片」的目标图工具独立成行：和动作下拉挤在一行会撑宽左卡片、挤窄右侧识别区
        ci_tools_row = QHBoxLayout()
        ci_tools_row.setContentsMargins(0, 0, 0, 0)
        ci_tools_row.addWidget(self.click_image_tools_box, 0, Qt.AlignmentFlag.AlignLeft)
        ci_tools_row.addStretch(1)
        form.addRow(ci_tools_row)
        self._add_action_image_row(form)

        self._build_click_coord_row(form)

        self.offset_box = QWidget()
        offset_row = QHBoxLayout(self.offset_box)
        offset_row.setContentsMargins(0, 0, 0, 0)
        offset_row.setSpacing(4)
        self.spin_rx = QSpinBox()
        self.spin_rx.setRange(0, 500)
        self.spin_rx.setFixedWidth(46)
        self.spin_ry = QSpinBox()
        self.spin_ry.setRange(0, 500)
        self.spin_ry.setFixedWidth(46)
        offset_row.addWidget(QLabel("X"))
        offset_row.addWidget(self.spin_rx)
        offset_row.addWidget(QLabel("Y"))
        offset_row.addWidget(self.spin_ry)
        offset_row.addStretch(1)
        offset_row.addWidget(QLabel("± 随机偏移"))
        form.addRow("偏移(±):", self.offset_box)
        self.lbl_offset = form.labelForField(self.offset_box)

        self.fixed_offset_box = QWidget()
        fixed_row = QHBoxLayout(self.fixed_offset_box)
        fixed_row.setContentsMargins(0, 0, 0, 0)
        fixed_row.setSpacing(4)
        self.spin_ox = QSpinBox()
        self.spin_ox.setRange(-9999, 9999)
        self.spin_ox.setFixedWidth(52)
        self.spin_oy = QSpinBox()
        self.spin_oy.setRange(-9999, 9999)
        self.spin_oy.setFixedWidth(52)
        self.spin_ox.valueChanged.connect(self._commit_current_rule)
        self.spin_oy.valueChanged.connect(self._commit_current_rule)
        fixed_row.addWidget(QLabel("X"))
        fixed_row.addWidget(self.spin_ox)
        fixed_row.addWidget(QLabel("Y"))
        fixed_row.addWidget(self.spin_oy)
        fixed_row.addStretch(1)
        fixed_row.addWidget(QLabel("固定偏移（可正可负）"))
        form.addRow("固定偏移:", self.fixed_offset_box)
        self.lbl_fixed_offset = form.labelForField(self.fixed_offset_box)

        self.spin_delay_ms = QSpinBox()
        self.spin_delay_ms.setRange(0, 60000)
        self.spin_delay_ms.setFixedWidth(64)
        self.spin_delay_ms.setToolTip("全局识别命中后等待多少毫秒再执行动作；0=立即执行")
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.spin_delay_ms)
        row.addWidget(QLabel("ms"))
        row.addStretch(1)
        row.addWidget(QLabel("命中后等待再执行"))
        form.addRow("命中延时:", row)

        self.combo_injection = QComboBox()
        self.combo_injection.addItem("继承全局设置", "")
        self.combo_injection.addItem("message（不抢鼠标）", "message")
        self.combo_injection.addItem("sendinput（前台输入）", "sendinput")
        self.combo_injection.setFixedWidth(145)
        self.combo_injection.setToolTip(
            "系统弹窗若对 window message 无响应，可单独给全局动作指定 sendinput"
        )
        form.addRow("注入方式:", self.combo_injection)
        left.addLayout(form)
        left.addStretch(1)

        self.lbl_hint = QLabel()
        theme.apply_role(self.lbl_hint, "hint_box")
        self.lbl_hint.setWordWrap(True)
        left.addWidget(self.lbl_hint)
        self._update_hint()
        self.chk_enabled.toggled.connect(lambda _v: self._update_hint())
        self.spin_cooldown.valueChanged.connect(lambda _v: self._update_hint())
        self._update_action_fields()

        card_recognize = QFrame()
        card_recognize.setObjectName("EditCard")
        right = QVBoxLayout(card_recognize)
        right.setContentsMargins(8, 6, 8, 6)
        right.setSpacing(3)
        rec_title = QLabel("识别条件与限制区域")
        rec_title.setObjectName("CardTitle")
        right.addWidget(rec_title)

        form2 = QFormLayout()
        form2.setVerticalSpacing(4)
        form2.setHorizontalSpacing(6)
        form2.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        sub_match = QLabel("识别判定（本条规则所有识别图共用）")
        sub_match.setWordWrap(True)
        theme.apply_role(sub_match, "section_title")
        form2.addRow(sub_match)
        self.combo_match_mode, self.btn_match_condition, self.lbl_match_summary, self.lbl_match_row = (
            _build_match_logic_row(form2, self)
        )
        self.combo_match_mode.currentIndexChanged.connect(self._on_match_mode_changed)
        self.btn_match_condition.clicked.connect(self.edit_match_condition)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        theme.apply_role(sep, "hint")
        form2.addRow(sep)
        sub_tpl = QLabel("识别图与限制区域（当前选中图）")
        sub_tpl.setWordWrap(True)
        theme.apply_role(sub_tpl, "section_title")
        form2.addRow(sub_tpl)

        tpl_scroll = QScrollArea()
        tpl_scroll.setFrameShape(QFrame.Shape.NoFrame)
        tpl_scroll.setWidgetResizable(True)
        tpl_scroll.setMaximumHeight(96)
        tpl_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tpl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        tpl_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        tpl_host = QWidget()
        self.tpl_cards_layout = QHBoxLayout(tpl_host)
        self.tpl_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.tpl_cards_layout.setSpacing(4)
        tpl_scroll.setWidget(tpl_host)
        form2.addRow("识别图:", tpl_scroll)
        row = QHBoxLayout()
        row.setSpacing(4)
        btn_cap_tpl = QPushButton("截取识别图")
        btn_cap_tpl.clicked.connect(self.capture_template)
        btn_import_tpl = QPushButton(_folder_open_icon(), "")
        btn_import_tpl.setFixedWidth(26)
        btn_import_tpl.setToolTip("从文件选择识别图（支持多选，将复制进 assets/templates/_global/）")
        btn_import_tpl.clicked.connect(self.import_templates_from_files)
        btn_del_tpl = QPushButton("删除选中图")
        btn_del_tpl.clicked.connect(self.remove_template)
        btn_folder = QPushButton("模板目录")
        btn_folder.clicked.connect(self.open_template_folder)
        btn_instant = QPushButton("即时试匹配")
        btn_instant.setToolTip("抓取当前游戏画面，实时显示各识别图置信度与命中框，不执行动作")
        btn_instant.clicked.connect(self.open_instant_match)
        row.addWidget(btn_cap_tpl)
        row.addWidget(btn_import_tpl)
        row.addWidget(btn_del_tpl)
        row.addStretch(1)
        form2.addRow(row)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(btn_folder)
        row.addWidget(btn_instant)
        row.addStretch(1)
        form2.addRow(row)

        self.spin_tpl_threshold = _template_threshold_spin(self)
        self.spin_tpl_threshold.valueChanged.connect(self._on_tpl_threshold_changed)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.spin_tpl_threshold)
        hint_tpl_thr = QLabel("0=跟随规则置信度")
        theme.apply_role(hint_tpl_thr, "hint")
        row.addWidget(hint_tpl_thr)
        row.addStretch(1)
        form2.addRow("单图阈值:", row)

        self.btn_cap_region = QPushButton("框选区域")
        self.btn_cap_region.clicked.connect(self.capture_limit_region)
        self.btn_cap_region.setToolTip("从游戏窗口框选当前选中识别图的搜索范围")
        self.btn_clear_region = QPushButton("清空")
        self.btn_clear_region.clicked.connect(self.clear_limit_region)
        self.btn_apply_region_all = QPushButton("应用到全部")
        self.btn_apply_region_all.clicked.connect(self.apply_region_to_all)
        self.btn_apply_region_all.setToolTip("把当前选中图的限制区域复制到本条全局规则的全部识别图")
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.btn_cap_region)
        row.addWidget(self.btn_clear_region)
        row.addWidget(self.btn_apply_region_all)
        row.addStretch(1)
        form2.addRow("限制区域:", row)

        self.region_inputs = [_small_spin(self, width=38) for _ in range(4)]
        for spin in self.region_inputs:
            spin.setToolTip("当前选中识别图的搜索范围；0 表示不限制该方向")
            spin.valueChanged.connect(self._on_tpl_region_changed)
        self.region_coord_box = QWidget()
        region_row = QHBoxLayout(self.region_coord_box)
        region_row.setContentsMargins(0, 0, 0, 0)
        region_row.setSpacing(3)
        for label, spin in zip("左上宽高", self.region_inputs):
            region_row.addWidget(QLabel(label))
            region_row.addWidget(spin)
        region_row.addStretch(1)
        form2.addRow("坐标:", self.region_coord_box)
        form2_host = QWidget()
        form2_host.setLayout(form2)
        form2_scroll = QScrollArea()
        form2_scroll.setFrameShape(QFrame.Shape.NoFrame)
        form2_scroll.setWidgetResizable(True)
        form2_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form2_scroll.setWidget(form2_host)
        right.addWidget(form2_scroll, 1)

        lbl_rec_hint = QLabel("组合判定对本条规则全部识别图生效；单图阈值与限制区域归属当前选中图，留 0 则识别整个客户区。识别图保存在 assets/templates/_global/。")
        theme.apply_role(lbl_rec_hint, "hint_box")
        lbl_rec_hint.setWordWrap(True)
        right.addWidget(lbl_rec_hint)

        self.card_action = card_action
        self.card_recognize = card_recognize
        mid.addWidget(card_action, 330)
        mid.addWidget(card_recognize, 370)
        layout.addLayout(mid, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.lbl_state = StatusBadge("未运行", "idle")
        self.lbl_state.setObjectName("RunState")
        row.addWidget(self.lbl_state)
        row.addStretch(1)
        btn_save = QPushButton("保存配置")
        btn_save.clicked.connect(self.save)
        row.addWidget(btn_save)
        layout.addLayout(row)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(58)
        self.log_view.setMaximumHeight(74)
        layout.addWidget(self.log_view)
        _hide_spin_buttons(self)
        self._collect_edit_controls(card_action, card_recognize)
        self._apply_edit_mode()

    def _collect_edit_controls(self, card_action, card_recognize):
        controls = []
        for root in (card_action, card_recognize):
            for w in root.findChildren(QWidget):
                if isinstance(w, (QAbstractButton, QLineEdit, QAbstractSpinBox, QComboBox)):
                    if not w.property("browse_only") and not w.property("edit_only"):
                        controls.append(w)
        controls += [self.chk_enabled, self.spin_cooldown]
        controls += list(self._rule_edit_buttons)
        seen, unique = set(), []
        for w in controls:
            if id(w) not in seen:
                seen.add(id(w))
                unique.append(w)
        self._edit_controls = unique

    def is_edit_mode(self) -> bool:
        return bool(self._editable)

    def set_edit_mode(self, enabled: bool, notify: bool = True) -> bool:
        enabled = bool(enabled)
        if enabled == self._editable:
            return True
        if not enabled:
            self._commit_current_rule()
            self.app_window.save_global_detect(self.current_config())
        self._editable = enabled
        self._apply_edit_mode()
        if notify:
            self.log(
                "已进入全局编辑模式，修改会在点「完成编辑」、离开本页或关闭程序时保存"
                if enabled else "已退出全局编辑模式（只读），配置已保存"
            )
        return True

    def toggle_edit_mode(self):
        self.set_edit_mode(not self._editable)

    def _require_edit(self) -> bool:
        return bool(self._editable)

    def _can_commit_rule(self) -> bool:
        return bool(self._editable and super()._can_commit_rule())

    def _apply_edit_mode(self):
        editable = self._editable
        self.btn_edit_mode.blockSignals(True)
        self.btn_edit_mode.setChecked(editable)
        self.btn_edit_mode.setText("完成编辑" if editable else "编辑")
        self.btn_edit_mode.blockSignals(False)
        self.lbl_readonly_badge.setText("编辑中" if editable else "只读")
        self.lbl_readonly_badge.set_state("editing" if editable else "readonly")
        for card in (self.card_action, self.card_recognize):
            card.setProperty("readonly", not editable)
            card.style().unpolish(card)
            card.style().polish(card)
        for w in getattr(self, "_edit_controls", []):
            w.setEnabled(editable)
        if hasattr(self, "tpl_cards_layout"):
            for i in range(self.tpl_cards_layout.count()):
                card = self.tpl_cards_layout.itemAt(i).widget()
                if card is None:
                    continue
                btn = card.findChild(QPushButton)
                if btn is not None and btn.property("edit_only"):
                    btn.setVisible(editable)
        self._update_action_fields(skip_commit=True)

    def _refresh_template_card_extras(self, card, name: str):
        if name in self.template_thresholds:
            card.setToolTip(f"{name}\n独立阈值：{self.template_thresholds[name]:.2f}")
        del_btn = card.findChild(QPushButton)
        if del_btn is not None and del_btn.property("edit_only"):
            del_btn.setVisible(self._editable)

    # --- 公共规则编辑基类钩子 ---
    def _load_extra_rule_fields(self, rule: dict):
        idx = self.combo_injection.findData(
            str(rule.get("action", {}).get("injection", "") or "")
        )
        self.combo_injection.setCurrentIndex(max(0, idx))

    def _commit_extra_rule_fields(self, rule: dict, action: dict, templates: list):
        action["key"] = self.edit_key.text().strip() or "f1"
        action["injection"] = self.combo_injection.currentData() or ""

    def _refresh_selected_template_extras(self):
        self._refresh_tpl_threshold()
        self._refresh_tpl_region()
        self._refresh_tpl_click()

    def _after_commit_rule(self):
        self._refresh_rule_list()

    def _update_hint(self):
        if not self.chk_enabled.isChecked():
            self.lbl_hint.setText("全局检测已关闭，所有脚本均不会被全局规则打断。")
        else:
            self.lbl_hint.setText(
                f"所有脚本运行中优先检测全局规则；命中后执行动作并冷却 {self.spin_cooldown.value()}ms，"
                "再返回原步骤原位继续（不消耗当前步检查次数与执行次数）。"
            )

    def set_running_state(self, text: str = ""):
        if text:
            self.lbl_state.setText(text)
            self.lbl_state.set_state("ok")
        elif not self.chk_enabled.isChecked():
            self.lbl_state.setText("全局检测已关闭")
            self.lbl_state.set_state("idle")
        else:
            self.lbl_state.setText("全局检测已启用")
            self.lbl_state.set_state("warn")

    def _refresh_rule_list(self, select_index=None):
        self._form_ready = False
        if select_index is not None:
            if not self.rules:
                self._current_index = -1  # 0 条规则时不能钳成 0
            else:
                self._current_index = max(0, min(select_index, len(self.rules) - 1))
        elif not (0 <= self._current_index < len(self.rules)):
            self._current_index = len(self.rules) - 1
        self.rule_list.set_steps(self.rules, self._current_index)
        self._form_ready = True

    def add_rule(self):
        if not self._require_edit():
            return
        self._commit_current_rule()
        rule = config.new_global_rule(f"全局处理{len(self.rules) + 1}")
        self.rules.append(rule)
        self._refresh_rule_list(len(self.rules) - 1)
        self._load_rule_to_form(rule)

    def remove_rule(self):
        if not self._require_edit() or not (0 <= self._current_index < len(self.rules)):
            return
        removed = self.rules.pop(self._current_index)
        self._refresh_rule_list()
        if self.rules:
            self._load_rule_to_form(self.rules[self._current_index])
        self.log(f"已删除全局规则：{removed.get('name', '')}")

    def current_config(self) -> dict:
        self._commit_current_rule()
        return {
            "enabled": self.chk_enabled.isChecked(),
            "cooldown_ms": self.spin_cooldown.value(),
            "rules": copy.deepcopy(self.rules),
        }

    def save(self):
        cfg = self.current_config()
        self.app_window.save_global_detect(cfg)
        self.log("配置已保存到 %APPDATA%\\ShiYang\\global.json")
        self.set_running_state()

    def load_config(self, cfg: dict):
        """导入配置包后原地刷新全局页"""
        self.cfg = config.normalize_global_detect(cfg)
        self.rules = copy.deepcopy(self.cfg["rules"])
        self._current_index = 0 if self.rules else -1
        self._current_template_rect = (
            list(self.rules[0].get("template_rect", [0, 0, 0, 0])) if self.rules else [0, 0, 0, 0]
        )
        self.chk_enabled.setChecked(self.cfg["enabled"])
        self.spin_cooldown.setValue(self.cfg["cooldown_ms"])
        self._refresh_rule_list(0 if self.rules else -1)
        if self.rules:
            self._load_rule_to_form(self.rules[0])
        self._apply_edit_mode()
        self.set_running_state()


