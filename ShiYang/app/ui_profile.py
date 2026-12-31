"""脚本页 ProfilePage：规则编辑、模板卡片、参数方案与运行控制。

从 ui.py 拆出；ui.py 仍重导出 ProfilePage，既有 ui.ProfilePage 引用不变。
"""
import copy

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from . import config, template_meta, theme, window
from .worker import AutomationWorker
from .widgets import PillTabs, StatusBadge
from .ui_common import (
    _StepStrip, _build_match_logic_row, _folder_open_icon, _hide_spin_buttons, _small_spin,
    _template_threshold_spin,
)
from .ui_mixins import _ActionImageMixin, _RuleEditorMixin


class ProfilePage(_RuleEditorMixin, _ActionImageMixin, QWidget):
    """具体功能/脚本页：脚本模板目录、限制区域、截图建模板、多步骤规则"""

    def __init__(self, name: str, cfg: dict, app_window, parent=None):
        super().__init__(parent)
        self.name = name
        self._editable = False  # 默认只读，防误触；点「编辑」后解锁配置控件
        norm = config.normalize_profile(cfg)
        self.active_variant = str(norm.get("active_variant", "") or config.DEFAULT_VARIANT_NAME)
        self.variants = copy.deepcopy(norm.get("variants", {}))
        self.cfg = config.effective_profile(norm)
        self.cfg["active_variant"] = self.active_variant
        self.cfg["variants"] = self.variants
        self.base_profile_cfg = config.effective_profile({**norm, "active_variant": ""})
        self.rules = copy.deepcopy(self.cfg["rules"])
        self.app_window = app_window
        self.worker = None
        self._last_elapsed = 0.0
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
        self.template_jumps = {}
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

        # 顶部：脚本标题 + 绑定状态 + 运行参数
        row = QHBoxLayout()
        row.setSpacing(6)
        self.lbl_title = QLabel(self.name)
        self.lbl_title.setMaximumWidth(160)
        self.lbl_title.setToolTip(self.name)
        theme.apply_role(self.lbl_title, "page_title")
        row.addWidget(self.lbl_title)
        self.lbl_readonly_badge = StatusBadge("只读", "readonly")
        row.addWidget(self.lbl_readonly_badge)
        self.lbl_bind = QLabel("窗口：未绑定")
        self.lbl_bind.setMaximumWidth(190)
        theme.apply_role(self.lbl_bind, "muted")
        self.btn_goto_bind = QPushButton("去绑定")
        self.btn_goto_bind.clicked.connect(self.app_window.goto_settings)
        row.addWidget(self.lbl_bind)
        row.addWidget(self.btn_goto_bind)
        row.addStretch(1)
        row.addWidget(QLabel("全局间隔"))
        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(50, 10000)
        self.spin_interval.setValue(int(self.cfg["interval_ms"]))
        self.spin_interval.setFixedWidth(60)
        self.spin_interval.setSuffix("ms")
        self.spin_interval.setToolTip("未单独设置检查间隔的步骤使用此默认间隔")
        row.addWidget(self.spin_interval)
        self.chk_loop = QCheckBox("轮转")
        self.chk_loop.setChecked(bool(self.cfg.get("loop_enabled", False)))
        self.chk_loop.toggled.connect(self._on_loop_toggled)
        row.addWidget(self.chk_loop)
        self.spin_loop = QSpinBox()
        self.spin_loop.setRange(1, 9999)
        self.spin_loop.setValue(int(self.cfg.get("loop_count", 1)))
        self.spin_loop.setFixedWidth(44)
        self.spin_loop.setEnabled(self.chk_loop.isChecked())
        row.addWidget(self.spin_loop)
        row.addWidget(QLabel("遍"))
        self.chk_global_detect = QCheckBox("全局检测")
        self.chk_global_detect.setChecked(bool(self.cfg.get("global_detect", True)))
        self.chk_global_detect.setToolTip(
            "本脚本运行时启用「全局」页的抢占检测：出现弹窗等内容时先执行对应动作，再返回本脚本原位继续"
        )
        row.addWidget(self.chk_global_detect)
        layout.addLayout(row)

        # 参数方案栏：同一脚本保存多套完整参数，识别图共用本脚本模板目录
        vrow = QHBoxLayout()
        vrow.setSpacing(4)
        vrow.addWidget(QLabel("参数方案"))
        self.combo_variant = QComboBox()
        self.combo_variant.setFixedWidth(136)
        self.combo_variant.setToolTip("同一脚本的多套参数方案；切换后立即按该方案运行，识别图共用本脚本模板目录")
        self.combo_variant.currentIndexChanged.connect(self._on_variant_selected)
        vrow.addWidget(self.combo_variant)
        self.pill_variants = PillTabs(self)
        self.pill_variants.selected.connect(self._on_pill_variant)
        vrow.addWidget(self.pill_variants)
        self.btn_variant_save = QPushButton("另存为")
        self.btn_variant_save.setToolTip("把当前全部步骤与运行参数另存为新方案")
        self.btn_variant_save.clicked.connect(self.save_variant_as)
        self.btn_variant_rename = QPushButton("重命名")
        self.btn_variant_rename.clicked.connect(self.rename_variant)
        self.btn_variant_delete = QPushButton("删除")
        self.btn_variant_delete.clicked.connect(self.delete_variant)
        for btn in (self.btn_variant_save, self.btn_variant_rename, self.btn_variant_delete):
            btn.setFixedWidth(56)
            vrow.addWidget(btn)
        self.lbl_variant_hint = QLabel("识别图共用本脚本模板目录")
        theme.apply_role(self.lbl_variant_hint, "hint")
        vrow.addWidget(self.lbl_variant_hint, 1)
        self.btn_edit_mode = QPushButton("编辑")
        self.btn_edit_mode.setObjectName("EditModeBtn")
        self.btn_edit_mode.setCheckable(True)
        self.btn_edit_mode.setToolTip(
            "默认只读防误触；点「编辑」后解锁步骤与参数修改，离开页面或开始运行时自动上锁"
        )
        self.btn_edit_mode.clicked.connect(self.toggle_edit_mode)
        vrow.addWidget(self.btn_edit_mode)
        layout.addLayout(vrow)
        self._refresh_variant_bar()

        # 步骤流程条：横向步骤芯片，直观展示顺序与跳转关系
        bar = QFrame()
        bar.setObjectName("FlowBar")
        bar.setFixedHeight(50)
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(5, 4, 5, 4)
        bar_lay.setSpacing(4)
        strip_scroll = QScrollArea()
        strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        strip_scroll.setWidgetResizable(True)
        strip_scroll.setMaximumHeight(40)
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
            ("＋", self.add_rule, "新增规则"),
            ("－", self.remove_rule, "删除选中规则"),
            ("←", lambda: self.move_rule(-1), "上移选中规则"),
            ("→", lambda: self.move_rule(1), "下移选中规则"),
        ):
            btn = QPushButton(text)
            btn.setFixedWidth(26)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            bar_lay.addWidget(btn)
            self._rule_edit_buttons.append(btn)
        layout.addWidget(bar)

        # 编辑区：左「步骤与执行动作」（置信度/上限下方即执行动作）+ 右「识别图与限制区域」
        mid = QHBoxLayout()
        mid.setSpacing(8)

        card_action = QFrame()
        card_action.setObjectName("EditCard")
        left = QVBoxLayout(card_action)
        left.setContentsMargins(8, 6, 8, 6)
        left.setSpacing(3)
        cap_title = QLabel("步骤与执行动作")
        cap_title.setObjectName("CardTitle")
        left.addWidget(cap_title)

        form = QFormLayout()
        self.form_action = form
        form.setVerticalSpacing(3)
        form.setHorizontalSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.chk_enabled_rule = QCheckBox("启用")
        self.chk_enabled = self.chk_enabled_rule  # 兼容旧控件名
        self.edit_rule_name = QLineEdit()
        self.edit_rule_name.setPlaceholderText("步骤名：开始 / 奖励 …")
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(self.chk_enabled)
        row.addWidget(self.edit_rule_name, 1)
        form.addRow("规则:", row)

        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.50, 1.00)
        self.spin_threshold.setSingleStep(0.01)
        self.spin_threshold.setValue(0.85)
        self.spin_threshold.setFixedWidth(60)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel("置信度"))
        row.addWidget(self.spin_threshold)
        row.addStretch(1)
        form.addRow("识别:", row)

        self.combo_action = QComboBox()
        self.combo_action.addItem("click", "click")
        self.combo_action.addItem("key", "key")
        self.combo_action.addItem("点击图片", "click_image")
        self.combo_action.addItem("执行脚本方案", "run_profile")
        self.combo_action.addItem("纯分流", "none")
        self.combo_action.setFixedWidth(98)
        self.combo_action.setToolTip(
            "命中后动作：click 点固定位置/识别图点 / key 键盘按键或组合键（如 ctrl+shift+f1） / "
            "点击图片：再识别另一张单独设置的目标图片并点击它（可设限制范围）/ "
            "执行脚本方案：调用另一个脚本的指定参数方案，跑完指定遍数后自动返回本流程 / 纯分流：不执行动作"
        )
        self.combo_action.currentIndexChanged.connect(self._update_action_fields)
        self.lbl_none_hint = QLabel("仅识别分流，不注入输入")
        theme.apply_role(self.lbl_none_hint, "hint")
        self.lbl_none_hint.setVisible(False)
        self._build_action_image_widgets(form)
        self._build_run_profile_widgets(form)

        self._offsets_expanded = False
        self.click_tools_box = QWidget()
        tools_row = QHBoxLayout(self.click_tools_box)
        tools_row.setContentsMargins(0, 0, 0, 0)
        tools_row.setSpacing(4)
        btn_pick_point = QPushButton("选取")
        btn_pick_point.setToolTip("在游戏窗口画面中点选点击位置")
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
        row.addWidget(self.lbl_none_hint)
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
        self.offset_box.setToolTip("每次点击在 X/Y ± 范围内独立随机，与下方固定偏移叠加")
        offset_row.addWidget(QLabel("X"))
        offset_row.addWidget(self.spin_rx)
        offset_row.addWidget(QLabel("Y"))
        offset_row.addWidget(self.spin_ry)
        offset_row.addStretch(1)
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
        hint_fixed = QLabel("固定偏移（可正可负）")
        theme.apply_role(hint_fixed, "hint")
        fixed_row.addWidget(hint_fixed)
        form.addRow("固定偏移:", self.fixed_offset_box)
        self.lbl_fixed_offset = form.labelForField(self.fixed_offset_box)

        self.spin_delay_ms = QSpinBox()
        self.spin_delay_ms.setRange(0, 60000)
        self.spin_delay_ms.setValue(0)
        self.spin_delay_ms.setFixedWidth(64)
        self.spin_delay_ms.setToolTip("识别命中后等待多少毫秒再执行动作或跳转；0=立即执行")
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.spin_delay_ms)
        row.addWidget(QLabel("ms"))
        row.addStretch(1)
        hint = QLabel("识别命中后等待再执行")
        theme.apply_role(hint, "hint")
        row.addWidget(hint)
        form.addRow("命中延时:", row)

        self.combo_jump = QComboBox()
        self.combo_jump.setFixedWidth(145)
        self.combo_jump.setToolTip(
            "命中后跳转到指定步骤；下一步 / 结束本遍（进入下一遍轮转） / 结束运行（立即整体停止） / 跳转到第 N 步"
        )
        self.chk_jump_only = QCheckBox("仅跳转进入")
        self.chk_jump_only.setToolTip(
            "勾选后正常顺序执行会跳过本步，只有被其他步骤跳转指名命中时才执行；"
            "用于成功/失败等分支处理步骤，可不设识别图，进入后直接执行动作。"
            "纯判定步骤可把动作设为「纯分流」，只按识别图跳转、不注入点击/按键"
        )
        self.chk_jump_only.toggled.connect(self._on_jump_only_toggled)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.combo_jump)
        row.addWidget(self.chk_jump_only)
        row.addStretch(1)
        form.addRow("命中后:", row)
        self._refresh_jump_combo()
        left.addLayout(form)
        left.addStretch(1)

        self.lbl_flow_hint = QLabel()
        theme.apply_role(self.lbl_flow_hint, "hint_box")
        self.lbl_flow_hint.setWordWrap(True)
        left.addWidget(self.lbl_flow_hint)
        self._update_flow_hint()
        self.chk_loop.toggled.connect(lambda _checked: self._update_flow_hint())
        self.spin_loop.valueChanged.connect(lambda _v: self._update_flow_hint())
        self._update_action_fields()

        card_recognize = QFrame()
        card_recognize.setObjectName("EditCard")
        right = QVBoxLayout(card_recognize)
        right.setContentsMargins(8, 6, 8, 6)
        right.setSpacing(3)
        head = QHBoxLayout()
        rec_title = QLabel("识别条件与限制区域")
        rec_title.setObjectName("CardTitle")
        head.addWidget(rec_title)
        head.addStretch(1)
        right.addLayout(head)
        self.lbl_size_drift = QLabel()
        self.lbl_size_drift.setWordWrap(True)
        theme.apply_role(self.lbl_size_drift, "danger")
        self.lbl_size_drift.hide()
        right.addWidget(self.lbl_size_drift)

        form2 = QFormLayout()
        form2.setVerticalSpacing(3)
        form2.setHorizontalSpacing(6)
        form2.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        sub_match = QLabel("识别判定（本步骤所有识别图共用）")
        sub_match.setWordWrap(True)
        theme.apply_role(sub_match, "section_title")
        form2.addRow(sub_match)

        self.spin_pre_wait = _small_spin(self, 60000, 56)
        self.spin_pre_wait.setToolTip("进入本步后先等待多少毫秒再开始第一次识别；不消耗检查上限，0=立即开始")
        self.chk_repeat = QCheckBox("检查上限")
        self.chk_repeat.setChecked(True)
        self.chk_repeat.toggled.connect(self._on_repeat_toggled)
        self.spin_repeat = QSpinBox()
        self.spin_repeat.setRange(0, 9999)
        self.spin_repeat.setValue(0)
        self.spin_repeat.setFixedWidth(44)
        tip = "勾选并设置次数后，连续未命中达到上限会自动跳到下一规则；0 或取消勾选 = 一直检查至命中"
        self.chk_repeat.setToolTip(tip)
        self.spin_repeat.setToolTip(tip)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel("识别前等待"))
        row.addWidget(self.spin_pre_wait)
        row.addWidget(QLabel("ms"))
        row.addStretch(1)
        form2.addRow(row)

        self.spin_check_interval = QSpinBox()
        self.spin_check_interval.setRange(0, 60000)
        self.spin_check_interval.setValue(0)
        self.spin_check_interval.setFixedWidth(56)
        self.spin_check_interval.setToolTip("本步两次检查之间的间隔（ms），越小检查频率越高；0=跟随顶部全局间隔")
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.chk_repeat)
        row.addWidget(self.spin_repeat)
        row.addWidget(QLabel("次"))
        row.addStretch(1)
        form2.addRow(row)

        self.spin_check_interval = QSpinBox()
        self.spin_check_interval.setRange(0, 60000)
        self.spin_check_interval.setValue(0)
        self.spin_check_interval.setFixedWidth(56)
        self.spin_check_interval.setToolTip("本步两次检查之间的间隔（ms），越小检查频率越高；0=跟随顶部全局间隔")
        # 「检查上限」与「检查间隔」分两行排布：右侧卡片较窄，同排放不下会被裁剪隐藏
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel("检查间隔"))
        row.addWidget(self.spin_check_interval)
        row.addWidget(QLabel("ms"))
        row.addStretch(1)
        form2.addRow(row)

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
        tpl_scroll.setMaximumHeight(90)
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
        btn_import_tpl.setToolTip("从文件选择识别图（支持多选，将复制进本脚本模板目录）")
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

        self.lbl_tpl_jump_name = QLabel()
        self.lbl_tpl_jump_name.setFixedWidth(56)
        theme.apply_role(self.lbl_tpl_jump_name, "muted")
        self.combo_tpl_jump = QComboBox()
        self.combo_tpl_jump.setFixedWidth(116)
        self.combo_tpl_jump.setToolTip(
            "为当前选中的识别图单独指定命中后跳转；选「跟随规则」则用左侧「命中后」设置"
        )
        self.combo_tpl_jump.currentIndexChanged.connect(self._on_tpl_jump_changed)
        self.spin_tpl_threshold = _template_threshold_spin(self)
        self.spin_tpl_threshold.valueChanged.connect(self._on_tpl_threshold_changed)
        row = QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(self.lbl_tpl_jump_name)
        row.addWidget(self.combo_tpl_jump)
        row.addStretch(1)
        form2.addRow("图命中后:", row)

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
        self.btn_apply_region_all.setToolTip("把当前选中图的限制区域复制到本步全部识别图")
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
        self._refresh_template_cards()
        form2_host = QWidget()
        form2_host.setLayout(form2)
        form2_scroll = QScrollArea()
        form2_scroll.setFrameShape(QFrame.Shape.NoFrame)
        form2_scroll.setWidgetResizable(True)
        form2_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form2_scroll.setWidget(form2_host)
        right.addWidget(form2_scroll, 1)

        lbl_rec_hint = QLabel("识别判定（等待/上限/间隔/组合）对本步全部识别图生效；单图阈值、跳转与限制区域归属当前选中图，留 0 则识别整个客户区。")
        theme.apply_role(lbl_rec_hint, "hint_box")
        lbl_rec_hint.setWordWrap(True)
        right.addWidget(lbl_rec_hint)

        mid.addWidget(card_action, 330)
        mid.addWidget(card_recognize, 370)
        layout.addLayout(mid, 1)

        # 底部：运行控制靠左；复制脚本 / 保存配置靠右（运行状态与用时在窗口状态栏右下角）
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_start = QPushButton("开始")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.clicked.connect(lambda _checked=False: self.start(False))
        self.btn_try = QPushButton("试运行")
        self.btn_try.setObjectName("TryBtn")
        self.btn_try.setToolTip("只识别、记录日志与跳转，不置前窗口、不注入点击或按键")
        self.btn_try.clicked.connect(lambda _checked=False: self.start(True))
        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setObjectName("PauseBtn")
        self.btn_pause.setEnabled(False)
        self.btn_pause.setToolTip("暂停运行；再点一次「继续」从暂停位置恢复")
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setObjectName("StopBtn")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        row.addWidget(self.btn_start)
        row.addWidget(self.btn_try)
        row.addWidget(self.btn_pause)
        row.addWidget(self.btn_stop)
        row.addStretch(1)
        self.btn_clone = QPushButton("复制脚本")
        self.btn_clone.setFixedWidth(64)
        self.btn_clone.setToolTip("基于当前脚本继承全部步骤与识别图，创建互不影响的新脚本")
        self.btn_clone.clicked.connect(lambda _checked=False: self.app_window.clone_profile_dialog(self.name))
        row.addWidget(self.btn_clone)
        btn_save = QPushButton("保存配置")
        btn_save.clicked.connect(self.save_profile)
        row.addWidget(btn_save)
        layout.addLayout(row)
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.timeout.connect(self._refresh_elapsed_label)
        self._update_run_buttons()

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(64)
        self.log_view.setMaximumHeight(80)
        layout.addWidget(self.log_view)
        _hide_spin_buttons(self)
        self._collect_edit_controls(card_action, card_recognize)
        self._apply_edit_mode()

    def _update_flow_hint(self):
        if self.chk_loop.isChecked():
            self.lbl_flow_hint.setText(
                f"流程顺序执行，整套重复 {self.spin_loop.value()} 遍后自动停止；"
                "每步可设检查间隔与命中延时。"
            )
        else:
            self.lbl_flow_hint.setText("流程顺序执行，跑完 1 遍自动停止；每步可设检查间隔与命中延时。")

    def is_running(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    # --- 只读 / 编辑模式（默认只读防误触） ---
    def _collect_edit_controls(self, card_action, card_recognize):
        self.card_action = card_action
        self.card_recognize = card_recognize
        controls = []
        for root in (card_action, card_recognize):
            for w in root.findChildren(QWidget):
                if isinstance(w, (QAbstractButton, QLineEdit, QAbstractSpinBox, QComboBox)):
                    if not w.property("browse_only") and not w.property("edit_only"):
                        controls.append(w)
        controls += [
            self.spin_interval, self.chk_loop, self.spin_loop, self.chk_global_detect,
            self.btn_variant_save, self.btn_variant_rename, self.btn_variant_delete,
        ]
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
        if enabled and self.is_running():
            if notify:
                QMessageBox.information(self, "无法进入编辑", "请先停止当前运行后再编辑脚本。")
            return False
        if enabled == self._editable:
            return True
        if not enabled:
            self._commit_current_rule()
            cfg = self.current_config()
            self._sync_variants_from_config(cfg)
            self.app_window.save_profile(self.name, cfg)
        self._editable = enabled
        self._apply_edit_mode()
        if notify:
            self.log(
                "已进入编辑模式，修改会在点「完成编辑」、离开本页或关闭程序时保存"
                if enabled else "已退出编辑模式（只读），配置已保存"
            )
        return True

    def toggle_edit_mode(self):
        self.set_edit_mode(not self._editable)

    def _require_edit(self) -> bool:
        """只读态控件已禁用；此处仅作程序化调用的兜底守卫，静默拒绝"""
        return self._editable

    # --- 公共规则编辑基类钩子 ---
    def _can_commit_rule(self) -> bool:
        return bool(self._editable and super()._can_commit_rule())

    def _bind_elide_width(self) -> int:
        return 190

    def _empty_template_text(self):
        return (
            "仅跳转进入：可不设识别图，进入后直接执行动作"
            if self.chk_jump_only.isChecked()
            else "尚未截取识别图，请点「截取识别图」或文件夹图标"
        )

    def _on_template_removed(self, name: str):
        self.template_jumps.pop(name, None)

    def _refresh_template_card_extras(self, card, name: str):
        if name in self.template_thresholds:
            card.setToolTip(f"{name}\n独立阈值：{self.template_thresholds[name]:.2f}")
        del_btn = card.findChild(QPushButton)
        if del_btn is not None and del_btn.property("edit_only"):
            del_btn.setVisible(self._editable)

    def _refresh_selected_template_extras(self):
        self._refresh_tpl_jump_combo()

    def _click_point_log_suffix(self) -> str:
        rx, ry = self.spin_rx.value(), self.spin_ry.value()
        ox, oy = self.spin_ox.value(), self.spin_oy.value()
        fix_text = f"，固定偏移 {ox:+d}/{oy:+d} px" if (ox or oy) else ""
        return f"，随机偏移 ±{rx}/±{ry} px{fix_text}"

    def _update_extra_action_fields(self, atype: str):
        self.lbl_none_hint.setVisible(atype == "none")
        show_rp = atype == "run_profile"
        self.run_profile_box.setVisible(show_rp)
        self.run_profile_opt_box.setVisible(show_rp)
        if self.lbl_run_profile is not None:
            self.lbl_run_profile.setVisible(show_rp)
        if self.lbl_run_profile_opt is not None:
            self.lbl_run_profile_opt.setVisible(show_rp)
        if show_rp:
            self._refresh_run_profile_combos()

    def _load_extra_rule_fields(self, rule: dict):
        jumps = rule.get("template_jumps")
        self.template_jumps = {str(k): int(v) for k, v in jumps.items()} if isinstance(jumps, dict) else {}
        self.chk_repeat.setChecked(bool(rule.get("repeat_check", True)))
        self.spin_repeat.setValue(max(0, int(rule.get("repeat_limit", 0) or 0)))
        self.spin_check_interval.setValue(max(0, int(rule.get("check_interval_ms", 0) or 0)))
        self.spin_pre_wait.setValue(max(0, int(rule.get("pre_check_delay_ms", 0) or 0)))
        self.chk_jump_only.setChecked(bool(rule.get("jump_only", False)))
        self._refresh_jump_combo(int(rule.get("jump_to", 0) or 0))
        action = rule.get("action", {})
        self.spin_run_loops.setValue(max(1, min(9999, int(action.get("run_loops", 1) or 1))))
        self.spin_run_timeout.setValue(
            max(0, min(3600000, int(action.get("run_timeout_ms", 0) or 0)))
        )
        self.combo_run_on_error.setCurrentIndex(
            max(0, self.combo_run_on_error.findData(action.get("run_on_error", "skip")))
        )
        self.combo_run_end_scope.setCurrentIndex(
            max(0, self.combo_run_end_scope.findData(action.get("run_end_scope", "chain")))
        )
        self._refresh_run_profile_combos(
            str(action.get("run_profile") or ""), str(action.get("run_variant") or "")
        )

    def _commit_extra_rule_fields(self, rule: dict, action: dict, templates: list):
        action.update({
            "run_profile": self.combo_run_profile.currentData() or "",
            "run_variant": self.combo_run_variant.currentData() or "",
            "run_loops": self.spin_run_loops.value(),
            "run_timeout_ms": self.spin_run_timeout.value(),
            "run_on_error": self.combo_run_on_error.currentData() or "skip",
            "run_end_scope": self.combo_run_end_scope.currentData() or "chain",
        })
        rule.update({
            "repeat_check": self.chk_repeat.isChecked(),
            "repeat_limit": self.spin_repeat.value(),
            "check_interval_ms": self.spin_check_interval.value(),
            "pre_check_delay_ms": self.spin_pre_wait.value(),
            "jump_to": int(self.combo_jump.currentData() or 0),
            "jump_only": self.chk_jump_only.isChecked(),
            "template_jumps": {
                k: int(v) for k, v in self.template_jumps.items()
                if k in templates and int(v) != 0
            },
        })

    def _after_commit_rule(self):
        self._refresh_jump_combo()

    def _apply_edit_mode(self):
        editable = self._editable
        self.btn_edit_mode.blockSignals(True)
        self.btn_edit_mode.setChecked(editable)
        self.btn_edit_mode.setText("完成编辑" if editable else "编辑")
        self.btn_edit_mode.blockSignals(False)
        self.btn_edit_mode.setEnabled(not self.is_running())
        self.lbl_readonly_badge.setText("编辑中" if editable else "只读")
        self.lbl_readonly_badge.set_state("editing" if editable else "readonly")
        self.lbl_title.setText(self.name)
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
        self._on_loop_toggled(self.chk_loop.isChecked())
        self._on_repeat_toggled(self.chk_repeat.isChecked())
        self._refresh_variant_bar()
        self._update_action_fields(skip_commit=True)

    def on_renamed(self, new_name: str):
        self.name = str(new_name)
        self.lbl_title.setToolTip(self.name)
        self._apply_edit_mode()
        self._refresh_variant_bar()

    def _build_run_profile_widgets(self, form):
        """「执行脚本方案」动作的目标脚本、参数方案、遍数、超时与异常策略控件"""
        self.run_profile_box = QWidget()
        rp = QVBoxLayout(self.run_profile_box)
        rp.setContentsMargins(0, 0, 0, 0)
        rp.setSpacing(3)
        rp_target = QHBoxLayout()
        rp_target.setSpacing(4)
        rp_limit = QHBoxLayout()
        rp_limit.setSpacing(4)
        self.combo_run_profile = QComboBox()
        self.combo_run_profile.setMinimumWidth(92)
        self.combo_run_profile.setToolTip("选择被调用的目标脚本")
        self.combo_run_profile.currentIndexChanged.connect(self._on_run_profile_target_changed)
        self.combo_run_variant = QComboBox()
        self.combo_run_variant.setMinimumWidth(84)
        self.combo_run_variant.setToolTip("目标脚本的参数方案；「当前方案」=跟随目标脚本当前启用的方案")
        self.combo_run_variant.currentIndexChanged.connect(self._commit_current_rule)
        self.spin_run_loops = _small_spin(self, 9999, 42)
        self.spin_run_loops.setRange(1, 9999)
        self.spin_run_loops.setValue(1)
        self.spin_run_loops.setToolTip("子流程执行遍数（1~9999）")
        self.spin_run_loops.valueChanged.connect(self._commit_current_rule)
        self.spin_run_timeout = _small_spin(self, 3600000, 62)
        self.spin_run_timeout.setToolTip("子流程超时保护（ms）；0 = 不限时长")
        self.spin_run_timeout.valueChanged.connect(self._commit_current_rule)
        rp_target.addWidget(QLabel("目标"))
        rp_target.addWidget(self.combo_run_profile)
        rp_target.addWidget(self.combo_run_variant)
        rp_target.addStretch(1)
        rp_limit.addWidget(QLabel("遍"))
        rp_limit.addWidget(self.spin_run_loops)
        rp_limit.addWidget(QLabel("超时"))
        rp_limit.addWidget(self.spin_run_timeout)
        rp_limit.addWidget(QLabel("ms"))
        rp_limit.addStretch(1)
        # 目标/方案与遍数/超时分两行，避免单行过宽把左卡片撑宽
        rp.addLayout(rp_target)
        rp.addLayout(rp_limit)
        form.addRow("子流程:", self.run_profile_box)
        self.lbl_run_profile = form.labelForField(self.run_profile_box)

        self.run_profile_opt_box = QWidget()
        rpo = QHBoxLayout(self.run_profile_opt_box)
        rpo.setContentsMargins(0, 0, 0, 0)
        rpo.setSpacing(4)
        self.combo_run_on_error = QComboBox()
        self.combo_run_on_error.addItem("跳过继续", "skip")
        self.combo_run_on_error.addItem("停止运行", "stop")
        self.combo_run_on_error.setToolTip(
            "目标脚本/方案不存在、子流程超时或触发嵌套限制时的处理方式"
        )
        self.combo_run_on_error.currentIndexChanged.connect(self._commit_current_rule)
        self.combo_run_end_scope = QComboBox()
        self.combo_run_end_scope.addItem("终止整条链", "chain")
        self.combo_run_end_scope.addItem("仅结束子流程", "sub")
        self.combo_run_end_scope.setToolTip("子流程中某步命中「结束运行」时的处理方式")
        self.combo_run_end_scope.currentIndexChanged.connect(self._commit_current_rule)
        rpo.addWidget(QLabel("异常"))
        rpo.addWidget(self.combo_run_on_error)
        rpo.addSpacing(8)
        rpo.addWidget(QLabel("结束运行"))
        rpo.addWidget(self.combo_run_end_scope)
        rpo.addStretch(1)
        form.addRow("子选项:", self.run_profile_opt_box)
        self.lbl_run_profile_opt = form.labelForField(self.run_profile_opt_box)

    def _refresh_run_profile_combos(self, selected_profile=None, selected_variant=None):
        """按当前全部脚本与参数方案刷新目标下拉（排除当前脚本，避免自调用）"""
        profiles = getattr(self.app_window, "profiles", {}) or {}
        if selected_profile is None:
            selected_profile = self.combo_run_profile.currentData() or ""
        if selected_variant is None:
            selected_variant = self.combo_run_variant.currentData() or ""
        self.combo_run_profile.blockSignals(True)
        self.combo_run_profile.clear()
        self.combo_run_profile.addItem("（请选择）", "")
        for name in sorted(profiles):
            if name != self.name:
                self.combo_run_profile.addItem(name, name)
        idx = self.combo_run_profile.findData(selected_profile) if selected_profile != self.name else -1
        self.combo_run_profile.setCurrentIndex(max(0, idx))
        self.combo_run_profile.blockSignals(False)
        self._refresh_run_variant_combos(selected_variant)

    def _refresh_run_variant_combos(self, selected_variant=""):
        target = self.combo_run_profile.currentData() or ""
        profiles = getattr(self.app_window, "profiles", {}) or {}
        variants = (
            config.normalize_profile(profiles[target]).get("variants", {})
            if target in profiles else {}
        )
        self.combo_run_variant.blockSignals(True)
        self.combo_run_variant.clear()
        self.combo_run_variant.addItem("当前方案", "")
        for name in variants:
            self.combo_run_variant.addItem(name, name)
        idx = self.combo_run_variant.findData(selected_variant if selected_variant in variants else "")
        self.combo_run_variant.setCurrentIndex(max(0, idx))
        self.combo_run_variant.blockSignals(False)

    def _on_run_profile_target_changed(self, *_args):
        if not self._form_ready or not self._require_edit():
            return
        self._refresh_run_variant_combos()
        self._commit_current_rule()

    def _on_loop_toggled(self, checked: bool):
        self.spin_loop.setEnabled(bool(checked) and self._editable)

    def _on_repeat_toggled(self, checked: bool):
        self.spin_repeat.setEnabled(bool(checked) and self._editable)

    def _on_jump_only_toggled(self, _checked: bool):
        self._commit_current_rule()
        if not self.template_names:
            self._refresh_template_cards(None)

    def _jump_options(self, include_default=False):
        """跳转目标下拉项：(显示文本, 数值)；None=跟随规则默认"""
        opts = []
        if include_default:
            opts.append(("跟随规则默认", None))
        opts += [("下一步", 0), ("结束本遍", -1), ("结束运行", -2)]
        opts += [(f"跳转到 {i + 1}. {r.get('name', '')}", i + 1) for i, r in enumerate(self.rules)]
        return opts

    def _refresh_jump_combo(self, keep_value=None):
        """命中后跳转目标：0=下一步，-1=结束本遍，-2=结束运行，>0=跳转到第 N 条规则（按界面序号）"""
        if keep_value is None:
            keep_value = self.combo_jump.currentData() if hasattr(self, "combo_jump") else 0
        self.combo_jump.blockSignals(True)
        self.combo_jump.clear()
        for label, value in self._jump_options():
            self.combo_jump.addItem(label, value)
        idx = self.combo_jump.findData(keep_value)
        self.combo_jump.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_jump.blockSignals(False)
        if hasattr(self, "combo_tpl_jump"):
            self._refresh_tpl_jump_combo()

    def _refresh_tpl_jump_combo(self):
        """刷新当前选中识别图专属的「命中后」跳转下拉"""
        self.combo_tpl_jump.blockSignals(True)
        self.combo_tpl_jump.clear()
        for label, value in self._jump_options(include_default=True):
            self.combo_tpl_jump.addItem(label, value)
        idx = self._selected_template
        name = self.template_names[idx] if 0 <= idx < len(self.template_names) else ""
        fm = QFontMetrics(self.lbl_tpl_jump_name.font())
        self.lbl_tpl_jump_name.setText(fm.elidedText(name, Qt.TextElideMode.ElideRight, 56) or "未选图")
        self.lbl_tpl_jump_name.setToolTip(name or "未选图")
        target = self.template_jumps.get(name) if name else None
        pos = self.combo_tpl_jump.findData(target)
        self.combo_tpl_jump.setCurrentIndex(pos if pos >= 0 else 0)
        self.combo_tpl_jump.setEnabled(bool(name) and self._require_edit())
        self.combo_tpl_jump.blockSignals(False)
        self._refresh_tpl_threshold()
        self._refresh_tpl_region()
        self._refresh_tpl_click()

    def _on_tpl_jump_changed(self):
        if not self._form_ready or not self._require_edit():
            return
        idx = self._selected_template
        if not (0 <= idx < len(self.template_names)):
            return
        name = self.template_names[idx]
        val = self.combo_tpl_jump.currentData()
        if val is None:
            self.template_jumps.pop(name, None)
        else:
            self.template_jumps[name] = int(val)
        self._commit_current_rule()

    def _refresh_rule_list(self, select_index=None):
        self.rule_list.blockSignals(True)
        if self.rules:
            idx = self._current_index if select_index is None else select_index
            idx = max(0, min(idx, len(self.rules) - 1))
            self.rule_list.set_steps(self.rules, idx)
            self._current_index = idx
        else:
            self.rule_list.set_steps([], -1)
            self._current_index = -1
        self.rule_list.blockSignals(False)

    def add_rule(self):
        if not self._require_edit():
            return
        self._commit_current_rule()
        rule = config.new_rule(f"步骤{len(self.rules) + 1}")
        self.rules.append(rule)
        self._refresh_rule_list(len(self.rules) - 1)
        self._refresh_jump_combo()
        self._load_rule_to_form(rule)
        self._current_template_rect = [0, 0, 0, 0]
        self.log("已新增规则：请先点「截取识别图」，再可选点「截取限制区域」")

    def remove_rule(self):
        if not self._require_edit():
            return
        if len(self.rules) <= 1:
            QMessageBox.warning(self, "无法删除", "每个功能页至少保留一条规则。")
            return
        self._commit_current_rule()
        idx = self._current_index
        self.rules.pop(idx)
        self._refresh_rule_list(min(idx, len(self.rules) - 1))
        self._refresh_jump_combo()
        self._load_rule_to_form(self.rules[self._current_index])
        self.log("已删除选中规则")

    def move_rule(self, delta: int):
        if not self._require_edit():
            return
        self._commit_current_rule()
        idx = self._current_index
        target = idx + delta
        if idx < 0 or not (0 <= target < len(self.rules)):
            return
        self.rules[idx], self.rules[target] = self.rules[target], self.rules[idx]
        self._refresh_rule_list(target)
        self._refresh_jump_combo()
        self._load_rule_to_form(self.rules[target])

    def _refresh_variant_bar(self):
        current = getattr(self, "active_variant", "")
        variants = getattr(self, "variants", {})
        self.combo_variant.blockSignals(True)
        self.combo_variant.clear()
        for name in variants:
            self.combo_variant.addItem(name, name)
        idx = self.combo_variant.findData(current if current in variants else "")
        self.combo_variant.setCurrentIndex(max(0, idx))
        self.combo_variant.blockSignals(False)
        exists = current in variants
        self.btn_variant_rename.setEnabled(exists and self._editable)
        self.btn_variant_delete.setEnabled(exists and len(variants) > 1 and self._editable)
        self.lbl_variant_hint.setText(
            f"当前：{current}（识别图共用）" if exists else "识别图共用本脚本模板目录"
        )
        # 方案不多时用胶囊条直观切换，方案较多时退回下拉避免挤压工具栏
        self.pill_variants.set_items([(n, n) for n in variants], current if exists else "")
        self.pill_variants.setVisible(0 < len(variants) <= 3)

    def _on_pill_variant(self, data: str):
        idx = self.combo_variant.findData(data)
        if idx >= 0:
            self.combo_variant.setCurrentIndex(idx)

    def _variant_autorun(self) -> bool:
        return bool(self.app_window.settings_page.chk_variant_autorun.isChecked())

    def _apply_variant_config(self, name: str, save_current: bool = True):
        """切换到 name 方案并同步页面与配置；save_current=False 时不覆盖原方案"""
        self._commit_current_rule()
        if save_current:
            saved_cfg = self.current_config()
            if self.active_variant and self.active_variant in self.variants:
                self.variants[self.active_variant] = copy.deepcopy(
                    saved_cfg["variants"][self.active_variant]
                )
            elif not self.active_variant:
                self.base_profile_cfg = config.effective_profile(saved_cfg)
            self.app_window.save_profile(self.name, saved_cfg)
        self.active_variant = name if name in self.variants else config.DEFAULT_VARIANT_NAME
        norm = config.normalize_profile({
            **self.base_profile_cfg,
            "active_variant": self.active_variant,
            "variants": self.variants,
        })
        self.load_config(norm)
        self._refresh_variant_bar()
        self.app_window.save_profile(self.name, self.current_config())
        self.log(f"参数方案已切换为「{self.active_variant}」")

    def _on_variant_selected(self, *_args):
        target = self.combo_variant.currentData() or ""
        if target == self.active_variant:
            return
        if self.is_running():
            reply = QMessageBox.question(
                self, "停止当前运行",
                f"「{self.name}」正在运行，是否停止并切换到方案「{target or config.DEFAULT_VARIANT_NAME}」？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self.combo_variant.blockSignals(True)
                self.combo_variant.setCurrentIndex(max(0, self.combo_variant.findData(self.active_variant)))
                self.combo_variant.blockSignals(False)
                self.pill_variants.setCurrentData(self.active_variant)
                return
            self.stop()
        self._apply_variant_config(target)
        if self._variant_autorun():
            self.app_window.request_start(self)

    def save_variant_as(self):
        if not self._require_edit():
            return
        name, ok = QInputDialog.getText(self, "另存参数方案", "新方案名称：")
        if not ok:
            return
        name = str(name).strip()
        if not config.valid_variant_name(name):
            QMessageBox.warning(
                self, "名称不可用", "方案名需 1~30 字，且不能包含 \\ / : * ? \" < > |"
            )
            return
        if name in self.variants:
            QMessageBox.warning(self, "已存在", f"方案「{name}」已存在，请换一个名称。")
            return
        self.variants[name] = config.effective_profile(self.current_config())
        self._apply_variant_config(name, save_current=False)
        self.log(f"已另存参数方案「{name}」")

    def rename_variant(self):
        if not self._require_edit():
            return
        old = self.active_variant
        if not old or old not in self.variants:
            return
        name, ok = QInputDialog.getText(self, "重命名参数方案", "新名称：", text=old)
        if not ok:
            return
        name = str(name).strip()
        if name == old:
            return
        if not config.valid_variant_name(name) or name in self.variants:
            QMessageBox.warning(self, "名称不可用", "方案名需 1~30 字且不能与现有方案重名。")
            return
        # 基于当前界面值生成最新方案表再改名，避免用改名前的旧快照覆盖刚保存的修改
        saved_cfg = self.current_config()
        variants = copy.deepcopy(saved_cfg["variants"])
        variants[name] = variants.pop(old)
        self.variants = variants
        self.active_variant = name
        self._apply_variant_config(name, save_current=False)
        changed = self.app_window.sync_run_profile_refs(rename_variant=(self.name, old, name))
        self.log(f"参数方案「{old}」已重命名为「{name}」"
                 + (f"，同步更新 {changed} 处跨脚本引用" if changed else ""))

    def delete_variant(self):
        if not self._require_edit():
            return
        name = self.active_variant
        if not name or name not in self.variants:
            return
        if len(self.variants) <= 1:
            QMessageBox.information(
                self, "删除参数方案", "至少需要保留一个方案；可直接重命名当前方案。"
            )
            return
        reply = QMessageBox.question(
            self, "删除参数方案",
            f"确定删除方案「{name}」？本脚本的识别图与其他方案不受影响。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.variants.pop(name, None)
        fallback = next(iter(self.variants))
        self._apply_variant_config(fallback, save_current=False)
        changed = self.app_window.sync_run_profile_refs(remove_variant=(self.name, name))
        self.log(f"已删除参数方案「{name}」，已切回方案「{fallback}」"
                 + (f"，同步清理 {changed} 处跨脚本引用" if changed else ""))

    def refresh_size_drift(self):
        """当前客户区尺寸与识别图采集时不一致时常驻提醒，避免误判匹配失败"""
        if not hasattr(self, "lbl_size_drift"):
            return
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            self.lbl_size_drift.hide()
            return
        try:
            cx, cy, cw, ch = window.client_rect(hwnd)
        except OSError:
            self.lbl_size_drift.hide()
            return
        drifts = template_meta.detect_drift(self.name, (cw, ch), self.rules)
        if not drifts:
            self.lbl_size_drift.hide()
            return
        detail = "、".join(f"{name}（采集时 {w}×{h}）" for name, (w, h) in drifts[:3])
        if len(drifts) > 3:
            detail += f" 等 {len(drifts)} 步"
        self.lbl_size_drift.setText(
            f"⚠ 客户区当前 {cw}×{ch}，与识别图采集尺寸不一致：{detail}；"
            "建议重新截取识别图或关闭「强制固定游戏窗口大小」。"
        )
        self.lbl_size_drift.show()

    def current_config(self) -> dict:
        self._commit_current_rule()
        effective = {
            "interval_ms": self.spin_interval.value(),
            "loop_enabled": self.chk_loop.isChecked(),
            "loop_count": self.spin_loop.value(),
            "global_detect": self.chk_global_detect.isChecked(),
            "rules": copy.deepcopy(self.rules),
        }
        cfg = config.normalize_profile({
            **self.base_profile_cfg,
            "active_variant": self.active_variant,
            "variants": self.variants,
        })
        active = cfg["active_variant"]
        cfg["variants"][active] = effective
        cfg.update(effective)  # 顶层与当前生效方案保持一致，便于旧配置兼容
        cfg["active_variant"] = active
        return cfg

    def _sync_variants_from_config(self, cfg: dict):
        """保存动作后把内存方案表与刚保存的配置对齐，避免后续改名/切换用到旧快照"""
        self.variants = copy.deepcopy(cfg["variants"])
        self.active_variant = str(cfg.get("active_variant", "") or self.active_variant)

    def save_profile(self):
        cfg = self.current_config()
        self._sync_variants_from_config(cfg)
        self.app_window.save_profile(self.name, cfg)
        self.log(f"本页配置已保存，共 {len(cfg['rules'])} 条规则")

    def start(self, dry_run: bool = False):
        self.app_window.request_start(self, dry_run=dry_run)

    def is_dry_run(self) -> bool:
        return bool(self.is_running() and self.worker and self.worker.dry_run)

    def _refresh_elapsed_label(self):
        self.app_window.update_run_status()

    def start_worker(self, run_cfg: dict, rule_items: list, global_detect: dict = None,
                     dry_run: bool = False, profile_name: str = "", profiles_snapshot=None):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            if not self.worker.wait(3000):
                # 旧线程尚未退出：不能直接替换 worker 引用（否则运行中的 QThread 被释放会崩溃）
                msg = "上一次运行仍在收尾，请稍等几秒后再启动"
                self.log("警告：" + msg)
                self.app_window.statusBar().showMessage(msg, 8000)
                self._update_run_buttons()
                return False
        self.worker = AutomationWorker(
            run_cfg, rule_items, global_detect,
            dry_run=dry_run, profile_name=profile_name or self.name,
            profiles_snapshot=profiles_snapshot,
        )
        self.worker.log.connect(self.log)
        self.worker.log.connect(self.app_window.global_detect_page.log)
        self.worker.error.connect(self.on_error)
        self.worker.status.connect(self.app_window.statusBar().showMessage)
        self.worker.finished.connect(self.on_worker_finished)
        enabled = [r for r, _ in rule_items if r.get("enabled", True)]
        names = "、".join(r.get("name", "") for r in enabled)
        mode = f"轮转 {run_cfg.get('loop_count', 1)} 遍" if run_cfg.get("loop_enabled") else "跑完自动停止"
        prefix = "[试运行] " if dry_run else ""
        variant_tag = f" / 方案「{self.active_variant}」" if getattr(self, "active_variant", "") else ""
        self.log(f"{prefix}已启动「{self.name}{variant_tag}」，{len(enabled)} 条启用规则（{mode}）：{names}")
        self.worker.start()
        self._elapsed_timer.start(500)
        self._update_run_buttons()
        self.app_window.update_window_title()
        verb = "试运行中" if dry_run else "正在运行"
        self.app_window.statusBar().showMessage(f"「{self.name}」{verb}，切换页面不会停止脚本")

    def toggle_pause(self):
        w = self.worker
        if not w or not w.isRunning():
            return
        if w.is_paused():
            w.resume()
            self.log("已继续运行")
            self.app_window.statusBar().showMessage(f"「{self.name}」继续运行")
        else:
            w.pause()
            self.log("已暂停，点「继续」从暂停位置恢复")
            self.app_window.statusBar().showMessage(f"「{self.name}」已暂停")
        self._update_run_buttons()
        self.app_window.update_window_title()

    def stop(self, timeout_ms: int = 3000) -> bool:
        """停止工作线程并等待收尾；返回线程是否已结束"""
        stopped = True
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            stopped = bool(self.worker.wait(timeout_ms))
            if not stopped:
                msg = "停止等待超时，工作线程可能仍在收尾（请稍候再关闭程序）"
                self.log("警告：" + msg)
                self.app_window.statusBar().showMessage(msg, 8000)
        self._finish_elapsed()
        self._update_run_buttons()
        self.app_window.update_window_title()
        return stopped

    def _finish_elapsed(self):
        self._elapsed_timer.stop()
        if self.worker:
            self._last_elapsed = self.worker.elapsed_seconds()
        self._refresh_elapsed_label()

    def on_error(self, text):
        self.log("错误: " + text)
        self.stop()

    def on_worker_finished(self):
        self._finish_elapsed()
        self._update_run_buttons()
        self.app_window.update_window_title()

    def load_config(self, cfg: dict):
        """导入配置包后原地刷新本页设置，不打断正在运行的 worker"""
        norm = config.normalize_profile(cfg)
        self.active_variant = str(norm.get("active_variant", "") or config.DEFAULT_VARIANT_NAME)
        self.variants = copy.deepcopy(norm.get("variants", {}))
        self.cfg = config.effective_profile(norm)
        self.cfg["active_variant"] = self.active_variant
        self.cfg["variants"] = self.variants
        self.base_profile_cfg = config.effective_profile({**norm, "active_variant": ""})
        self.rules = copy.deepcopy(self.cfg["rules"])
        self._current_index = 0 if self.rules else -1
        self._current_template_rect = (
            list(self.rules[0].get("template_rect", [0, 0, 0, 0])) if self.rules else [0, 0, 0, 0]
        )
        self.spin_interval.setValue(self.cfg["interval_ms"])
        self.chk_loop.setChecked(self.cfg["loop_enabled"])
        self.spin_loop.setValue(self.cfg["loop_count"])
        self.spin_loop.setEnabled(self.chk_loop.isChecked())
        self.chk_global_detect.setChecked(self.cfg["global_detect"])
        self._refresh_rule_list(0 if self.rules else -1)
        if self.rules:
            self._load_rule_to_form(self.rules[0])

    def apply_profile_refs(self, cfg: dict):
        """按已落盘配置同步 run_profile 引用到本页内存，避免旧表单覆盖引用更新"""
        norm = config.normalize_profile(cfg)

        def _sync(rules, src_rules):
            for rule, src in zip(rules, src_rules):
                action = rule.get("action")
                src_action = src.get("action")
                if isinstance(action, dict) and isinstance(src_action, dict) \
                        and action.get("type") == "run_profile":
                    action["run_profile"] = str(src_action.get("run_profile") or "")
                    action["run_variant"] = str(src_action.get("run_variant") or "")

        _sync(self.rules, norm["rules"])
        for vname, vcfg in self.variants.items():
            if vname in norm["variants"]:
                _sync(vcfg.get("rules", []), norm["variants"][vname]["rules"])
        if self.combo_action.currentData() == "run_profile" \
                and 0 <= self._current_index < len(self.rules):
            action = self.rules[self._current_index].get("action", {})
            self._refresh_run_profile_combos(
                str(action.get("run_profile") or ""), str(action.get("run_variant") or "")
            )

    def _update_run_buttons(self):
        running = self.is_running()
        paused = bool(running and self.worker and self.worker.is_paused())
        dry = self.is_dry_run()
        self.btn_start.setEnabled(not running)
        self.btn_start.setText("运行中" if running else "开始")
        self.btn_start.setProperty("running", running)
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)
        self.btn_try.setEnabled(not running)
        self.btn_try.setText("试运行中" if (running and dry) else "试运行")
        if hasattr(self, "btn_edit_mode"):
            self.btn_edit_mode.setEnabled(not running)
            if running and self._editable:
                self.set_edit_mode(False, notify=False)
        self.btn_pause.setEnabled(running)
        self.btn_pause.setText("继续" if paused else "暂停")
        self.btn_pause.setProperty("paused", paused)
        self.btn_pause.style().unpolish(self.btn_pause)
        self.btn_pause.style().polish(self.btn_pause)
        self.btn_stop.setEnabled(running)
        self.app_window.update_run_status()
