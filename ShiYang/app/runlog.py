import threading
from datetime import datetime
from pathlib import Path
from . import config


class RunLogger:
    """线程安全的按日落盘日志器；磁盘异常一律静默跳过，不影响自动化执行"""

    def __init__(self, enabled: bool = True, keep_days: int = 7, profile: str = "", directory=None):
        self.enabled = bool(enabled)
        self.keep_days = keep_days
        self.profile = str(profile or "")
        self.directory = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._date = ""
        self._path = None
        if self.enabled:
            self._prune()

    def _prune(self):
        try:
            days = max(1, min(365, int(self.keep_days)))
        except (TypeError, ValueError):
            days = 7
        try:
            if self.directory is not None:
                import time
                cutoff = time.time() - days * 86400
                for path in self.directory.glob("ShiYang_*.log"):
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        try:
                            path.unlink()
                        except OSError:
                            pass
            else:
                config.prune_logs(days)
        except (OSError, ValueError, TypeError):
            pass

    def _ensure_file(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if self._path is not None and self._date == today:
            return
        try:
            folder = self.directory if self.directory is not None else config.log_dir()
            folder.mkdir(parents=True, exist_ok=True)
            self._path = folder / f"ShiYang_{today}.log"
            self._date = today
            self._prune()
        except (OSError, ValueError, TypeError):
            self._path = None

    def write(self, text: str):
        if not self.enabled:
            return
        try:
            with self._lock:
                self._ensure_file()
                if self._path is None:
                    return
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                tag = f" [{self.profile}]" if self.profile else ""
                with self._path.open("a", encoding="utf-8") as fp:
                    fp.write(f"{stamp}{tag} {text}\n")
        except (OSError, ValueError, TypeError):
            pass
