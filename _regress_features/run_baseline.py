"""ShiYang 回归基线一键入口：自动发现并串行运行 test_*.py 套件，校验成品目录未被污染。

用法：
    python run_baseline.py                 # 运行全部套件
    python run_baseline.py --only run_profile   # 只跑名称含 run_profile 的套件
    python run_baseline.py --list          # 列出套件清单
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "ShiYang"

EXCLUDE: set[str] = set()  # 需要永久跳过的套件文件名（目前无）


def discover_suites() -> list[str]:
    """自动发现本目录下全部 test_*.py 套件，新增回归无需再改本文件。"""
    return sorted(
        p.name for p in HERE.glob("test_*.py") if p.is_file() and p.name not in EXCLUDE
    )


SUITES = discover_suites()

PASS_MARKERS = ("ALL PASS", "\nOK\n", "OK (skipped=")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot() -> dict[str, str]:
    """成品目录快照：根目录 json + 模板图片，用于检出回归残留污染。"""
    snap = {}
    if not ROOT.is_dir():
        raise FileNotFoundError(f"找不到源码目录，无法校验回归污染：{ROOT}")
    for name in ("config.json", "global.json", "profiles.json", "wallpaper.json"):
        p = ROOT / name
        if p.is_file():
            snap[name] = _sha256(p)
    tpl = ROOT / "assets" / "templates"
    if tpl.is_dir():
        for p in sorted(tpl.rglob("*")):
            if p.is_file():
                snap[str(p.relative_to(ROOT)).replace("\\", "/")] = _sha256(p)
    return snap


def diff_snapshot(before: dict[str, str], after: dict[str, str]) -> list[str]:
    changes = []
    for key in sorted(set(before) | set(after)):
        if key not in before:
            changes.append(f"新增 {key}")
        elif key not in after:
            changes.append(f"删除 {key}")
        elif before[key] != after[key]:
            changes.append(f"修改 {key}")
    return changes


def run_suite(name: str, timeout: int) -> tuple[bool, float, str, str]:
    path = HERE / name
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("APPDATA", None)  # 由每个回归脚本自行设置隔离目录
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(HERE),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        elapsed = time.monotonic() - started
        passed = proc.returncode == 0 and any(m in out for m in PASS_MARKERS)
        if proc.returncode == 0 and not passed:
            out += "\n[判定异常] 退出码为 0，但未输出通过标记（ALL PASS / OK），疑似空跑。\n"
        return passed, elapsed, out, ""
    except subprocess.TimeoutExpired as e:
        elapsed = time.monotonic() - started
        out = ""
        if e.stdout:
            out += e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else e.stdout
        if e.stderr:
            out += e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else e.stderr
        return False, elapsed, out, f"超时（>{timeout}s）"
    except OSError as e:
        return False, time.monotonic() - started, "", f"启动失败：{e}"


def main() -> int:
    parser = argparse.ArgumentParser(description="ShiYang 回归基线一键入口")
    parser.add_argument("--only", default="", help="仅运行文件名包含该子串的套件")
    parser.add_argument("--list", action="store_true", help="列出套件清单后退出")
    parser.add_argument("--timeout", type=int, default=180, help="单套件超时秒数（默认 180）")
    args = parser.parse_args()

    if args.list:
        for i, name in enumerate(SUITES, 1):
            print(f"{i:2d}. {name}")
        return 0

    selected = [s for s in SUITES if args.only.lower() in s.lower()] if args.only else list(SUITES)
    if not selected:
        print(f"没有匹配的套件：{args.only}")
        return 2
    missing = [str(HERE / s) for s in selected if not (HERE / s).is_file()]
    if missing:
        print("缺少回归脚本：\n" + "\n".join(missing))
        return 2

    before = snapshot()
    print(f"ShiYang 回归基线：{len(selected)}/{len(SUITES)} 套 · 串行隔离执行")
    print("-" * 72)
    results = []
    t_all = time.monotonic()
    for i, name in enumerate(selected, 1):
        ok, elapsed, out, err = run_suite(name, args.timeout)
        results.append((name, ok, elapsed, out, err))
        status = "PASS" if ok else "FAIL"
        detail = f"  {err}" if err else ""
        print(f"[{i:2d}/{len(selected)}] {status}  {name:<30s} {elapsed:6.2f}s{detail}", flush=True)
        if not ok:
            tail = [line for line in out.strip().splitlines() if line.strip()][-20:]
            for line in tail:
                print(f"       | {line}")
            if err:
                print(f"       | {err}")

    changes = diff_snapshot(before, snapshot())
    total = time.monotonic() - t_all
    passed = sum(1 for _, ok, *_ in results if ok)
    print("-" * 72)
    print(f"结果：{passed}/{len(results)} 套通过 · 总用时 {total:.2f}s")
    if changes:
        print(f"成品目录发生变化（{len(changes)} 项），请检查回归隔离：")
        for item in changes[:30]:
            print(f"  - {item}")
    else:
        print("成品目录快照一致（无残留污染）")
    return 0 if passed == len(results) and not changes else 1


if __name__ == "__main__":
    raise SystemExit(main())
