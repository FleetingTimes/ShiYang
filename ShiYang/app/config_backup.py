"""用户配置的原子写、自动备份、损坏恢复与高风险快照子系统。

从 config.py 拆出的独立模块，减轻主配置模块体积；所有对外名称仍由
config.py 重新导出（config.backup_context / config.create_high_risk_snapshot 等），
调用方与测试无需改动。路径与配置读写通过 ``config`` 模块属性动态解析，
保持 ``config.user_dir`` / ``config.app_dir`` 可被测试或调用方替换的行为。
"""
import hashlib
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# 注意：`from . import config` 必须放在文件末尾（所有名称定义之后）。
# config.py 会在初始化时回导本模块；若此处提前导入 config，反向先导入 config_backup 时
# 会因名称尚未定义而触发循环导入 ImportError。放到末尾后两种导入顺序都能正常完成。

BACKUP_KEEP = 6              # 每个文件保留的普通滚动快照
PROTECTED_KEEP = 10          # 每个文件保留的关键快照（每日首变 / 高风险操作）
BACKUP_THROTTLE_SEC = 60     # 同文件低风险写盘节流窗口（秒）
_RECOVERY_NOTICES: list[str] = []
_WRITE_LOCK = threading.RLock()  # 进程内串行化 profiles.json 读-改-写
_BACKUP_LOCK = threading.RLock()  # 保护备份目录与元数据
_backup_ctx = threading.local()


def consume_recovery_notices() -> list[str]:
    """取出并清空启动期间产生的配置恢复提示，供界面展示一次。"""
    notices = list(_RECOVERY_NOTICES)
    _RECOVERY_NOTICES.clear()
    return notices


