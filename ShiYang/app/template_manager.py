"""识别图可视化管理：缩略图浏览、重命名、替换、删除与未使用图清理。

所有删除动作都先把图片归档到 backups/deleted_templates/，可人工找回；
重命名/删除会同步更新 profiles.json 中的规则引用（增量保存，不覆盖其他脚本）。
"""
import os
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import config, detector, template_meta, theme, window


def _safe_name(name: str) -> str:
    return "".join(c for c in name if c not in '\\/:*?"<>|').strip()


def _archive(path: Path) -> Path:
    dest = config.archive_template_image(path)
    if dest is None:
        raise OSError(f"无法归档图片：{path}")
    return dest


def _sync_condition(cond, old_name: str, new_name: str | None) -> bool:
    """同步 expr 条件树里的图片名（重命名/删除时避免条件失效）。"""
    if not isinstance(cond, dict):
        return False
    changed = False
    if cond.get("type") == "tpl" and Path(str(cond.get("name", ""))).name == old_name:
        cond["name"] = new_name if new_name else ""
        changed = True
    for term in cond.get("terms", []) or []:
        if _sync_condition(term, old_name, new_name):
            changed = True
    return changed


class TemplateManagerDialog(QDialog):
    def __init__(self, app_window, parent=None):
        super().__init__(parent)
        self.app_window = app_window
        self.setWindowTitle("识别图管理")
        self.resize(860, 540)
        self._current_dir = None
        self._current_owner = None  # 当前目录归属：脚本名或 config.GLOBAL_TEMPLATE_DIR
        self._items = []
        self._build_ui()
        self._reload_profiles()

    def _build_ui(self):
        root = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        left = QVBoxLayout()
        left_w = QLabel("脚本 / 全局检测")
        left.addWidget(left_w)
        self.list_scripts = QListWidget()
        self.list_scripts.setFixedWidth(180)
        self.list_scripts.currentItemChanged.connect(self._on_script_changed)
        left.addWidget(self.list_scripts, 1)
        left_widget = QWidget()
        left_widget.setLayout(left)
        split.addWidget(left_widget)

        right = QVBoxLayout()
        self.lbl_info = QLabel("选择左侧脚本查看识别图")
        theme.apply_role(self.lbl_info, "muted")
        right.addWidget(self.lbl_info)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["缩略图", "文件名", "状态 / 尺寸"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(0, 72)
        self.table.setRowHeight(0, 60)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        right.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.btn_rename = QPushButton("重命名...")
        self.btn_replace = QPushButton("替换图片...")
        self.btn_delete = QPushButton("删除所选...")
        self.btn_open = QPushButton("打开目录")
        self.btn_cleanup = QPushButton("清理未使用图片...")
        for btn in (self.btn_rename, self.btn_replace, self.btn_delete, self.btn_open, self.btn_cleanup):
            row.addWidget(btn)
        self.btn_rename.clicked.connect(self.rename_selected)
        self.btn_replace.clicked.connect(self.replace_selected)
        self.btn_delete.clicked.connect(self.delete_selected)
        self.btn_open.clicked.connect(self.open_current_dir)
        self.btn_cleanup.clicked.connect(self.cleanup_unused)
        row.addStretch(1)
        right.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        right_widget = QWidget()
        right_widget.setLayout(right)
        split.addWidget(right_widget)
        split.setSizes([190, 650])
        self._update_buttons()

    def _reload_profiles(self):
        self.profiles = config.load_profiles()
        self.nav = config.load_nav()
        self.refs = config.collect_referenced_templates(self.profiles)
        self.roles = config.collect_template_roles(self.profiles)
        self.global_roles = config.collect_global_template_roles()
        self.list_scripts.clear()
        names = [p for p in config.nav_all_listed(self.nav) if p in self.profiles]
        names.extend(p for p in self.profiles if p not in names)  # 包含 _未分组 中的脚本
        for profile in names:
            self.list_scripts.addItem(profile)
        self.list_scripts.addItem(config.GLOBAL_TEMPLATE_DIR)
        if self.list_scripts.count():
            self.list_scripts.setCurrentRow(0)

    def _on_script_changed(self, current, _previous=None):
        if current is None:
            return
        name = current.text()
        self._current_owner = name
        self._current_dir = config.profile_template_dir(name, nav=self.nav) if name != config.GLOBAL_TEMPLATE_DIR \
            else config.profile_template_dir(config.GLOBAL_TEMPLATE_DIR)
        self._refresh_table()

    def _refresh_table(self):
        self.table.setRowCount(0)
        self._items = []
        if not self._current_dir or not self._current_dir.is_dir():
            self.lbl_info.setText("该脚本暂无识别图目录")
            self._update_buttons()
            return
        if self._current_dir.name == config.GLOBAL_TEMPLATE_DIR:
            detect, action = self.global_roles["detect"], self.global_roles["action"]
        else:
            role = self.roles.get(self._current_dir.name, {"detect": set(), "action": set()})
            detect, action = role["detect"], role["action"]
        for path in sorted(config._iter_template_images(self._current_dir)):
            row = self.table.rowCount()
            self._items.append(path)
            self.table.insertRow(row)
            self.table.setRowHeight(row, 56)
            pix = QPixmap(str(path))
            thumb = QLabel()
            if not pix.isNull():
                thumb.setPixmap(pix.scaled(62, 46, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, 0, thumb)
            self.table.setItem(row, 1, QTableWidgetItem(path.name))
            try:
                from PIL import Image
                with Image.open(path) as im:
                    size_text = f"{im.width}×{im.height}"
            except Exception:
                size_text = "尺寸未知"
            in_detect, in_action = path.name in detect, path.name in action
            if in_detect and in_action:
                state, color = "识别+动作图", "#e65100"
            elif in_action:
                state, color = "动作目标图", "#e65100"
            elif in_detect:
                state, color = "识别图引用", None
            elif self._current_dir.name == config.GLOBAL_TEMPLATE_DIR:
                state, color = "全局图（不清理）", None
            else:
                state, color = "未引用", "#c62828"
            item = QTableWidgetItem(f"{state} · {size_text}")
            if color:
                item.setForeground(QColor(color))
            self.table.setItem(row, 2, item)
        self.lbl_info.setText(
            f"{self._current_dir.name}：{len(self._items)} 张图片"
            "（橙色为点击图片动作目标图，默认不清理；删除前自动归档）"
        )
        self._update_buttons()

    def _selected_path(self):
        row = self.table.currentRow()
        return self._items[row] if 0 <= row < len(self._items) else None

    def _update_buttons(self):
        has = self._selected_path() is not None
        self.btn_rename.setEnabled(has)
        self.btn_replace.setEnabled(has)
        self.btn_delete.setEnabled(has)
        self.btn_open.setEnabled(self._current_dir is not None and self._current_dir.is_dir())

    def _sync_references(self, old_name: str, new_name: str | None, owner: str | None = None):
        """重命名(old→new)或删除(new=None)时只同步当前脚本的引用（含其参数方案）。

        不同脚本的识别图目录彼此独立，允许同名图片；因此只改当前目录归属的脚本，
        不按文件名跨脚本替换，避免误改其他脚本的引用。
        """
        owner = self._current_owner if owner is None else owner
        if not owner or owner == config.GLOBAL_TEMPLATE_DIR:
            return 0
        latest = config.load_profiles()
        cfg = latest.get(owner)
        if not isinstance(cfg, dict):
            return 0
        changed = False
        buckets = [cfg] + [v for v in (cfg.get("variants") or {}).values() if isinstance(v, dict)]
        for bucket in buckets:
            for rule in bucket.get("rules", []):
                if not isinstance(rule, dict):
                    continue
                tpls = rule.get("templates", [])
                new_tpls = []
                for t in tpls:
                    if Path(str(t)).name == old_name:
                        changed = True
                        if new_name:
                            new_tpls.append(new_name)
                    else:
                        new_tpls.append(t)
                rule["templates"] = new_tpls
                if Path(str(rule.get("template", ""))).name == old_name:
                    changed = True
                    rule["template"] = new_name if new_name else ""
                for key in ("template_regions", "template_thresholds", "template_click_points", "template_jumps"):
                    d = rule.get(key)
                    if isinstance(d, dict) and old_name in d:
                        changed = True
                        val = d.pop(old_name)
                        if new_name:
                            d[new_name] = val
                if _sync_condition(rule.get("condition"), old_name, new_name):
                    changed = True
                action = rule.get("action")
                if isinstance(action, dict):
                    for key in ("template", "action_template"):
                        if Path(str(action.get(key, ""))).name == old_name:
                            changed = True
                            action[key] = new_name if new_name else ""
                    d = action.get("template_click_points")
                    if isinstance(d, dict) and old_name in d:
                        changed = True
                        val = d.pop(old_name)
                        if new_name:
                            d[new_name] = val
        if not changed:
            return 0
        self.profiles = config.save_profiles_merged({owner: cfg})
        self.app_window.profiles = self.profiles
        pages = getattr(self.app_window, "pages", {})
        page = pages.get(owner)
        if page is not None:
            page.load_config(self.profiles.get(owner, cfg))
        return 1

    def _sync_global_references(self, old_name: str, new_name: str | None, owner: str | None = None) -> bool:
        """同步全局检测规则中的识别图与动作目标图引用（仅当操作的是 _global 目录时生效）。"""
        owner = self._current_owner if owner is None else owner
        if owner != config.GLOBAL_TEMPLATE_DIR:
            return False
        cfg = config.load_global_detect()
        changed = False
        for rule in cfg.get("rules", []):
            if not isinstance(rule, dict):
                continue
            tpls = rule.get("templates", [])
            new_tpls = []
            for t in tpls:
                if Path(str(t)).name == old_name:
                    changed = True
                    if new_name:
                        new_tpls.append(new_name)
                else:
                    new_tpls.append(t)
            rule["templates"] = new_tpls
            if Path(str(rule.get("template", ""))).name == old_name:
                changed = True
                rule["template"] = new_name if new_name else ""
            for key in ("template_regions", "template_thresholds"):
                d = rule.get(key)
                if isinstance(d, dict) and old_name in d:
                    changed = True
                    val = d.pop(old_name)
                    if new_name:
                        d[new_name] = val
            if _sync_condition(rule.get("condition"), old_name, new_name):
                changed = True
            action = rule.get("action")
            if isinstance(action, dict):
                for key in ("template", "action_template"):
                    if Path(str(action.get(key, ""))).name == old_name:
                        changed = True
                        action[key] = new_name if new_name else ""
                d = action.get("template_click_points")
                if isinstance(d, dict) and old_name in d:
                    changed = True
                    val = d.pop(old_name)
                    if new_name:
                        d[new_name] = val
        if changed:
            config.save_global_detect(cfg)
        return changed

    def _action_target_names(self) -> set[str]:
        names = set(self.global_roles["action"])
        for role in self.roles.values():
            names |= role["action"]
        return names

    def rename_selected(self):
        path = self._selected_path()
        if path is None:
            return
        new_stem, ok = QInputDialog.getText(self, "重命名识别图", "新文件名（不含扩展名）:", text=path.stem)
        if not ok:
            return
        new_stem = _safe_name(new_stem)
        if not new_stem:
            return
        new_path = path.with_name(new_stem + path.suffix)
        if new_path == path:
            return
        if new_path.exists():
            QMessageBox.warning(self, "重命名失败", "同目录下已存在同名图片")
            return
        try:
            path.rename(new_path)
            template_meta.rename_template_size(path, new_path)
            owner = self._current_owner
            n = self._sync_references(path.name, new_path.name, owner)
            g = self._sync_global_references(path.name, new_path.name, owner)
            self._reload_profiles()
            self._refresh_table()
            if owner == config.GLOBAL_TEMPLATE_DIR:
                detail = "已同步全局检测引用" if g else "全局检测未引用该图"
            else:
                detail = f"同步 {n} 个脚本引用"
            self.lbl_info.setText(f"已重命名为 {new_path.name}，{detail}")
        except OSError as e:
            QMessageBox.warning(self, "重命名失败", str(e))

    def replace_selected(self):
        path = self._selected_path()
        if path is None:
            return
        src, _ = QFileDialog.getOpenFileName(self, "选择替换图片", "", "图片 (*.png *.jpg *.jpeg *.bmp)")
        if not src or Path(src) == path:
            return
        try:
            data = Path(src).read_bytes()
            detector.load_template(src)  # 先校验新图有效，避免覆盖坏图
            _archive(path)               # 替换前归档旧图，保证可找回
            config._atomic_write_bytes(path, data)
            hwnd = getattr(self.app_window, "bound_hwnd", lambda: 0)()
            client_wh = None
            if hwnd:
                try:
                    _x, _y, cw, ch = window.client_rect(hwnd)
                    client_wh = (cw, ch)
                except OSError:
                    pass
            if client_wh:
                template_meta.record_template_size(path, client_wh)
            else:
                template_meta.remove_template_size(path)
            self._refresh_table()
            self.lbl_info.setText(f"已替换 {path.name}（旧图已归档，引用保持不变）")
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "替换失败", str(e))

    def delete_selected(self):
        path = self._selected_path()
        if path is None:
            return
        extra = ""
        if path.name in self._action_target_names():
            extra = "\n\n警告：此图是「点击图片」动作的目标图，删除后对应步骤将无法找到目标图片！"
        if QMessageBox.question(
            self, "删除识别图",
            f"确定删除「{path.name}」？\n原图会先归档到 backups/deleted_templates/。{extra}",
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            with config.backup_context(f"删除识别图「{path.name}」", high_risk=True):
                _archive(path)
                path.unlink()
                template_meta.remove_template_size(path)
                owner = self._current_owner
                n = self._sync_references(path.name, None, owner)
                g = self._sync_global_references(path.name, None, owner)
            self._reload_profiles()
            self._refresh_table()
            if owner == config.GLOBAL_TEMPLATE_DIR:
                detail = "已同步全局检测引用" if g else "全局检测未引用该图"
            else:
                detail = f"同步 {n} 个脚本引用"
            self.lbl_info.setText(f"已删除 {path.name}，归档完成，{detail}")
        except OSError as e:
            QMessageBox.warning(self, "删除失败", str(e))

    def open_current_dir(self):
        if self._current_dir and self._current_dir.is_dir():
            try:
                os.startfile(str(self._current_dir))
            except OSError as e:
                QMessageBox.information(self, "目录", f"{self._current_dir}\n（无法自动打开：{e}）")

    def cleanup_unused(self):
        unused = config.find_unused_template_images()
        action_only = config.find_action_only_templates()
        if not unused and not action_only:
            QMessageBox.information(self, "清理未使用图片", "当前没有未被任何脚本引用的识别图。")
            return
        lines = [f"未被任何脚本引用的图片：{len(unused)} 张（将先归档再删除）"]
        preview = "\n".join(str(p.relative_to(config.templates_root())) for p in unused[:10])
        if preview:
            lines.append(preview)
        if len(unused) > 10:
            lines.append(f"… 共 {len(unused)} 张")
        if action_only:
            lines.append(
                f"\n另有 {len(action_only)} 张「点击图片」动作目标图："
                + "、".join(p.name for p in action_only[:6])
                + ("…" if len(action_only) > 6 else "")
                + "\n这些图默认保留，不会清理。"
            )
        box = QMessageBox(self)
        box.setWindowTitle("清理未使用图片")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("\n".join(lines))
        btn_ok = box.addButton("归档并清理", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        chk_action = None
        if action_only:
            chk_action = QCheckBox(
                f"同时清理 {len(action_only)} 张动作目标图（对应步骤将无法找到目标图片）"
            )
            box.setCheckBox(chk_action)
        box.exec()
        if box.clickedButton() is not btn_ok:
            return
        targets = list(unused)
        if chk_action is not None and chk_action.isChecked():
            targets.extend(action_only)
        if not targets:
            return
        count = 0
        with config.backup_context("批量清理未使用识别图", high_risk=True):
            for path in targets:
                try:
                    _archive(path)  # 归档失败时抛 OSError，跳过删除，绝不无备份删图
                    path.unlink()
                    template_meta.remove_template_size(path)
                    count += 1
                except OSError:
                    continue
        self._reload_profiles()
        self._refresh_table()
        self.lbl_info.setText(f"已归档并清理 {count} 张图片（动作目标图默认保留）")
