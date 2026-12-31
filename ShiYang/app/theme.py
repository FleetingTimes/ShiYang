"""ShiYang 设计令牌与统一 QSS。

所有颜色、字号、圆角、间距集中在此，UI 层不再散落内联 setStyleSheet。
保留既有 objectName / class 属性，确保交互与回归测试完全兼容。
"""

# ---- 色板（语义化）----
PALETTE = {
    "primary": "#e53935",
    "primary_dark": "#c62828",
    "primary_deep": "#b71c1c",
    "primary_soft": "#fdecea",
    "primary_tint": "#fff5f5",
    "primary_hover": "#fff2f2",
    "primary_border": "rgba(229, 57, 53, 0.22)",
    "primary_border_strong": "rgba(229, 57, 53, 0.48)",
    "text": "#332828",
    "text_sub": "#6d5e5e",
    "text_muted": "#948686",
    "text_faint": "#b3a7a7",
    "on_primary": "#ffffff",
    "surface": "#ffffff",
    "surface_card": "rgba(255, 255, 255, 0.94)",
    "surface_soft": "rgba(247, 244, 244, 0.94)",
    "surface_hover": "#fff2f2",
    "surface_disabled": "#f3eeee",
    "border": "#e6d8d8",
    "border_light": "#efe3e3",
    "ok": "#2e7d32",
    "ok_soft": "#eaf4eb",
    "warn": "#ef6c00",
    "warn_dark": "#e65100",
    "warn_soft": "#fff3e0",
    "danger": "#b71c1c",
    "danger_soft": "#fff0f0",
    "idle": "#9a8c8c",
    "idle_soft": "#f2eded",
    "checkbox_on": "#475569",      # 勾选框用中性深灰蓝，红色只留给主操作/危险项
    "checkbox_border": "#334155",
}

# ---- 度量 ----
METRICS = {
    "fs_xs": 10,    # 提示、脚注（原 9px 统一提到 10px）
    "fs_sm": 11,    # 正文、表单、按钮
    "fs_md": 12,    # 卡片标题、子导航
    "fs_lg": 14,    # 主导航
    "fs_title": 17, # 页面标题
    "radius_sm": 4,
    "radius_md": 6,
    "radius_lg": 8,
    "space_xs": 2,
    "space_sm": 4,
    "space_md": 6,
    "space_lg": 10,
    "control_h": 24,
}


def _c(key: str) -> str:
    return PALETTE[key]


def _f(key: str) -> str:
    return f"{METRICS[key]}px"


def apply_role(widget, role: str):
    """给控件打语义角色属性，由统一 QSS 接管样式。"""
    widget.setProperty("role", role)
    return widget


