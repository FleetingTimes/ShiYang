"""回归套件公共夹具：统一断言、通过标记与隔离用户目录。

新回归优先使用本模块，避免每套脚本各写一套 assert / 打印 / 统计：

    from _harness import Suite, isolated_appdata

    suite = Suite("test_xxx_features")
    with isolated_appdata("shiyang_xxx_") as tmp:
        ...
        suite.check(cond, "说明")
        suite.eq(actual, expected, "说明")
    suite.finish()   # 全部通过输出 "ALL PASS (N)"，否则 "FAILED (k/N)" 并以 1 退出
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent / "ShiYang"


class Suite:
    """一个回归套件的断言收集器。"""

    def __init__(self, name: str):
        self.name = str(name)
        self.passed = 0
        self.failed: list[str] = []

    def check(self, condition, message: str) -> bool:
        if condition:
            self.passed += 1
            print(f"[PASS] {message}", flush=True)
            return True
        self._fail(message)
        return False

    def eq(self, actual, expected, message: str) -> bool:
        if actual == expected:
            self.passed += 1
            print(f"[PASS] {message}", flush=True)
            return True
        self._fail(f"{message}（期望 {expected!r}，实际 {actual!r}）")
        return False

    def _fail(self, message: str) -> None:
        self.failed.append(message)
        print(f"[FAIL] {message}", flush=True)

    def finish(self) -> None:
        total = self.passed + len(self.failed)
        if self.failed:
            print(f"FAILED ({len(self.failed)}/{total})", flush=True)
            raise SystemExit(1)
        print(f"ALL PASS ({total})", flush=True)
        raise SystemExit(0)


@contextmanager
def isolated_appdata(prefix: str = "shiyang_regress_"):
    """建立临时 APPDATA 并把运行环境切到 Qt offscreen；退出时尽力清理。

    需在导入 app.* 之前进入，保证配置默认路径指向临时目录，不触碰真实用户数据。
    """
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    old = {k: os.environ.get(k) for k in ("APPDATA", "QT_QPA_PLATFORM", "PYTHONIOENCODING")}
    os.environ["APPDATA"] = str(tmp / "appdata")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    try:
        yield tmp
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(tmp, ignore_errors=True)
