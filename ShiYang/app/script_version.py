"""单脚本回滚：按脚本查看历史版本，只恢复选中的一个脚本。"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from . import config, theme


class ScriptVersionDialog(QDialog):
    def __init__(self, app_window, parent=None):
        super().__init__(parent)
        self.app_window = app_window
        self.setWindowTitle("单脚本回滚")
        self.resize(720, 440)
        self._build_ui()
        self._reload_scripts()

    def _build_ui(self):
        root = QHBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        left = QVBoxLayout()
        left.addWidget(QLabel("有历史版本的脚本"))
        self.list_scripts = QListWidget()
        self.list_scripts.setFixedWidth(190)
        self.list_scripts.currentItemChanged.connect(self._on_script_changed)
        left.addWidget(self.list_scripts, 1)
        left_w = QWidget()
        left_w.setLayout(left)
        split.addWidget(left_w)

        right = QVBoxLayout()
        self.lbl_hint = QLabel(
            "选择一个脚本版本后点「仅恢复此脚本」；其他脚本、导航与识别图都不会被改动。"
        )
        theme.apply_role(self.lbl_hint, "muted")
        self.lbl_hint.setWordWrap(True)
        right.addWidget(self.lbl_hint)
        self.list_versions = QListWidget()
        self.list_versions.itemSelectionChanged.connect(self._update_buttons)
        right.addWidget(self.list_versions, 1)
        row = QHBoxLayout()
        self.btn_restore = QPushButton("仅恢复此脚本...")
        self.btn_restore.setEnabled(False)
        self.btn_restore.clicked.connect(self.restore_selected)
        row.addWidget(self.btn_restore)
        row.addStretch(1)
        right.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        right.addWidget(buttons)
        right_w = QWidget()
        right_w.setLayout(right)
        split.addWidget(right_w)
        split.setSizes([200, 500])
        self._update_buttons()

    def _reload_scripts(self):
        current = self.list_scripts.currentItem()
        selected = current.text() if current else ""
        self.list_scripts.clear()
        for name in config.script_version_names():
            self.list_scripts.addItem(name)
        if self.list_scripts.count():
            items = self.list_scripts.findItems(selected, Qt.MatchFlag.MatchExactly)
            if items:
                self.list_scripts.setCurrentItem(items[0])
            else:
                self.list_scripts.setCurrentRow(0)
        else:
            self._reload_versions()

    def _on_script_changed(self, current, _previous=None):
        self._reload_versions()

    def _reload_versions(self):
        self.list_versions.clear()
        item = self.list_scripts.currentItem()
        if item is None:
            self.lbl_hint.setText("暂无单脚本历史版本。保存脚本或执行高风险操作后会逐步记录。")
            self._update_buttons()
            return
        name = item.text()
        versions = config.list_script_versions(name)
        for ver in versions:
            label = f"{ver['created']}  {ver['label']}"
            if ver["steps"] != "":
                label += f"  ·  {ver['steps']} 个步骤 / {ver['variants']} 个方案"
            lw = QListWidgetItem(label)
            lw.setData(Qt.ItemDataRole.UserRole, str(ver["path"]))
            self.list_versions.addItem(lw)
        self.lbl_hint.setText(
            f"脚本「{name}」有 {len(versions)} 个历史版本；恢复时仅替换此脚本配置，"
            "其他脚本、导航与识别图均不受影响。"
        )
        self._update_buttons()

    def _update_buttons(self):
        self.btn_restore.setEnabled(self.list_versions.currentRow() >= 0)

    def restore_selected(self):
        item = self.list_versions.currentItem()
        script_item = self.list_scripts.currentItem()
        if item is None or script_item is None:
            return
        name = script_item.text()
        path = item.data(Qt.ItemDataRole.UserRole)
        reply = QMessageBox.question(
            self, "单脚本回滚",
            f"确定把脚本「{name}」恢复到所选版本吗？\n\n"
            "• 仅替换该脚本的步骤与参数方案；\n"
            "• 其他脚本、侧栏分组与识别图都不受影响；\n"
            "• 恢复前会自动为当前配置留一份带标签快照。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        ok, msg = config.restore_script_version(name, path)
        if not ok:
            QMessageBox.warning(self, "回滚失败", msg)
            return
        self._reload_scripts()
        restart = QMessageBox.question(
            self, "回滚完成",
            msg + "\n\n是否立即重启程序？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if restart == QMessageBox.StandardButton.Yes:
            self.app_window.restart_application()
