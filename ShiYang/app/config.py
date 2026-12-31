import copy
import hashlib
from contextlib import contextmanager
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

APP_NAME = "ShiYang"
LEGACY_APP_NAME = "GameScreenAssistant"  # v1.x 旧配置目录，首次启动时一次性迁移
DEFAULT_SCRIPT_NAMES = ["示例1", "示例2", "示例3", "示例4", "示例5"]  # 旧版默认脚本的中性示例名，仅兼容/迁移使用
DEFAULT_PROFILE_NAMES = DEFAULT_SCRIPT_NAMES + ["活动", "扩展", "归档"]  # 旧版兼容
SYSTEM_NAMES = ("全局", "设置")
# 旧版扁平导航把 daily 数组固定映射到「日常」分组；现在它只是普通分组名，
# 仅在读取没有 groups 字段的旧格式配置时用于还原，不再强制存在。
BUILTIN_GROUP = "日常"

# 侧栏只有两类实体：纯容器「分组」与可运行「脚本」
# groups: 有序分组名；children: 分组 -> 脚本名；expanded: 分组展开状态
# daily / top / daily_expanded 仅为兼容旧版写出的镜像字段，不再参与强制加载
EMPTY_NAV = {
    "groups": [],
    "children": {},
    "expanded": {},
    "daily": [],
    "top": [],
    "daily_expanded": False,
}
DEFAULT_NAV = EMPTY_NAV

GLOBAL_DEFAULT = {
    "hwnd": 0,                       # 绑定的窗口句柄（失效后需重新绑定）
    "hwnd_pid": 0,                   # 绑定时目标窗口所属进程 ID，用于识别句柄被系统复用给其他窗口（0=旧配置未记录）
    "hwnd_title": "",                # 绑定时目标窗口标题，用于旧配置补记 PID 时核对同一窗口
    "activate_before_action": True,  # 执行动作前把游戏窗口置前
    "activate_alt_tap": False,       # 置前失败时是否用「Alt 轻触」兜底（可能触发游戏菜单栏，默认关闭）
    "force_window_size": False,      # 强制把游戏窗口客户区固定为指定大小
    "game_width": 1280,              # 目标客户区宽度（物理像素）
    "game_height": 720,              # 目标客户区高度（物理像素）
    "force_window_pos": False,       # 强制把游戏窗口客户区左上角固定在指定屏幕坐标
    "game_x": 0,                     # 目标客户区左上角 X（物理像素，多屏可为负）
    "game_y": 0,                     # 目标客户区左上角 Y（物理像素，多屏可为负）
    "save_logs": True,               # 运行日志落盘到 %APPDATA%\ShiYang\logs
    "log_keep_days": 7,              # 日志文件保留天数，1~365
    "input_method": "sendinput",     # sendinput（前台真实输入）/ message（窗口消息投递）
    "auto_run_on_variant_switch": False,  # 切换副本参数方案后是否立即开始运行
    "emergency_stop_key": "f12",          # 全局急停热键；空字符串表示禁用
}

WALLPAPER_DEFAULT = {
    "wallpaper_dir": "",             # 默认壁纸目录，留空用 %APPDATA%\ShiYang\wallpapers（随机显示）
    "local_wallpaper": "",           # 可选：固定单张壁纸绝对路径，留空则从壁纸目录随机
    "wallpaper_softness": 35,        # 首页壁纸柔和度 0~100（35=轻遮白罩，默认）
    "show_clock_card": True,         # 首页显示时间问候卡
}
WALLPAPER_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

PLACEHOLDER_TEMPLATE = "target.png"  # 旧版占位名，实际并无此文件，迁移时忽略
GLOBAL_TEMPLATE_DIR = "_global"      # 全局检测的专属模板目录：assets/templates/_global/
UNGROUPED_GROUP = "_未分组"          # 未显示在侧栏的脚本，其识别图放在 assets/templates/_未分组/<脚本名>/
ORPHAN_TEMPLATE_DIR = "孤儿图"        # 无脚本引用的历史识别图归档目录
DEFAULT_VARIANT_NAME = "默认方案"    # 每个脚本至少有这一个可改名的真实参数方案
RESERVED_DIR_NAMES = (GLOBAL_TEMPLATE_DIR, UNGROUPED_GROUP)

RULE_DEFAULT = {
    "name": "步骤1",
    "enabled": True,
    "templates": [],                 # 本副本目录中的识别图列表，满足任意一张即算命中；空=尚未截取
    "template": "",                  # 兼容旧单图字段，始终同步为首张识别图
    "template_rect": [0, 0, 0, 0],   # 最近一次截取识别图时在客户区的位置，用于框选提示
    "template_regions": {},          # 每张识别图独立的限制区域：{图名: [x,y,w,h]}；缺省/全 0=整个客户区
    "region": [0, 0, 0, 0],          # 旧版步骤级限制区域，加载时自动迁移到 template_regions
    "threshold": 0.85,
    "template_thresholds": {},       # 单张识别图独立阈值：{模板文件名: 0.50~1.00}；未配置则跟随 threshold
    "match_mode": "any",             # 多图组合：any=任一命中(默认) / all=全部命中 / expr=自定义 AND/OR/NOT
    "condition": None,               # expr 的条件树：{"op":"AND"|"OR","terms":[{"type":"tpl","name":..,"neg":bool}, ...]}
    "not_confirm_ms": 0,             # NOT 条件需连续多少毫秒未出现才成立，0=当次判定
    "repeat_check": True,            # 是否启用重复检查上限；未勾选或上限为 0 时一直检查至命中
    "repeat_limit": 0,               # 重复检查次数上限，0=不限次数；超过仍未命中则自动进入下一规则
    "check_interval_ms": 0,          # 单步检查间隔（ms），0=跟随全局 interval_ms；越小检查频率越高
    "pre_check_delay_ms": 0,         # 进入本步后、首次识别前等待（ms），不消耗检查上限
    "delay_ms": 0,                   # 识别命中后等待多少毫秒再执行动作
    "jump_to": 0,                    # 命中执行后的跳转：0=下一步，-1=结束本遍，-2=结束运行，>0=跳转到第 N 条规则
    "jump_only": False,              # 仅跳转进入：顺序执行跳过本步，只有被其他步骤跳转命中时才执行
    "template_jumps": {},            # 识别图级跳转：{模板文件名: 跳转目标}，命中该图时优先于 jump_to
    "action": {
        "type": "click",
        "key": "f1",                 # type=key 时使用的按键名
        "click_point": [],           # click_basis=client 时相对游戏窗口客户区的 [x, y]；空=未选，退回模板中心
        "click_basis": "template",   # template=跟随命中识别图内的点；client=固定客户区坐标（兼容旧配置）
        "template_click_points": {}, # 每张识别图内部的点击点：{图名: [x, y]}，相对该图左上角；未设=图中心
        "offset_x": 0,               # 点击位置 X 方向固定偏移（可正可负，在随机偏移之前叠加）
        "offset_y": 0,               # 点击位置 Y 方向固定偏移（可正可负，在随机偏移之前叠加）
        "offset_range_x": 0,         # 点击位置 X 方向随机偏移范围 ±N 像素
        "offset_range_y": 0,         # 点击位置 Y 方向随机偏移范围 ±N 像素
        "action_template": "",       # type=click_image 时：要再识别并点击的目标图片（独立设置，不属于本步识别图）
        "action_region": [0, 0, 0, 0],  # 查找目标图片的限制区域，相对客户区；全 0=整个客户区
        "action_threshold": 0.85,    # 目标图片匹配阈值 0.50~1.00
        "action_wait_ms": 3000,      # 命中本步识别图后等待目标图片出现的最长时长；0=只查一次
        "action_click_point": [],    # 相对目标图片左上角的点击点；空=点目标图片中心
        "run_profile": "",           # type=run_profile 时：被调用的目标副本名
        "run_variant": "",           # 目标副本中的参数方案名；空=目标副本当前启用的方案
        "run_loops": 1,              # 子流程执行遍数 1~9999
        "run_timeout_ms": 0,         # 子流程超时保护（ms），0=不限
        "run_on_error": "skip",      # 目标缺失/超时/禁止嵌套时：skip=跳过继续 / stop=停止整条链
        "run_end_scope": "chain",    # 子流程命中「结束运行」时：chain=终止整条链 / sub=仅结束子流程
    },
}

PROFILE_DEFAULT = {
    "interval_ms": 200,
    "loop_enabled": False,           # 是否勾选轮转整套流程
    "loop_count": 1,                 # 轮转次数：整套规则列表重复执行 N 遍
    "global_detect": True,           # 本副本是否启用全局检测（抢占式弹窗处理等）
    "rules": [],
    "active_variant": "",            # 当前启用的参数方案名；normalize_profile 自动补齐为「默认方案」
    "variants": {},                  # 同副本多套参数：{方案名: 完整核心参数快照（识别图共用副本目录）}
}

