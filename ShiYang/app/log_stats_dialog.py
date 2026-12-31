"""运行日志统计对话框：每日汇总表格 + 导出 CSV。"""
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import log_stats


class LogStatsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("运行日志统计")
        self.resize(640, 380)
        self._stats = []
        root = QVBoxLayout(self)
        self.lbl_summary = QLabel("")
        root.addWidget(self.lbl_summary)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels([
            "日期", "正式运行", "试运行", "完成", "成功率", "执行次数", "错误", "累计用时"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)
        row = QHBoxLayout()
        btn_refresh = QPushButton("刷新")
        btn_refresh.clicked.connect(self.refresh)
        btn_export = QPushButton("导出 CSV...")
        btn_export.clicked.connect(self.export_csv)
        row.addWidget(btn_refresh)
        row.addWidget(btn_export)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        root.addLayout(row)
        self.refresh()

    def refresh(self):
        self._stats = log_stats.collect_stats()
        self.table.setRowCount(0)
        for i, s in enumerate(self._stats):
            self.table.insertRow(i)
            for col, text in enumerate([
                s.date, str(s.runs), str(s.dry_runs), str(s.completed),
                s.success_rate, str(s.executions), str(s.errors), s.elapsed_text,
            ]):
                self.table.setItem(i, col, QTableWidgetItem(text))
        total_runs = sum(s.runs for s in self._stats)
        total_exec = sum(s.executions for s in self._stats)
        total_err = sum(s.errors for s in self._stats)
        self.lbl_summary.setText(
            f"共 {len(self._stats)} 天日志 · 正式运行 {total_runs} 次 · "
            f"执行 {total_exec} 次 · 错误/注入失败 {total_err} 次"
        )

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出日志统计", "ShiYang_运行统计.csv", "CSV 文件 (*.csv)"
        )
        if not path:
            return
        try:
            log_stats.export_csv(self._stats, path)
            QMessageBox.information(self, "导出完成", f"已导出到：{path}")
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))
