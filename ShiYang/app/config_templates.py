"""识别图目录布局、迁移、孤儿图整理与清理（由 config.py 拆分）。

所有对 config 顶层名称的访问都通过 ``config.`` 动态解析，保证测试或调用方替换
config.templates_root / config.archive_template_image 等属性时行为一致。
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

def legacy_templates_root() -> Path:
    """旧版可写识别图根目录（程序目录 assets/templates），仅用于兼容读取与一次性迁移"""
    return config.app_dir() / "assets" / "templates"


def templates_root() -> Path:
    """可写识别图根目录

    打包便携版放在 %APPDATA%/ShiYang/templates（与配置同生命周期，更新程序目录不丢图）；
    源码模式沿用项目 assets/templates，便于开发与回归隔离。
    """
    if getattr(sys, "frozen", False):
        folder = config.user_dir() / "templates"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return folder
    return config.app_dir() / "assets" / "templates"


def template_group_for(name: str, nav=None, group=None) -> str:
    """返回脚本识别图所在分组目录名；_global 返回空串（仍在 templates 根下）"""
    name = str(name or "").strip()
    if name == config.GLOBAL_TEMPLATE_DIR:
        return ""
    if group:
        return str(group).strip()
    nav = nav if nav is not None else config.load_nav()
    kind, owner = config.nav_owner(nav, name, prefer_child=True)
    return owner if kind == "child" else config.UNGROUPED_GROUP


def legacy_profile_template_dir(name: str) -> Path:
    """旧版平铺目录 assets/templates/<脚本名>/，仅供兼容读取与迁移"""
    return config.templates_root() / name


def profile_template_dir(name: str, nav=None, group=None) -> Path:
    """脚本专属识别图目录：assets/templates/<分组>/<脚本名>/；全局为 assets/templates/_global/"""
    grp = config.template_group_for(name, nav=nav, group=group)
    folder = (config.templates_root() / grp / name) if grp else (config.templates_root() / name)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


def _iter_template_images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    try:
        return sorted(
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in config.IMAGE_EXTS
        )
    except OSError:
        return []


def _merge_template_images(src_dirs: list[Path], dst_dir: Path) -> int:
    """把旧目录中的识别图并入目标目录；同名不同内容时另存为 *_旧N，绝不覆盖丢图"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst_resolved = dst_dir.resolve()
    moved = 0
    for src in src_dirs:
        if not src.is_dir() or src.resolve() == dst_resolved:
            continue
        for item in config._iter_template_images(src):
            target = dst_dir / item.name
            if target.exists():
                try:
                    same = target.read_bytes() == item.read_bytes()
                except OSError:
                    same = False
                if same:
                    item.unlink(missing_ok=True)
                    continue
                n = 1
                while True:
                    target = dst_dir / f"{item.stem}_旧{n}{item.suffix}"
                    if not target.exists():
                        break
                    n += 1
            shutil.move(str(item), str(target))
            moved += 1
        try:
            if not any(src.iterdir()):
                src.rmdir()
        except OSError:
            pass
    return moved


def _unique_image_dest(dest: Path, src: Path) -> Path | None:
    """为目标图片找不覆盖的安全落点；内容完全相同返回 None（源可安全移除）"""
    if not dest.exists():
        return dest
    try:
        if dest.read_bytes() == src.read_bytes():
            return None
    except OSError:
        pass
    n = 1
    while True:
        cand = dest.with_name(f"{dest.stem}_旧{n}{dest.suffix}")
        if not cand.exists():
            return cand
        n += 1


def _baseline_rel_allowed(rel: Path, profiles: dict, nav: dict) -> bool:
    """判断基线图片是否属于现存脚本或全局检测，避免已删脚本/测试残留目录被复活。"""
    parts = Path(rel).parts
    if not parts:
        return False
    if parts[0] == config.GLOBAL_TEMPLATE_DIR:
        return True
    listed = set(config.nav_all_listed(nav)) | set(profiles)
    groups = {g.lower() for g in config.nav_groups(nav)}
    if parts[0] == config.UNGROUPED_GROUP:
        return len(parts) >= 3 and parts[1] in listed
    if parts[0].lower() in groups:
        return len(parts) >= 3 and parts[1] in listed
    return len(parts) == 2 and parts[0] in listed


