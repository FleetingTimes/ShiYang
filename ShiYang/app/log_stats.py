"""运行日志统计：从按日落盘日志汇总每日运行次数、成功率、执行次数与用时。"""
import csv
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

from . import config

LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}:\d{2}(?:\s+\[[^\]]*\])?\s+(.*)$")
EXEC_RE = re.compile(r"(?:拟执行|执行)\s+(\d+)\s+次")
ELAPSED_RE = re.compile(r"用时\s+(\d+):(\d{2})")


@dataclass
class DailyStat:
    date: str
    runs: int = 0
    dry_runs: int = 0
    completed: int = 0
    errors: int = 0
    executions: int = 0
    seconds: int = 0

    @property
    def success_rate(self) -> str:
        real = self.runs - self.dry_runs
        if real <= 0:
            return "--"
        return f"{min(100, self.completed * 100 // real)}%"

    @property
    def elapsed_text(self) -> str:
        h, rem = divmod(self.seconds, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def collect_stats(directory=None) -> list[DailyStat]:
    folder = Path(directory) if directory else config.log_dir()
    if not folder.is_dir():
        return []
    stats = {}
    for path in sorted(folder.glob("ShiYang_*.log")):
        date = stats.get(path.stem.replace("ShiYang_", "")) or DailyStat(path.stem.replace("ShiYang_", ""))
        stats[date.date] = date
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            m = LINE_RE.match(line)
            if not m:
                continue
            day, text = m.group(1), m.group(2)
            if day != date.date:
                # 按日志开头日期为准，跨日续写仍归入文件日期
                continue
            if "===== 开始" in text:
                if "试运行" in text:
                    date.dry_runs += 1
                else:
                    date.runs += 1
            elif "流程已完成：" in text or "命中「结束运行」，已提前停止：" in text or "试运行完成：" in text:
                date.completed += 1
                em = EXEC_RE.search(text)
                if em:
                    date.executions += int(em.group(1))
                tm = ELAPSED_RE.search(text)
                if tm:
                    date.seconds += int(tm.group(1)) * 60 + int(tm.group(2))
            elif text.startswith("错误") or "警告：输入注入失败" in text:
                date.errors += 1
    return sorted(stats.values(), key=lambda d: d.date, reverse=True)


def export_csv(stats: list[DailyStat], dest) -> Path:
    dest = Path(dest)
    headers = ["日期", "正式运行", "试运行", "完成次数", "成功率", "执行次数", "错误数", "累计用时"]
    with dest.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(headers)
        for s in stats:
            writer.writerow([
                s.date, s.runs, s.dry_runs, s.completed, s.success_rate,
                s.executions, s.errors, s.elapsed_text,
            ])
    return dest