GLOBAL_RULE_DEFAULT = {
    "name": "全局处理",
    "enabled": True,
    "templates": [],                 # assets/templates/_global/ 中的识别图，任一命中即触发
    "template": "",
    "template_rect": [0, 0, 0, 0],
    "template_regions": {},          # 每张识别图独立的限制区域：{图名: [x,y,w,h]}；缺省/全 0=整个客户区
    "region": [0, 0, 0, 0],          # 旧版步骤级限制区域，加载时自动迁移到 template_regions
    "threshold": 0.90,               # 全局检测默认更保守，降低误报
    "template_thresholds": {},       # 单张识别图独立阈值；未配置则跟随 threshold
    "match_mode": "any",             # 同副本规则：any / all / expr
    "condition": None,               # expr 条件树
    "not_confirm_ms": 0,             # NOT 连续未出现确认时长
    "delay_ms": 0,                   # 命中后等待多少毫秒再执行全局动作
    "action": {
        "type": "click",
        "key": "f1",
        "click_point": [],
        "click_basis": "template",
        "template_click_points": {},
        "offset_x": 0,
        "offset_y": 0,
        "offset_range_x": 0,
        "offset_range_y": 0,
        "action_template": "",
        "action_region": [0, 0, 0, 0],
        "action_threshold": 0.85,
        "action_wait_ms": 3000,
        "action_click_point": [],
        "injection": "",             # 空=继承全局注入方式；可单独指定 sendinput / message
    },
}

GLOBAL_DETECT_DEFAULT = {
    "enabled": True,                 # 全局检测总开关
    "cooldown_ms": 800,              # 全局动作执行完成后的冷却，防同一次弹窗连触
    "rules": [],                     # 按列表顺序匹配，第一条命中即执行并返回
}


def app_dir() -> Path:
    """运行根目录：源码模式为项目根，打包模式为 exe 所在目录"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    """只读内置资源目录：打包时为 --add-data 解包出的 _MEIPASS/assets"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "assets"
    return app_dir() / "assets"


def user_dir() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home())))
    folder = base / APP_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --- 用户配置原子写 / 自动备份 / 损坏恢复（实现见 app/config_backup.py，此处重新导出保持 API 不变） ---
from .config_backup import (  # noqa: E402,F401
    BACKUP_KEEP, PROTECTED_KEEP, BACKUP_THROTTLE_SEC,
    _RECOVERY_NOTICES, _WRITE_LOCK, _BACKUP_LOCK, _backup_ctx,
    consume_recovery_notices, backup_dir, _atomic_write_bytes, _atomic_write_text,
    _is_user_config, backup_context, current_backup_context,
    _meta_path, _load_backup_meta, _save_backup_meta, _set_backup_meta,
    _prune_backups, _backup_before_write, create_high_risk_snapshot,
)



# --- 单脚本粒度版本与回滚 ---
SCRIPT_VERSION_KEEP = 12  # 每个脚本保留的独立版本数


def script_version_dir() -> Path:
    folder = backup_dir() / "script_versions"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


def _script_version_meta_path() -> Path:
    return script_version_dir() / "meta.json"