def migrate_templates_to_user_dir() -> list[str]:
    """把旧程序目录 assets/templates 的识别图无损并入用户目录（幂等，可反复调用）

    只迁移「现存脚本 / 全局检测」的基线图，已删脚本与测试残留不搬入用户目录；
    保留原有「分组/脚本」层级；同名不同内容另存 *_旧N，绝不覆盖丢图。
    返回本次迁移的相对路径列表。
    """
    if not getattr(sys, "frozen", False):
        return []  # 源码模式：程序目录即项目资源，不做搬迁
    legacy = config.legacy_templates_root()
    root = config.templates_root()
    try:
        if legacy.resolve() == root.resolve() or not legacy.is_dir():
            return []
    except OSError:
        return []
    profiles = config.load_profiles()
    nav = config.load_nav()
    has_global_rules = bool(config.load_global_detect().get("rules"))
    moved = []
    for item in sorted(legacy.rglob("*")):
        if not item.is_file() or item.suffix.lower() not in config.IMAGE_EXTS:
            continue
        try:
            rel = item.relative_to(legacy)
        except ValueError:
            continue
        if not config._baseline_rel_allowed(rel, profiles, nav):
            continue  # 已删脚本或测试残留基线：不迁入，也不删除基线原件
        if rel.parts[0] == config.GLOBAL_TEMPLATE_DIR and not has_global_rules:
            continue  # 全局检测没有任何规则时，不把内置全局基线图带进首启空态
        dest = config._unique_image_dest(root / rel, item)
        if dest is None:
            item.unlink(missing_ok=True)
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item), str(dest))
            moved.append(str(rel))
        except OSError:
            continue
    for folder in sorted([p for p in legacy.rglob("*") if p.is_dir()],
                         key=lambda p: len(p.parts), reverse=True):
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    return moved


def move_profile_template_dir(name: str, new_group: str, nav=None) -> int:
    """脚本变更分组（或分组改名/从侧栏移出）后，同步迁移其识别图目录"""
    name = str(name or "").strip()
    if not name or name == config.GLOBAL_TEMPLATE_DIR:
        return 0
    nav = nav if nav is not None else config.load_nav()
    target = config.profile_template_dir(name, nav=nav, group=new_group).resolve()
    base = config.templates_root().resolve()
    sources = []
    legacy = (base / name).resolve()
    if legacy.parent == base and legacy.is_dir():
        sources.append(legacy)
    try:
        for d in sorted(base.iterdir()):
            if not d.is_dir() or d.name == config.GLOBAL_TEMPLATE_DIR:
                continue
            cand = (d / name).resolve()
            if cand.parent == d.resolve() and cand.is_dir() and cand != target:
                sources.append(cand)
    except OSError:
        pass
    moved = config._merge_template_images(sources, target)
    if moved:
        from . import template_meta
        for src in sources:
            template_meta.rename_prefix(src, target)
    return moved


