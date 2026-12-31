"""即时试匹配：抓当前游戏画面，直接显示每张识别图的实时置信度与命中框。

复用 AutomationWorker._match_rule 与 detector.find_template，
判定逻辑与真实运行完全一致，但不注入任何输入。
"""
from pathlib import Path
import time

import cv2
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import config, screenshot, theme, window
from .detector import find_template, load_template
from .worker import AutomationWorker


def _collect_condition_names(rule):
    """返回条件中引用的 (NOT 项图名集合, 正向项图名集合)，用于 NOT 确认提示判定"""
    neg, pos = set(), set()
    cond = rule.get("condition")

    def walk(node):
        if not isinstance(node, dict):
            return
        op = str(node.get("op", "")).strip().upper()
        if op in ("AND", "OR") and isinstance(node.get("terms"), list):
            for t in node["terms"]:
                if isinstance(t, dict):
                    walk(t)
            return
        name = str(node.get("name", "")).strip()
        if name:
            (neg if node.get("neg", False) else pos).add(name)

    walk(cond)
    return neg, pos


def _to_pixmap(bgr):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    img = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


class InstantMatchDialog(QDialog):
    def __init__(self, app_window, profile_name: str, parent=None):
        super().__init__(parent)
        self.app_window = app_window
        self.profile_name = profile_name
        self.setWindowTitle(f"即时试匹配 · {profile_name}")
        self.resize(980, 560)
        self._scale = 1.0
        self._boxes = []
        self._shown_rule_idx = None
        self._neg_states = {}  # 规则序号 -> NOT 确认计时状态，与真实运行的确认时长口径一致
        page = getattr(app_window, "pages", {}).get(profile_name)
        if page is not None and hasattr(page, "current_config") and not page.is_running():
            try:
                app_window.save_profile(profile_name, page.current_config())
            except Exception:
                pass
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("规则:"))
        self.combo_rule = QComboBox()
        self.combo_rule.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.combo_rule, 1)
        btn_refresh = QPushButton("重新抓取并匹配")
        btn_refresh.clicked.connect(self.refresh)
        top.addWidget(btn_refresh)
        root.addLayout(top)

        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)
        left = QVBoxLayout()
        self.lbl_hint = QLabel("")
        theme.apply_role(self.lbl_hint, "muted")
        left.addWidget(self.lbl_hint)
        self.lbl_preview = QLabel("抓取中...")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setStyleSheet("background: #1b1b1b; border: 1px solid #444;")
        left.addWidget(self.lbl_preview, 1)
        left_w = QWidget()
        left_w.setLayout(left)
        split.addWidget(left_w)

        right = QVBoxLayout()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["识别图", "阈值", "实测置信度"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        right.addWidget(self.table, 1)
        self.lbl_result = QLabel("")
        right.addWidget(self.lbl_result)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        right_w = QWidget()
        right_w.setLayout(right)
        split.addWidget(right_w)
        split.setSizes([600, 340])

    def _rules(self):
        if self.profile_name == config.GLOBAL_TEMPLATE_DIR:
            cfg = config.normalize_global_detect(config.load_global_detect())
        else:
            profile = config.load_profiles().get(self.profile_name)
            if not profile:
                return []
            cfg = config.effective_profile(profile)
        return [r for r in cfg.get("rules", []) if r.get("enabled", True)]

    def refresh(self):
        rules = self._rules()
        current = self.combo_rule.currentIndex()
        self.combo_rule.blockSignals(True)
        self.combo_rule.clear()
        for idx, rule in enumerate(rules):
            self.combo_rule.addItem(rule.get("name") or f"步骤{idx + 1}", idx)
        self.combo_rule.setCurrentIndex(min(max(0, current), max(0, len(rules) - 1)))
        new_idx = self.combo_rule.currentData()
        self.combo_rule.blockSignals(False)
        if self._shown_rule_idx != new_idx:
            # 切换规则相当于重新进入步骤：清空 NOT 连续未出现计时，避免沿用别的规则/旧会话状态；
            # 同一规则下重新抓取则保留计时，便于观察确认进度
            self._neg_states.clear()
            self._shown_rule_idx = new_idx
        self._match()

    def _match(self):
        hwnd = self.app_window.bound_hwnd()
        expected_pid = int(getattr(self.app_window, "_bound_pid", 0) or 0)
        if not hwnd or not window.matches_pid(hwnd, expected_pid):
            # 不弹模态框（构造对话框时会立即刷新，弹窗会打断操作），改为在窗口内提示
            self.combo_rule.blockSignals(True)
            self.combo_rule.clear()
            self.combo_rule.blockSignals(False)
            self.lbl_preview.setText("尚未绑定窗口")
            self.lbl_hint.setText("请先在「设置」页绑定游戏窗口，再点击「重新抓取并匹配」。")
            self.lbl_result.setText("综合判定：未执行（窗口未绑定或句柄已失效）")
            self.table.setRowCount(0)
            return
        idx = self.combo_rule.currentData()
        rules = self._rules()
        if idx is None or idx >= len(rules):
            self._boxes = []
            self.lbl_preview.setText("当前脚本没有启用规则")
            self.lbl_hint.setText("")
            self.lbl_result.setText("综合判定：未执行（没有启用规则）")
            self.table.setRowCount(0)
            return
        rule = rules[idx]
        try:
            image, _rect = screenshot.grab_client(hwnd, activate=False)
            cx, cy, cw, ch = window.client_rect(hwnd)
            client = (cx, cy, cw, ch)
        except Exception as e:
            self._boxes = []
            self.lbl_preview.setText(f"抓取失败：{e}")
            self.lbl_hint.setText("")
            self.lbl_result.setText("综合判定：未执行（抓取失败）")
            self.table.setRowCount(0)
            return

        names, templates, thresholds, missing = [], [], [], []
        default_thr = float(rule.get("threshold", 0.85))
        overrides = rule.get("template_thresholds") or {}
        for name in rule.get("templates", []):
            try:
                path = config.resolve_template(name, self.profile_name)
                tpl = load_template(path)
            except (OSError, ValueError) as e:
                missing.append(str(name or "(空名)"))
                continue
            fname = Path(path).name
            names.append(fname)
            templates.append(tpl)
            try:
                thresholds.append(float(overrides.get(fname, default_thr)))
            except (TypeError, ValueError):
                thresholds.append(default_thr)
        if not templates:
            self._boxes = []
            self.lbl_preview.setText("当前步骤没有可用识别图")
            self.lbl_result.setText(
                "综合判定：无可匹配图片" + (f"（跳过 {len(missing)} 张缺失/损坏图）" if missing else "")
            )
            self.lbl_hint.setText(
                f"客户区 {client[2]}×{client[3]} ｜已跳过 {len(missing)} 张缺失/损坏图："
                + "、".join(missing[:4])
                if missing else ""
            )
            self.table.setRowCount(0)
            return

        try:
            neg_confirm_ms = max(0, min(60000, int(rule.get("not_confirm_ms", 0) or 0)))
        except (TypeError, ValueError):
            neg_confirm_ms = 0
        neg_state = self._neg_states.setdefault(int(idx), {})
        now = time.monotonic()
        hit, _region = AutomationWorker._match_rule(
            image, client, rule, templates, names, thresholds,
            neg_state=neg_state, neg_confirm_ms=neg_confirm_ms, now=now,
            unavailable=set(missing),
        )
        self._draw_preview(image, client, rule, templates, names, thresholds)
        self._fill_table(names, templates, thresholds, hit)
        if missing:
            self.lbl_hint.setText(
                self.lbl_hint.text()
                + f" ｜已跳过 {len(missing)} 张缺失/损坏图：{'、'.join(missing[:4])}"
            )
        if hit:
            self.lbl_result.setText("综合判定：命中")
            return
        pending_ms = 0.0
        neg_names, pos_names = _collect_condition_names(rule)
        thr_by_name = {names[i]: thresholds[i] for i in range(len(names))}
        score_by_name = {
            self._boxes[i][1]: self._boxes[i][2]
            for i in range(min(len(names), len(self._boxes)))
        }
        # 只有条件里的正向项都满足时，“NOT 确认中”才是有意义的提示
        positives_ready = all(
            name in score_by_name and score_by_name[name] >= thr_by_name.get(name, 1.0)
            for name in pos_names
        )
        if neg_confirm_ms > 0 and isinstance(neg_state, dict) and positives_ready:
            for name in neg_names:
                t0 = neg_state.get(name)
                if isinstance(t0, (int, float)):
                    remain = neg_confirm_ms - (now - t0) * 1000.0
                    if remain > pending_ms:
                        pending_ms = remain
        if pending_ms > 0:
            self.lbl_result.setText(
                f"综合判定：未命中（NOT 条件确认中，还需约 {pending_ms / 1000.0:.1f} 秒）"
            )
        else:
            self.lbl_result.setText("综合判定：未命中")

    def _draw_preview(self, image, client, rule, templates, names, thresholds):
        pix = _to_pixmap(image)
        max_w, max_h = 620, 400
        scale = min(max_w / max(1, pix.width()), max_h / max(1, pix.height()), 1.0)
        self._scale = scale
        pix = pix.scaled(int(pix.width() * scale), int(pix.height() * scale),
                         Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(pix)
        overrides = rule.get("template_regions") or {}
        self._boxes = []
        for idx, tpl in enumerate(templates):
            cfg_region = overrides.get(names[idx]) if isinstance(overrides, dict) else None
            # _crop_client 第二个返回值是屏幕坐标（含客户区左上角偏移），画框必须用相对客户区的局部区域；
            # 匹配直接使用它返回的裁剪图，避免用屏幕坐标重复裁剪客户区截图导致偏移/越界。
            screen, _screen_region = AutomationWorker._crop_client(
                image, client, cfg_region or [0, 0, 0, 0]
            )
            rx, ry, rw, rh = AutomationWorker._client_region(
                cfg_region or [0, 0, 0, 0], client[2], client[3]
            )
            found = find_template(screen, tpl, thresholds[idx])
            if found:
                score, x, y, w, h = found
                rect = (int((rx + x) * scale), int((ry + y) * scale), int(w * scale), int(h * scale))
                box = (rect, names[idx], score, True)
                painter.setPen(QPen(QColor("#2e7d32"), 2))
            else:
                rect = (int(rx * scale), int(ry * scale), int(rw * scale), int(rh * scale))
                box = (rect, names[idx], 0.0, False)
                painter.setPen(QPen(QColor("#e53935"), 1, Qt.PenStyle.DashLine))
            self._boxes.append(box)
            painter.drawRect(*rect)
            painter.drawText(rect[0], max(12, rect[1] - 3), f"{names[idx]} {box[2]:.3f}")
        painter.end()
        self.lbl_preview.setPixmap(pix)
        self.lbl_hint.setText(f"客户区 {client[2]}×{client[3]} · 绿框=命中，红虚线=搜索范围（不执行任何动作）")

    def _fill_table(self, names, templates, thresholds, hit):
        self.table.setRowCount(0)
        for idx, name in enumerate(names):
            self.table.insertRow(idx)
            self.table.setItem(idx, 0, QTableWidgetItem(name))
            self.table.setItem(idx, 1, QTableWidgetItem(f"{thresholds[idx]:.2f}"))
            score = self._boxes[idx][2] if idx < len(self._boxes) else 0.0
            ok = score >= thresholds[idx]
            cell = QTableWidgetItem(f"{score:.3f} {'✓' if ok else '✗'}")
            cell.setForeground(QColor("#2e7d32") if ok else QColor("#c62828"))
            self.table.setItem(idx, 2, cell)
