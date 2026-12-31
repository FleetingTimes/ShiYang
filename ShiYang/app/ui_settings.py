"""设置页与关于页。"""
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
from .ui_common import _folder_open_icon, _hide_spin_buttons
from .widgets import NavItemBtn, PillTabs, SectionCard, StatusBadge, ToggleSwitch
from .version import (
    APP_AUTHOR, APP_BUILD_DATE, APP_DISCLAIMER, APP_ENVIRONMENT, APP_INTRO, window_title,
)
from .worker import AutomationWorker

# 主窗口标题栏统一由 app/version.py 派生，避免版本号分散硬编码
APP_TITLE = window_title()
SIDEBAR_QSS = COMPACT_QSS = theme.qss()

class ImportBundleDialog(QDialog):
    """导入配置包选项：同名脚本是否另存副本、是否按包内导航恢复分组。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导入配置包")
        self.setMinimumWidth(430)
        lay = QVBoxLayout(self)
        msg = QLabel(
            "导入将追加包内脚本的步骤配置与识别图（其他脚本保留），"
            "若包含全局检测也会一并覆盖；不会改动窗口绑定与壁纸。"
        )
        msg.setWordWrap(True)
        lay.addWidget(msg)
        self.chk_rename = QCheckBox("同名脚本另存为副本（不覆盖现有脚本，自动命名为「原名 副本N」）")
        self.chk_rename.setChecked(False)
        self.chk_restore_nav = QCheckBox("按配置包恢复分组与顺序（取消则新脚本放入首个分组，不改现有脚本归属）")
        self.chk_restore_nav.setChecked(True)
        lay.addWidget(self.chk_rename)
        lay.addWidget(self.chk_restore_nav)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_ok = QPushButton("导入")
        btn_ok.setDefault(True)
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self.accept)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)


class SettingsPage(QWidget):
    """设置：常规 / 导入导出 两个分组；脚本与分组管理统一在侧栏右键与拖拽"""

    def __init__(self, app_window, parent=None):
        super().__init__(parent)
        self.app_window = app_window
        self._build_ui()
        self.refresh_bind()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(2)
        title = QLabel("设置")
        theme.apply_role(title, "section_title")
        layout.addWidget(title)

        tabs = QTabWidget()
        tabs.setObjectName("SettingsTabs")
        layout.addWidget(tabs, 1)
        self.settings_tabs = tabs

        def make_tab(label: str) -> QVBoxLayout:
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            content = QWidget()
            box = QVBoxLayout(content)
            box.setContentsMargins(0, 0, 4, 0)
            box.setSpacing(2)
            scroll.setWidget(content)
            tabs.addTab(scroll, label)
            return box

        box_general = make_tab("常规")
        box_bundle = make_tab("导入/导出")
        box_about = make_tab("关于")

        g = self.app_window.global_cfg
        grp_win = SectionCard("游戏窗口绑定（所有功能共用）")
        form_win = QFormLayout(grp_win)
        form_win.setVerticalSpacing(3)
        self.combo_windows = QComboBox()
        self.combo_windows.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_windows.setMinimumContentsLength(8)
        self.combo_windows.currentIndexChanged.connect(self.on_window_selected)
        btn_refresh = QPushButton("刷新列表")
        btn_refresh.clicked.connect(self.app_window.refresh_windows)
        self.btn_bind = QPushButton("绑定窗口")
        self.btn_bind.clicked.connect(self.bind_window)
        row = QHBoxLayout()
        row.addWidget(self.combo_windows, 1)
        row.addWidget(btn_refresh)
        row.addWidget(self.btn_bind)
        form_win.addRow("可见窗口:", row)
        self.lbl_bind_status = QLabel("尚未绑定窗口")
        form_win.addRow("绑定状态:", self.lbl_bind_status)
        self.check_activate = QCheckBox("执行动作前自动置前游戏窗口")
        self.check_activate.setChecked(bool(g.get("activate_before_action", True)))
        btn_save_global = QPushButton("保存窗口绑定")
        btn_save_global.clicked.connect(self.app_window.save_global)
        row = QHBoxLayout()
        row.addWidget(self.check_activate)
        row.addStretch(1)
        row.addWidget(btn_save_global)
        form_win.addRow(row)
        self.check_alt_tap = QCheckBox("置前失败时尝试 Alt 轻触兜底（少数窗口需要；可能触发游戏菜单栏，默认关闭）")
        self.check_alt_tap.setToolTip(
            "常规置前（SetForegroundWindow / 附着输入线程 / SwitchToThisWindow）都失败后，\n"
            "临时模拟一次 Alt 按键以绕过前台锁。Alt 会发给当时的前台窗口，可能打开游戏菜单栏，\n"
            "因此默认关闭；确认你的游戏不受影响时再开启。"
        )
        self.check_alt_tap.setChecked(bool(g.get("activate_alt_tap", False)))
        form_win.addRow(self.check_alt_tap)
        self.combo_input_method = QComboBox()
        self.combo_input_method.addItems(["SendInput（前台真实输入，兼容性最好，默认）", "窗口消息（不抢鼠标，后台投递）"])
        self.combo_input_method.setCurrentIndex(
            1 if g.get("input_method", "sendinput") == "message" else 0
        )
        self.combo_input_method.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo_input_method.setToolTip(
            "SendInput：移动真实光标并走系统输入队列，绝大多数游戏都能响应，但会抢占鼠标。\n"
            "窗口消息：只向绑定窗口投递点击/按键消息，不移动真实光标、不改变系统按键状态；\n"
            "部分只认真实输入的程序（尤其全屏游戏）可能无响应，遇到无效请改回 SendInput。"
        )
        form_win.addRow("注入方式:", self.combo_input_method)
        self.lbl_input_hint = QLabel(
            "提示：窗口消息模式不移动真实光标、不改变系统按键状态，仅部分窗口化程序响应；游戏内无效请改用 SendInput。"
        )
        self.lbl_input_hint.setWordWrap(True)
        theme.apply_role(self.lbl_input_hint, "muted")
        form_win.addRow("", self.lbl_input_hint)
        self.chk_variant_autorun = ToggleSwitch("切换参数方案后立即开始运行（关闭时需手动点开始）")
        self.chk_variant_autorun.setChecked(bool(g.get("auto_run_on_variant_switch", False)))
        self.chk_variant_autorun.toggled.connect(self.app_window.on_variant_autorun_toggled)
        form_win.addRow("参数方案:", self.chk_variant_autorun)
        stop_key = str(g.get("emergency_stop_key", emergency_stop.DEFAULT_STOP_KEY))
        self.lbl_stop_key = QLabel()
        self._update_stop_key_label(stop_key)
        btn_record_stop = QPushButton("录制急停键...")
        btn_record_stop.clicked.connect(self.record_stop_key)
        btn_disable_stop = QPushButton("禁用")
        btn_disable_stop.clicked.connect(self.disable_stop_key)
        row_stop = QHBoxLayout()
        row_stop.addWidget(self.lbl_stop_key, 1)
        row_stop.addWidget(btn_record_stop)
        row_stop.addWidget(btn_disable_stop)
        form_win.addRow("全局急停:", row_stop)
        box_general.addWidget(grp_win)

        grp_size = SectionCard("强制固定游戏窗口大小")
        form_size = QFormLayout(grp_size)
        form_size.setVerticalSpacing(3)
        self.check_force_size = QCheckBox("启用：自动把已绑定窗口固定为下方客户区大小")
        self.check_force_size.setChecked(bool(g.get("force_window_size", False)))
        self.check_force_size.toggled.connect(self.app_window.on_force_size_toggled)
        form_size.addRow(self.check_force_size)
        self.spin_game_w = QSpinBox()
        self.spin_game_w.setRange(320, 7680)
        self.spin_game_w.setValue(int(g.get("game_width", 1280)))
        self.spin_game_w.setFixedWidth(74)
        self.spin_game_h = QSpinBox()
        self.spin_game_h.setRange(240, 4320)
        self.spin_game_h.setValue(int(g.get("game_height", 720)))
        self.spin_game_h.setFixedWidth(74)
        btn_read_size = QPushButton("读取当前")
        btn_read_size.clicked.connect(self.read_current_size)
        btn_apply_size = QPushButton("立即固定")
        btn_apply_size.clicked.connect(self.apply_window_size)
        row = QHBoxLayout()
        row.addWidget(QLabel("宽:"))
        row.addWidget(self.spin_game_w)
        row.addWidget(QLabel("高:"))
        row.addWidget(self.spin_game_h)
        row.addWidget(btn_read_size)
        row.addWidget(btn_apply_size)
        form_size.addRow("目标大小:", row)
        self.lbl_size_status = QLabel("")
        theme.apply_role(self.lbl_size_status, "muted")
        form_size.addRow(self.lbl_size_status)
        box_general.addWidget(grp_size)

        grp_pos = SectionCard("强制固定游戏窗口位置")
        form_pos = QFormLayout(grp_pos)
        form_pos.setVerticalSpacing(3)
        self.check_force_pos = QCheckBox("启用：自动把已绑定窗口固定在下方客户区坐标")
        self.check_force_pos.setToolTip("开启后拖动窗口会被拉回原位；如需移动请先关闭本开关")
        self.check_force_pos.setChecked(bool(g.get("force_window_pos", False)))
        self.check_force_pos.toggled.connect(self.app_window.on_force_pos_toggled)
        form_pos.addRow(self.check_force_pos)
        self.spin_game_x = QSpinBox()
        self.spin_game_x.setRange(-3840, 7680)
        self.spin_game_x.setValue(int(g.get("game_x", 0) or 0))
        self.spin_game_x.setFixedWidth(74)
        self.spin_game_y = QSpinBox()
        self.spin_game_y.setRange(-3840, 7680)
        self.spin_game_y.setValue(int(g.get("game_y", 0) or 0))
        self.spin_game_y.setFixedWidth(74)
        btn_read_pos = QPushButton("读取当前")
        btn_read_pos.clicked.connect(self.read_current_pos)
        btn_apply_pos = QPushButton("立即固定")
        btn_apply_pos.clicked.connect(self.apply_window_pos)
        row = QHBoxLayout()
        row.addWidget(QLabel("X:"))
        row.addWidget(self.spin_game_x)
        row.addWidget(QLabel("Y:"))
        row.addWidget(self.spin_game_y)
        row.addWidget(btn_read_pos)
        row.addWidget(btn_apply_pos)
        form_pos.addRow("目标位置:", row)
        self.lbl_pos_status = QLabel("")
        theme.apply_role(self.lbl_pos_status, "muted")
        form_pos.addRow(self.lbl_pos_status)
        box_general.addWidget(grp_pos)
        # 宽高/坐标改动后自动防抖保存，避免重开程序丢失上次设置
        for spin in (self.spin_game_w, self.spin_game_h, self.spin_game_x, self.spin_game_y):
            spin.valueChanged.connect(self.app_window.on_window_layout_changed)

        wp_cfg = config.load_wallpaper()
        grp_wp = SectionCard("首页壁纸（本地文件夹随机显示）")
        form_wp = QFormLayout(grp_wp)
        form_wp.setVerticalSpacing(3)
        self.edit_wp_dir = QLineEdit(str(wp_cfg.get("wallpaper_dir", "")))
        self.edit_wp_dir.setPlaceholderText("留空使用 %APPDATA%\\ShiYang\\wallpapers")
        btn_open_wp_dir = QPushButton("打开目录")
        btn_open_wp_dir.clicked.connect(self.open_wallpaper_dir)
        btn_pick_wp_dir = QPushButton("选择文件夹...")
        btn_pick_wp_dir.clicked.connect(self.pick_wallpaper_dir)
        row = QHBoxLayout()
        row.addWidget(self.edit_wp_dir, 1)
        row.addWidget(btn_open_wp_dir)
        row.addWidget(btn_pick_wp_dir)
        form_wp.addRow("壁纸目录:", row)

        self.lbl_fixed_wp = QLabel("")
        theme.apply_role(self.lbl_fixed_wp, "muted")
        btn_pick_local = QPushButton("选择图片...")
        btn_pick_local.clicked.connect(self.pick_local_wallpaper)
        btn_clear_local = QPushButton("清除")
        btn_clear_local.clicked.connect(self.clear_local_wallpaper)
        row = QHBoxLayout()
        row.addWidget(self.lbl_fixed_wp, 1)
        row.addWidget(btn_pick_local)
        row.addWidget(btn_clear_local)
        form_wp.addRow("固定单图:", row)
        self._set_fixed_wallpaper(str(wp_cfg.get("local_wallpaper", "")))

        self.lbl_wp_preview = QLabel()
        self.lbl_wp_preview.setObjectName("WallpaperPreview")
        self.lbl_wp_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_wp_preview.setFixedSize(210, 118)
        self.lbl_wp_preview_info = QLabel("")
        theme.apply_role(self.lbl_wp_preview_info, "hint")
        self.lbl_wp_preview_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_wp_shuffle = QPushButton("换一张预览")
        self.btn_wp_shuffle.clicked.connect(self.shuffle_wp_preview)
        prev_box = QWidget()
        prev_lay = QVBoxLayout(prev_box)
        prev_lay.setContentsMargins(0, 0, 0, 0)
        prev_lay.setSpacing(3)
        prev_lay.addWidget(self.lbl_wp_preview, 0, Qt.AlignmentFlag.AlignHCenter)
        prev_lay.addWidget(self.lbl_wp_preview_info)
        prev_lay.addWidget(self.btn_wp_shuffle, 0, Qt.AlignmentFlag.AlignHCenter)
        form_wp.addRow("预览:", prev_box)

        self.slider_wp_softness = QSlider(Qt.Orientation.Horizontal)
        self.slider_wp_softness.setRange(0, 100)
        try:
            softness = max(0, min(100, int(wp_cfg.get("wallpaper_softness", 35))))
        except (TypeError, ValueError):
            softness = 35
        self.slider_wp_softness.setValue(softness)
        self.lbl_wp_softness = QLabel(f"{softness}%")
        self.lbl_wp_softness.setFixedWidth(36)
        self.slider_wp_softness.valueChanged.connect(self._on_wp_softness_changed)
        row = QHBoxLayout()
        row.addWidget(self.slider_wp_softness, 1)
        row.addWidget(self.lbl_wp_softness)
        form_wp.addRow("柔和度:", row)

        self.chk_clock_card = QCheckBox("显示首页时间问候卡")
        self.chk_clock_card.setChecked(bool(wp_cfg.get("show_clock_card", True)))
        self.chk_clock_card.toggled.connect(self._on_clock_card_toggled)
        form_wp.addRow("时间卡:", self.chk_clock_card)

        btn_save_wp = QPushButton("保存并刷新首页")
        btn_save_wp.clicked.connect(self.save_wallpaper)
        self.lbl_wp_status = QLabel("")
        theme.apply_role(self.lbl_wp_status, "muted")
        row = QHBoxLayout()
        row.addWidget(btn_save_wp)
        row.addWidget(self.lbl_wp_status, 1)
        form_wp.addRow(row)

        self._wp_preview_path = None
        self.edit_wp_dir.textChanged.connect(self._update_wp_preview)
        self._update_wp_preview()

        box_general.addWidget(grp_wp)
        box_general.addStretch(1)

        grp_bundle = SectionCard("配置包导入 / 导出")
        vbox_bundle = QVBoxLayout(grp_bundle)
        vbox_bundle.setContentsMargins(6, 6, 6, 6)
        vbox_bundle.setSpacing(3)
        hint_bundle = QLabel(
            "导出可按全部脚本（含全局检测）或当前脚本打包为 zip；导入为合并式恢复，"
            "不包含窗口绑定与壁纸等本机设置。"
        )
        hint_bundle.setWordWrap(True)
        theme.apply_role(hint_bundle, "muted")
        vbox_bundle.addWidget(hint_bundle)
        row = QHBoxLayout()
        self.combo_export_scope = QComboBox()
        self.combo_export_scope.addItems(["全部脚本 + 全局检测", "仅当前脚本"])
        self.combo_export_scope.setFixedWidth(150)
        btn_export = QPushButton("导出配置包...")
        btn_export.clicked.connect(self.export_bundle)
        btn_import = QPushButton("导入配置包...")
        btn_import.clicked.connect(self.import_bundle)
        row.addWidget(QLabel("范围:"))
        row.addWidget(self.combo_export_scope)
        row.addWidget(btn_export)
        row.addWidget(btn_import)
        row.addStretch(1)
        vbox_bundle.addLayout(row)
        self.lbl_bundle_status = QLabel("")
        theme.apply_role(self.lbl_bundle_status, "muted")
        vbox_bundle.addWidget(self.lbl_bundle_status)
        box_bundle.addWidget(grp_bundle)

        grp_bak = SectionCard("配置备份与恢复")
        vbox_bak = QVBoxLayout(grp_bak)
        vbox_bak.setContentsMargins(6, 6, 6, 6)
        vbox_bak.setSpacing(4)
        self.list_backups = QListWidget()
        self.list_backups.setMaximumHeight(120)
        self.list_backups.itemSelectionChanged.connect(self._on_backup_selected)
        vbox_bak.addWidget(self.list_backups)
        row = QHBoxLayout()
        btn_refresh_bak = QPushButton("刷新列表")
        btn_refresh_bak.clicked.connect(self.refresh_backups)
        self.btn_restore_bak = QPushButton("恢复所选备份...")
        self.btn_restore_bak.setEnabled(False)
        self.btn_restore_bak.clicked.connect(self.restore_selected_backup)
        self.btn_script_rollback = QPushButton("单脚本回滚...")
        self.btn_script_rollback.clicked.connect(self.open_script_rollback)
        btn_open_bak = QPushButton("打开备份目录")
        btn_open_bak.clicked.connect(self.open_backup_dir)
        row.addWidget(btn_refresh_bak)
        row.addWidget(self.btn_restore_bak)
        row.addWidget(self.btn_script_rollback)
        row.addWidget(btn_open_bak)
        row.addStretch(1)
        vbox_bak.addLayout(row)
        self.lbl_bak_status = QLabel("按内容去重与 60 秒节流自动留档；每日首变和高风险操作强制保留关键快照")
        theme.apply_role(self.lbl_bak_status, "muted")
        vbox_bak.addWidget(self.lbl_bak_status)
        box_bundle.addWidget(grp_bak)
        self.refresh_backups()

        grp_paths = SectionCard("配置与识别图位置")
        form_paths = QFormLayout(grp_paths)
        form_paths.setVerticalSpacing(3)
        lbl_cfg_path = QLabel(str(config.user_dir()))
        lbl_tpl_path = QLabel(str(config.templates_root()))
        lbl_cfg_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl_tpl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form_paths.addRow("配置文件:", lbl_cfg_path)
        row = QHBoxLayout()
        row.addWidget(lbl_tpl_path, 1)
        btn_manage_tpl = QPushButton("管理识别图...")
        btn_manage_tpl.clicked.connect(self.open_template_manager)
        row.addWidget(btn_manage_tpl)
        form_paths.addRow("识别图:", row)
        box_bundle.addWidget(grp_paths)

        grp_log = SectionCard("运行日志（落盘 + 按步统计）")
        form_log = QFormLayout(grp_log)
        form_log.setVerticalSpacing(3)
        self.check_save_logs = QCheckBox("启用：把运行日志与按步统计写入文件")
        self.check_save_logs.setChecked(bool(g.get("save_logs", True)))
        self.check_save_logs.toggled.connect(self.app_window.on_save_logs_toggled)
        form_log.addRow(self.check_save_logs)
        self.spin_log_keep = QSpinBox()
        self.spin_log_keep.setRange(1, 365)
        self.spin_log_keep.setValue(max(1, min(365, int(g.get("log_keep_days", 7) or 7))))
        self.spin_log_keep.setFixedWidth(58)
        self.spin_log_keep.valueChanged.connect(self.app_window.on_log_keep_changed)
        btn_open_logs = QPushButton("打开日志目录")
        btn_open_logs.clicked.connect(self.open_log_dir)
        btn_log_stats = QPushButton("查看统计")
        btn_log_stats.clicked.connect(self.open_log_stats)
        row = QHBoxLayout()
        row.addWidget(QLabel("保留:"))
        row.addWidget(self.spin_log_keep)
        row.addWidget(QLabel("天"))
        row.addStretch(1)
        row.addWidget(btn_log_stats)
        row.addWidget(btn_open_logs)
        form_log.addRow(row)
        lbl_log_dir = QLabel(str(config.log_dir()))
        lbl_log_dir.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form_log.addRow("日志目录:", lbl_log_dir)
        box_bundle.addWidget(grp_log)
        box_bundle.addStretch(1)

        # --- 关于 ---
        grp_about = SectionCard("应用信息")
        vbox_about = QVBoxLayout(grp_about)
        vbox_about.setContentsMargins(8, 6, 8, 6)
        vbox_about.setSpacing(3)
        row_about_head = QHBoxLayout()
        row_about_head.setSpacing(8)
        lbl_about_icon = QLabel()
        icon_pix = _app_icon_pixmap()
        if not icon_pix.isNull():
            lbl_about_icon.setPixmap(icon_pix.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))
        lbl_about_icon.setFixedSize(40, 40)
        row_about_head.addWidget(lbl_about_icon)
        lbl_about_title = QLabel(window_title())
        theme.apply_role(lbl_about_title, "section_title")
        row_about_head.addWidget(lbl_about_title)
        row_about_head.addStretch(1)
        is_admin = input_sim.is_admin()
        self.badge_about_admin = StatusBadge(
            "管理员运行" if is_admin else "非管理员运行", "ok" if is_admin else "warn"
        )
        if not is_admin:
            self.badge_about_admin.setToolTip("游戏若以管理员运行，请右键以管理员身份启动本工具")
        row_about_head.addWidget(self.badge_about_admin)
        vbox_about.addLayout(row_about_head)
        lbl_about_meta = QLabel(
            f"作者：{APP_AUTHOR}　·　更新时间：{APP_BUILD_DATE}　·　环境：{APP_ENVIRONMENT}"
        )
        lbl_about_meta.setWordWrap(True)
        theme.apply_role(lbl_about_meta, "hint")
        vbox_about.addWidget(lbl_about_meta)
        lbl_about_intro = QLabel(APP_INTRO)
        lbl_about_intro.setWordWrap(True)
        theme.apply_role(lbl_about_intro, "muted")
        vbox_about.addWidget(lbl_about_intro)
        lbl_about_disclaimer = QLabel(APP_DISCLAIMER)
        lbl_about_disclaimer.setWordWrap(True)
        theme.apply_role(lbl_about_disclaimer, "hint")
        vbox_about.addWidget(lbl_about_disclaimer)
        box_about.addWidget(grp_about)

        grp_about_paths = SectionCard("数据与目录")
        form_about_paths = QFormLayout(grp_about_paths)
        form_about_paths.setVerticalSpacing(3)
        for label, path in (
            ("配置目录:", config.user_dir()),
            ("识别图:", config.templates_root()),
            ("壁纸目录:", config.wallpaper_dir()),
            ("日志目录:", config.log_dir()),
            ("自动备份:", config.backup_dir()),
        ):
            lbl = QLabel(str(path))
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setToolTip(str(path))
            form_about_paths.addRow(label, lbl)
        row = QHBoxLayout()
        btn_open_data = QPushButton("打开数据目录")
        btn_open_data.clicked.connect(self.open_user_dir)
        btn_open_backups = QPushButton("打开备份目录")
        btn_open_backups.clicked.connect(self.open_backup_dir)
        btn_copy_diag = QPushButton("复制诊断信息")
        btn_copy_diag.clicked.connect(self.copy_diagnostics)
        row.addWidget(btn_open_data)
        row.addWidget(btn_open_backups)
        row.addWidget(btn_copy_diag)
        row.addStretch(1)
        form_about_paths.addRow(row)
        self.lbl_about_status = QLabel("")
        theme.apply_role(self.lbl_about_status, "muted")
        form_about_paths.addRow(self.lbl_about_status)
        box_about.addWidget(grp_about_paths)

        grp_about_run = SectionCard("运行状态")
        form_about_run = QFormLayout(grp_about_run)
        form_about_run.setVerticalSpacing(3)
        self.lbl_about_bind = QLabel("")
        self.lbl_about_input = QLabel("")
        self.lbl_about_counts = QLabel("")
        self.lbl_about_recovery = QLabel("")
        self.lbl_about_recovery.setWordWrap(True)
        theme.apply_role(self.lbl_about_recovery, "muted")
        form_about_run.addRow("窗口绑定:", self.lbl_about_bind)
        form_about_run.addRow("注入方式:", self.lbl_about_input)
        form_about_run.addRow("本机数据:", self.lbl_about_counts)
        form_about_run.addRow("自动恢复:", self.lbl_about_recovery)
        box_about.addWidget(grp_about_run)
        box_about.addStretch(1)
        self.refresh_about()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_about()

    def open_dir(self, folder: Path, title: str):
        try:
            os.startfile(str(folder))
        except OSError as e:
            QMessageBox.information(self, title, f"{folder}\n（无法自动打开：{e}）")

    def open_user_dir(self):
        self.open_dir(config.user_dir(), "数据目录")

    def open_backup_dir(self):
        self.open_dir(config.backup_dir(), "备份目录")

    def _about_diagnostics(self) -> str:
        aw = self.app_window
        hwnd = aw.bound_hwnd()
        bound = f"{window.title(hwnd)} (HWND {hwnd})" if hwnd and window.is_valid(hwnd) else "未绑定"
        method = (
            "窗口消息（message）"
            if aw.global_cfg.get("input_method") == "message"
            else "SendInput"
        )
        notices = getattr(aw, "recovery_notices", []) or []
        return "\n".join([
            window_title(),
            f"作者: {APP_AUTHOR} / 更新时间: {APP_BUILD_DATE}",
            f"运行环境: {APP_ENVIRONMENT}",
            f"管理员权限: {'是' if input_sim.is_admin() else '否'}",
            f"窗口绑定: {bound}",
            f"注入方式: {method}",
            f"脚本: {len(aw.profiles)} 个 / 分组: {len(config.nav_groups(aw.nav))} 个",
            f"识别图: {len(config._iter_template_images(config.templates_root()))} 张",
            f"配置备份: {len(list(config.backup_dir().glob('*.bak')))} 份",
            f"配置目录: {config.user_dir()}",
            f"最近自动恢复: {'；'.join(notices) if notices else '无'}",
        ])

    def copy_diagnostics(self):
        try:
            QApplication.clipboard().setText(self._about_diagnostics())
            self.lbl_about_status.setText("诊断信息已复制到剪贴板")
        except (OSError, RuntimeError) as e:
            self.lbl_about_status.setText(f"复制失败：{e}")
        self.app_window.statusBar().showMessage("诊断信息已复制", 3000)

    def refresh_about(self):
        if not hasattr(self, "lbl_about_bind"):
            return
        aw = self.app_window
        hwnd = aw.bound_hwnd()
        self.lbl_about_bind.setText(
            f"{window.title(hwnd)} (HWND {hwnd})" if hwnd and window.is_valid(hwnd) else "未绑定"
        )
        self.lbl_about_input.setText(
            "窗口消息（message，不移动真实光标）"
            if aw.global_cfg.get("input_method") == "message"
            else "SendInput（前台真实输入，默认）"
        )
        n_images = len(config._iter_template_images(config.templates_root()))
        n_baks = len(list(config.backup_dir().glob("*.bak")))
        self.lbl_about_counts.setText(
            f"脚本 {len(aw.profiles)} 个 · 分组 {len(config.nav_groups(aw.nav))} 个 · "
            f"识别图 {n_images} 张 · 备份 {n_baks} 份"
        )
        notices = getattr(aw, "recovery_notices", []) or []
        self.lbl_about_recovery.setText("；".join(notices) if notices else "无（配置正常）")
        theme.apply_role(self.lbl_about_recovery, "danger" if notices else "muted")
        self.lbl_about_recovery.style().unpolish(self.lbl_about_recovery)
        self.lbl_about_recovery.style().polish(self.lbl_about_recovery)

    def refresh_bind(self, text: str = "", bound: bool = False):
        if text:
            self.lbl_bind_status.setText(text)

    def refresh_windows(self):
        self.app_window.refresh_windows()

    def on_window_selected(self, _index):
        hwnd = self.combo_windows.currentData()
        if hwnd:
            self.lbl_bind_status.setText(f"已选择: {window.title(hwnd)}，请点击「绑定窗口」确认")

    def bind_window(self):
        self.app_window.bind_window(self.combo_windows.currentData())

    def read_current_size(self):
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            self.lbl_size_status.setText("请先绑定游戏窗口")
            return
        try:
            _x, _y, w, h = window.client_rect(hwnd)
            self.spin_game_w.setValue(w)
            self.spin_game_h.setValue(h)
            self.lbl_size_status.setText(f"已读入当前客户区 {w}x{h}")
        except OSError as e:
            self.lbl_size_status.setText(f"读取失败: {e}")

    def apply_window_size(self):
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            QMessageBox.warning(self, "未绑定窗口", "请先在上方选择并绑定游戏窗口。")
            return
        self.app_window.save_global()
        w, h = self.spin_game_w.value(), self.spin_game_h.value()
        ok, actual = window.ensure_client_size(hwnd, w, h)
        if ok:
            self.lbl_size_status.setText(f"已固定为 {actual[2]}x{actual[3]}")
            self.app_window.refresh_bind_status()
        else:
            self.lbl_size_status.setText(
                f"未能固定为 {w}x{h}，当前 {actual[2]}x{actual[3]}（游戏可能限制窗口尺寸）"
            )

    def read_current_pos(self):
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            self.lbl_pos_status.setText("请先绑定游戏窗口")
            return
        try:
            x, y, _w, _h = window.client_rect(hwnd)
            self.spin_game_x.setValue(x)
            self.spin_game_y.setValue(y)
            self.lbl_pos_status.setText(f"已读入当前客户区位置 ({x}, {y})")
        except OSError as e:
            self.lbl_pos_status.setText(f"读取失败: {e}")

    def apply_window_pos(self):
        hwnd = self.app_window.bound_hwnd()
        if not hwnd or not window.is_valid(hwnd):
            QMessageBox.warning(self, "未绑定窗口", "请先在上方选择并绑定游戏窗口。")
            return
        self.app_window.save_global()
        x, y = self.spin_game_x.value(), self.spin_game_y.value()
        ok, actual = window.ensure_client_pos(hwnd, x, y)
        if ok:
            self.lbl_pos_status.setText(f"已固定到 ({actual[0]}, {actual[1]})")
            self.app_window.refresh_bind_status()
        else:
            self.lbl_pos_status.setText(
                f"未能移动到 ({x}, {y})，当前 ({actual[0]}, {actual[1]})"
            )

    def _update_stop_key_label(self, key_name: str):
        text = key_name or "已禁用"
        self.lbl_stop_key.setText(text if key_name else f"{text}（运行中无法一键急停）")
        theme.apply_role(self.lbl_stop_key, "danger" if key_name else "muted")

    def record_stop_key(self):
        name = keycapture.capture_key(self)
        if not name:
            return
        self._update_stop_key_label(name)
        self.app_window.set_emergency_stop_key(name)
        self.app_window.save_global()

    def disable_stop_key(self):
        self._update_stop_key_label("")
        self.app_window.set_emergency_stop_key("")
        self.app_window.save_global()

    def open_log_dir(self):
        folder = config.log_dir()
        try:
            os.startfile(str(folder))
        except OSError as e:
            QMessageBox.information(self, "日志目录", f"{folder}\n（无法自动打开：{e}）")

    def open_wallpaper_dir(self):
        folder = config.wallpaper_dir({"wallpaper_dir": self.edit_wp_dir.text().strip()})
        self.open_dir(folder, "壁纸目录")

    def pick_wallpaper_dir(self):
        start = self.edit_wp_dir.text().strip() or str(config.user_dir() / "wallpapers")
        folder = QFileDialog.getExistingDirectory(self, "选择壁纸文件夹", start)
        if folder:
            self.edit_wp_dir.setText(folder)
            self._update_wp_preview()

    def _set_fixed_wallpaper(self, path: str):
        """只保留有效的固定单图；显示文件名而非绝对路径，失效则回到目录随机。"""
        path = str(path or "").strip()
        self._fixed_wallpaper = path if config.is_wallpaper_image(path) else ""
        if self._fixed_wallpaper:
            self.lbl_fixed_wp.setText(Path(self._fixed_wallpaper).name)
        else:
            self.lbl_fixed_wp.setText("未设置（从壁纸目录随机）")

    def pick_local_wallpaper(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择固定壁纸图片", "", "图片 (*.jpg *.jpeg *.png *.bmp *.webp)"
        )
        if path:
            self._set_fixed_wallpaper(path)
            self._update_wp_preview()

    def clear_local_wallpaper(self):
        self._set_fixed_wallpaper("")
        self._update_wp_preview()

    def _current_wp_cfg(self) -> dict:
        cfg = config.load_wallpaper()
        cfg["wallpaper_dir"] = self.edit_wp_dir.text().strip()
        cfg["local_wallpaper"] = self._fixed_wallpaper
        cfg["wallpaper_softness"] = self.slider_wp_softness.value()
        cfg["show_clock_card"] = self.chk_clock_card.isChecked()
        return cfg

    def _update_wp_preview(self, *_args):
        if not hasattr(self, "slider_wp_softness"):
            return
        cfg = self._current_wp_cfg()
        fixed = cfg["local_wallpaper"]
        images = config.list_wallpapers({"wallpaper_dir": cfg["wallpaper_dir"]})
        if fixed and config.is_wallpaper_image(fixed):
            path = Path(fixed)
        elif images:
            path = self._wp_preview_path if self._wp_preview_path in images else images[0]
        else:
            path = None
        self._wp_preview_path = path
        if path is None:
            self.lbl_wp_preview.clear()
            self.lbl_wp_preview.setText("目录中暂无图片")
            self.lbl_wp_preview_info.setText("把图片放进壁纸目录即可随机显示")
            return
        pix = QPixmap()
        if pix.load(str(path)):
            scaled = pix.scaled(
                210, 118,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_wp_preview.setPixmap(apply_soft_veil(scaled, cfg["wallpaper_softness"]))
            self.lbl_wp_preview_info.setText(f"{path.name}（目录共 {len(images)} 张）")
        else:
            self.lbl_wp_preview.clear()
            self.lbl_wp_preview_info.setText(f"无法读取：{path.name}")

    def shuffle_wp_preview(self):
        images = config.list_wallpapers({"wallpaper_dir": self.edit_wp_dir.text().strip()})
        if not images:
            self._update_wp_preview()
            return
        pool = [p for p in images if p != self._wp_preview_path] or images
        self._wp_preview_path = random.choice(pool)
        self._update_wp_preview()

    def _on_wp_softness_changed(self, value):
        self.lbl_wp_softness.setText(f"{value}%")
        self.app_window.preview_wallpaper_softness(value)
        self._update_wp_preview()

    def _on_clock_card_toggled(self, checked):
        self.app_window.preview_clock_card(checked)

    def save_wallpaper(self):
        cfg = self._current_wp_cfg()
        config.save_wallpaper(cfg)
        self.lbl_wp_status.setText("已保存并刷新首页")
        self.app_window.reload_wallpaper(randomize=True)

    def open_template_manager(self):
        from .template_manager import TemplateManagerDialog
        TemplateManagerDialog(self.app_window, self).exec()

    def open_log_stats(self):
        from .log_stats_dialog import LogStatsDialog
        LogStatsDialog(self).exec()

    def refresh_backups(self):
        items = backup_manager.list_backups()
        self._backup_items = items
        self.list_backups.clear()
        last_date = ""
        today = datetime.now().strftime("%Y-%m-%d")
        for item in items:
            if item["date"] != last_date:
                tag = "今天" if item["date"] == today else item["date"]
                head = QListWidgetItem(f"── {tag} ──")
                head.setFlags(Qt.ItemFlag.NoItemFlags)
                head.setForeground(QColor(theme.PALETTE["text_muted"]))
                self.list_backups.addItem(head)
                last_date = item["date"]
            detail = item["diff"] or item["summary"]
            label = (
                f"  {item['mtime'][11:]}  [{item['kind_label']}] {item['target']}"
                f"  {item['label']} · {detail}"
            )
            lw = QListWidgetItem(label)
            lw.setData(Qt.ItemDataRole.UserRole, str(item["path"]))
            self.list_backups.addItem(lw)
        self.btn_restore_bak.setEnabled(False)
        key = sum(1 for i in items if i["kind"] in ("milestone", "high_risk"))
        self.lbl_bak_status.setText(
            f"共 {len(items)} 份（关键快照 {key} 份）；恢复前先留标签快照，也可单脚本回滚"
            if items else "暂无备份；点击「刷新列表」更新"
        )

    def _on_backup_selected(self):
        item = self.list_backups.currentItem()
        self.btn_restore_bak.setEnabled(bool(item and item.data(Qt.ItemDataRole.UserRole)))

    def open_script_rollback(self):
        from .script_version import ScriptVersionDialog
        ScriptVersionDialog(self.app_window, self).exec()
        self.refresh_backups()

    def restore_selected_backup(self):
        item = self.list_backups.currentItem()
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        ok, msg = backup_manager.restore_backup(path)
        if ok:
            reply = QMessageBox.question(
                self, "备份已恢复", msg + "\n\n是否立即重启程序？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            self.lbl_bak_status.setText(msg)
            if reply == QMessageBox.StandardButton.Yes:
                self.app_window.restart_application()
        else:
            QMessageBox.warning(self, "恢复失败", msg)
            self.lbl_bak_status.setText(msg)

    def export_bundle(self):
        page = self.app_window.active_page
        if self.combo_export_scope.currentIndex() == 0:
            for pname, page in self.app_window.pages.items():
                if (pname in self.app_window.profiles
                        and hasattr(page, "current_config") and not page.is_running()):
                    self.app_window.save_profile(pname, page.current_config())
            profile_names, include_global, desc = None, True, "全部脚本与全局检测"
        else:
            if not page or page.name not in self.app_window.profiles:
                QMessageBox.information(self, "导出配置包", "请先打开要导出的脚本页面，或选择导出全部。")
                return
            target = page.name
            self.app_window.save_profile(target, page.current_config())
            profile_names, include_global, desc = [target], False, f"脚本「{target}」"
        default = f"ShiYang_配置_{datetime.now():%Y%m%d}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出配置包", default, "ShiYang 配置包 (*.zip)")
        if not path:
            return
        try:
            manifest = config.export_config_bundle(Path(path), profile_names, include_global)
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))
            return
        msg = f"已导出 {desc}：{len(manifest['profiles'])} 个脚本"
        self.lbl_bundle_status.setText(msg)
        self.app_window.statusBar().showMessage(msg + f" -> {path}")

    def import_bundle(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入配置包", "", "ShiYang 配置包 (*.zip)")
        if not path:
            return
        dlg = ImportBundleDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        rename_conflicts = dlg.chk_rename.isChecked()
        restore_nav = dlg.chk_restore_nav.isChecked()
        try:
            with config.backup_context("导入配置包", high_risk=True):
                config.create_high_risk_snapshot("导入配置包前")
                result = config.import_config_bundle(
                    Path(path), rename_conflicts=rename_conflicts, restore_nav=restore_nav
                )
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            QMessageBox.warning(self, "导入失败", str(e))
            return
        self.app_window.apply_import_result(result)
        msg = (
            f"已导入 {len(result['profiles'])} 个脚本、{result['templates']} 张识别图"
            + ("（含全局检测）" if result["global"] else "")
        )
        self.lbl_bundle_status.setText(msg)
        self.app_window.statusBar().showMessage(msg)


