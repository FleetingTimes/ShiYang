"""配置备份的浏览、差异摘要与一键恢复。

备份文件命名由 config._backup_before_write 生成：<stem>.<时间戳>.bak，
损坏原件为 <stem>.<时间戳>.corrupt；标签与类型保存在 backups/backup_meta.json。
恢复前总是先把当前配置另存一份带标签快照，保证恢复动作本身也可逆。
"""
import json
from datetime import datetime
from pathlib import Path

from . import config

RESTORABLE = {
    "config": "config.json",
    "profiles": "profiles.json",
    "global": "global.json",
    "wallpaper": "wallpaper.json",
}

FIELD_LABELS = {
    "nav": "导航结构",
    "global": "全局设置",
    "emergency_stop_key": "急停热键",
    "injection": "注入方式",
    "interval_ms": "检查间隔",
    "hwnd": "窗口绑定",
    "window_title": "窗口绑定",
    "wallpaper_dir": "壁纸目录",
    "local_wallpaper": "固定壁纸",
    "wallpaper_softness": "壁纸柔和度",
    "show_clock_card": "时间问候卡",
    "enabled": "启用开关",
    "cooldown_ms": "全局冷却",
    "rules": "规则列表",
    "profiles": "脚本配置",
}

KIND_LABELS = {
    "auto": "自动快照",
    "milestone": "每日基线",
    "high_risk": "关键快照",
}


def _summary(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return "内容无法解析（损坏原件）"
    if not isinstance(data, dict):
        return "内容格式异常"
    if "profiles" in data and isinstance(data["profiles"], dict):
        return f"{len(data['profiles'])} 个脚本"
    if path.stem.startswith("profiles.") and "rules" not in data:
        return "脚本配置"
    if "nav" in data:
        return "导航与全局配置"
    if "wallpaper_softness" in data:
        return f"壁纸柔和度 {data.get('wallpaper_softness', 35)}%"
    return f"{len(data)} 项配置"


def _read_json_quiet(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _diff_summary(path: Path, stem: str, current: dict | None) -> str:
    """描述该备份相对当前配置的差异，便于判断该恢复哪一份。"""
    old = _read_json_quiet(path)
    if not isinstance(old, dict) or not isinstance(current, dict):
        return ""
    parts = []
    if stem == "profiles":
        a = old.get("profiles") if isinstance(old.get("profiles"), dict) else {}
        b = current.get("profiles") if isinstance(current.get("profiles"), dict) else {}
        added = sorted(set(b) - set(a))
        removed = sorted(set(a) - set(b))
        changed = [
            n for n in (set(a) & set(b))
            if json.dumps(a[n], ensure_ascii=False, sort_keys=True)
            != json.dumps(b[n], ensure_ascii=False, sort_keys=True)
        ]
        if added:
            parts.append("新增脚本 " + "、".join(added[:3]) + ("…" if len(added) > 3 else ""))
        if removed:
            parts.append("删除脚本 " + "、".join(removed[:3]) + ("…" if len(removed) > 3 else ""))
        if changed:
            parts.append(f"{len(changed)} 个脚本内容不同")
        def _nav_structure(value):
            if not isinstance(value, dict):
                return {}
            return {k: value.get(k) for k in ("groups", "top", "children", "daily")}
        if _nav_structure(old.get("nav")) != _nav_structure(current.get("nav")):
            parts.append("导航结构有变化")
    else:
        keys = sorted(set(old) | set(current))
        changed_keys = [k for k in keys if old.get(k) != current.get(k)]
        if changed_keys:
            labels = [FIELD_LABELS.get(k, k) for k in changed_keys[:4]]
            parts.append("改动：" + "、".join(labels) + ("…" if len(changed_keys) > 4 else ""))
    return "；".join(parts) if parts else "与当前配置一致"


def list_backups(limit: int = 60) -> list[dict]:
    folder = config.backup_dir()
    meta = config._load_backup_meta()
    currents = {
        stem: _read_json_quiet(config.user_dir() / filename)
        for stem, filename in RESTORABLE.items()
    }
    items = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix not in (".bak", ".corrupt"):
            continue
        stem = path.stem.rsplit(".", 1)[0]
        if stem not in RESTORABLE:
            continue
        try:
            st = path.stat()
            dt = datetime.fromtimestamp(st.st_mtime)
            mtime = dt.strftime("%Y-%m-%d %H:%M:%S")
        except OSError:
            continue
        info = meta.get(path.name, {})
        kind = "corrupt" if path.suffix == ".corrupt" else info.get("kind", "auto")
        if kind not in KIND_LABELS:
            kind = "auto"
        items.append({
            "path": path,
            "name": path.name,
            "target": RESTORABLE[stem],
            "mtime": mtime,
            "date": dt.strftime("%Y-%m-%d"),
            "size": st.st_size,
            "summary": _summary(path),
            "label": info.get("label", "自动快照"),
            "kind": kind,
            "kind_label": KIND_LABELS[kind],
            "diff": _diff_summary(path, stem, currents.get(stem)),
        })
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items[:limit]


def restore_backup(path) -> tuple[bool, str]:
    """把指定备份恢复到对应的用户配置文件；恢复前先留带标签快照。"""
    path = Path(path)
    stem = path.stem.rsplit(".", 1)[0]
    if stem not in RESTORABLE or path.suffix not in (".bak", ".corrupt"):
        return False, "不是可识别的配置备份文件"
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return False, "备份内容格式异常，已取消恢复"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return False, f"备份文件读取失败：{e}"
    target = config.user_dir() / RESTORABLE[stem]
    restored = 0
    try:
        with config.backup_context(f"恢复备份前（{path.name}）", high_risk=True):
            if stem == "profiles":
                config.create_high_risk_snapshot(
                    "恢复备份前", targets=(), script_names=tuple(config.load_profiles())
                )
            config._backup_before_write(target, raw)
            config._atomic_write_bytes(target, raw)
            if stem == "profiles":
                restored = config.restore_archived_templates(data)
    except OSError as e:
        return False, f"写入配置失败：{e}"
    msg = f"已恢复 {target.name}（恢复前已自动备份当前版本）"
    if restored:
        msg += f"，并从归档补回 {restored} 张识别图"
    return True, msg + "，请重启程序以载入全部配置"
