"""配置包（zip）导出、导入与事务回滚（由 config.py 拆分）。

对 config 顶层名称统一经 ``config.`` 动态解析，保证 config.save_nav / config._atomic_write_bytes
等测试补丁点继续生效；config.py 在末尾重新导出本模块的全部公共入口。
"""
import hashlib
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

BUNDLE_FORMAT = "ShiYangConfig"
BUNDLE_VERSION = 1
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
INVALID_NAME_CHARS = set('\\/:*?"<>|')


def _iter_bundle_images(zf: zipfile.ZipFile, prefix: str):
    """安全遍历 zip 中的模板图片，返回 (归档路径, 文件名)"""
    for arc in zf.namelist():
        if not arc.startswith(prefix):
            continue
        rel = PurePosixPath(arc[len(prefix):])
        if not rel.name or rel.name != arc[len(prefix):]:
            continue  # 忽略子目录与目录条目
        if rel.suffix.lower() in IMAGE_EXTS:
            yield arc, rel.name


def _iter_bundle_template_images(zf: zipfile.ZipFile):
    """遍历配置包中的模板图片，返回 (归档路径, 分组名或空, 脚本名, 文件名)

    兼容旧平铺 templates/<脚本>/<图> 与两级 templates/<分组>/<脚本>/<图>。
    """
    for arc in zf.namelist():
        if not arc.startswith("templates/"):
            continue
        parts = arc.split("/")
        if len(parts) == 3 and parts[2] and parts[2].lower().endswith(tuple(IMAGE_EXTS)):
            yield arc, "", parts[1], parts[2]
        elif len(parts) == 4 and parts[3] and parts[3].lower().endswith(tuple(IMAGE_EXTS)):
            yield arc, parts[1], parts[2], parts[3]


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _bundle_nav_summary(nav: dict, names: list[str]) -> dict:
    """提取与本次导出脚本相关的导航归属（分组列表 + 分组内脚本顺序）

    以 template_group_for（首个归属分组）为准，保证包内 nav 与实际图片路径一致；
    脚本同时列在多个分组时只归入其真实归属组。
    """
    owner_of = {n: config.template_group_for(n, nav=nav) for n in names}
    groups = []
    for g in config.nav_groups(nav):
        if g in owner_of.values() and g not in groups:
            groups.append(g)
    for g in owner_of.values():
        if g and g != config.UNGROUPED_GROUP and g not in groups:
            groups.append(g)
    children = {}
    for g in groups:
        kids = [s for s in config.nav_children(nav, g) if owner_of.get(s) == g]
        for n in names:
            if owner_of[n] == g and n not in kids:
                kids.append(n)
        children[g] = kids
    return {"groups": groups, "children": children}