def _load_script_version_meta() -> dict:
    try:
        data = json.loads(_script_version_meta_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _save_script_version_meta(meta: dict) -> None:
    try:
        raw = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_write_bytes(_script_version_meta_path(), raw)
    except OSError:
        pass


def _safe_version_name(name: str) -> str:
    return "".join(c for c in str(name) if c not in '\\/:*?"<>|').strip() or "未命名脚本"


def save_script_version(name: str, cfg: dict, *, label: str = "", force: bool = False) -> bool:
    """为单个脚本留存独立版本；默认按 60 秒节流 + 内容哈希去重 + 每日首变必留。"""
    name = str(name or "").strip()
    if not name or not isinstance(cfg, dict):
        return False
    with _BACKUP_LOCK:
        folder = script_version_dir()
        safe = _safe_version_name(name)
        raw = (json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        meta = _load_script_version_meta()
        versions = sorted(folder.glob(f"{safe}.*.json"), key=lambda p: p.name)
        if not force:
            for p in versions:
                try:
                    if hashlib.sha256(p.read_bytes()).hexdigest() == digest:
                        return False
                except OSError:
                    continue
            today = datetime.now().strftime("%Y-%m-%d")
            has_today = any(
                datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d") == today
                for p in versions
            )
            if versions and has_today:
                try:
                    latest = max(p.stat().st_mtime for p in versions)
                    if time.time() - latest < BACKUP_THROTTLE_SEC:
                        return False
                except OSError:
                    pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        fname = f"{safe}.{stamp}.json"
        try:
            _atomic_write_bytes(folder / fname, raw)
        except OSError:
            return False
        meta[fname] = {
            "script": name,
            "label": label or "自动版本",
            "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "steps": len(cfg.get("rules") or []),
            "variants": len(cfg.get("variants") or {}),
        }
        current = sorted(folder.glob(f"{safe}.*.json"), key=lambda p: p.name)
        for stale in current[:-SCRIPT_VERSION_KEEP]:
            try:
                stale.unlink()
            except OSError:
                pass
            meta.pop(stale.name, None)
        meta = {k: v for k, v in meta.items() if (folder / k).is_file()}
        _save_script_version_meta(meta)
        return True


def list_script_versions(script_name: str | None = None) -> list[dict]:
    folder = script_version_dir()
    meta = _load_script_version_meta()
    safe = _safe_version_name(script_name) if script_name else None
    pattern = f"{safe}.*.json" if safe else "*.json"
    result = []
    for p in sorted(folder.glob(pattern), key=lambda x: x.name, reverse=True):
        info = meta.get(p.name, {})
        if script_name and info.get("script", p.name.rsplit(".", 2)[0]) != script_name:
            continue
        try:
            dt = datetime.fromtimestamp(p.stat().st_mtime)
        except OSError:
            continue
        result.append({
            "path": p,
            "name": p.name,
            "script": info.get("script", p.name.rsplit(".", 2)[0]),
            "label": info.get("label", "自动版本"),
            "created": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "steps": info.get("steps", ""),
            "variants": info.get("variants", ""),
        })
    return result


def script_version_names() -> list[str]:
    """有历史版本的脚本名（按最近版本时间倒序）。"""
    items = list_script_versions()
    seen = set()
    names = []
    for item in items:
        name = item["script"]
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def restore_script_version(script_name: str, version_path) -> tuple[bool, str]:
    """只回滚选中的脚本，其他脚本、导航与识别图完全不动。"""
    script_name = str(script_name or "").strip()
    p = Path(version_path)
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return False, f"版本文件读取失败：{e}"
    if not isinstance(cfg, dict) or not isinstance(cfg.get("rules"), list):
        return False, "版本文件内容异常，已取消回滚"
    cfg = normalize_profile(cfg)
    with backup_context(f"单脚本回滚「{script_name}」", high_risk=True):
        create_high_risk_snapshot(
            f"单脚本回滚「{script_name}」前", targets=("profiles",), script_names=(script_name,)
        )
        save_profiles_merged({script_name: cfg})
    return True, (
        f"已仅恢复脚本「{script_name}」（{len(cfg['rules'])} 个步骤），"
        "其他脚本与识别图均未改动，请重启程序或重新打开该脚本以载入"
    )


def _write_json_safe(path: Path, data: dict) -> None:
    """用户配置统一写入口：自动备份旧内容 + 原子替换。"""
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if _is_user_config(path):
        _backup_before_write(path, raw)
    _atomic_write_bytes(path, raw)


def _restore_from_backup(path: Path, reason: str) -> dict:
    """配置文件损坏时按时间倒序尝试最近一份有效备份，并保留损坏原件供人工抢救。"""
    folder = backup_dir()
    try:
        if path.is_file():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            _atomic_write_bytes(folder / f"{path.stem}.{stamp}.corrupt", path.read_bytes())
    except OSError:
        pass
    try:
        cands = sorted(folder.glob(f"{path.stem}.*.bak"), key=lambda p: p.name, reverse=True)
    except OSError:
        cands = []
    for bak in cands:
        try:
            raw = bak.read_bytes()
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            try:
                _atomic_write_bytes(path, raw)
                _RECOVERY_NOTICES.append(
                    f"配置文件 {path.name} {reason}，已自动从备份「{bak.name}」恢复。"
                )
                return data
            except OSError:
                pass
    _RECOVERY_NOTICES.append(
        f"配置文件 {path.name} {reason}，且没有可用的自动备份，已重置为默认配置"
        "（损坏原件已另存到 backups 目录）。"
    )
    return {}


def _migration_state_path() -> Path:
    return user_dir() / "migration_done.json"


def migration_done(key: str) -> bool:
    """一次性迁移标记：防止旧版主脚本在配置重置/旧包导入后复活"""
    return bool(_read_json(_migration_state_path()).get(key))


def mark_migration_done(key: str) -> None:
    path = _migration_state_path()
    data = _read_json(path)
    data[key] = True
    _write_json_safe(path, data)


def reset_migration_state() -> None:
    """仅供回归测试重置一次性迁移标记"""
    _migration_state_path().unlink(missing_ok=True)


def log_dir() -> Path:
    """运行日志目录：%APPDATA%\\ShiYang\\logs\\，按天分文件 ShiYang_YYYY-MM-DD.log"""
    folder = user_dir() / "logs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


def prune_logs(keep_days: int = 7) -> int:
    """清理超过保留天数的日志文件，返回删除数量；失败时静默跳过"""
    try:
        days = max(1, min(365, int(keep_days)))
    except (TypeError, ValueError):
        days = 7
    cutoff = time.time() - days * 86400
    removed = 0
    try:
        for path in log_dir().glob("ShiYang_*.log"):
            if path.is_file() and path.stat().st_mtime < cutoff:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


def legacy_user_dir() -> Path:
    base = Path(os.environ.get("APPDATA", str(Path.home())))
    return base / LEGACY_APP_NAME


def migrate_legacy_config() -> list[str]:
    """首次以 ShiYang 启动时把旧 GameScreenAssistant 的用户配置复制过来（不覆盖已有文件）"""
    old = legacy_user_dir()
    new = user_dir()
    if not old.is_dir() or old.resolve() == new.resolve():
        return []
    copied = []
    for filename in ("config.json", "profiles.json", "wallpaper.json", "global.json"):
        src, dst = old / filename, new / filename
        if src.is_file() and not dst.exists():
            try:
                shutil.copy2(src, dst)
                copied.append(filename)
            except OSError:
                pass
    return copied


def user_config_path() -> Path:
    return user_dir() / "config.json"


def user_profiles_path() -> Path:
    return user_dir() / "profiles.json"


def user_wallpaper_path() -> Path:
    return user_dir() / "wallpaper.json"


def user_global_detect_path() -> Path:
    return user_dir() / "global.json"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        # 文件不存在是正常初始状态/主动重置，不能从备份复活旧配置；仅损坏时恢复
        if path.is_file() and _is_user_config(path):
            return _restore_from_backup(path, "损坏")
        return {}


def new_rule(name: str = "步骤1") -> dict:
    rule = json.loads(json.dumps(RULE_DEFAULT))
    rule["name"] = name
    return rule


def new_profile() -> dict:
    cfg = json.loads(json.dumps(PROFILE_DEFAULT))
    cfg["rules"] = [new_rule()]
    return cfg


def new_global_rule(name: str = "全局处理") -> dict:
    return {**json.loads(json.dumps(GLOBAL_RULE_DEFAULT)), "name": name}


def _clean_templates(value, fallback="") -> list[str]:
    items = value if isinstance(value, (list, tuple)) else [value]
    result = []
    for item in items:
        if isinstance(item, str):
            name = item.strip()
            if name and name.lower() != PLACEHOLDER_TEMPLATE and name not in result:
                result.append(name)
    if (not result and isinstance(fallback, str)
            and fallback.strip()
            and fallback.strip().lower() != PLACEHOLDER_TEMPLATE):
        result = [fallback.strip()]
    return result


def _condition_is_pure_not(value, depth: int = 0) -> bool:
    """判断原始条件树是否只由 NOT 项组成（纯 NOT 条件不依赖任何正向识别图）"""
    if not isinstance(value, dict) or depth > 2:
        return False
    op = str(value.get("op", "")).strip().upper()
    if op not in ("AND", "OR"):
        return False
    raw_terms = value.get("terms")
    if not isinstance(raw_terms, (list, tuple)):
        return False
    leaves = 0
    for item in raw_terms[:32]:
        if not isinstance(item, dict):
            continue
        if "op" in item:
            if not _condition_is_pure_not(item, depth + 1):
                return False
            leaves += 1
            continue
        if not str(item.get("name", "")).strip() or not bool(item.get("neg", False)):
            return False
        leaves += 1
    return leaves > 0


def _clean_condition(value, templates, depth: int = 0, allow_neg_missing: bool = False):
    """清洗 AND/OR/NOT 条件树；只保留本步实际存在的识别图，最多嵌套 3 层。

    allow_neg_missing=True 时额外保留未出现在模板列表里的 NOT 项，用于零模板纯 NOT 规则
    （这类规则不需要识别图，只依赖“某图未出现”条件）。
    """
    if not isinstance(value, dict) or depth > 2:
        return None
    op = str(value.get("op", "")).strip().upper()
    if op not in ("AND", "OR"):
        return None
    raw_terms = value.get("terms")
    if not isinstance(raw_terms, (list, tuple)):
        return None
    terms = []
    for item in raw_terms[:32]:
        if not isinstance(item, dict):
            continue
        if "op" in item:
            nested = _clean_condition(item, templates, depth + 1, allow_neg_missing)
            if nested:
                terms.append(nested)
            continue
        name = str(item.get("name", "")).strip()
        neg = bool(item.get("neg", False))
        if name and (name in templates or (allow_neg_missing and neg)):
            terms.append({"type": "tpl", "name": name, "neg": neg})
    return {"op": op, "terms": terms} if terms else None


def _merge_rule(override) -> dict:
    merged = new_rule()
    if not isinstance(override, dict):
        return merged
    for key, value in override.items():
        explicit_basis = None
        if key == "action" and isinstance(value, dict):
            explicit_basis = value.get("click_basis")
            merged["action"].update(value)
            if str(merged["action"].get("type", "")) not in (
                "click", "key", "none", "click_image", "run_profile"
            ):
                merged["action"]["type"] = "click"
            merged["action"]["action_template"] = str(merged["action"].get("action_template") or "").strip()
            merged["action"]["action_region"] = _clean_region(merged["action"].get("action_region"))
            try:
                merged["action"]["action_threshold"] = round(
                    max(0.50, min(1.00, float(merged["action"].get("action_threshold", 0.85) or 0.85))), 2
                )
            except (TypeError, ValueError):
                merged["action"]["action_threshold"] = 0.85
            try:
                merged["action"]["action_wait_ms"] = max(
                    0, min(60000, int(merged["action"].get("action_wait_ms", 3000) or 0))
                )
            except (TypeError, ValueError):
                merged["action"]["action_wait_ms"] = 3000
            acp = merged["action"].get("action_click_point")
            if isinstance(acp, (list, tuple)) and len(acp) == 2:
                try:
                    merged["action"]["action_click_point"] = [max(0, int(acp[0])), max(0, int(acp[1]))]
                except (TypeError, ValueError):
                    merged["action"]["action_click_point"] = []
            else:
                merged["action"]["action_click_point"] = []
            point = merged["action"].get("click_point")
            if isinstance(point, (list, tuple)) and len(point) == 2:
                try:
                    merged["action"]["click_point"] = [max(0, int(point[0])), max(0, int(point[1]))]
                except (TypeError, ValueError):
                    merged["action"]["click_point"] = []
            elif point not in (None, ""):
                merged["action"]["click_point"] = []
            if explicit_basis in ("template", "client"):
                merged["action"]["click_basis"] = explicit_basis
            else:
                # 旧配置存在客户区固定点时沿用旧行为；新配置默认跟随识别图
                merged["action"]["click_basis"] = (
                    "client" if merged["action"]["click_point"] else "template"
                )
            for axis in ("offset_x", "offset_y"):
                try:
                    merged["action"][axis] = max(-9999, min(9999, int(merged["action"].get(axis, 0) or 0)))
                except (TypeError, ValueError):
                    merged["action"][axis] = 0
            for axis in ("offset_range_x", "offset_range_y"):
                try:
                    merged["action"][axis] = max(0, int(merged["action"].get(axis, 0) or 0))
                except (TypeError, ValueError):
                    merged["action"][axis] = 0
            merged["action"]["run_profile"] = str(merged["action"].get("run_profile") or "").strip()
            merged["action"]["run_variant"] = str(merged["action"].get("run_variant") or "").strip()
            try:
                merged["action"]["run_loops"] = max(
                    1, min(9999, int(merged["action"].get("run_loops", 1) or 1))
                )
            except (TypeError, ValueError):
                merged["action"]["run_loops"] = 1
            try:
                merged["action"]["run_timeout_ms"] = max(
                    0, min(3600000, int(merged["action"].get("run_timeout_ms", 0) or 0))
                )
            except (TypeError, ValueError):
                merged["action"]["run_timeout_ms"] = 0
            on_error = str(merged["action"].get("run_on_error", "skip") or "skip").strip().lower()
            merged["action"]["run_on_error"] = on_error if on_error in ("skip", "stop") else "skip"
            end_scope = str(merged["action"].get("run_end_scope", "chain") or "chain").strip().lower()
            merged["action"]["run_end_scope"] = end_scope if end_scope in ("chain", "sub") else "chain"
        elif key == "template_rect" and isinstance(value, list) and len(value) == 4:
            merged[key] = _clean_region(value)
        elif key in merged:
            merged[key] = value
    templates = _clean_templates(override.get("templates"), override.get("template", merged["template"]))
    merged["templates"] = templates
    merged["template"] = templates[0] if templates else ""
    try:
        merged["threshold"] = max(0.50, min(1.00, float(override.get("threshold", merged["threshold"]))))
    except (TypeError, ValueError):
        merged["threshold"] = 0.85
    tt = override.get("template_thresholds")
    cleaned_thresholds = {}
    if isinstance(tt, dict):
        for key, value in tt.items():
            if not isinstance(key, str) or key.strip() not in templates:
                continue
            try:
                val = round(max(0.50, min(1.00, float(value))), 2)
            except (TypeError, ValueError):
                continue
            if abs(val - merged["threshold"]) > 1e-6:  # 与规则阈值相同则不单独存储
                cleaned_thresholds[key.strip()] = val
    merged["template_thresholds"] = cleaned_thresholds
    merged["repeat_check"] = bool(override.get("repeat_check", merged["repeat_check"]))
    try:
        merged["repeat_limit"] = max(0, min(9999, int(override.get("repeat_limit", merged["repeat_limit"]))))
    except (TypeError, ValueError):
        merged["repeat_limit"] = 0
    if merged["repeat_limit"] == 20:  # v1.13 旧默认 20 次 -> 新默认 0（不限次数）
        merged["repeat_limit"] = 0
    for key in ("pre_check_delay_ms", "check_interval_ms", "delay_ms"):
        try:
            merged[key] = max(0, min(60000, int(override.get(key, merged[key]) or 0)))
        except (TypeError, ValueError):
            merged[key] = 0
    try:
        merged["jump_to"] = max(-2, min(9999, int(override.get("jump_to", merged["jump_to"]))))
    except (TypeError, ValueError):
        merged["jump_to"] = 0
    merged["jump_only"] = bool(override.get("jump_only", merged["jump_only"]))
    tj = override.get("template_jumps")
    cleaned_jumps = {}
    if isinstance(tj, dict):
        for key, value in tj.items():
            if not isinstance(key, str) or not key.strip():
                continue
            try:
                target = max(-2, min(9999, int(value)))
            except (TypeError, ValueError):
                continue
            if target != 0:  # 0=跟随规则默认，不单独存储
                cleaned_jumps[key.strip()] = target
    merged["template_jumps"] = cleaned_jumps
    # 限制区域归属到每张识别图；旧版步骤级 region 自动迁移为该步每张图的区域
    tr = override.get("template_regions")
    cleaned_regions = {}
    if isinstance(tr, dict):
        for key, value in tr.items():
            if isinstance(key, str) and key.strip() in templates:
                reg = _clean_region(value)
                if any(reg):  # 全 0 等同整个客户区，无需单独存储
                    cleaned_regions[key.strip()] = reg
    elif any(_clean_region(override.get("region"))):
        legacy_region = _clean_region(override.get("region"))
        cleaned_regions = {name: list(legacy_region) for name in templates}
    merged["template_regions"] = cleaned_regions
    merged.pop("region", None)
    tcp = merged["action"].get("template_click_points")
    cleaned_click_points = {}
    if isinstance(tcp, dict):
        for key, value in tcp.items():
            if not isinstance(key, str) or key.strip() not in templates:
                continue
            if isinstance(value, (list, tuple)) and len(value) == 2:
                try:
                    cleaned_click_points[key.strip()] = [max(0, int(value[0])), max(0, int(value[1]))]
                except (TypeError, ValueError):
                    continue
    merged["action"]["template_click_points"] = cleaned_click_points
    mode = str(override.get("match_mode", merged["match_mode"]) or "any").strip().lower()
    merged["match_mode"] = mode if mode in ("any", "all", "expr") else "any"
    raw_condition = override.get("condition")
    if merged["match_mode"] == "expr":
        cond = _clean_condition(raw_condition, templates)
        if not cond and _condition_is_pure_not(raw_condition):
            # 纯 NOT 条件（可无识别图）：保留条件里的 NOT 项，让零模板纯 NOT 规则能持久化
            cond = _clean_condition(raw_condition, templates, allow_neg_missing=True)
        merged["condition"] = cond
    else:
        merged["condition"] = None
    if merged["match_mode"] == "expr" and not merged["condition"]:
        merged["match_mode"] = "any"
    try:
        merged["not_confirm_ms"] = max(0, min(60000, int(override.get("not_confirm_ms", 0) or 0)))
    except (TypeError, ValueError):
        merged["not_confirm_ms"] = 0
    return merged


def _clean_region(value, default=(0, 0, 0, 0)):
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return [max(0, int(v)) for v in value]
        except (TypeError, ValueError):
            pass
    return list(default)


def _merge_global_rule(override) -> dict:
    """全局检测规则：复用副本规则的清洗，另收敛阈值与注入方式，去掉跳转/重复检查等副本字段"""
    merged = new_global_rule()
    if not isinstance(override, dict):
        return merged
    subset = {k: v for k, v in override.items() if k in merged}
    cleaned = _merge_rule({**subset, "threshold": override.get("threshold", merged["threshold"])})
    merged.update({
        k: cleaned[k]
        for k in (
            "templates", "template", "template_rect", "template_regions", "threshold",
            "template_thresholds", "match_mode", "condition", "not_confirm_ms", "action",
        )
    })
    merged["name"] = str(override.get("name") or merged["name"])
    merged["enabled"] = bool(override.get("enabled", True))
    try:
        merged["threshold"] = max(0.50, min(1.00, float(override.get("threshold", merged["threshold"]))))
    except (TypeError, ValueError):
        merged["threshold"] = 0.90
    try:
        merged["delay_ms"] = max(0, min(60000, int(override.get("delay_ms", 0) or 0)))
    except (TypeError, ValueError):
        merged["delay_ms"] = 0
    injection = str(override.get("injection", merged["action"].get("injection", "")) or "").strip().lower()
    merged["action"]["injection"] = injection if injection in ("sendinput", "message") else ""
    # 全局抢占不支持调用子流程（会造成抢占递归与时序混乱）
    if merged["action"].get("type") in ("none", "run_profile"):
        merged["action"]["type"] = "click"
    merged.pop("region", None)
    return merged


def normalize_global_detect(override) -> dict:
    result = json.loads(json.dumps(GLOBAL_DETECT_DEFAULT))
    result["rules"] = [new_global_rule()]
    if not isinstance(override, dict):
        return result
    result["enabled"] = bool(override.get("enabled", True))
    try:
        result["cooldown_ms"] = max(0, min(60000, int(override.get("cooldown_ms", 800))))
    except (TypeError, ValueError):
        result["cooldown_ms"] = 800
    rules = override.get("rules")
    if isinstance(rules, list):
        # 显式给出 rules（包括空数组）时以内容为准：允许全局检测没有任何规则
        result["rules"] = [_merge_global_rule(r) for r in rules if isinstance(r, dict)]
    elif any(k in override for k in ("templates", "template", "region", "template_regions", "threshold", "action")):
        result["rules"] = [_merge_global_rule(override)]
    return result


def load_global_detect() -> dict:
    """全局检测配置：内置默认 -> 程序旁 global.json -> 用户 %APPDATA%\\ShiYang\\global.json"""
    cfg = normalize_global_detect({})
    for path in (app_dir() / "global.json", user_global_detect_path()):
        if path.is_file():
            cfg = normalize_global_detect(_read_json(path))
    return cfg


def save_global_detect(cfg: dict) -> None:
    _write_json_safe(user_global_detect_path(), normalize_global_detect(cfg))


def valid_variant_name(name) -> bool:
    """参数方案名：1~30 字，不含 Windows 文件名非法字符"""
    if not isinstance(name, str):
        return False
    name = name.strip()
    return 1 <= len(name) <= 30 and not any(c in name for c in '\\/:*?"<>|')


def _normalize_profile_core(override) -> dict:
    """清洗一套核心参数（顶层默认或某个方案），不包含 variants 字段"""
    result = new_profile()
    if not isinstance(override, dict):
        return result
    try:
        result["interval_ms"] = max(50, int(override.get("interval_ms", 200)))
    except (TypeError, ValueError):
        result["interval_ms"] = 200
    result["loop_enabled"] = bool(override.get("loop_enabled", False))
    result["global_detect"] = bool(override.get("global_detect", True))
    try:
        result["loop_count"] = max(1, min(9999, int(override.get("loop_count", 1))))
    except (TypeError, ValueError):
        result["loop_count"] = 1

    rules = override.get("rules")
    if isinstance(rules, list):
        cleaned = [_merge_rule(r) for r in rules if isinstance(r, dict)]
        if cleaned:
            result["rules"] = cleaned
    elif any(k in override for k in ("template", "region", "template_regions", "threshold", "action")):
        legacy = {k: override[k] for k in ("template", "region", "threshold", "action") if k in override}
        if "cooldown_ms" in override:
            legacy["cooldown_ms"] = override["cooldown_ms"]
        result["rules"] = [_merge_rule({**legacy, "name": "步骤1"})]
    result.pop("active_variant", None)
    result.pop("variants", None)
    return result


def normalize_profile(override) -> dict:
    result = _normalize_profile_core(override)
    if not isinstance(override, dict):
        result["active_variant"] = DEFAULT_VARIANT_NAME
        result["variants"] = {DEFAULT_VARIANT_NAME: _normalize_profile_core(result)}
        return result
    variants = {}
    raw = override.get("variants")
    if isinstance(raw, dict):
        for key, value in raw.items():
            name = str(key).strip()
            if valid_variant_name(name) and isinstance(value, dict) and name not in variants:
                variants[name] = _normalize_profile_core(value)
    result["variants"] = variants
    active = str(override.get("active_variant", "") or "").strip()
    if active not in variants:
        # 每个脚本至少有一个有名字的真实方案；旧版无名顶层参数升级为「默认方案」
        name = DEFAULT_VARIANT_NAME
        idx = 2
        while name in variants:
            name = f"{DEFAULT_VARIANT_NAME}{idx}"
            idx += 1
        variants = {name: _normalize_profile_core(result), **variants}
        result["variants"] = variants
        active = name
    result["active_variant"] = active
    return result


def effective_profile(cfg: dict) -> dict:
    """返回副本当前生效方案的核心参数；识别图共用副本模板目录"""
    norm = normalize_profile(cfg)
    active = norm.get("active_variant", "")
    source = norm["variants"][active] if active in norm["variants"] else norm
    return {
        "interval_ms": source["interval_ms"],
        "loop_enabled": source["loop_enabled"],
        "loop_count": source["loop_count"],
        "global_detect": source["global_detect"],
        "rules": copy.deepcopy(source["rules"]),
    }


# --- 跨脚本调用（run_profile）目标解析与引用维护 ---
def _variant_buckets(cfg: dict) -> list[tuple[str, dict]]:
    """返回 [(方案名, 参数字典)]；顶层与某方案镜像时跳过顶层，避免重复统计引用"""
    if not isinstance(cfg, dict):
        return []
    variants = cfg.get("variants")
    pairs = [(str(n), v) for n, v in variants.items()
             if isinstance(n, str) and isinstance(v, dict)] if isinstance(variants, dict) else []
    if not pairs:
        return [("", cfg)]
    keys = ("interval_ms", "loop_enabled", "loop_count", "global_detect")
    try:
        top_sig = json.dumps({k: cfg.get(k) for k in keys} | {"rules": cfg.get("rules", [])},
                             ensure_ascii=False, sort_keys=True)
        for _name, v in pairs:
            sig = json.dumps({k: v.get(k) for k in keys} | {"rules": v.get("rules", [])},
                             ensure_ascii=False, sort_keys=True)
            if sig == top_sig:
                active = cfg.get("active_variant", "")
                return [("" if n == active else n, v) for n, v in pairs]
    except (TypeError, ValueError):
        pass
    return [("", cfg)] + pairs


def iter_mutable_rules(profiles: dict):
    """原地遍历所有副本（含各参数方案）中的规则 dict，用于同步维护跨脚本引用"""
    if not isinstance(profiles, dict):
        return
    for cfg in profiles.values():
        for _vname, bucket in _variant_buckets(cfg):
            rules = bucket.get("rules")
            if isinstance(rules, list):
                for rule in rules:
                    if isinstance(rule, dict):
                        yield rule


def resolve_sub_profile(profiles: dict, name: str, variant: str = ""):
    """解析跨脚本调用目标，返回 (生效核心参数, 实际方案名, 错误信息)"""
    name = str(name or "").strip()
    if not name or name not in profiles:
        return None, "", f"目标副本「{name or '未设置'}」不存在"
    norm = normalize_profile(profiles[name])
    variant = str(variant or "").strip()
    if variant:
        if variant not in norm["variants"]:
            return None, "", f"目标副本「{name}」中不存在参数方案「{variant}」"
        chosen = variant
    else:
        chosen = norm.get("active_variant", "")
    return effective_profile({**norm, "active_variant": chosen}), chosen, ""


def update_run_profile_refs(profiles: dict, *, rename_profile=None, remove_profile=None,
                            rename_variant=None, remove_variant=None) -> int:
    """副本/方案改名或删除时同步维护所有 run_profile 动作引用，返回受影响动作数"""
    changed = 0
    for rule in iter_mutable_rules(profiles):
        action = rule.get("action")
        if not isinstance(action, dict) or action.get("type") != "run_profile":
            continue
        if rename_profile and action.get("run_profile") == rename_profile[0]:
            action["run_profile"] = rename_profile[1]
            changed += 1
        if remove_profile and action.get("run_profile") == remove_profile:
            action["run_profile"] = ""
            changed += 1
        if rename_variant and action.get("run_profile") == rename_variant[0] \
                and action.get("run_variant") == rename_variant[1]:
            action["run_variant"] = rename_variant[2]
            changed += 1
        if remove_variant and action.get("run_profile") == remove_variant[0] \
                and action.get("run_variant") == remove_variant[1]:
            action["run_variant"] = ""
            changed += 1
    # 顶层是当前生效方案的镜像，同步回去确保界面/旧读取路径看到同样的引用更新
    for cfg in (profiles or {}).values():
        if not isinstance(cfg, dict):
            continue
        variants = cfg.get("variants")
        active = cfg.get("active_variant", "")
        if isinstance(variants, dict) and active in variants:
            core = copy.deepcopy(variants[active])
            cfg.update(core)
            cfg["variants"] = variants
            cfg["active_variant"] = active
    return changed


def find_run_profile_refs(profiles: dict, profile_name: str = "", variant_name: str = "") -> list[str]:
    """查找引用指定副本/方案的调用方描述，供删除前提示"""
    refs = []
    if not isinstance(profiles, dict):
        return refs
    for pname, cfg in profiles.items():
        if not isinstance(cfg, dict):
            continue
        for vname, bucket in _variant_buckets(cfg):
            rules = bucket.get("rules")
            if not isinstance(rules, list):
                continue
            for rule in rules:
                if not isinstance(rule, dict):
                    continue
                action = rule.get("action")
                if not isinstance(action, dict) or action.get("type") != "run_profile":
                    continue
                if profile_name and action.get("run_profile") != profile_name:
                    continue
                if variant_name and action.get("run_variant") != variant_name:
                    continue
                where = f"「{pname}{' / ' + vname if vname else ''}」"
                step = str(rule.get("name") or "未命名步骤")
                desc = f"{where}的步骤「{step}」"
                if desc not in refs:
                    refs.append(desc)
    return refs


def load_global() -> dict:
    cfg = dict(GLOBAL_DEFAULT)
    cfg.update({k: v for k, v in _read_json(app_dir() / "config.json").items() if k in GLOBAL_DEFAULT})
    cfg.update({k: v for k, v in _read_json(user_config_path()).items() if k in GLOBAL_DEFAULT})
    return cfg


def save_global(cfg: dict) -> None:
    _write_json_safe(user_config_path(), {k: cfg.get(k, v) for k, v in GLOBAL_DEFAULT.items()})


def load_wallpaper() -> dict:
    cfg = dict(WALLPAPER_DEFAULT)
    builtin = app_dir() / "wallpaper.json"
    if builtin.is_file():
        cfg.update({k: v for k, v in _read_json(builtin).items() if k in WALLPAPER_DEFAULT})
    cfg.update({k: v for k, v in _read_json(user_wallpaper_path()).items() if k in WALLPAPER_DEFAULT})
    return cfg


def save_wallpaper(cfg: dict) -> None:
    _write_json_safe(user_wallpaper_path(), {k: cfg.get(k, v) for k, v in WALLPAPER_DEFAULT.items()})


def sanitize_fixed_wallpaper(cfg: dict | None = None) -> tuple[dict, bool]:
    """固定单图指向的文件已失效时清空该字段并整份落盘，返回 (配置, 是否清理)。

    必须整份保存：save_wallpaper 按 WALLPAPER_DEFAULT 白名单重写，只传单键会重置其他设置。
    """
    cleaned = dict(cfg if cfg is not None else load_wallpaper())
    fixed = str(cleaned.get("local_wallpaper", "")).strip()
    if fixed and not is_wallpaper_image(fixed):
        cleaned["local_wallpaper"] = ""
        save_wallpaper(cleaned)
        return cleaned, True
    return cleaned, False


def is_wallpaper_image(path) -> bool:
    p = Path(path)
    return p.is_file() and p.suffix.lower() in WALLPAPER_EXTS


def wallpaper_dir(settings: dict | None = None) -> Path:
    """有效壁纸目录：用户自定义目录优先，否则 %APPDATA%\\ShiYang\\wallpapers。"""
    cfg = settings if settings is not None else load_wallpaper()
    custom = str(cfg.get("wallpaper_dir", "")).strip()
    folder = Path(custom) if custom else user_dir() / "wallpapers"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        folder = user_dir() / "wallpapers"
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def list_wallpapers(settings: dict | None = None) -> list[Path]:
    folder = wallpaper_dir(settings)
    try:
        return sorted((p for p in folder.iterdir() if is_wallpaper_image(p)),
                      key=lambda x: x.name.lower())
    except OSError:
        return []


def ensure_default_wallpapers(settings: dict | None = None) -> Path:
    """确保用户壁纸目录可用，并把旧版固定壁纸无损收进目录以启用随机显示。"""
    cfg = dict(settings if settings is not None else load_wallpaper())
    folder = wallpaper_dir(cfg)
    legacy = ("wallpaper_mode" in cfg) or ("wallpaper_api" in cfg)
    old = str(cfg.get("local_wallpaper", "")).strip()
    if legacy and old and is_wallpaper_image(old):
        target = folder / Path(old).name
        if not target.exists():
            try:
                shutil.copy2(old, target)
            except OSError:
                pass
        cfg["local_wallpaper"] = ""
        save_wallpaper(cfg)
    if not list_wallpapers(cfg):
        fallback = Path(__file__).resolve().parent.parent / "assets" / "wallpapers" / "default.jpg"
        sources = (
            resource_dir() / "wallpapers" / "default.jpg",
            app_dir() / "assets" / "wallpapers" / "default.jpg",
            fallback,
        )
        for src in sources:
            if src.is_file():
                try:
                    shutil.copy2(src, folder / "default.jpg")
                except OSError:
                    pass
                break
    return folder


def load_profiles() -> dict:
    """加载全部副本配置：首次使用为空（不预置任何脚本），此后严格以用户配置为准"""
    user_data = _read_json(user_profiles_path())
    saved = user_data.get("profiles") if isinstance(user_data, dict) else None
    if isinstance(saved, dict):
        return {
            str(name): normalize_profile(cfg)
            for name, cfg in saved.items()
            if isinstance(cfg, dict) and str(name).strip()
        }

    # 首次运行：读取程序自带的 profiles.json（首启默认是空，不预置任何脚本）
    builtin = _read_json(app_dir() / "profiles.json")
    entries = builtin.get("profiles", {}) if isinstance(builtin, dict) else {}
    if isinstance(entries, dict):
        profiles = {
            str(name): normalize_profile(cfg)
            for name, cfg in entries.items()
            if isinstance(cfg, dict) and str(name).strip()
        }
    else:
        profiles = {}

    if not user_profiles_path().exists():
        old = _read_json(user_config_path())
        legacy_keys = ("region", "template", "threshold", "interval_ms", "action")
        first = next(iter(profiles), None)
        if any(k in old for k in legacy_keys) and first is not None:
            merged = {k: old[k] for k in legacy_keys if k in old}
            existing = profiles[first]
            merged["rules"] = [_merge_rule({**existing["rules"][0], **{
                k: v for k, v in merged.items() if k != "interval_ms"
            }})]
            profiles[first] = normalize_profile(merged)

    return profiles


def ensure_user_profiles_initialized() -> bool:
    """首次启动把随包默认（空态）落盘为用户 profiles.json，此后完全以用户文件为准。

    这样后续版本调整随包默认值时，不会改变已首次启动过的用户看到的内容。
    """
    if user_profiles_path().exists():
        return False
    _write_json_safe(user_profiles_path(), {"profiles": load_profiles(), "nav": load_nav()})
    return True


def save_profiles(profiles: dict) -> None:
    with _WRITE_LOCK:
        data = _read_json(user_profiles_path())
        data["profiles"] = profiles
        if not isinstance(data.get("nav"), dict):
            data["nav"] = load_nav()
        _write_json_safe(user_profiles_path(), data)


def save_profiles_merged(updates: dict, *, deletes=()) -> dict:
    """按脚本增量合并写盘：先读磁盘最新配置，只覆盖本次传入的脚本，返回合并后的全量配置。

    避免某个页面/实例的陈旧内存字典把其他脚本的新修改整份覆盖回去。
    """
    with _WRITE_LOCK:
        current = load_profiles()  # 与首次启动默认/损坏恢复保持同一语义
        merged = copy.deepcopy(current)
        for key in deletes:
            merged.pop(str(key), None)
        for name, cfg in updates.items():
            merged[name] = copy.deepcopy(cfg)
        save_profiles(merged)
        ctx = current_backup_context()
        label = (ctx or {}).get("label", "")
        for name, cfg in updates.items():
            try:
                save_script_version(name, merged[name], label=label)
            except OSError:
                pass
        return merged


def _clean_names(value) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        name = str(item).strip()
        if name and name not in result and name not in SYSTEM_NAMES:
            result.append(name)
    return result


def _nav_from_dict(nav: dict) -> tuple[list[str], dict[str, list[str]], dict[str, bool]]:
    """把存储的 nav 结构解析为 (groups, children, expanded)。

    - 新格式：直接由 groups / children / expanded 还原，允许 0 个分组（首启空态）；
    - 旧格式（无 groups 字段，只有 daily/top/daily_expanded）：把 daily 还原为
      「日常」分组下的脚本、top 作为其余分组，仅在读取旧数据时生效。
    """
    if not isinstance(nav, dict):
        return [], {}, {}
    if isinstance(nav.get("groups"), list):
        groups = _clean_names(nav["groups"])
        children: dict[str, list[str]] = {g: [] for g in groups}
        raw_children = nav.get("children")
        if isinstance(raw_children, dict):
            for key, items in raw_children.items():
                group = str(key).strip()
                if group in children and isinstance(items, list):
                    children[group] = _clean_names(items)
        expanded: dict[str, bool] = {g: False for g in groups}
        raw_expanded = nav.get("expanded")
        if isinstance(raw_expanded, dict):
            for key, state in raw_expanded.items():
                group = str(key).strip()
                if group in expanded:
                    expanded[group] = bool(state)
        return groups, children, expanded

    if not any(k in nav for k in ("daily", "top", "children", "daily_expanded", "expanded")):
        return [], {}, {}

    # 旧格式：daily 对应「日常」分组，top 为其余顶层分组
    top = [g for g in _clean_names(nav.get("top", [])) if g != BUILTIN_GROUP]
    groups = [BUILTIN_GROUP] + top
    children = {g: [] for g in groups}
    raw_children = nav.get("children")
    if isinstance(raw_children, dict):
        for key, items in raw_children.items():
            group = str(key).strip()
            if not group or group in SYSTEM_NAMES or not isinstance(items, list):
                continue
            if group not in children:
                groups.append(group)
                children[group] = []
            children[group] = _clean_names(items)
    if isinstance(nav.get("daily"), list):
        children[BUILTIN_GROUP] = _clean_names(nav["daily"])
    expanded = {g: False for g in groups}
    if isinstance(nav.get("expanded"), dict):
        for key, state in nav["expanded"].items():
            group = str(key).strip()
            if group in expanded:
                expanded[group] = bool(state)
    else:
        expanded[BUILTIN_GROUP] = bool(nav.get("daily_expanded", False))
    return groups, children, expanded


def _nav_legacy_mirror(groups: list[str], children: dict[str, list[str]],
                       expanded: dict[str, bool]) -> dict:
    """旧版兼容镜像字段：仅反映「日常」分组现状，不再反向约束导航结构"""
    return {
        "daily": list(children.get(BUILTIN_GROUP, [])),
        "top": [g for g in groups if g != BUILTIN_GROUP],
        "daily_expanded": bool(expanded.get(BUILTIN_GROUP, False)),
    }


def load_nav() -> dict:
    """侧栏导航：纯分组容器 + 各分组下的脚本子项；无配置时为空导航，兼容旧 daily/top 格式"""
    groups: list[str] | None = None
    children: dict[str, list[str]] = {}
    expanded: dict[str, bool] = {}
    for path in (app_dir() / "profiles.json", user_profiles_path()):
        saved = _read_json(path).get("nav")
        if not isinstance(saved, dict):
            continue
        groups, children, expanded = _nav_from_dict(saved)
    if groups is None:
        groups, children, expanded = [], {}, {}
    children = {g: list(children.get(g, [])) for g in groups}
    expanded = {g: bool(expanded.get(g, False)) for g in groups}
    return {
        "groups": list(groups),
        "children": children,
        "expanded": expanded,
        **_nav_legacy_mirror(groups, children, expanded),
    }


def save_nav(nav: dict) -> None:
    if isinstance(nav.get("groups"), list):
        groups = _clean_names(nav["groups"])
        raw_children = nav.get("children") if isinstance(nav.get("children"), dict) else {}
        children = {g: _clean_names(raw_children.get(g, [])) for g in groups}
        raw_expanded = nav.get("expanded") if isinstance(nav.get("expanded"), dict) else {}
        expanded = {g: bool(raw_expanded.get(g, False)) for g in groups}
    else:
        groups, children, expanded = _nav_from_dict(nav)
    mirror = _nav_legacy_mirror(groups, children, expanded)
    nav["groups"] = groups
    nav["children"] = children
    nav["expanded"] = expanded
    nav.update(mirror)
    with _WRITE_LOCK:
        data = _read_json(user_profiles_path())
        data["nav"] = {
            "groups": groups,
            "children": children,
            "expanded": expanded,
            **mirror,
        }
        if not isinstance(data.get("profiles"), dict):
            data["profiles"] = load_profiles()
        _write_json_safe(user_profiles_path(), data)


# --- 分组容器 / 脚本子项导航辅助 ---
def nav_groups(nav: dict) -> list[str]:
    """所有分组（纯容器，均可改名/删除；允许为空）"""
    if isinstance(nav.get("groups"), list):
        return _clean_names(nav["groups"])
    if any(k in nav for k in ("daily", "top", "children", "daily_expanded", "expanded")):
        return _nav_from_dict(nav)[0]
    return []


def nav_top_groups(nav: dict) -> list[str]:
    """兼容旧名，等同 nav_groups"""
    return nav_groups(nav)


def nav_children(nav: dict, group: str) -> list[str]:
    """返回指定分组下的脚本列表副本"""
    return list(nav.get("children", {}).get(group, []))


def nav_owner(nav: dict, name: str, prefer_child: bool = False) -> tuple[str, str]:
    """返回 (kind, group)：group=分组本身；child=分组下的脚本；''=不在导航中

    分组与子脚本同名时，按脚本名查询归属须传 prefer_child=True，
    否则「<分组>/<同名脚本>」会被误判成分组，识别图落到 _未分组。
    """
    groups = nav_groups(nav)
    if prefer_child:
        for group in groups:
            if name in nav.get("children", {}).get(group, []):
                return ("child", group)
    if name in groups:
        return ("group", name)
    for group in groups:
        if name in nav.get("children", {}).get(group, []):
            return ("child", group)
    return ("", "")


def nav_all_listed(nav: dict) -> list[str]:
    """侧栏中显示全部脚本名（去重保序，不含分组名）"""
    result = []
    for group in nav_groups(nav):
        for name in nav.get("children", {}).get(group, []):
            if name not in result:
                result.append(name)
    return result


def parse_nav_target(nav: dict, target) -> tuple[str, str]:
    """把界面位置值统一解析为 ('child', 分组名)；没有任何分组时返回 ('', '')"""
    groups = nav_groups(nav)
    fallback = BUILTIN_GROUP if BUILTIN_GROUP in groups else (groups[0] if groups else "")
    if isinstance(target, (tuple, list)) and len(target) >= 2:
        group = str(target[1]).strip() if str(target[0]) == "child" else str(target[0]).strip()
        if group in groups:
            return ("child", group)
    if isinstance(target, str):
        group = target[6:].strip() if target.startswith("child:") else target.strip()
        if group in groups:
            return ("child", group)
        if group in ("daily", ""):
            return ("child", fallback)
    return ("child", fallback)


def nav_remove(nav: dict, name: str, prefer_child: bool = False) -> tuple[str, str]:
    """从导航移除脚本或分组；移除分组时同步清理其 children / expanded"""
    kind, group = nav_owner(nav, name, prefer_child=prefer_child)
    if kind == "group":
        nav["groups"] = [g for g in nav_groups(nav) if g != name]
        nav.get("children", {}).pop(name, None)
        nav.get("expanded", {}).pop(name, None)
    elif kind == "child":
        items = nav.get("children", {}).get(group, [])
        if name in items:
            items.remove(name)
    return (kind, group)


def nav_place(nav: dict, name: str, target) -> tuple[str, str]:
    """把脚本放入指定分组（先移除旧归属）并自动展开该分组；没有分组时抛 ValueError"""
    _kind, group = parse_nav_target(nav, target)
    if not group:
        raise ValueError("还没有任何分组，请先新增一个分组再放置脚本")
    nav_remove(nav, name, prefer_child=True)
    nav.setdefault("children", {}).setdefault(group, []).append(name)
    nav.setdefault("expanded", {})[group] = True
    return ("child", group)


def valid_group_name(name: str) -> bool:
    """分组名同样用作识别图目录名，不能与系统页或保留目录同名"""
    return (valid_profile_name(name)
            and str(name).strip() not in SYSTEM_NAMES
            and str(name).strip() not in RESERVED_DIR_NAMES)


def nav_add_group(nav: dict, name: str) -> bool:
    name = str(name or "").strip()
    if not valid_group_name(name):
        raise ValueError("分组名不能为空、不能超过 40 字，且不能包含 \\ / : * ? \" < > | 等字符")
    groups = nav_groups(nav)
    if any(g.lower() == name.lower() for g in groups):
        raise ValueError(f"分组「{name}」已存在")
    groups.append(name)
    nav["groups"] = groups
    nav.setdefault("children", {}).setdefault(name, [])
    nav.setdefault("expanded", {})[name] = True
    return True


def nav_rename_group(nav: dict, old: str, new: str) -> bool:
    old, new = str(old or "").strip(), str(new or "").strip()
    if not valid_group_name(new):
        raise ValueError("分组名不合法")
    groups = nav_groups(nav)
    if old not in groups:
        raise ValueError(f"分组「{old}」不存在")
    if any(g.lower() == new.lower() for g in groups if g != old):
        raise ValueError(f"分组「{new}」已存在")
    nav["groups"] = [new if g == old else g for g in groups]
    children = nav.setdefault("children", {})
    children[new] = children.pop(old, [])
    expanded = nav.setdefault("expanded", {})
    expanded[new] = expanded.pop(old, False)
    return True


def nav_remove_group(nav: dict, name: str) -> bool:
    groups = nav_groups(nav)
    if name not in groups:
        raise ValueError(f"分组「{name}」不存在")
    children = list(nav_children(nav, name))
    if children:
        raise ValueError(
            f"分组「{name}」下还有 {len(children)} 个脚本，不能直接删除："
            + "、".join(children)
            + "\n请先移出或删除这些脚本。"
        )
    nav_remove(nav, name)
    return True


def nav_move_group_to(nav: dict, name: str, target: str, before: bool = True) -> bool:
    """拖拽排序：把分组 name 移动到 target 分组之前或之后"""
    groups = nav_groups(nav)
    if name not in groups or target not in groups or name == target:
        return False
    groups.remove(name)
    idx = groups.index(target) + (0 if before else 1)
    groups.insert(idx, name)
    nav["groups"] = groups
    return True


def nav_move_child_to(nav: dict, name: str, target_group: str,
                      target_name: str = "", before: bool = True) -> bool:
    """拖拽排序：把脚本 name 移动到目标分组中 target_name 之前/之后（空则追加末尾）"""
    if target_group not in nav_groups(nav) or name == target_name:
        return False
    kind, old_group = nav_owner(nav, name, prefer_child=True)
    if kind != "child":
        return False
    items = nav.get("children", {}).get(old_group, [])
    if name in items:
        items.remove(name)
    target_items = nav.setdefault("children", {}).setdefault(target_group, [])
    if target_name and target_name in target_items:
        idx = target_items.index(target_name) + (0 if before else 1)
    else:
        idx = len(target_items)
    target_items.insert(idx, name)
    nav.setdefault("expanded", {})[target_group] = True
    return True


def nav_move_group(nav: dict, name: str, delta: int) -> bool:
    groups = nav_groups(nav)
    if name not in groups:
        return False
    idx = groups.index(name)
    target = idx + delta
    if not (0 <= target < len(groups)):
        return False
    groups[idx], groups[target] = groups[target], groups[idx]
    nav["groups"] = groups
    return True


# --- 副本继承/复制、改名与脚本管理 ---
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
INVALID_NAME_CHARS = set('\\/:*?"<>|')


def valid_profile_name(name: str) -> bool:
    """副本名同时用作侧栏标签与模板目录名，需避开 Windows 非法路径字符"""
    name = str(name or "").strip()
    return bool(name) and len(name) <= 40 and not any(c in INVALID_NAME_CHARS for c in name)


def clone_profile(src: str, dst: str, group: str = None) -> tuple[dict, int]:
    """基于源副本继承/复制：深拷贝全部步骤参数与识别图，之后两副本互不影响"""
    if not valid_profile_name(dst):
        raise ValueError("脚本名不能为空、不能超过 40 字，且不能包含 \\ / : * ? \" < > |")
    if src == dst:
        raise ValueError("新脚本名不能与源脚本相同")
    profiles = load_profiles()
    if src not in profiles:
        raise ValueError(f"源脚本「{src}」不存在")
    if dst in profiles:
        raise ValueError(f"脚本「{dst}」已存在")
    cfg = normalize_profile(json.loads(json.dumps(profiles[src], ensure_ascii=False)))
    target_group = group if group else template_group_for(dst)
    dst_dir = profile_template_dir(dst, group=target_group)
    seen = set()
    copied = 0
    seen_dirs = set()
    for src_dir in [profile_template_dir(src)] + _all_profile_template_dirs(src):
        try:
            dir_key = src_dir.resolve()
        except OSError:
            continue
        if dir_key in seen_dirs:
            continue
        seen_dirs.add(dir_key)
        for item in _iter_template_images(src_dir):
            if item.name in seen:
                continue
            seen.add(item.name)
            shutil.copy2(item, dst_dir / item.name)
            copied += 1
    profiles[dst] = cfg
    save_profiles(profiles)
    return cfg, copied


def _all_profile_template_dirs(name: str) -> list[Path]:
    """列出脚本名在模板根下所有可能出现的历史/当前目录（根层与分组/未分组层）"""
    base = templates_root().resolve()
    if not base.is_dir() or not name:
        return []
    folders = []
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        if d.name == name:
            folders.append(d)
        for sub in sorted(d.iterdir()):
            if sub.is_dir() and sub.name == name:
                folders.append(sub)
    return folders


def profile_template_image_count(name: str) -> int:
    """返回指定脚本（当前两级目录与所有历史目录合计）的识别图数量"""
    if not valid_profile_name(name) or name == GLOBAL_TEMPLATE_DIR:
        return 0
    names = set()
    for folder in [profile_template_dir(name)] + _all_profile_template_dirs(name):
        names.update(p.name for p in _iter_template_images(folder))
    return len(names)


def delete_profile(name: str, remove_templates: bool = True) -> tuple[bool, int]:
    """彻底删除脚本配置；可选一并删除其专属识别图目录。返回 (是否删除成功, 删除图片数)"""
    name = str(name or "").strip()
    if not valid_profile_name(name) or name in (".", "..", GLOBAL_TEMPLATE_DIR):
        return False, 0
    profiles = load_profiles()
    if name not in profiles:
        return False, 0
    removed = profile_template_image_count(name) if remove_templates else 0
    save_profiles_merged({}, deletes=(name,))
    if remove_templates:
        nav = load_nav()
        if name not in nav_groups(nav):
            folders = {profile_template_dir(name, nav=nav).resolve()}
            folders.update(_all_profile_template_dirs(name))
            archive = backup_dir() / "deleted_templates" / (
                f"{name}_{datetime.now():%Y%m%d-%H%M%S-%f}"
            )
            base = templates_root().resolve()
            for folder in folders:
                try:
                    if not folder.is_dir():
                        continue
                    try:
                        rel = folder.relative_to(base)
                    except ValueError:
                        rel = Path(folder.name)
                    for item in _iter_template_images(folder):
                        dest = archive / rel / item.name
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, dest)
                except OSError:
                    pass
            from . import template_meta
            for folder in folders:
                try:
                    if folder.is_dir():
                        shutil.rmtree(folder)
                    template_meta.remove_prefix(folder)
                except OSError:
                    pass
    return True, removed


def migrate_legacy_top_scripts(once: bool = False) -> list[tuple[str, str, int]]:
    """旧版「与分组同名的脚本」一次性转成该分组下的主脚本子项。

    同步迁移识别图目录与所有 run_profile 引用；无实际步骤与识别图时仅移除同名脚本配置。
    返回 [(旧名, 新名, 迁移图片数), ...]，天然幂等。
    once=True 由应用启动调用并写永久标记，避免旧主脚本在配置重置后复活。
    """
    if once and migration_done("legacy_top_scripts"):
        return []
    profiles = load_profiles()
    nav = load_nav()
    all_scripts = set(nav_all_listed(nav))
    migrated = []
    refs_changed = 0
    base = (app_dir() / "assets" / "templates").resolve()
    for group in nav_groups(nav):
        if group == BUILTIN_GROUP or group not in profiles:
            continue
        cfg = profiles.pop(group)
        src_dir = (base / group).resolve()
        src_imgs = [
            p for p in sorted(src_dir.iterdir())
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        ] if src_dir.parent == base and src_dir.is_dir() else []
        rules = cfg.get("rules", [])
        variants = cfg.get("variants", {})
        has_rules = any(
            r.get("templates") or (r.get("action", {}).get("type") not in ("", "none"))
            for r in rules if isinstance(r, dict)
        )
        if not has_rules and not variants and not src_imgs:
            continue  # 空壳分组，不留占位脚本
        new_name = f"{group}（主脚本）"
        idx = 2
        used = {k.lower() for k in profiles} | {s.lower() for s in all_scripts}
        while new_name.lower() in used:
            new_name = f"{group}（主脚本{idx}）"
            idx += 1
        profiles[new_name] = cfg
        all_scripts.add(new_name)
        dst_dir = (base / group / new_name).resolve()
        copied = 0
        if src_dir.parent == base and dst_dir.parent.parent == base and src_dir.is_dir():
            try:
                dst_dir.mkdir(parents=True, exist_ok=True)
                for img in src_imgs:
                    shutil.copy2(img, dst_dir / img.name)
                    copied += 1
                if copied == len(src_imgs):
                    for img in src_imgs:
                        img.unlink(missing_ok=True)
                    if not any(src_dir.iterdir()):
                        src_dir.rmdir()
            except OSError:
                pass  # 复制失败保留旧目录，识别图不丢
        children = nav.setdefault("children", {}).setdefault(group, [])
        children.insert(0, new_name)
        refs_changed += update_run_profile_refs(profiles, rename_profile=(group, new_name))
        migrated.append((group, new_name, copied))
    if migrated:
        save_profiles(profiles)
        save_nav(nav)
    if once:
        mark_migration_done("legacy_top_scripts")
    return migrated


def rename_profile(old: str, new: str) -> tuple[bool, str, int]:
    """脚本改名事务：配置键、导航归属、跨脚本引用与专属识别图目录同步，失败回滚。

    返回 (是否成功, 错误说明, 同步的跨脚本引用数)。
    """
    old, new = str(old or "").strip(), str(new or "").strip()
    if not valid_profile_name(old) or not valid_profile_name(new):
        return False, "脚本名不能为空、不能超过 40 字且不能含 Windows 非法字符", 0
    if old == new:
        return False, "新名称与原名称相同", 0
    if new.lower() in {s.lower() for s in SYSTEM_NAMES}:
        return False, f"「{new}」为系统保留名称", 0
    profiles = load_profiles()
    if old not in profiles:
        return False, f"脚本「{old}」不存在", 0
    if any(k.lower() == new.lower() for k in profiles):
        return False, f"脚本「{new}」已存在（名称不区分大小写）", 0
    nav = load_nav()
    if any(g.lower() == new.lower() for g in nav_groups(nav)):
        return False, f"「{new}」已作为分组名使用，请换一个名字", 0
    if new in RESERVED_DIR_NAMES:
        return False, f"「{new}」为系统保留目录名，请换一个名字", 0
    kind, owner = nav_owner(nav, old, prefer_child=True)
    group = owner if kind == "child" else UNGROUPED_GROUP
    base = templates_root().resolve()
    src_dir = (base / group / old).resolve()
    legacy_dir = (base / old).resolve()
    dst_dir = (base / group / new).resolve()
    if src_dir.parent != (base / group).resolve() or dst_dir.parent != (base / group).resolve():
        return False, "识别图目录路径异常", 0
    if dst_dir.exists():
        return False, f"目标识别图目录已存在：{dst_dir}", 0

    user_path = user_profiles_path()
    backup = user_path.read_bytes() if user_path.exists() else None
    copied = False
    try:
        sources = [d for d in (src_dir, legacy_dir) if d.is_dir()]
        if sources and any(_iter_template_images(d) for d in sources):
            dst_dir.mkdir(parents=True, exist_ok=True)
            for d in sources:
                for item in _iter_template_images(d):
                    if not (dst_dir / item.name).exists():
                        shutil.copy2(item, dst_dir / item.name)
            copied = True
        profiles = {
            (new if key == old else key): cfg for key, cfg in profiles.items()
        }
        changed = update_run_profile_refs(profiles, rename_profile=(old, new))
        for g, items in nav.get("children", {}).items():
            nav["children"][g] = [new if item == old else item for item in items]
        save_profiles(profiles)
        save_nav(nav)
    except OSError as exc:
        if copied and dst_dir.is_dir():
            shutil.rmtree(dst_dir, ignore_errors=True)
        if backup is not None:
            _atomic_write_bytes(user_path, backup)
        return False, f"改名失败并已回滚：{exc}", 0
    # 配置与导航全部落盘成功后才清理旧图目录，避免异常时源图丢失而无法回滚
    if copied:
        from . import template_meta
        for d in sources:
            template_meta.rename_prefix(d, dst_dir)
            shutil.rmtree(d, ignore_errors=True)
    return True, "", changed


# --- 拆分模块重导出（保持 config.* 公共 API 与测试补丁点不变） ---
from .config_templates import (  # noqa: E402
    legacy_templates_root, templates_root, template_group_for,
    legacy_profile_template_dir, profile_template_dir, _iter_template_images,
    _merge_template_images, _unique_image_dest, _baseline_rel_allowed,
    migrate_templates_to_user_dir, move_profile_template_dir, migrate_grouped_templates,
    collect_template_roles, collect_global_template_roles, collect_referenced_templates,
    _orphan_candidate_dirs, reconcile_orphan_templates, _template_image_usage,
    _template_usage_context, _scan_template_images, find_unused_template_images,
    find_action_only_templates, archive_template_image, _archived_image_origins,
    restore_archived_templates, cleanup_unused_templates, resolve_template,
)
from .config_bundle import (  # noqa: E402
    BUNDLE_FORMAT, BUNDLE_VERSION, _iter_bundle_images, _iter_bundle_template_images,
    _file_sha256, _bundle_nav_summary, export_config_bundle, _apply_bundle_nav,
    import_config_bundle,
)