def migrate_grouped_templates(once: bool = False) -> list[tuple[str, str, int]]:
    """把旧平铺 assets/templates/<脚本名>/ 的识别图一次性迁入 <分组>/<脚本名>/（幂等）

    once=True 由应用启动调用，完成后写标记，不再重复扫描。
    """
    if once and config.migration_done("grouped_templates"):
        return []
    profiles = config.load_profiles()
    nav = config.load_nav()
    groups = {g.lower() for g in config.nav_groups(nav)}
    base = config.templates_root().resolve()
    if not base.is_dir():
        return []
    migrated = []
    ungrouped = (base / config.UNGROUPED_GROUP).resolve()
    for name in profiles:
        if name == config.GLOBAL_TEMPLATE_DIR or name.lower() in groups:
            continue
        target = config.profile_template_dir(name, nav=nav).resolve()
        sources = []
        legacy = (base / name).resolve()
        if legacy.parent == base and legacy.is_dir():
            sources.append(legacy)
        hidden = (ungrouped / name).resolve()
        if hidden.parent == ungrouped and hidden.is_dir():
            sources.append(hidden)
        sources = [s for s in sources if s != target]
        if not sources:
            continue
        moved = config._merge_template_images(sources, target)
        migrated.append((name, config.template_group_for(name, nav=nav), moved))
    # 根下既非分组、也非脚本的遗留目录（历史通用图/旧隐藏脚本）归入 _未分组/
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        if (d.name in (config.GLOBAL_TEMPLATE_DIR, config.UNGROUPED_GROUP)
                or d.name.lower() in groups or d.name in profiles):
            continue
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        if not entries:
            try:
                d.rmdir()
            except OSError:
                pass
            continue
        target = (base / config.UNGROUPED_GROUP / d.name).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            for item in entries:
                if item.is_file() and not (target / item.name).exists():
                    shutil.move(str(item), str(target / item.name))
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
        else:
            shutil.move(str(d), str(target))
    if once:
        config.mark_migration_done("grouped_templates")
    return migrated


def collect_template_roles(profiles: dict) -> dict[str, dict[str, set[str]]]:
    """返回 {脚本名: {"detect": 识别图名集合, "action": 动作目标图名集合}}。

    点击图片动作的目标图保存在 action["action_template"]，与识别图同目录，
    必须单独纳入引用统计，否则会被清理逻辑误判为未引用而删除。
    """
    result = {name: {"detect": set(), "action": set()} for name in profiles}
    for name, cfg in profiles.items():
        if not isinstance(cfg, dict):
            continue
        buckets = [cfg] + [v for v in (cfg.get("variants") or {}).values() if isinstance(v, dict)]
        for bucket in buckets:
            for rule in bucket.get("rules", []):
                if not isinstance(rule, dict):
                    continue
                for tpl in rule.get("templates", []):
                    if tpl:
                        result[name]["detect"].add(Path(str(tpl)).name)
                action = rule.get("action")
                if not isinstance(action, dict):
                    continue
                if action.get("template"):  # 旧单图字段，始终同步为首张识别图
                    result[name]["detect"].add(Path(str(action["template"])).name)
                if action.get("action_template"):
                    result[name]["action"].add(Path(str(action["action_template"])).name)
    return result


def collect_global_template_roles() -> dict[str, set[str]]:
    """全局检测专属目录 _global 中的识别图 / 动作目标图引用。"""
    roles = {"detect": set(), "action": set()}
    for rule in config.load_global_detect().get("rules", []):
        if not isinstance(rule, dict):
            continue
        for tpl in rule.get("templates", []):
            if tpl:
                roles["detect"].add(Path(str(tpl)).name)
        if rule.get("template"):
            roles["detect"].add(Path(str(rule["template"])).name)
        action = rule.get("action")
        if isinstance(action, dict) and action.get("action_template"):
            roles["action"].add(Path(str(action["action_template"])).name)
    return roles


def collect_referenced_templates(profiles: dict) -> dict[str, set[str]]:
    """返回 {脚本名: {该脚本所有方案引用的图片文件名}}（识别图 + 动作目标图）"""
    return {
        name: roles["detect"] | roles["action"]
        for name, roles in config.collect_template_roles(profiles).items()
    }