def backup_dir() -> Path:
    folder = config.user_dir() / "backups"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """同目录临时文件 + fsync + os.replace，避免写入中断产生半截 JSON。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _is_user_config(path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(config.user_dir().resolve())
        return True
    except (OSError, ValueError):
        return False


@contextmanager
def backup_context(label: str, *, high_risk: bool = False):
    """为一段操作打上备份标签；high_risk=True 时对同一文件只留一份操作前快照。"""
    active = getattr(_backup_ctx, "active", None)
    ctx = {
        "label": str(label or "").strip(),
        "high_risk": bool(high_risk),
        "snapshotted": set(),
    }
    _backup_ctx.active = ctx
    try:
        yield ctx
    finally:
        _backup_ctx.active = active


def current_backup_context() -> dict | None:
    return getattr(_backup_ctx, "active", None)


def _meta_path() -> Path:
    return backup_dir() / "backup_meta.json"


def _load_backup_meta() -> dict:
    try:
        data = json.loads(_meta_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _save_backup_meta(meta: dict) -> None:
    try:
        raw = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_write_bytes(_meta_path(), raw)
    except OSError:
        pass


def _set_backup_meta(name: str, label: str, kind: str, *, meta: dict | None = None) -> dict:
    if meta is None:
        meta = _load_backup_meta()
    meta[name] = {
        "label": label or "自动快照",
        "kind": kind,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    folder = backup_dir()
    meta = {k: v for k, v in meta.items() if (folder / k).is_file()}
    _save_backup_meta(meta)
    return meta


def _prune_backups(stem: str, folder: Path, *, meta: dict | None = None) -> None:
    """普通快照与关键快照分开淘汰，保证每日里程碑/高风险快照不被高频保存挤掉。"""
    if meta is None:
        meta = _load_backup_meta()
    baks = sorted(folder.glob(f"{stem}.*.bak"), key=lambda p: p.name)
    protected_kinds = ("milestone", "high_risk")
    normal = [p for p in baks if meta.get(p.name, {}).get("kind") not in protected_kinds]
    protected = [p for p in baks if meta.get(p.name, {}).get("kind") in protected_kinds]
    stale_names = set()
    for p in normal[:-BACKUP_KEEP] + protected[:-PROTECTED_KEEP]:
        try:
            p.unlink()
            stale_names.add(p.name)
        except OSError:
            pass
    # 损坏原件（*.corrupt）同样只保留最近若干份，避免配置反复损坏时无限堆积
    corrupts = sorted(folder.glob(f"{stem}.*.corrupt"), key=lambda p: p.name)
    for p in corrupts[:-BACKUP_KEEP]:
        try:
            p.unlink()
            stale_names.add(p.name)
        except OSError:
            pass
    if stale_names:
        _save_backup_meta({k: v for k, v in meta.items() if k not in stale_names})


def _backup_before_write(path: Path, new_data: bytes) -> None:
    """覆盖用户配置前留一份快照。

    内容哈希去重（与任意已有 .bak 相同则不新建）+ 同文件 60 秒节流 +
    每日首变里程碑 + 高风险带标签快照；兼容旧版命名与损坏自动恢复。
    """
    try:
        old_data = path.read_bytes()
    except OSError:
        return
    if not old_data or old_data == new_data:
        return
    ctx = current_backup_context()
    high_risk = bool(ctx and ctx.get("high_risk"))
    label = (ctx or {}).get("label", "")
    path = Path(path)
    with _BACKUP_LOCK:
        if high_risk and path in ctx["snapshotted"]:
            return
        folder = backup_dir()
        stem = path.stem
        baks = sorted(folder.glob(f"{stem}.*.bak"), key=lambda p: p.name)
        old_hash = hashlib.sha256(old_data).hexdigest()
        meta = _load_backup_meta()
        # 1) 与任意已有快照内容一致：不新建；有标签时补记到该快照
        for bak in baks:
            try:
                if hashlib.sha256(bak.read_bytes()).hexdigest() == old_hash:
                    if label:
                        kind = "high_risk" if high_risk else meta.get(bak.name, {}).get("kind", "auto")
                        meta = _set_backup_meta(bak.name, label, kind, meta=meta)
                    if high_risk:
                        ctx["snapshotted"].add(path)
                    return
            except OSError:
                continue
        today = datetime.now().strftime("%Y-%m-%d")
        has_today = any(
            datetime.fromtimestamp(b.stat().st_mtime).strftime("%Y-%m-%d") == today
            for b in baks
        )
        is_milestone = not has_today
        # 2) 同文件 60 秒节流：保留这段修改开始前的首份，不记录中间态
        if not high_risk and not is_milestone and baks:
            try:
                latest = max(b.stat().st_mtime for b in baks)
                if time.time() - latest < BACKUP_THROTTLE_SEC:
                    return
            except OSError:
                pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        name = f"{stem}.{stamp}.bak"
        try:
            _atomic_write_bytes(folder / name, old_data)
        except OSError:
            return
        kind = "high_risk" if high_risk else ("milestone" if is_milestone else "auto")
        meta = _set_backup_meta(name, label or ("当日首变" if is_milestone else "自动快照"),
                                kind, meta=meta)
        if high_risk:
            ctx["snapshotted"].add(path)
        _prune_backups(stem, folder, meta=meta)


def create_high_risk_snapshot(label: str, *, targets=("profiles",),
                              script_names=None) -> int:
    """高风险操作前强制留一份带标签的操作前快照（不受节流与哈希去重限制）。

    script_names 不为空时，同时为这几个脚本单独留存可回滚版本。
    """
    ctx = current_backup_context()
    with _BACKUP_LOCK:
        folder = backup_dir()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        meta = _load_backup_meta()
        made = 0
        for stem in targets:
            src = config.user_dir() / f"{stem}.json"
            try:
                raw = src.read_bytes()
            except OSError:
                continue
            if not raw:
                continue
            name = f"{stem}.{stamp}.bak"
            try:
                _atomic_write_bytes(folder / name, raw)
            except OSError:
                continue
            meta = _set_backup_meta(name, label or "高风险操作前", "high_risk", meta=meta)
            made += 1
            if ctx is not None and ctx.get("high_risk"):
                ctx["snapshotted"].add(src)
            _prune_backups(stem, folder, meta=meta)
        if script_names:
            profiles = config.load_profiles()
            for sname in script_names:
                if sname in profiles:
                    config.save_script_version(sname, profiles[sname], label=label, force=True)
        return made


from . import config  # noqa: E402  (见文件顶部说明：必须在全部名称定义之后)