def export_config_bundle(dest: Path, profile_names=None, include_global: bool = True) -> dict:
    """导出 zip 配置包：脚本参数 + 导航归属 + 识别图 + 可选全局检测

    不含窗口绑定与壁纸等本机信息；同一脚本在新旧目录存在同名不同内容的识别图时，
    按哈希比对后以 _legacy 后缀一并保留，避免静默丢图。
    """
    dest = Path(dest)
    profiles = config.load_profiles()
    nav = config.load_nav()
    names = sorted(profiles) if profile_names is None else [n for n in profile_names if n in profiles]
    nav_snapshot = config._bundle_nav_summary(nav, names)
    manifest = {
        "format": config.BUNDLE_FORMAT,
        "version": config.BUNDLE_VERSION,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "profiles": names,
        "variants": {n: len(profiles[n].get("variants", {})) for n in names},
        "global_detect": bool(include_global),
        "nav": nav_snapshot,
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("profiles.json", json.dumps(
            {"profiles": {n: profiles[n] for n in names}}, ensure_ascii=False, indent=2
        ))
        for name in names:
            grp = config.template_group_for(name, nav=nav)
            primary = config.profile_template_dir(name, nav=nav, group=grp)
            legacy = config.legacy_profile_template_dir(name)
            images = {item.name: item for item in config._iter_template_images(primary)}
            primary_hashes = {fn: config._file_sha256(item) for fn, item in images.items()}
            for item in config._iter_template_images(legacy):
                fn = item.name
                if fn not in images:
                    images[fn] = item
                    continue
                if config._file_sha256(item) == primary_hashes.get(fn):
                    continue
                stem, ext = os.path.splitext(fn)
                alias = f"{stem}_legacy{ext}"
                i = 2
                while alias in images:
                    alias = f"{stem}_legacy{i}{ext}"
                    i += 1
                images[alias] = item
            arc_prefix = f"templates/{grp}/{name}" if grp else f"templates/{name}"
            for filename, item in sorted(images.items()):
                zf.write(item, f"{arc_prefix}/{filename}")
        if include_global:
            zf.writestr("global.json", json.dumps(config.load_global_detect(), ensure_ascii=False, indent=2))
            for item in config._iter_template_images(config.profile_template_dir(config.GLOBAL_TEMPLATE_DIR)):
                zf.write(item, f"templates/{config.GLOBAL_TEMPLATE_DIR}/{item.name}")
    return manifest


def _apply_bundle_nav(nav: dict, bundle_nav: dict, name_map: dict, valid_names: set) -> None:
    """按配置包内的分组结构恢复导航；已有脚本保持本机归属，不抢位置。"""
    groups = config._clean_names(bundle_nav.get("groups", []))
    children = bundle_nav.get("children") if isinstance(bundle_nav.get("children"), dict) else {}
    known = {g.lower() for g in config.nav_groups(nav)}
    for group in groups:
        if not config.valid_group_name(group):
            continue
        if group.lower() not in known:
            try:
                config.nav_add_group(nav, group)
                known.add(group.lower())
            except ValueError:
                pass
        if group not in config.nav_groups(nav):
            continue
        for orig in config._clean_names(children.get(group, [])):
            target = name_map.get(orig, orig)
            if target not in valid_names:
                continue
            kind, _owner = config.nav_owner(nav, target, prefer_child=True)
            if not kind:
                config.nav_place(nav, target, group)


def import_config_bundle(src: Path, import_global: bool = True,
                         rename_conflicts: bool = False,
                         restore_nav: bool = True) -> dict:
    """合并导入 zip 配置包：同名脚本覆盖步骤与追加图片，其余脚本保留；不改窗口绑定/壁纸

    rename_conflicts=True 时，同名脚本自动另存为「<原名> 副本N」，并同步重写包内
    run_profile 引用；restore_nav=True 时按包内导航归属恢复分组（已有脚本不抢归属）。
    所有校验与 zip 读取都在落盘前完成，写盘失败时回滚到导入前状态。
    """
    src = Path(src)
    result = {"profiles": [], "templates": 0, "global": False, "skipped": [], "refs_remapped": 0}
    with zipfile.ZipFile(src, "r") as zf:
        for arc in zf.namelist():
            posix = PurePosixPath(arc)
            if posix.is_absolute() or ".." in posix.parts:
                raise ValueError("配置包包含非法路径，已拒绝导入")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("不是有效的 ShiYang 配置包（缺少 manifest.json）") from e
        if not isinstance(manifest, dict) or manifest.get("format") != config.BUNDLE_FORMAT:
            raise ValueError("配置包格式不匹配")
        if int(manifest.get("version", 0)) > config.BUNDLE_VERSION:
            raise ValueError("配置包版本高于当前程序，请升级后再导入")
        try:
            data = json.loads(zf.read("profiles.json").decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("配置包缺少 profiles.json") from e
        entries = data.get("profiles", {}) if isinstance(data, dict) else {}
        if not isinstance(entries, dict):
            raise ValueError("配置包中的 profiles 字段格式错误")
        gdata = None
        if import_global and "global.json" in zf.namelist():
            try:
                candidate = json.loads(zf.read("global.json").decode("utf-8"))
                if isinstance(candidate, dict):
                    gdata = candidate
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
        # 先把所有图片字节读齐：zip 损坏/截断会在任何写盘动作之前暴露
        bundle_images = [(arc, grp, name, fn, zf.read(arc))
                         for arc, grp, name, fn in config._iter_bundle_template_images(zf)]

    bundle_nav = manifest.get("nav") if isinstance(manifest.get("nav"), dict) else {}
    profiles = config.load_profiles()
    nav = config.load_nav()
    existing = set(profiles) | set(config.nav_all_listed(nav))
    name_map = {}
    imported = {}
    valid_names = set()
    for name, cfg in entries.items():
        name = str(name).strip()
        if not config.valid_profile_name(name) or not isinstance(cfg, dict):
            result["skipped"].append(name)
            continue
        target = name
        if rename_conflicts and target in existing:
            base = f"{name} 副本"
            target = base if base not in existing else f"{base}2"
            i = 2
            while target in existing:
                i += 1
                target = f"{base}{i}"
        existing.add(target)
        name_map[name] = target
        imported[target] = config.normalize_profile(cfg)
        valid_names.add(target)
        result["profiles"].append(target)
    for old, new in name_map.items():
        if old != new:
            result["refs_remapped"] += config.update_run_profile_refs(imported, rename_profile=(old, new))
    # 导入会覆盖同名脚本：先为这些脚本留存可单脚本回滚的版本
    # 记录导入前的版本目录与元数据，失败时一并回滚，避免留下孤立版本
    ctx = config.current_backup_context()
    ver_folder = config.script_version_dir()
    ver_meta_path = config._script_version_meta_path()
    before_ver_meta = ver_meta_path.read_bytes() if ver_meta_path.is_file() else None
    versions_before = {p.name for p in ver_folder.glob("*.json") if p.name != "meta.json"}
    for sname in imported:
        if sname in profiles:
            try:
                config.save_script_version(
                    sname, profiles[sname],
                    label=(ctx or {}).get("label") or "导入配置包前", force=True,
                )
            except OSError:
                pass
    profiles.update(imported)

    nav_touched = bool(restore_nav and bundle_nav)
    if restore_nav and bundle_nav:
        config._apply_bundle_nav(nav, bundle_nav, name_map, valid_names)
    # 导入的新脚本必须出现在侧栏：包内未给归属（或选择了不恢复包内导航）时，
    # 统一放入首个分组；空态时先建「导入脚本」分组，避免脚本落入“未显示”状态
    unplaced = [n for n in result["profiles"] if not config.nav_owner(nav, n, prefer_child=True)[0]]
    if unplaced:
        nav_touched = True
        if not config.nav_groups(nav):
            try:
                config.nav_add_group(nav, "导入脚本")
            except ValueError:
                pass
        target_group = config.nav_groups(nav)[0] if config.nav_groups(nav) else ""
        if target_group:
            for n in unplaced:
                config.nav_place(nav, n, target_group)
    groups = {g.lower() for g in config.nav_groups(nav)}
    reverse_map = {v: k for k, v in name_map.items()}
    bundle_group_of = {}
    if restore_nav:
        pkg_children = bundle_nav.get("children")
        if isinstance(pkg_children, dict):
            for grp, kids in pkg_children.items():
                if isinstance(kids, list) and (config.valid_group_name(grp) or grp == config.UNGROUPED_GROUP):
                    for orig in config._clean_names(kids):
                        bundle_group_of.setdefault(orig, grp)

    write_plan = []
    for arc, arc_group, name, filename, raw in bundle_images:
        orig = reverse_map.get(name, name)
        name = name_map.get(name, name)
        if name == config.GLOBAL_TEMPLATE_DIR:
            if import_global and gdata is not None:
                write_plan.append((config.profile_template_dir(config.GLOBAL_TEMPLATE_DIR) / filename, raw))
                result["templates"] += 1
            continue
        if name not in valid_names or arc_group == config.GLOBAL_TEMPLATE_DIR:
            continue
        native_kind, native_group = config.nav_owner(nav, name, prefer_child=True)
        if native_kind == "child":
            group = native_group
        elif restore_nav and orig in bundle_group_of:
            group = bundle_group_of[orig]
        elif arc_group and (config.valid_group_name(arc_group) or arc_group == config.UNGROUPED_GROUP):
            group = arc_group if (arc_group.lower() in groups or arc_group == config.UNGROUPED_GROUP) \
                else config.template_group_for(name, nav=nav)
        else:
            group = config.template_group_for(name, nav=nav)
        write_plan.append((config.profile_template_dir(name, nav=nav, group=group) / filename, raw))
        result["templates"] += 1

    profiles_path = config.user_profiles_path()
    global_path = config.user_global_detect_path()
    before_profiles = profiles_path.read_bytes() if profiles_path.is_file() else None
    before_global = global_path.read_bytes() if global_path.is_file() else None
    overwritten = {}
    for dest, _raw in write_plan:
        if dest.is_file() and dest not in overwritten:
            try:
                overwritten[dest] = dest.read_bytes()
            except OSError:
                pass
    created_files = []
    try:
        config.save_profiles(profiles)
        if nav_touched:
            config.save_nav(nav)
        for dest, raw in write_plan:
            if not dest.is_file():
                created_files.append(dest)
            config._atomic_write_bytes(dest, raw)
        if gdata is not None:
            config.save_global_detect(gdata)
            result["global"] = True
    except OSError as exc:
        try:
            if before_profiles is None:
                profiles_path.unlink(missing_ok=True)
            else:
                config._atomic_write_bytes(profiles_path, before_profiles)
            if before_global is None:
                global_path.unlink(missing_ok=True)
            else:
                config._atomic_write_bytes(global_path, before_global)
            for dest in created_files:
                dest.unlink(missing_ok=True)
            for dest, raw in overwritten.items():
                config._atomic_write_bytes(dest, raw)
            for name in sorted(
                {p.name for p in ver_folder.glob("*.json") if p.name != "meta.json"} - versions_before
            ):
                (ver_folder / name).unlink(missing_ok=True)
            if before_ver_meta is None:
                ver_meta_path.unlink(missing_ok=True)
            else:
                config._atomic_write_bytes(ver_meta_path, before_ver_meta)
        except OSError:
            pass
        raise ValueError(f"导入失败并已回滚：{exc}") from exc
    return result

from . import config  # noqa: E402  （置于末尾，避免与 config.py 循环导入）
