"""主窗口 MainWindow 与界面模块对外入口。

ProfilePage 在 ui_profile.py，条件对话框与选图导入等通用组件在 ui_common.py。
本模块只保留仍被外部（导航延迟加载、回归脚本）引用的重导出符号，
其余使用处直接从各自模块导入，避免无意义的依赖扩散。
"""
import sys
import time

from PyQt6.QtCore import QProcess, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QWidget,
    QFileDialog, QInputDialog,  # 对外重导出：回归脚本替换文件对话框
)

from . import config, emergency_stop, input_sim, single_instance, theme, window
from .nav_pane import NAV_MIME, NavPaneMixin, _NavItemButton  # NAV_MIME/_NavItemButton 对外重导出
from .ui_common import (
    _BackdropStack, _hide_spin_buttons,
    # 以下为重导出：供回归脚本与 nav_pane 延迟加载使用（定义处均在 ui_common）
    _MatchConditionDialog, _ask_duplicate_action, _choose_and_import_images,
    _confirm_overwrite, CloneProfileDialog, nav_target_options,
)
from .ui_global import GlobalDetectPage
from .ui_profile import ProfilePage
from .ui_settings import SettingsPage
from .version import window_title
from .wallpaper import WallpaperPage, pick_wallpaper, softness_params
from .widgets import StatusBadge
from .worker import AutomationWorker

APP_TITLE = window_title()
SIDEBAR_QSS = COMPACT_QSS = theme.qss()


