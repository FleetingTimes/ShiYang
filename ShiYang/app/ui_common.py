"""UI 基础组件：卡片、对话框、步骤条、spin 与通用辅助函数。"""
import hashlib
import shutil
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
    QStackedWidget, QStyle, QVBoxLayout, QWidget,
)

from . import config, theme
from .widgets import SectionCard


def _hide_spin_buttons(container):
    """统一关闭所有数字输入框的上下箭头按钮"""
    for spin in container.findChildren(QAbstractSpinBox):
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)


def _small_spin(parent, maximum=8192, width=48):
    spin = QSpinBox(parent)
    spin.setRange(0, maximum)
    spin.setFixedWidth(width)
    spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    return spin


def _template_threshold_spin(parent, width=52):
    """单张识别图独立阈值：0.00 显示为「跟随」，表示继承规则级置信度"""
    spin = QDoubleSpinBox(parent)
    spin.setRange(0.0, 1.0)
    spin.setSingleStep(0.01)
    spin.setDecimals(2)
    spin.setValue(0.0)
    spin.setSpecialValueText("跟随")
    spin.setFixedWidth(width)
    spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    spin.setToolTip("当前选中识别图的独立阈值（0.50~1.00）；「跟随」表示使用规则级置信度")
    return spin


def _condition_summary(condition) -> str:
    """把条件树转为简短摘要，直接显示在「组合」行右侧"""
    if not isinstance(condition, dict):
        return ""
    parts = []
    for term in condition.get("terms", []):
        if not isinstance(term, dict):
            continue
        if "op" in term:
            parts.append("(" + _condition_summary(term) + ")")
            continue
        name = str(term.get("name", "")).strip()
        if name:
            parts.append(("非 " if term.get("neg") else "") + name)
    joiner = " 且 " if str(condition.get("op", "AND")).upper() == "AND" else " 或 "
    return joiner.join(parts)


def _build_match_logic_row(form, parent):
    """两页共用的「组合」行：任一命中 / 全部命中 / 自定义 AND/OR/NOT"""
    combo = QComboBox()
    combo.addItem("任一命中(OR)", "any")
    combo.addItem("全部命中(AND)", "all")
    combo.addItem("自定义组合", "expr")
    combo.setFixedWidth(104)
    combo.setToolTip(
        "多张识别图的判定方式：任一命中 / 全部命中 / 自定义「必须出现 + 必须不出现」组合"
    )
    btn = QPushButton("设置条件")
    btn.setFixedWidth(72)
    btn.setToolTip("勾选必须出现与必须不出现的识别图，支持 AND / OR / NOT")
    lbl_summary = QLabel()
    theme.apply_role(lbl_summary, "hint")
    lbl_summary.setWordWrap(True)
    host = QWidget()
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    row.addWidget(combo)
    row.addWidget(btn)
    row.addWidget(lbl_summary, 1)
    form.addRow("组合:", host)
    return combo, btn, lbl_summary, form.labelForField(host)


def _folder_open_icon() -> QIcon:
    app = QApplication.instance()
    return app.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon) if app else QIcon()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()