def _orphan_candidate_dirs(base: Path, nav: dict, profiles: dict) -> list[Path]:
    """找出可能属于历史脚本的识别图目录（_未分组/*、根下遗留、分组下的非现存脚本目录）"""
    groups = {g.lower() for g in config.nav_groups(nav)}
    candidates = []
    ungrouped = (base / config.UNGROUPED_GROUP).resolve()
    if ungrouped.is_dir():
        for d in sorted(ungrouped.iterdir()):
            if d.is_dir() and d.name not in (config.ORPHAN_TEMPLATE_DIR,):
                candidates.append(d.resolve())
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name in (config.GLOBAL_TEMPLATE_DIR, config.UNGROUPED_GROUP, config.ORPHAN_TEMPLATE_DIR):
            continue
        if d.name.lower() in groups:
            # 分组目录本身跳过，但其中已删除脚本的旧目录是候选
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and sub.name not in profiles and sub.name != config.ORPHAN_TEMPLATE_DIR:
                    candidates.append(sub.resolve())
        elif d.name in profiles:
            continue
        else:
            candidates.append(d.resolve())
    return candidates


def reconcile_orphan_templates() -> list[tuple[str, str, int]]:
    """把历史遗留识别图按规则引用归位到具体脚本；无引用的图保留原位不动

    只复制有明确归属的图片，不删除、不自动归档未引用图；同名目标图已存在时保留目标。
    返回 [(来源, 去向, 图片数), ...]。
    """
    profiles = config.load_profiles()
    nav = config.load_nav()
    refs = config.collect_referenced_templates(profiles)
    base = config.templates_root().resolve()
    if not base.is_dir():
        return []
    report = []
    for src in config._orphan_candidate_dirs(base, nav, profiles):
        if not src.is_dir() or src == base:
            continue
        images = config._iter_template_images(src)
        if not images:
            try:
                src.rmdir()
            except OSError:
                pass
            continue
        src_label = f"{src.parent.name}/{src.name}"
        if src.name in profiles:
            target = config.profile_template_dir(src.name, nav=nav).resolve()
            moved = config._merge_template_images([src], target)
            if moved:
                report.append((src_label, src.name, moved))
            try:
                if not any(src.iterdir()):
                    src.rmdir()
            except OSError:
                pass
            continue
        owners = {}
        for img in images:
            users = [n for n, names in refs.items() if img.name in names]
            if users:
                owners[img.name] = users
        if owners:
            moved_total = 0
            all_users = sorted({u for users in owners.values() for u in users})
            unresolved = False
            for profile_name in all_users:
                target = config.profile_template_dir(profile_name, nav=nav)
                target.mkdir(parents=True, exist_ok=True)
                for img in images:
                    if profile_name not in owners.get(img.name, []):
                        continue
                    dest = config._unique_image_dest(target / img.name, img)
                    if dest is None:
                        continue  # 内容完全相同，无需重复复制
                    try:
                        shutil.copy2(img, dest)
                        moved_total += 1
                    except OSError:
                        unresolved = True
            if not unresolved:
                for img in images:
                    if img.name in owners:
                        img.unlink(missing_ok=True)
            report.append((src_label, "、".join(all_users), moved_total))
        try:
            if not any(src.iterdir()):
                src.rmdir()
        except OSError:
            pass
    merged, index = [], {}
    for src, dst, cnt in report:
        if src in index:
            entry = merged[index[src]]
            entry[1] = f"{entry[1]}、{dst}" if entry[1] != dst else dst
            entry[2] += cnt
        else:
            index[src] = len(merged)
            merged.append([src, dst, cnt])
    return [tuple(item) for item in merged]


def _template_image_usage(path: Path, base: Path, roles: dict, groups: set[str],
                          all_used: set[str], all_action_only: set[str]) -> tuple[bool, bool]:
    """按图片所在目录归属判定 (是否被引用, 是否仅动作目标图)，与识别图管理面板口径一致。"""
    try:
        parts = path.relative_to(base).parts
    except ValueError:
        return True, False  # 目录外路径保守处理，不列入清理
    owner = None
    if parts[0] == config.GLOBAL_TEMPLATE_DIR:
        owner = config.GLOBAL_TEMPLATE_DIR
    elif len(parts) >= 3 and parts[0].lower() in groups and parts[1] in roles:
        owner = parts[1]
    elif len(parts) >= 3 and parts[0] == config.UNGROUPED_GROUP and parts[1] in roles:
        owner = parts[1]
    elif len(parts) >= 2 and parts[0] in roles:
        owner = parts[0]
    if owner is not None:
        role = roles[owner]
        used = role["detect"] | role["action"]
        action_only = role["action"] - role["detect"]
    else:
        used, action_only = all_used, all_action_only
    return path.name in used, path.name in action_only