class MainWindow(NavPaneMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setFixedSize(860, 520)
        self.setStyleSheet(COMPACT_QSS)
        self.migrated_files = config.migrate_legacy_config()
        # 先把旧便携程序目录里的识别图无损并入用户目录，再执行后续目录整理
        self.migrated_user_templates = config.migrate_templates_to_user_dir()
        self.migrated_scripts = config.migrate_legacy_top_scripts(once=True)
        self.migrated_templates = config.migrate_grouped_templates(once=False)
        self.reconciled_orphans = config.reconcile_orphan_templates()
        config.ensure_user_profiles_initialized()
        self.global_cfg = config.load_global()
        self.global_detect_cfg = config.load_global_detect()
        self.profiles = config.load_profiles()
        self.nav = config.load_nav()
        self.pages = {}
        self.nav_buttons = {}
        self.active_page = None
        self._script_clipboard = ""
        self.recovery_notices = []
        self._layout_save_timer = QTimer(self)
        self._layout_save_timer.setSingleShot(True)
        self._layout_save_timer.setInterval(300)
        self._layout_save_timer.timeout.connect(self._save_global_quiet)
        self._bound_hwnd = int(self.global_cfg.get("hwnd", 0) or 0)
        self._bound_pid = int(self.global_cfg.get("hwnd_pid", 0) or 0)
        self._bound_title = str(self.global_cfg.get("hwnd_title", "") or "")
        self._wallpaper_loader = None
        self._emergency_stop = emergency_stop.EmergencyStopMonitor(
            str(self.global_cfg.get("emergency_stop_key", emergency_stop.DEFAULT_STOP_KEY))
        )
        self._emergency_stop.triggered.connect(self._on_emergency_stop)
        self._emergency_stop.start()
        self._build_ui()
        _hide_spin_buttons(self)
        self.refresh_bind_status()
        self.reload_wallpaper()
        self._size_timer = QTimer(self)
        self._size_timer.timeout.connect(self._enforce_window_layout)
        self._size_timer.start(800)
        if self.migrated_user_templates:
            self.statusBar().showMessage(
                f"已将 {len(self.migrated_user_templates)} 张识别图并入用户数据目录（更新程序不再影响图片）"
            )
        elif self.reconciled_orphans:
            self.statusBar().showMessage(
                "已按规则引用整理历史识别图："
                + "、".join(f"{src} → {dst}" for src, dst, _c in self.reconciled_orphans[:4])
                + ("…" if len(self.reconciled_orphans) > 4 else "")
            )
        elif self.migrated_templates:
            self.statusBar().showMessage(
                "已按「分组 / 脚本」整理识别图目录："
                + "、".join(f"{n} → {g}/{n}" for n, g, _c in self.migrated_templates)
            )
        elif self.migrated_scripts:
            self.statusBar().showMessage(
                "已将旧版与分组同名的脚本迁移为分组内主脚本："
                + "、".join(f"{a} → {b}" for a, b, _c in self.migrated_scripts)
            )
        elif self.migrated_files:
            self.statusBar().showMessage(
                "已从旧目录 %APPDATA%\\GameScreenAssistant 迁移配置："
                + "、".join(self.migrated_files)
            )
        elif not input_sim.is_admin():
            self.statusBar().showMessage(
                "提示：游戏若以管理员运行，请右键以管理员身份启动本工具。"
            )
        notices = config.consume_recovery_notices()
        self.recovery_notices = notices
        if notices:
            if QApplication.platformName() == "offscreen":
                self.statusBar().showMessage("；".join(notices))
            else:
                QTimer.singleShot(0, lambda: QMessageBox.information(
                    self, "配置自动恢复", "\n\n".join(notices)
                ))

    def _build_ui(self):
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())

        self.stacked = _BackdropStack()
        self.wallpaper_page = WallpaperPage()
        self.stacked.addWidget(self.wallpaper_page)
        for name, cfg in self.profiles.items():
            page = ProfilePage(name, cfg, self)
            self.pages[name] = page
            self.stacked.addWidget(page)
        self.global_detect_page = GlobalDetectPage(self.global_detect_cfg, self)
        self.stacked.addWidget(self.global_detect_page)
        self.settings_page = SettingsPage(self)
        self.stacked.addWidget(self.settings_page)
        root_layout.addWidget(self.stacked, 1)
        self.setCentralWidget(root)

        # 状态栏右下角显示运行状态与有效运行时间，左下角仍显示操作信息
        status_box = QWidget()
        status_row = QHBoxLayout(status_box)
        status_row.setContentsMargins(0, 0, 6, 0)
        status_row.setSpacing(10)
        self.lbl_run_state = StatusBadge("未运行", "idle")
        self.lbl_run_state.setObjectName("RunState")
        self.lbl_elapsed = QLabel("用时 --:--")
        self.lbl_elapsed.setObjectName("ElapsedLabel")
        self.lbl_elapsed.setToolTip("本次有效运行时间（不含暂停）")
        status_row.addWidget(self.lbl_run_state)
        status_row.addWidget(self.lbl_elapsed)
        self.statusBar().addPermanentWidget(status_box)

        self._rebuild_nav()
        self._daily_expanded = bool(self.nav.get("expanded", {}).get("日常", False))
        self.refresh_windows()

    def select_page(self, name: str):
        for btn in self.nav_buttons.values():
            btn.setChecked(False)
        target = (
            self.settings_page if name == "设置"
            else self.global_detect_page if name == "全局"
            else self.pages.get(name)
        )
        if target is None:
            self.stacked.setCurrentWidget(self.wallpaper_page)
            return
        # 离开脚本页自动上锁，防止误触修改
        for page in self.pages.values():
            if page is not target and page.is_edit_mode():
                page.set_edit_mode(False, notify=False)
        if name in self.nav_buttons:
            self.nav_buttons[name].setChecked(True)
        # 切换页面不停止正在运行的脚本；只有启动另一个脚本时才询问是否停止
        self.stacked.setCurrentWidget(target)

    def update_run_status(self):
        """统一刷新状态栏右下角的运行状态与有效运行时间（不含暂停）"""
        if not hasattr(self, "lbl_run_state"):
            return
        running = [p for p in self.pages.values() if p.is_running()]
        if not running:
            self.lbl_run_state.setText("未运行")
            self.lbl_run_state.set_state("idle")
            last = [getattr(p, "_last_elapsed", 0) for p in self.pages.values()]
            best = max(last) if last else 0
            self.lbl_elapsed.setText(
                "上次 " + AutomationWorker.format_elapsed(best) if best > 0 else "用时 --:--"
            )
            return
        p = running[0]
        paused = bool(p.worker and p.worker.is_paused())
        dry = p.is_dry_run()
        state = "已暂停" if paused else ("试运行中" if dry else "运行中")
        self.lbl_run_state.setText(state)
        self.lbl_run_state.set_state("paused" if paused else ("dry" if dry else "running"))
        self.lbl_elapsed.setText("用时 " + AutomationWorker.format_elapsed(p.worker.elapsed_seconds()))

    def update_window_title(self):
        running = [p for p in self.pages.values() if p.is_running()]
        if not running:
            self.setWindowTitle(APP_TITLE)
            return
        p = running[0]
        try_text = "试运行" if p.is_dry_run() else "运行"
        state = "已暂停" if (p.worker and p.worker.is_paused()) else (try_text + "中")
        self.setWindowTitle(f"{APP_TITLE} · 「{p.name}」{state}")

    def goto_settings(self):
        self.select_page("设置")

    def delete_profile(self, name: str, confirm: bool = True, remove_templates=None) -> bool:
        """彻底删除脚本：配置、导航、页面，并按需清理其识别图目录"""
        if name not in self.profiles:
            return False
        page = self.pages.get(name)
        if page is not None and page.is_running():
            if confirm:
                QMessageBox.warning(self, "无法删除", f"脚本「{name}」正在运行，请先停止后再删除。")
            return False
        if confirm:
            img_count = config.profile_template_image_count(name)
            box = QMessageBox(self)
            box.setWindowTitle("删除脚本")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(f"确定彻底删除脚本「{name}」吗？")
            refs = config.find_run_profile_refs(self.profiles, profile_name=name)
            box.setInformativeText(
                (f"该脚本目录下有 {img_count} 张识别图。\n" if img_count else "")
                + (f"有 {len(refs)} 处步骤通过「执行脚本方案」引用了本脚本，删除后将清空这些目标："
                   + "、".join(refs[:3]) + ("…" if len(refs) > 3 else "") + "\n" if refs else "")
                + "删除后不再出现在导航、复制源与导出列表中；"
                + "若仅删配置而保留识别图，之后新建同名脚本会继续看到这些旧图。"
            )
            btn_all = box.addButton("删除脚本及识别图", QMessageBox.ButtonRole.AcceptRole)
            btn_cfg = box.addButton("仅删除脚本", QMessageBox.ButtonRole.ActionRole)
            btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(btn_all)
            box.exec()
            clicked = box.clickedButton()
            if clicked is None or clicked is btn_cancel:
                return False
            remove_templates = clicked is btn_all
        elif remove_templates is None:
            remove_templates = True
        try:
            with config.backup_context(f"删除脚本「{name}」", high_risk=True):
                config.create_high_risk_snapshot(
                    f"删除脚本「{name}」前", script_names=(name,)
                )
                ok, removed = config.delete_profile(name, remove_templates=remove_templates)
                if not ok:
                    return False
                self.profiles.pop(name, None)
                # 基于磁盘最新配置同步引用，避免用旧内存整份覆盖（config.delete_profile 已落盘删除）
                self.sync_run_profile_refs(remove_profile=name)
                config.nav_remove(self.nav, name, prefer_child=True)
                config.save_nav(self.nav)
        except OSError as e:
            QMessageBox.warning(self, "删除失败", str(e))
            return False
        if page is not None and self.active_page is page:
            self.select_page("设置")
        if page is not None:
            self.stacked.removeWidget(page)
            page.deleteLater()
            self.pages.pop(name, None)
        self._rebuild_nav()
        self.refresh_run_profile_combos()
        self.statusBar().showMessage(
            f"已删除脚本「{name}」" + (f"及 {removed} 张识别图" if removed else "")
        )
        return True

    # --- 壁纸 ---
    def reload_wallpaper(self, randomize: bool = False):
        cfg, cleared = config.sanitize_fixed_wallpaper()
        config.ensure_default_wallpapers(cfg)
        exclude = self.wallpaper_page.current_path if randomize else None
        data, source, path = pick_wallpaper(cfg, exclude=exclude)
        self.wallpaper_page.set_image(data, source, path)
        self.wallpaper_page.set_softness(cfg.get("wallpaper_softness", 35))
        self.wallpaper_page.set_clock_visible(cfg.get("show_clock_card", True))
        prefix = "已忽略失效的固定单图；" if cleared else ""
        if randomize:
            self.statusBar().showMessage(prefix + f"首页壁纸：{source}", 4000)
        elif cleared:
            self.statusBar().showMessage("已忽略失效的固定单图，改用壁纸目录随机", 4000)
        self.apply_content_background()
        if hasattr(self, "settings_page"):
            if cleared:
                self.settings_page._set_fixed_wallpaper("")
            self.settings_page._update_wp_preview()

    def show_home_wallpaper(self):
        """点击侧栏 Logo：回到首页并随机换一张壁纸，等价于首次启动效果。"""
        self.select_page("")
        self.reload_wallpaper(randomize=True)

    def preview_wallpaper_softness(self, value: int):
        self.wallpaper_page.set_softness(value)
        cfg = config.load_wallpaper()
        cfg["wallpaper_softness"] = value
        self._draw_content_background(cfg)

    def preview_clock_card(self, visible: bool):
        self.wallpaper_page.set_clock_visible(visible)

    def _draw_content_background(self, cfg: dict):
        """内容区背景跟随首页当前壁纸，柔和度兜底 55%（白罩），保证工作页可读。"""
        path = self.wallpaper_page.current_path
        if path is None or not path.is_file():
            _, _, path = pick_wallpaper(cfg)
        pix = QPixmap()
        if path is not None and path.is_file():
            pix.load(str(path))
        try:
            softness = max(0, min(100, int(cfg.get("wallpaper_softness", 35))))
        except (TypeError, ValueError):
            softness = 35
        veil = max(softness_params(softness)[0], 0.55)
        self.stacked.set_background(pix, int(round((1.0 - veil) * 100)))

    def apply_content_background(self):
        self._draw_content_background(config.load_wallpaper())

    # --- 窗口绑定与大小固定 ---
    def bound_hwnd(self) -> int:
        return self._bound_hwnd

    def current_global(self) -> dict:
        return {
            "hwnd": self._bound_hwnd,
            "hwnd_pid": self._bound_pid,
            "hwnd_title": self._bound_title,
            "activate_before_action": self.settings_page.check_activate.isChecked(),
            "activate_alt_tap": self.settings_page.check_alt_tap.isChecked(),
            "force_window_size": self.settings_page.check_force_size.isChecked(),
            "game_width": self.settings_page.spin_game_w.value(),
            "game_height": self.settings_page.spin_game_h.value(),
            "force_window_pos": self.settings_page.check_force_pos.isChecked(),
            "game_x": self.settings_page.spin_game_x.value(),
            "game_y": self.settings_page.spin_game_y.value(),
            "save_logs": self.settings_page.check_save_logs.isChecked(),
            "log_keep_days": self.settings_page.spin_log_keep.value(),
            "input_method": "message" if self.settings_page.combo_input_method.currentIndex() == 1 else "sendinput",
            "auto_run_on_variant_switch": self.settings_page.chk_variant_autorun.isChecked(),
            "emergency_stop_key": str(self.global_cfg.get("emergency_stop_key", "")),
        }

    def save_global(self):
        config.save_global(self.current_global())
        self.statusBar().showMessage("窗口设置已保存到 %APPDATA%\\ShiYang\\config.json")

    def _save_global_quiet(self):
        config.save_global(self.current_global())

    def on_window_layout_changed(self, _value=None):
        """固定窗口大小/位置数值改动后自动落盘（300ms 防抖），无需手动点保存"""
        self._layout_save_timer.start()

    def save_global_detect(self, cfg: dict):
        self.global_detect_cfg = config.normalize_global_detect(cfg)
        config.save_global_detect(self.global_detect_cfg)
        self.statusBar().showMessage("全局检测已保存到 %APPDATA%\\ShiYang\\global.json")

    def resolved_global_detect(self, profile_name: str, profile_enabled: bool = True) -> dict:
        """把当前界面全局规则打包给工作线程，并预先解析模板路径；缺图仅提示，不阻断脚本启动"""
        cfg = self.global_detect_page.current_config()
        if not cfg["enabled"] or not profile_enabled:
            cfg["enabled"] = False
            return cfg
        paths = []
        for rule in cfg["rules"]:
            for name in rule.get("templates", []):
                try:
                    paths.append(str(config.resolve_template(name, config.GLOBAL_TEMPLATE_DIR)))
                except FileNotFoundError:
                    self.global_detect_page.log(
                        f"[全局] 找不到识别图「{name}」，请到「全局」页重新截取或在 assets/templates/_global/ 中补齐"
                    )
                    paths.append("")
        cfg["_template_paths"] = paths
        return cfg

    def on_force_size_toggled(self, checked: bool):
        self.save_global()
        if checked:
            self._enforce_window_size()

    def on_force_pos_toggled(self, checked: bool):
        """勾选固定位置时，自动把当前客户区坐标记为锁定目标，避免沿用旧坐标把窗口弹走"""
        if checked and self._bound_hwnd and window.is_valid(self._bound_hwnd):
            try:
                x, y, _w, _h = window.client_rect(self._bound_hwnd)
                self.settings_page.spin_game_x.setValue(x)
                self.settings_page.spin_game_y.setValue(y)
            except OSError:
                pass
        self.save_global()
        if checked:
            self._enforce_window_pos()

    def on_variant_autorun_toggled(self, _checked: bool):
        self.save_global()

    def on_save_logs_toggled(self, _checked: bool):
        self.save_global()

    def on_log_keep_changed(self, _value: int):
        self.save_global()

    def _enforce_window_layout(self):
        self._enforce_window_size()
        self._enforce_window_pos()
        if self.active_page is not None and hasattr(self.active_page, "refresh_size_drift"):
            self.active_page.refresh_size_drift()

    def _enforce_window_size(self):
        g = self.current_global()
        if not g["force_window_size"] or not g["hwnd"] or not window.is_valid(g["hwnd"]):
            return
        try:
            ok, client = window.ensure_client_size(g["hwnd"], g["game_width"], g["game_height"])
        except OSError:
            return
        if not ok:
            self.settings_page.lbl_size_status.setText(
                f"无法固定为 {g['game_width']}x{g['game_height']}，当前 {client[2]}x{client[3]}"
            )

    def _enforce_window_pos(self):
        g = self.current_global()
        if not g["force_window_pos"] or not g["hwnd"] or not window.is_valid(g["hwnd"]):
            return
        try:
            ok, client = window.ensure_client_pos(g["hwnd"], g["game_x"], g["game_y"])
        except OSError:
            return
        if not ok:
            self.settings_page.lbl_pos_status.setText(
                f"无法固定在 ({g['game_x']}, {g['game_y']})，当前 ({client[0]}, {client[1]})"
            )

    def save_profile(self, name: str, cfg: dict):
        """增量保存单个脚本：从磁盘最新配置合并，避免陈旧内存覆盖其他脚本的修改"""
        self.profiles = config.save_profiles_merged({name: cfg})

    def sync_run_profile_refs(self, **kwargs) -> int:
        """脚本/参数方案改名或删除后同步全部配置与已打开页面的 run_profile 引用"""
        self.profiles = config.load_profiles()
        changed = config.update_run_profile_refs(self.profiles, **kwargs)
        config.save_profiles(self.profiles)
        for pname, page in self.pages.items():
            if isinstance(page, ProfilePage) and pname in self.profiles and not page.is_running():
                page.apply_profile_refs(self.profiles[pname])
        self.refresh_run_profile_combos()
        return changed

    def refresh_run_profile_combos(self):
        """脚本或方案增删后刷新各页「执行脚本方案」的目标下拉"""
        for page in self.pages.values():
            if isinstance(page, ProfilePage) and page.combo_action.currentData() == "run_profile":
                action = (
                    page.rules[page._current_index].get("action", {})
                    if 0 <= page._current_index < len(page.rules) else {}
                )
                page._refresh_run_profile_combos(
                    str(action.get("run_profile") or ""), str(action.get("run_variant") or "")
                )

    def refresh_windows(self):
        combo = self.settings_page.combo_windows
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("（请选择游戏窗口）", 0)
        for item in window.list_windows():
            combo.addItem(f"{item['title']}  [{item['process']}]", item["hwnd"])
        if self._bound_hwnd:
            idx = combo.findData(self._bound_hwnd)
            if idx > 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def bind_window(self, hwnd):
        if not hwnd:
            QMessageBox.warning(self, "未选择窗口", "请先在下拉框中选择游戏窗口，再点击「绑定窗口」。")
            return
        if not window.is_valid(hwnd):
            QMessageBox.warning(self, "窗口已失效", "所选窗口已关闭或不可见，请先点「刷新列表」。")
            self.refresh_windows()
            return
        try:
            client = window.client_rect(hwnd)
        except OSError as e:
            QMessageBox.warning(self, "绑定失败", str(e))
            return
        self._bound_hwnd = int(hwnd)
        self._bound_pid = int(window.pid(hwnd))
        self._bound_title = window.title(hwnd)
        self.save_global()
        self.refresh_bind_status()
        if self.settings_page.check_force_size.isChecked():
            self._enforce_window_size()
        if self.settings_page.check_force_pos.isChecked():
            self._enforce_window_pos()
        self.statusBar().showMessage(f"绑定成功: {window.title(hwnd)}，客户区 {client[2]}x{client[3]}")

    def refresh_bind_status(self):
        prev = (self._bound_hwnd, self._bound_pid, self._bound_title)
        hwnd = self._bound_hwnd
        if hwnd and window.is_valid(hwnd):
            cur_title = window.title(hwnd)
            if self._bound_pid == 0:
                # 旧配置未记录进程 ID：必须同时有绑定时标题且当前标题一致，才能把当前进程
                # 补记为合法归属；标题缺失（更早版本）或已变化都视为句柄已失效，清空并落盘，
                # 让用户重新绑定。
                if not self._bound_title or cur_title != self._bound_title:
                    self._bound_hwnd = 0
                    self._bound_title = ""
                    hwnd = 0
                else:
                    self._bound_pid = int(window.pid(hwnd))
        valid = bool(hwnd and window.matches_pid(hwnd, self._bound_pid))
        text = "尚未绑定窗口"
        if valid:
            try:
                client = window.client_rect(hwnd)
                text = f"已绑定: {window.title(hwnd)} | {client[2]}x{client[3]}"
                if window.target_is_elevated(hwnd) and not input_sim.is_admin():
                    text += "（需以管理员运行本工具）"
            except OSError:
                # 窗口刚最小化/瞬间不可取客户区：只显示未就绪，不抹掉绑定记录
                valid = False
                text = "尚未绑定窗口"
        else:
            self._bound_hwnd = 0
            self._bound_pid = 0
            self._bound_title = ""
            text = "尚未绑定窗口"
        # 绑定状态相对上次有任何变化（补记 PID、窗口关闭/不可见/句柄复用被判失效）都同步落盘，
        # 避免磁盘里留着旧句柄，下次启动重复检测或误判为仍然有效。
        if (self._bound_hwnd, self._bound_pid, self._bound_title) != prev:
            self._save_global_quiet()
        self.settings_page.refresh_bind(text, valid)
        for page in self.pages.values():
            page.refresh_bind(text, valid)
            page.refresh_size_drift()

    # --- 运行 ---
    def request_start(self, page: ProfilePage, dry_run: bool = False):
        g = self.current_global()
        if not g["hwnd"] or not window.matches_pid(g["hwnd"], g.get("hwnd_pid", 0)):
            QMessageBox.warning(self, "未绑定窗口", "请先在「设置」页选择游戏窗口并点击「绑定窗口」。")
            self.goto_settings()
            return
        if not dry_run and window.target_is_elevated(g["hwnd"]) and not input_sim.is_admin():
            QMessageBox.warning(
                self, "权限不足",
                "游戏以管理员权限运行，本工具当前不是管理员，Windows 会拦截鼠标点击与按键注入。\n\n"
                "请关闭本工具后，右键 ShiYang.exe →「以管理员身份运行」再重试。",
            )
            return
        cfg = page.current_config()
        enabled = [rule for rule in cfg["rules"] if rule.get("enabled", True)]
        if not enabled:
            QMessageBox.warning(self, "没有启用规则", "请至少启用一条规则，并为它选择识别图片。")
            return
        # 传全部规则并保留原始顺序，禁用规则占位但跳过，跳转序号与界面一致
        rule_items = []
        for rule in cfg["rules"]:
            if not rule.get("enabled", True):
                rule_items.append((rule, []))
                continue
            paths = []
            for name in rule.get("templates", []):
                try:
                    paths.append(config.resolve_template(name, page.name))
                except FileNotFoundError as e:
                    QMessageBox.warning(
                        self, "规则模板错误",
                        f"「{page.name}」的规则「{rule.get('name', '')}」：{e}",
                    )
                    return
            if not paths and not rule.get("jump_only", False):
                QMessageBox.warning(
                    self, "规则模板错误",
                    f"「{page.name}」的规则「{rule.get('name', '')}」尚未截取识别图。",
                )
                return
            rule_items.append((rule, paths))
        if self.active_page and self.active_page is not page and self.active_page.is_running():
            old_name = self.active_page.name
            old_mode = "试运行" if self.active_page.is_dry_run() else "运行"
            new_mode = "试运行" if dry_run else "运行"
            reply = QMessageBox.question(
                self, "切换运行脚本",
                f"「{old_name}」正在{old_mode}，是否停止「{old_name}」并启动「{page.name}」{new_mode}？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            self.active_page.stop()
        # 从 GUI 线程（用户刚点「开始运行」时）先把游戏置前，成功率高于工作线程后台置前；试运行不抢焦点
        if not dry_run and g["activate_before_action"]:
            if g.get("activate_alt_tap", False):
                window.activate(g["hwnd"], allow_alt_tap=True)
            else:
                window.activate(g["hwnd"])
        self.active_page = page
        run_cfg = {
            **g,
            "interval_ms": cfg["interval_ms"],
            "loop_enabled": cfg["loop_enabled"],
            "loop_count": cfg["loop_count"],
        }
        global_detect = self.resolved_global_detect(page.name, cfg.get("global_detect", True))
        self.global_detect_page.set_running_state(
            "全局检测：本脚本未启用" if not cfg.get("global_detect", True)
            else ("全局检测：总开关已关闭" if not global_detect.get("enabled", True) else "")
        )
        page.start_worker(run_cfg, rule_items, global_detect, dry_run=dry_run,
                          profiles_snapshot=self.profiles)

    def set_emergency_stop_key(self, key_name: str):
        self.global_cfg["emergency_stop_key"] = str(key_name or "")
        self._emergency_stop.set_key(self.global_cfg["emergency_stop_key"])
        self._save_global_quiet()

    def _on_emergency_stop(self, key_name: str):
        running = [name for name, page in self.pages.items() if page.is_running()]
        if not running:
            # 空闲时按下急停键很可能是游戏内热键：不打扰、不写日志，继续监视
            return
        for page in self.pages.values():
            page.stop()
        msg = f"已按全局急停键 {key_name.upper()}，停止 {len(running)} 个运行任务"
        self.statusBar().showMessage(msg, 5000)
        self._log_emergency_stop(msg)

    @staticmethod
    def _log_emergency_stop(msg: str):
        try:
            from .runlog import RunLogger
            RunLogger().write(msg)
        except Exception:
            pass

    def restart_application(self):
        # 先关闭窗口并主动释放单实例锁，再拉起新进程，避免新实例撞上「已在运行」弹窗
        try:
            if not self.close():
                return  # 仍有工作线程未收尾，窗口未关闭，不重启
            QApplication.processEvents()
            single_instance.release()
            QProcess.startDetached(sys.executable, sys.argv[1:])
        except OSError:
            return

    def closeEvent(self, event):
        # 编辑模式下未点「完成编辑」直接关窗：先把编辑中的页面提交并落盘，避免静默丢失修改
        for page in self.pages.values():
            if getattr(page, "is_edit_mode", None) and page.is_edit_mode():
                try:
                    page.set_edit_mode(False, notify=False)
                except OSError as e:
                    page.log(f"关闭前保存失败：{e}")
        # 再等工作线程收尾再停急停监控：若超时忽略关闭、窗口留在前台，监控线程必须仍在运行，
        # 否则脚本还在跑而急停键已经失效。
        pending = [p for p in self.pages.values() if p.worker and p.worker.isRunning()]
        for page in pending:
            page.worker.stop()
        # 分批等待所有工作线程收尾（期间保持事件循环响应），避免线程仍在运行时销毁窗口/QThread
        deadline = time.monotonic() + 12.0
        while any(p.worker and p.worker.isRunning() for p in pending) and time.monotonic() < deadline:
            QApplication.processEvents()
            for page in pending:
                if page.worker and page.worker.isRunning():
                    page.worker.wait(100)
        still = [p.name for p in pending if p.worker and p.worker.isRunning()]
        if still:
            event.ignore()
            QMessageBox.warning(
                self, "仍有任务在收尾",
                "以下脚本的工作线程尚未结束：\n" + "、".join(still)
                + "\n\n请稍等几秒后再关闭窗口。",
            )
            return
        self._emergency_stop.stop_monitor()
        self._emergency_stop.wait(1000)
        for page in self.pages.values():
            page.stop(0)
        super().closeEvent(event)