class _TemplateCard(QFrame):
    """单张识别图的缩略图卡片：点击选中，右上角 × 删除"""

    clicked = pyqtSignal(int)
    remove_requested = pyqtSignal(int)

    def __init__(self, index: int, name: str, profile: str, parent=None):
        super().__init__(parent)
        self.index = index
        self.setObjectName("tplCard")
        self.setFixedSize(106, 46)
        self.setProperty("selected", False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(1)

        thumb = QLabel()
        thumb.setFixedSize(100, 27)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        try:
            path = config.resolve_template(name, profile)
            pm = QPixmap(str(path))
            if pm.isNull():
                raise FileNotFoundError(name)
            thumb.setPixmap(
                pm.scaled(98, 26, Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
            )
        except (FileNotFoundError, OSError):
            thumb.setText("缺图")
            theme.apply_role(thumb, "danger")
        lay.addWidget(thumb, 0, Qt.AlignmentFlag.AlignCenter)

        lbl = QLabel(name)
        lbl.setFixedWidth(100)
        lbl.setToolTip(name)
        fm = QFontMetrics(lbl.font())
        lbl.setText(fm.elidedText(name, Qt.TextElideMode.ElideRight, 100))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        theme.apply_role(lbl, "hint")
        lay.addWidget(lbl, 0, Qt.AlignmentFlag.AlignCenter)

        btn = QPushButton("×", self)
        btn.setFixedSize(16, 16)
        btn.move(88, 1)
        btn.setProperty("edit_only", True)
        btn.setToolTip("删除此识别图")
        theme.apply_role(btn, "tiny_close")
        btn.clicked.connect(lambda: self.remove_requested.emit(self.index))

    def set_selected(self, selected: bool):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        self.clicked.emit(self.index)
        super().mousePressEvent(event)


class _BackdropStack(QStackedWidget):
    """右侧内容区容器：先铺白底与半透明背景图，再由当前页面覆盖绘制"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bg = QPixmap()
        self._opacity = 0.0
        self.setAutoFillBackground(False)

    def set_background(self, pixmap: QPixmap, opacity: int):
        self._bg = QPixmap(pixmap) if not pixmap.isNull() else QPixmap()
        self._opacity = max(0.0, min(1.0, float(opacity) / 100.0))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(255, 253, 253))
        if not self._bg.isNull() and self._opacity > 0.001:
            scaled = self._bg.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            ox = (self.width() - scaled.width()) // 2
            oy = (self.height() - scaled.height()) // 2
            painter.setOpacity(self._opacity)
            painter.drawPixmap(ox, oy, scaled)
            painter.setOpacity(1.0)
        painter.end()
        super().paintEvent(event)


class _StepChip(QFrame):
    """流程条上的单个步骤芯片：序号、名称、启用状态与识别图/动作摘要"""

    clicked = pyqtSignal(int)

    def __init__(self, index: int, rule: dict, current: bool = False, parent=None):
        super().__init__(parent)
        self.index = index
        self.setObjectName("StepChip")
        self.setFixedSize(98, 36)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(5, 2, 5, 2)
        lay.setSpacing(0)

        title = QLabel()
        title.setObjectName("ChipTitle")
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(title)

        sub = QLabel()
        sub.setObjectName("ChipSub")
        sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        sub.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        theme.apply_role(sub, "chip_sub")
        lay.addWidget(sub)
        self.update_rule(index, rule, current)

    def update_rule(self, index: int, rule: dict, current: bool = False):
        self.index = index
        enabled = bool(rule.get("enabled", True))
        self.setProperty("selected", bool(current))
        self.setProperty("disabled", not enabled)
        self.style().unpolish(self)
        self.style().polish(self)
        name = str(rule.get("name", ""))
        tpls = rule.get("templates") or ([rule["template"]] if rule.get("template") else [])
        atype = rule.get("action", {}).get("type", "click")
        atype_text = {
            "none": "纯分流", "click_image": "点击图片", "run_profile": "执行脚本方案"
        }.get(atype, atype)
        title = self.findChild(QLabel, "ChipTitle")
        if title:
            text = f"{'●' if enabled else '○'} {index + 1}. {name}"
            fm = QFontMetrics(title.font())
            title.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, 86))
            theme.apply_role(title, "chip_title")
            title.setProperty("current", bool(current and enabled))
            title.setProperty("disabled", not enabled)
        sub = self.findChild(QLabel, "ChipSub")
        if sub:
            sub.setText(f"{len(tpls)}图 · {atype_text}")
        self.setToolTip(
            f"{index + 1}. {name} | {'启用' if enabled else '停用'} | 动作 {atype_text}"
            + (" | 仅跳转进入" if rule.get("jump_only", False) else "") + "\n"
            f"识别图：{'、'.join(tpls) if tpls else '未设置'}"
        )

    def mousePressEvent(self, event):
        self.clicked.emit(self.index)
        super().mousePressEvent(event)


class _StepStrip(QWidget):
    """横向流程条：按规则顺序展示步骤芯片，兼容原 rule_list 的 currentRowChanged 接口"""

    currentRowChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current = -1
        self._rules = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.chips_layout = lay

    def _existing_chips(self) -> list:
        result = []
        for i in range(self.chips_layout.count()):
            w = self.chips_layout.itemAt(i).widget()
            if isinstance(w, _StepChip):
                result.append(w)
        return result

    def set_steps(self, rules: list, current: int = -1):
        self._rules = rules
        self._current = current if rules else -1
        chips = self._existing_chips()
        # 数量不变时复用芯片，避免点击芯片期间销毁信号发送者
        if len(chips) == len(rules):
            for i, chip in enumerate(chips):
                chip.update_rule(i, rules[i], current=(i == self._current))
            return
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for i, rule in enumerate(rules):
            chip = _StepChip(i, rule, current=(i == self._current), parent=self)
            chip.clicked.connect(self.setCurrentRow)
            self.chips_layout.addWidget(chip)
            if i < len(rules) - 1:
                arrow = QLabel("›")
                theme.apply_role(arrow, "arrow")
                arrow.setFixedWidth(10)
                arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.chips_layout.addWidget(arrow)
        self.chips_layout.addStretch(1)

    def setCurrentRow(self, row: int):
        if row < 0 or row >= len(self._rules) or row == self._current:
            return
        self._current = row
        for i, chip in enumerate(self._existing_chips()):
            chip.update_rule(i, self._rules[i], current=(i == row))
        self.currentRowChanged.emit(row)

    def currentRow(self) -> int:
        return self._current

    def count(self) -> int:
        return len(self._rules)


def nav_target_options(nav: dict) -> list[tuple[str, str]]:
    """所有可放置位置：仅分组（data 为分组名，兼容旧 daily / child:xxx 写法）"""
    return [(group, group) for group in config.nav_groups(nav)]


class CloneProfileDialog(QDialog):
    """复制脚本：输入新名称并选择放入任意分组"""

    def __init__(self, src: str, default_group="", parent=None, options=None):
        super().__init__(parent)
        self.setWindowTitle("复制脚本")
        self.setMinimumWidth(360)
        form = QFormLayout(self)
        self.edit_name = QLineEdit(f"{src} - 脚本")
        self.edit_name.selectAll()
        form.addRow("新脚本名:", self.edit_name)
        self.combo_group = QComboBox()
        for label, data in (options if options is not None else nav_target_options({})):
            self.combo_group.addItem(label, data)
        raw = str(default_group or "")
        default = "日常" if raw in ("daily", "top") else (
            raw[6:] if raw.startswith("child:") else raw
        )
        idx = self.combo_group.findData(default)
        if idx >= 0:
            self.combo_group.setCurrentIndex(idx)
        elif self.combo_group.count():
            self.combo_group.setCurrentIndex(0)
        form.addRow("所属分组:", self.combo_group)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_ok = QPushButton("确定")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        row.addWidget(btn_ok)
        row.addWidget(btn_cancel)
        form.addRow(row)


class _MatchConditionDialog(QDialog):
    """编辑识别图的 AND / OR / NOT 组合条件（勾选式，无需手写表达式）"""

    def __init__(self, template_names, condition=None, not_confirm_ms=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置识别图组合条件")
        self.setMinimumWidth(380)
        names = [str(n) for n in (template_names or []) if str(n).strip()]
        layout = QVBoxLayout(self)

        tip = QLabel("「必须出现」与「必须不出现」共同成立才算命中；例如勾选「开始.png」出现且「弹窗.png」不出现。")
        tip.setWordWrap(True)
        theme.apply_role(tip, "hint")
        layout.addWidget(tip)

        pos_box = SectionCard("必须出现")
        pos_lay = QVBoxLayout(pos_box)
        self.combo_pos_op = QComboBox()
        self.combo_pos_op.addItem("全部出现（且）", "AND")
        self.combo_pos_op.addItem("任一出现（或）", "OR")
        self.combo_pos_op.setFixedWidth(130)
        top = QHBoxLayout()
        top.addWidget(QLabel("组内关系:"))
        top.addWidget(self.combo_pos_op)
        top.addStretch(1)
        pos_lay.addLayout(top)
        self.chk_positive = {}
        for name in names:
            cb = QCheckBox(name)
            cb.toggled.connect(lambda checked, n=name: self._on_toggled(n, checked, True))
            self.chk_positive[name] = cb
            pos_lay.addWidget(cb)
        layout.addWidget(pos_box)

        neg_box = SectionCard("必须不出现（NOT）")
        neg_lay = QVBoxLayout(neg_box)
        self.chk_negative = {}
        for name in names:
            cb = QCheckBox(name)
            cb.toggled.connect(lambda checked, n=name: self._on_toggled(n, checked, False))
            self.chk_negative[name] = cb
            neg_lay.addWidget(cb)
        row = QHBoxLayout()
        row.addWidget(QLabel("连续未出现确认:"))
        self.spin_neg_confirm = _small_spin(self, 60000, 62)
        self.spin_neg_confirm.setValue(max(0, int(not_confirm_ms or 0)))
        self.spin_neg_confirm.setToolTip("NOT 条件需连续多少毫秒未出现才成立；0=当次判定")
        row.addWidget(self.spin_neg_confirm)
        row.addWidget(QLabel("ms（0=立即）"))
        row.addStretch(1)
        neg_lay.addLayout(row)
        layout.addWidget(neg_box)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_ok = QPushButton("确定")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_ok)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

        if isinstance(condition, dict):
            top_op = str(condition.get("op", "AND")).upper()
            pos_op = "AND"
            for term in condition.get("terms", []):
                if not isinstance(term, dict):
                    continue
                if "op" in term:
                    pos_op = str(term.get("op", "AND")).upper()
                    for sub in term.get("terms", []):
                        if isinstance(sub, dict) and not sub.get("neg"):
                            cb = self.chk_positive.get(str(sub.get("name", "")))
                            if cb:
                                cb.setChecked(True)
                elif term.get("neg"):
                    cb = self.chk_negative.get(str(term.get("name", "")))
                    if cb:
                        cb.setChecked(True)
                else:
                    cb = self.chk_positive.get(str(term.get("name", "")))
                    if cb:
                        cb.setChecked(True)
            if top_op == "OR" and not any(
                isinstance(t, dict) and (t.get("neg") or "op" in t)
                for t in condition.get("terms", [])
            ):
                pos_op = "OR"
            idx = self.combo_pos_op.findData(pos_op)
            self.combo_pos_op.setCurrentIndex(idx if idx >= 0 else 0)

    def _on_toggled(self, name, checked, is_positive):
        if checked:
            other = self.chk_negative.get(name) if is_positive else self.chk_positive.get(name)
            if other and other.isChecked():
                other.blockSignals(True)
                other.setChecked(False)
                other.blockSignals(False)

    def result(self):
        pos = [n for n, cb in self.chk_positive.items() if cb.isChecked()]
        neg = [n for n, cb in self.chk_negative.items() if cb.isChecked()]
        terms = []
        pos_op = self.combo_pos_op.currentData() or "AND"
        if pos_op == "OR" and pos:
            if len(pos) > 1:
                terms.append({"op": "OR", "terms": [
                    {"type": "tpl", "name": n, "neg": False} for n in pos
                ]})
            else:
                terms.append({"type": "tpl", "name": pos[0], "neg": False})
        else:
            terms.extend({"type": "tpl", "name": n, "neg": False} for n in pos)
        terms.extend({"type": "tpl", "name": n, "neg": True} for n in neg)
        return {"op": "AND", "terms": terms}, self.spin_neg_confirm.value()


def _ask_duplicate_action(parent, name: str) -> str:
    """同名但内容不同：new=另存为新图 / overwrite=覆盖原图 / cancel=取消"""
    box = QMessageBox(parent)
    box.setWindowTitle("模板图片已存在")
    box.setText(f"模板目录中已存在同名图片「{name}」，但内容不同。")
    box.setInformativeText("为避免影响引用该图名的阈值、限制区域与点击点，建议另存为新图。")
    btn_new = box.addButton("另存为新图（推荐）", QMessageBox.ButtonRole.ActionRole)
    btn_over = box.addButton("覆盖原图", QMessageBox.ButtonRole.DestructiveRole)
    btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(btn_new)
    box.exec()
    clicked = box.clickedButton()
    if clicked is btn_new:
        return "new"
    if clicked is btn_over:
        return "overwrite"
    return "cancel"


def _confirm_overwrite(parent, name: str) -> bool:
    return QMessageBox.warning(
        parent, "确认覆盖图片",
        f"覆盖「{name}」后，所有引用该图名的单图阈值、限制区域、点击点与分支跳转仍按文件名生效，"
        "可能与新图不匹配。确定覆盖吗？",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    ) == QMessageBox.StandardButton.Yes


def _unique_template_name(folder: Path, stem: str, suffix: str, reserved: set) -> str:
    idx = 2
    while True:
        candidate = f"{stem}_{idx}{suffix}"
        if not (folder / candidate).exists() and candidate not in reserved:
            return candidate


def _choose_and_import_images(parent, target_dir: Path, multi: bool = True,
                              title: str = "从文件选择图片") -> tuple[list[str], list[str]]:
    """从任意文件夹选图并复制进模板目录，返回 (最终文件名列表, 日志提示列表)。

    同名处理：内容完全相同则直接复用；内容不同则询问「另存为新图 / 覆盖原图 / 取消」。
    """
    target_dir = Path(target_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        QMessageBox.warning(parent, "模板目录不可用", f"无法创建模板目录 {target_dir}：{e}")
        return [], []

    start_dir = str(target_dir) if target_dir.is_dir() else ""
    file_filter = "图片 (*.png *.jpg *.jpeg *.bmp)"
    if multi:
        paths, _ = QFileDialog.getOpenFileNames(parent, title, start_dir, file_filter)
    else:
        path, _ = QFileDialog.getOpenFileName(parent, title, start_dir, file_filter)
        paths = [path] if path else []
    if not paths:
        return [], []

    names: list[str] = []
    notes: list[str] = []
    reserved: set = set()
    for raw in paths:
        src = Path(raw)
        if not src.is_file():
            continue
        dst = target_dir / src.name
        try:
            src_hash = _file_sha256(src)
            if dst.is_file():
                if _file_sha256(dst) == src_hash:
                    names.append(dst.name)
                    reserved.add(dst.name)
                    notes.append(f"「{dst.name}」与模板目录中已有图片相同，已直接复用")
                    continue
                choice = _ask_duplicate_action(parent, dst.name)
                if choice == "cancel":
                    continue
                if choice == "new":
                    final_name = _unique_template_name(target_dir, src.stem, src.suffix, reserved)
                    final_dst = target_dir / final_name
                else:
                    if not _confirm_overwrite(parent, dst.name):
                        continue
                    final_name = dst.name
                    final_dst = dst
            else:
                final_name = dst.name
                final_dst = dst
            if src.resolve() != final_dst.resolve():
                shutil.copy2(src, final_dst)
            names.append(final_name)
            reserved.add(final_name)
            notes.append(f"已从文件导入图片：{final_name}")
        except OSError as e:
            notes.append(f"导入「{src.name}」失败：{e}")
    return names, notes