def _template_usage_context() -> tuple[dict, set[str], set[str], set[str]]:
    profiles = config.load_profiles()
    nav = config.load_nav()
    roles = config.collect_template_roles(profiles)
    detect = set().union(*(r["detect"] for r in roles.values())) if roles else set()
    action = set().union(*(r["action"] for r in roles.values())) if roles else set()
    groles = config.collect_global_template_roles()
    roles[config.GLOBAL_TEMPLATE_DIR] = groles
    detect |= groles["detect"]
    action |= groles["action"]
    groups = {g.lower() for g in config.nav_groups(nav)}
    return roles, groups, detect | action, action - detect


def _scan_template_images(want_used: bool) -> list[Path]:
    roles, groups, all_used, all_action_only = config._template_usage_context()
    base = config.templates_root().resolve()
    if not base.is_dir():
        return []
    result = []
    for img in sorted(p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in config.IMAGE_EXTS):
        try:
            if img.relative_to(base).parts[0] == config.GLOBAL_TEMPLATE_DIR:
                continue  # 全局检测目录保留基线图，不参与未使用清理
        except ValueError:
            continue
        used, action_only = config._template_image_usage(img, base, roles, groups, all_used, all_action_only)
        if want_used and action_only:
            result.append(img)
        elif not want_used and not used:
            result.append(img)
    return sorted(result)


def find_unused_template_images() -> list[Path]:
    """列出未被所属脚本（或全局检测）引用的图片；动作目标图自动排除。"""
    return config._scan_template_images(False)


def find_action_only_templates() -> list[Path]:
    """列出仅作为所属脚本「点击图片」动作目标被引用的图片（默认不参与清理）。"""
    return config._scan_template_images(True)


def archive_template_image(path: Path) -> Path | None:
    """删除识别图前先归档到 backups/deleted_templates/，返回归档路径。"""
    path = Path(path)
    folder = config.backup_dir() / "deleted_templates"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = folder / f"{stamp}_{path.name}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        manifest = folder / f"{stamp}_清理清单.txt"
        with manifest.open("a", encoding="utf-8") as f:
            f.write(f"{path.name}\t{path}\n")
        return dest
    except OSError:
        return None