def qss() -> str:
    """生成完整应用样式表（侧栏 + 主区域 + 语义角色 + 自制复合控件）。"""
    p = PALETTE
    m = METRICS
    return f"""
/* ===== 全局基线 ===== */
QWidget {{ font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif; }}
QLabel {{ font-size: {m['fs_sm']}px; color: {p['text']}; }}
QLabel[role="page_title"] {{ font-size: {m['fs_title']}px; font-weight: 700; color: {p['primary']}; }}
QLabel[role="section_title"] {{ font-size: 13px; font-weight: 600; color: {p['primary_deep']}; }}
QLabel[role="card_title"], QLabel#CardTitle {{ font-size: {m['fs_md']}px; font-weight: 700; color: {p['primary_deep']}; }}
QLabel[role="muted"] {{ font-size: {m['fs_sm']}px; color: {p['text_sub']}; }}
QLabel[role="hint"] {{ font-size: {m['fs_xs']}px; color: {p['text_muted']}; }}
QLabel[role="faint"] {{ font-size: {m['fs_xs']}px; color: {p['text_faint']}; }}
QLabel[role="empty"] {{ font-size: {m['fs_sm']}px; color: {p['text_muted']}; }}
QLabel[role="accent"] {{ font-size: {m['fs_xs']}px; font-weight: 600; color: {p['primary_deep']}; }}
QLabel[role="danger"] {{ font-size: {m['fs_xs']}px; font-weight: 600; color: {p['danger']}; }}
QLabel[role="ok"] {{ font-size: {m['fs_xs']}px; font-weight: 600; color: {p['ok']}; }}
QLabel[role="warn"] {{ font-size: {m['fs_xs']}px; font-weight: 600; color: {p['warn_dark']}; }}
QLabel[role="chip_sub"] {{ font-size: {m['fs_xs']}px; color: {p['text_muted']}; }}
QLabel[role="chip_title"] {{ font-size: {m['fs_sm']}px; font-weight: 600; color: {p['text']}; }}
QLabel[role="chip_title"][current="true"] {{ color: {p['primary_deep']}; }}
QLabel[role="chip_title"][disabled="true"] {{ color: {p['text_muted']}; font-weight: 400; }}
QLabel[role="arrow"] {{ font-size: 15px; font-weight: 700; color: #d6b4b4; }}
QLabel[role="hint_box"] {{
    font-size: {m['fs_xs']}px; color: #9a7676;
    background: rgba(253, 236, 234, 0.75);
    border-radius: {m['radius_sm']}px; padding: 4px 6px;
}}
QPushButton[role="tiny_close"] {{
    background: {p['surface']}; border: 1px solid #e0b4b4; color: {p['primary_dark']};
    font-size: {m['fs_sm']}px; padding: 0px; border-radius: 3px; min-height: 0;
}}
QPushButton[role="tiny_close"]:hover {{ background: {p['primary_soft']}; border-color: {p['primary']}; }}
#ElapsedLabel {{ font-size: {m['fs_sm']}px; color: {p['text_muted']}; padding: 0 2px; }}
QStatusBar::item {{ border: none; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* ===== 侧栏导航 ===== */
QFrame#Sidebar {{
    background: {p['surface']};
    border-right: none;
}}
QPushButton.NavBtn {{
    background: transparent; border: none; color: {p['primary']};
    font-size: {m['fs_lg']}px; font-weight: 600; text-align: left;
    padding: 6px 10px; border-radius: {m['radius_sm']}px;
}}
QPushButton.NavBtn:hover {{ background: {p['primary_hover']}; }}
QPushButton.NavBtn:checked {{
    background: {p['primary_soft']}; border-left: 3px solid {p['primary']};
    padding-left: 7px; border-top-left-radius: 4px; border-bottom-left-radius: 4px;
}}
QPushButton.GroupBtn {{
    background: transparent; border: none; color: {p['primary_dark']};
    font-size: {m['fs_md']}px; font-weight: 600; text-align: left;
    padding: 5px 8px 5px 7px; border-radius: {m['radius_sm']}px;
}}
QPushButton.GroupBtn:hover {{ background: {p['primary_hover']}; }}
QPushButton.GroupBtn:checked {{
    background: {p['primary_tint']}; border-left: 3px solid #ef9a9a;
    padding-left: 5px; border-top-left-radius: 4px; border-bottom-left-radius: 4px;
}}
QPushButton.SubBtn {{
    background: transparent; border: none; color: {p['text_sub']};
    font-size: {m['fs_sm']}px; text-align: left;
    padding: 4px 6px 4px 14px; border-radius: {m['radius_sm']}px;
}}
QPushButton.SubBtn:hover {{ background: {p['primary_hover']}; color: {p['primary_deep']}; }}
QPushButton.SubBtn:checked {{
    background: {p['primary_soft']}; color: {p['primary_deep']}; font-weight: 600;
    border-left: 3px solid {p['primary']}; padding-left: 11px;
    border-top-left-radius: 4px; border-bottom-left-radius: 4px;
}}
QFrame#SidebarDivider {{ background: {p['border_light']}; border: none; }}

/* ===== 首页壁纸层 ===== */
QWidget#WallpaperOverlay {{ background: transparent; }}
QLabel#WallpaperSource {{ font-size: 10px; color: #8e828e; padding: 4px 12px; background: transparent; }}
QFrame#ClockCard {{
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-radius: 14px;
}}
QLabel#ClockTime {{ font-size: 40px; font-weight: 300; color: {p['text']}; }}
QLabel#ClockDate {{ font-size: 12px; color: {p['text_sub']}; }}
QLabel#ClockGreeting {{ font-size: 11px; color: {p['text_muted']}; }}
QLabel#WallpaperPreview {{
    background: {p['surface']}; border: 1px solid {p['border']};
    border-radius: {m['radius_sm']}px;
}}

/* ===== 容器卡片 ===== */
QGroupBox, SectionCard {{
    font-size: {m['fs_sm']}px; font-weight: 600; color: {p['primary_deep']};
    background: {p['surface_card']};
    border: 1px solid {p['primary_border']}; border-radius: {m['radius_md']}px;
    margin-top: 8px; padding: 10px 8px 8px 8px;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 9px; padding: 0 4px; }}
QFrame#FlowBar, QFrame#EditCard {{
    background: {p['surface_card']};
    border: 1px solid {p['primary_border']}; border-radius: {m['radius_md']}px;
}}
QFrame#EditCard[readonly="true"] {{ background: {p['surface_soft']}; }}
QFrame#StepChip {{
    background: {p['surface']};
    border: 1px solid {p['border']}; border-radius: {m['radius_sm']}px;
}}
QFrame#StepChip[selected="true"] {{ background: {p['primary_soft']}; border: 2px solid {p['primary']}; }}
QFrame#StepChip[disabled="true"] {{ background: {p['surface_disabled']}; border-style: dashed; }}
QFrame#tplCard {{
    border: 1px solid {p['border']}; border-radius: {m['radius_sm']}px;
    background: {p['surface']};
}}
QFrame#tplCard[selected="true"] {{ border: 2px solid {p['primary']}; background: {p['primary_tint']}; }}

/* ===== 按钮体系 ===== */
QPushButton {{
    font-size: {m['fs_sm']}px; padding: 3px 9px; min-height: 20px;
    background: {p['surface']}; border: 1px solid {p['border']};
    border-radius: {m['radius_sm']}px; color: {p['text']};
}}
QPushButton:hover {{ background: {p['primary_hover']}; border-color: {p['primary']}; }}
QPushButton:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']}; border-color: {p['border_light']};
}}
QPushButton.DangerBtn {{ color: {p['danger']}; background: {p['danger_soft']}; border-color: #f0caca; }}
QPushButton.DangerBtn:hover {{ background: {p['primary_soft']}; border-color: {p['primary']}; }}
#EditModeBtn {{
    background: {p['warn_soft']}; border: 1px solid {p['warn']}; color: {p['warn_dark']};
    font-size: {m['fs_sm']}px; font-weight: 600; padding: 3px 10px;
}}
#EditModeBtn:checked {{ background: {p['primary']}; border-color: {p['primary_dark']}; color: {p['on_primary']}; }}
#EditModeBtn:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']}; border: 1px solid {p['border']};
}}
#PrimaryBtn {{
    background: {p['primary']}; color: {p['on_primary']}; border: 1px solid {p['primary_dark']};
    font-weight: 600; padding: 3px 13px;
}}
#PrimaryBtn:hover {{ background: {p['primary_dark']}; }}
#PrimaryBtn[running="true"] {{
    background: #d8cfcf; color: #8a7d7d; border: 1px solid #c9bebe; font-weight: 600;
}}
#PauseBtn {{
    background: {p['warn']}; color: {p['on_primary']}; border: 1px solid {p['warn_dark']};
    font-weight: 600; padding: 3px 11px;
}}
#PauseBtn:hover {{ background: {p['warn_dark']}; }}
#PauseBtn:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']}; border: 1px solid {p['border']};
}}
#PauseBtn[paused="true"] {{ background: {p['ok']}; border: 1px solid #2b7a2e; }}
#PauseBtn[paused="true"]:hover {{ background: #388e3c; }}
#StopBtn {{
    background: {p['surface']}; color: {p['danger']}; border: 1px solid {p['primary']};
    font-weight: 600; padding: 3px 11px;
}}
#StopBtn:hover {{ background: {p['primary_soft']}; }}
#StopBtn:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']}; border: 1px solid {p['border']};
}}
#TryBtn {{
    background: {p['warn_soft']}; color: {p['warn_dark']}; border: 1px solid {p['warn']};
    font-weight: 600; padding: 3px 10px;
}}
#TryBtn:hover {{ background: #ffedd5; }}
#TryBtn:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']}; border: 1px solid {p['border']};
}}

/* ===== 表单控件 ===== */
QSpinBox, QDoubleSpinBox, QLineEdit, QComboBox {{
    font-size: {m['fs_sm']}px; padding: 2px 5px; min-height: 18px;
    background: {p['surface']}; border: 1px solid {p['border']};
    border-radius: {m['radius_sm']}px; color: {p['text']};
}}
QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QComboBox:focus {{
    border-color: {p['primary']};
}}
QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled, QComboBox:disabled {{
    background: {p['surface_disabled']}; color: {p['text_faint']};
}}
QListWidget, QPlainTextEdit {{
    font-size: {m['fs_sm']}px; background: {p['surface_card']};
    border: 1px solid {p['primary_border']}; border-radius: {m['radius_sm']}px;
}}
QCheckBox {{ font-size: {m['fs_sm']}px; color: {p['text']}; spacing: 4px; }}
QCheckBox::indicator {{
    width: 13px; height: 13px; border: 1px solid {p['border']};
    border-radius: 3px; background: {p['surface']};
}}
QCheckBox::indicator:hover {{ border-color: {p['checkbox_border']}; }}
QCheckBox::indicator:checked {{ background: {p['checkbox_on']}; border-color: {p['checkbox_border']}; }}
QCheckBox:disabled {{ color: {p['text_faint']}; }}

/* ===== 滑块与滚动条 ===== */
QSlider::groove:horizontal {{ height: 4px; background: #f3dede; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p['primary']}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {p['primary']}; border: 1px solid {p['primary_dark']};
    width: 12px; height: 12px; margin: -5px 0; border-radius: 6px;
}}
QScrollBar:vertical {{ width: 8px; background: transparent; }}
QScrollBar:horizontal {{ height: 8px; background: transparent; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: #e0cece; border-radius: 4px; min-height: 24px; min-width: 24px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: #d3b9b9; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ===== 设置页标签 ===== */
QTabWidget#SettingsTabs {{ background: transparent; border: none; }}
QTabWidget#SettingsTabs::pane {{ border: none; background: transparent; margin-top: 2px; }}
QTabWidget#SettingsTabs QTabBar::tab {{
    background: rgba(255,255,255,0.62); color: {p['text_sub']};
    border: 1px solid {p['primary_border']}; border-bottom: none;
    border-top-left-radius: {m['radius_sm']}px; border-top-right-radius: {m['radius_sm']}px;
    padding: 5px 15px; margin-right: 2px;
    font-size: {m['fs_sm']}px; font-weight: 600;
}}
QTabWidget#SettingsTabs QTabBar::tab:selected {{
    background: {p['surface']}; color: {p['primary_deep']};
    border-color: {p['primary_border_strong']}; border-bottom: 2px solid {p['primary']};
    padding-bottom: 4px;
}}
QTabWidget#SettingsTabs QTabBar::tab:hover:!selected {{ background: {p['primary_hover']}; }}

/* ===== 自制复合控件 ===== */
StatusBadge {{
    font-size: {m['fs_xs']}px; font-weight: 600; padding: 2px 7px;
    border-radius: 9px; border: 1px solid transparent;
}}
StatusBadge[state="idle"] {{ color: {p['idle']}; background: {p['idle_soft']}; }}
StatusBadge[state="running"] {{ color: {p['ok']}; background: {p['ok_soft']}; border-color: #c8e3ca; }}
StatusBadge[state="paused"] {{ color: {p['warn_dark']}; background: {p['warn_soft']}; border-color: #ffd8a8; }}
StatusBadge[state="dry"] {{ color: {p['warn_dark']}; background: {p['warn_soft']}; border-color: #ffd8a8; }}
StatusBadge[state="readonly"] {{ color: {p['idle']}; background: {p['idle_soft']}; border-color: {p['border_light']}; }}
StatusBadge[state="editing"] {{ color: {p['primary_deep']}; background: {p['primary_soft']}; border-color: {p['primary_border']}; }}

PillTabs {{ background: transparent; border: none; }}
PillTabs QPushButton {{
    font-size: {m['fs_xs']}px; padding: 2px 9px; min-height: 18px;
    background: {p['surface']}; color: {p['text_sub']};
    border: 1px solid {p['border']}; border-radius: 9px;
}}
PillTabs QPushButton:hover {{ background: {p['primary_hover']}; border-color: {p['primary_border_strong']}; }}
PillTabs QPushButton:checked {{
    background: {p['primary']}; color: {p['on_primary']};
    border-color: {p['primary_dark']}; font-weight: 600;
}}

ToggleSwitch {{
    font-size: {m['fs_sm']}px; padding: 2px 8px; min-height: 20px;
    background: {p['surface']}; color: {p['text_sub']};
    border: 1px solid {p['border']}; border-radius: 10px;
}}
ToggleSwitch:hover {{ border-color: {p['primary']}; }}
ToggleSwitch:checked {{
    background: {p['primary_soft']}; color: {p['primary_deep']};
    border-color: {p['primary']}; font-weight: 600;
}}

/* ===== 右键菜单（与侧栏共用色板、圆角与字号）===== */
QMenu {{
    background: {p['surface']};
    border: 1px solid {p['primary_border_strong']};
    border-radius: {m['radius_md']}px;
    padding: 4px 2px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: {m['fs_sm']}px;
    color: {p['text']};
}}
QMenu::item {{
    background: transparent;
    color: {p['text']};
    border-radius: {m['radius_sm']}px;
    padding: 5px 22px 5px 10px;
    margin: 1px 4px;
    min-width: 104px;
}}
QMenu::item:selected {{
    background: {p['primary_hover']};
    color: {p['primary_deep']};
}}
QMenu::item:disabled {{
    background: transparent;
    color: {p['text_faint']};
}}
QMenu::separator {{
    height: 1px;
    background: {p['border_light']};
    margin: 4px 10px;
}}
QMenu::indicator {{
    width: 13px;
    height: 13px;
}}
"""
