"""识别图采集时的客户区尺寸记录与尺寸漂移检查。

客户区尺寸变化后，按旧尺寸截取的识别图容易匹配失败却找不到原因。
这里在每张识别图落盘时记录当时的客户区大小，运行时给出醒目提示。
"""
import json
from collections import Counter
from pathlib import Path

from . import config


def _meta_path() -> Path:
    return config.user_dir() / "template_sizes.json"


def _load() -> dict:
    try:
        data = config._read_json(_meta_path())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _key(path) -> str:
    try:
        return str(Path(path).resolve().relative_to(config.templates_root().resolve())).replace("\\", "/")
    except (OSError, ValueError):
        return str(Path(path).resolve())


def _save(data: dict) -> None:
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    config._atomic_write_bytes(_meta_path(), raw)


def record_template_size(path, client_wh: tuple[int, int]):
    if not client_wh or client_wh[0] <= 0 or client_wh[1] <= 0:
        return
    data = _load()
    data[_key(path)] = [int(client_wh[0]), int(client_wh[1])]
    _save(data)


def remove_template_size(path) -> bool:
    """删除识别图后清理其采集尺寸记录，避免残留与误报。"""
    key = _key(path)
    data = _load()
    if key not in data:
        return False
    data.pop(key, None)
    _save(data)
    return True


def rename_template_size(old_path, new_path) -> bool:
    """识别图重命名后迁移采集尺寸记录，保持尺寸漂移提醒有效。"""
    old_key, new_key = _key(old_path), _key(new_path)
    if old_key == new_key:
        return False
    data = _load()
    if old_key not in data:
        return False
    data[new_key] = data.pop(old_key)
    _save(data)
    return True


def remove_prefix(directory) -> int:
    """删除脚本识别图目录后清理其下所有图片的采集尺寸记录。"""
    prefix = _key(directory).rstrip("/") + "/"
    data = _load()
    stale = [k for k in data if k.startswith(prefix)]
    if not stale:
        return 0
    for k in stale:
        data.pop(k, None)
    _save(data)
    return len(stale)


def rename_prefix(old_dir, new_dir) -> int:
    """识别图目录迁移（改名/换分组）后批量迁移尺寸记录。"""
    old_prefix = _key(old_dir).rstrip("/") + "/"
    new_prefix = _key(new_dir).rstrip("/") + "/"
    if old_prefix == new_prefix:
        return 0
    data = _load()
    keys = [k for k in data if k.startswith(old_prefix)]
    if not keys:
        return 0
    for k in keys:
        data[new_prefix + k[len(old_prefix):]] = data.pop(k)
    _save(data)
    return len(keys)


def get_template_size(path) -> tuple[int, int] | None:
    val = _load().get(_key(path))
    if isinstance(val, (list, tuple)) and len(val) == 2:
        try:
            return int(val[0]), int(val[1])
        except (TypeError, ValueError):
            return None
    return None


def detect_drift(profile_name: str, client_wh: tuple[int, int] | None, rules: list[dict]) -> list[tuple[str, tuple[int, int]]]:
    """返回 [(规则名, 采集时客户区尺寸), ...]；无记录或尺寸一致时不提示。"""
    if not client_wh or client_wh[0] <= 0 or client_wh[1] <= 0:
        return []
    result = []
    for idx, rule in enumerate(rules or []):
        if not isinstance(rule, dict) or not rule.get("enabled", True):
            continue
        sizes = []
        for name in rule.get("templates", []):
            try:
                path = config.resolve_template(name, profile_name)
            except FileNotFoundError:
                continue
            size = get_template_size(path)
            if size and size != tuple(client_wh):
                sizes.append(size)
        if sizes:
            common = Counter(sizes).most_common(1)[0][0]
            result.append((str(rule.get("name", "") or f"步骤{idx + 1}"), common))
    return result