def _archived_image_origins(archive_root: Path) -> list[tuple[Path, Path]]:
    """扫描 deleted_templates，返回 [(归档图片, 原始相对 templates_root 路径)]"""
    result = []
    try:
        base = config.templates_root().resolve()
    except OSError:
        return result
    for path in sorted(archive_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in config.IMAGE_EXTS:
            continue
        try:
            parts = path.relative_to(archive_root).parts
        except ValueError:
            continue
        if len(parts) >= 2:
            result.append((path, Path(*parts[1:])))
            continue
        # 根目录单文件 <时间戳>_<图名>：从同名清理清单找回原始相对路径
        for manifest in archive_root.glob("*_清理清单.txt"):
            stamp = manifest.name[:-len("_清理清单.txt")]
            if not path.name.startswith(stamp + "_"):
                continue
            try:
                lines = manifest.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                seg = line.split("\t")
                if len(seg) >= 2 and Path(seg[0]).name == path.name:
                    try:
                        result.append((path, Path(seg[1]).resolve().relative_to(base)))
                    except (OSError, ValueError):
                        pass
    return result


def restore_archived_templates(backup_data: dict) -> int:
    """恢复 profiles 备份时，从归档补回备份中引用但当前缺失的识别图。

    只补回备份实际引用的图片，不还原未引用图；不覆盖当前已有图片。
    """
    profiles = backup_data.get("profiles")
    if not isinstance(profiles, dict):
        return 0
    archive_root = config.backup_dir() / "deleted_templates"
    if not archive_root.is_dir():
        return 0
    nav = backup_data.get("nav") if isinstance(backup_data.get("nav"), dict) else config.load_nav()
    roles = config.collect_template_roles(profiles)
    referenced = {n: r["detect"] | r["action"] for n, r in roles.items()}
    try:
        base = config.templates_root().resolve()
    except OSError:
        return 0
    target_dirs = {}
    exact_map = {}
    for name in profiles:
        try:
            d = config.profile_template_dir(name, nav=nav).resolve()
        except OSError:
            continue
        target_dirs[name] = d
        try:
            exact_map[str(d.relative_to(base)).replace("\\", "/")] = name
        except ValueError:
            pass
    for name in profiles:
        grp = config.template_group_for(name, nav=nav)
        for prefix in (Path(name), Path(config.UNGROUPED_GROUP) / name, Path(grp) / name):
            exact_map.setdefault(str(prefix).replace("\\", "/"), name)
    restored = 0
    for path, orig in config._archived_image_origins(archive_root):
        fname = path.name
        owner = exact_map.get(str(orig.parent).replace("\\", "/"))
        if owner is None or fname not in referenced.get(owner, set()):
            candidates = [n for n, names in referenced.items() if fname in names]
            owner = candidates[0] if len(candidates) == 1 else None
        if owner is None or owner not in target_dirs:
            continue
        dest = target_dirs[owner] / fname
        if dest.is_file():
            continue
        try:
            config._atomic_write_bytes(dest, path.read_bytes())
            restored += 1
        except OSError:
            continue
    return restored


def cleanup_unused_templates() -> int:
    """归档并删除所有未被任何脚本引用的识别图并清理空目录，返回成功删除张数。

    归档失败时保留原图，绝不无备份删除。
    """
    from . import template_meta
    images = config.find_unused_template_images()
    base = config.templates_root().resolve()
    removed = 0
    for img in images:
        if config.archive_template_image(img) is None:
            continue
        try:
            img.unlink()
            removed += 1
            template_meta.remove_template_size(img)
        except OSError:
            continue
    for folder in sorted([p for p in base.rglob("*") if p.is_dir()], key=lambda p: len(p.parts), reverse=True):
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    return removed


def resolve_template(name: str, profile: str = "") -> Path:
    """模板查找：绝对路径 -> 两级专属目录 -> 旧平铺目录 -> 分组/通用目录（兼容过渡）"""
    candidate = Path(name)
    if candidate.is_absolute() and candidate.is_file():
        return candidate
    grp = config.template_group_for(profile) if profile else ""
    folders = []
    if profile:
        if grp:
            folders += [
                config.templates_root() / grp / profile,
                config.resource_dir() / "templates" / grp / profile,
            ]
        folders += [
            config.legacy_profile_template_dir(profile),
            config.resource_dir() / "templates" / profile,
        ]
        if grp:
            folders += [config.templates_root() / grp, config.resource_dir() / "templates" / grp]
    folders += [
        config.templates_root() / config.UNGROUPED_GROUP,  # 旧版通用/未归属识别图兜底
        config.templates_root(),
        config.resource_dir() / "templates",
    ]
    for folder in folders:
        target = folder / candidate.name
        if target.is_file():
            return target
    hint = (f"assets/templates/{grp}/{profile}" if grp
            else (f"assets/templates/{profile}" if profile else "assets/templates"))
    raise FileNotFoundError(f"找不到模板图 '{name}'，请放到 {hint} 目录或通过界面截图/选择")

from . import config  # noqa: E402  （置于末尾，避免与 config.py 循环导入）
