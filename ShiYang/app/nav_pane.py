"""侧栏导航面板控制器：分组/脚本树、右键菜单、应用内剪贴板、拖拽与分组导入导出。

从 ui.py 抽出的纯搬移模块；MainWindow 通过 NavPaneMixin 获得全部导航能力，
对外方法名、属性名与行为保持不变。
"""
import copy
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QMimeData, QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QDrag, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QMenu, QMessageBox, QScrollArea, QVBoxLayout, QWidget,
)

from . import config
from .widgets import NavItemBtn, menu_action


# 运行时延迟解析 ui.py 中的页面/对话框类型，避免与 ui.py 循环导入
def ProfilePage(*args, **kwargs):
    from .ui import ProfilePage as _Cls
    return _Cls(*args, **kwargs)


def CloneProfileDialog(*args, **kwargs):
    from .ui import CloneProfileDialog as _Cls
    return _Cls(*args, **kwargs)


def nav_target_options(nav):
    from .ui import nav_target_options as _fn
    return _fn(nav)


def _asset_path(name: str) -> Path | None:
    """定位内置 Logo / 图标资源，兼容源码模式与 PyInstaller 打包模式。

    打包后 config.resource_dir() 已指向 _MEIPASS/assets（本身即 assets 目录），
    不能再拼接一层 "assets"；源码模式则从项目根 assets 读取。
    """
    candidates = (
        (config.resource_dir() / name, config.app_dir() / "assets" / name)
        if getattr(sys, "frozen", False)
        else (config.app_dir() / "assets" / name, config.resource_dir() / name)
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def _logo_pixmap() -> QPixmap:
    path = _asset_path("logo.png")
    return QPixmap(str(path)) if path is not None else QPixmap()


def _app_icon_pixmap() -> QPixmap:
    """「拾」应用图标：关于页与窗口图标共用同一素材。"""
    for name in ("app_icon.png", "app_icon.ico"):
        path = _asset_path(name)
        if path is not None:
            return QPixmap(str(path))
    return QPixmap()


class _ClickableLogoLabel(QLabel):
    """点击侧栏 Logo 立即回到首页并随机换一张壁纸。"""

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击随机切换首页壁纸")

    def mouseReleaseEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


NAV_MIME = "application/x-shiyang-nav"


class _NavItemButton(NavItemBtn):
    """侧栏分组 / 脚本按钮：矢量图标 + 右键菜单 + 拖拽排序与跨分组移动"""

    def __init__(self, kind: str, name: str, text: str, css_class: str,
                 app_window, callback, layout):
        super().__init__(text, "group" if kind == "group" else "profile")
        self.nav_kind = kind  # "group" | "profile"
        self.nav_name = name
        self.app_window = app_window
        self._drag_start = None
        self._drop_before = True
        self._drop_active = False
        self._hover_timer = None
        self.setProperty("class", css_class)
        self.setCheckable(True)
        self.clicked.connect(callback)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.setAcceptDrops(True)
        layout.addWidget(self)

    def _on_context_menu(self, pos: QPoint):
        if self.nav_kind == "group":
            self.app_window._show_group_menu(self.nav_name, self, pos)
        else:
            self.app_window._show_profile_menu(self.nav_name, self, pos)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start is not None and not (event.buttons() & Qt.MouseButton.LeftButton):
            self._drag_start = None
        if self._drag_start is not None:
            delta = event.position().toPoint() - self._drag_start
            if delta.manhattanLength() >= QApplication.startDragDistance():
                self._drag_start = None
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(NAV_MIME, f"{self.nav_kind}:{self.nav_name}".encode("utf-8"))
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.MoveAction)
                return
        super().mouseMoveEvent(event)

    def _valid_drop(self, event) -> bool:
        if not event.mimeData().hasFormat(NAV_MIME):
            return False
        raw = bytes(event.mimeData().data(NAV_MIME)).decode("utf-8", "ignore")
        src_kind, _, src_name = raw.partition(":")
        if src_kind == "group":
            return self.nav_kind == "group" and src_name != self.nav_name
        return src_kind == "profile" and src_name in self.app_window.profiles

    def dragEnterEvent(self, event):
        if not self._valid_drop(event):
            event.ignore()
            return
        event.acceptProposedAction()
        self._drop_active = True
        self._update_drop_position(event)
        self._schedule_expand()

    def dragMoveEvent(self, event):
        if not self._valid_drop(event):
            event.ignore()
            return
        event.acceptProposedAction()
        self._update_drop_position(event)

    def dragLeaveEvent(self, event):
        self._stop_expand()
        self._drop_active = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if not self._valid_drop(event):
            event.ignore()
            return
        raw = bytes(event.mimeData().data(NAV_MIME)).decode("utf-8", "ignore")
        src_kind, _, src_name = raw.partition(":")
        before = self._drop_before
        self._stop_expand()
        self._drop_active = False
        self.update()
        event.acceptProposedAction()
        self.app_window._handle_nav_drop(
            src_kind, src_name, self.nav_kind, self.nav_name, before
        )

    def _update_drop_position(self, event):
        self._drop_before = event.position().y() < self.height() / 2
        self.update()

    def _schedule_expand(self):
        if self.nav_kind != "group" or self._hover_timer is not None:
            return
        entry = self.app_window.group_widgets.get(self.nav_name)
        if not entry or not entry[1].isHidden():
            return
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._expand_on_hover)
        self._hover_timer.start(500)

    def _expand_on_hover(self):
        self._hover_timer = None
        entry = self.app_window.group_widgets.get(self.nav_name)
        if entry and entry[1].isHidden():
            self.app_window.toggle_group(self.nav_name)

    def _stop_expand(self):
        if self._hover_timer is not None:
            self._hover_timer.stop()
            self._hover_timer = None

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_active:
            painter = QPainter(self)
            painter.setPen(QColor("#e53935"))
            y = 1 if self._drop_before else self.height() - 2
            painter.drawLine(QPoint(2, y), QPoint(self.width() - 2, y))



class NavPaneMixin:
    """MainWindow 的侧栏导航与控制逻辑（保持原方法签名与行为）"""

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(132)
        sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        sidebar.customContextMenuRequested.connect(self._show_sidebar_blank_menu)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(0)

        self.logo_label = _ClickableLogoLabel()
        pix = _logo_pixmap()
        if not pix.isNull():
            self.logo_label.setPixmap(pix.scaled(128, 58, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setFixedHeight(70)
        self.logo_label.clicked.connect(self.show_home_wallpaper)
        side_layout.addWidget(self.logo_label)

        line = QFrame()
        line.setObjectName("SidebarDivider")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFixedHeight(1)
        side_layout.addWidget(line)

        nav_scroll = QScrollArea()
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setWidgetResizable(True)
        nav_box = QWidget()
        nav_layout = QVBoxLayout(nav_box)
        nav_layout.setContentsMargins(4, 6, 4, 6)
        nav_layout.setSpacing(2)
        nav_box.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        nav_box.customContextMenuRequested.connect(self._show_sidebar_blank_menu)
        self.nav_layout = nav_layout

        self.groups_box = QWidget()
        self.groups_layout = QVBoxLayout(self.groups_box)
        self.groups_layout.setContentsMargins(0, 0, 0, 0)
        self.groups_layout.setSpacing(2)
        self.group_widgets = {}
        nav_layout.addWidget(self.groups_box)

        btn_global = self._add_nav_button("全局", "NavBtn", lambda _checked=False: self.select_page("全局"), nav_layout)
        self.nav_buttons["全局"] = btn_global
        btn_settings = self._add_nav_button("设置", "NavBtn", lambda _checked=False: self.select_page("设置"), nav_layout)
        self.nav_buttons["设置"] = btn_settings
        nav_layout.addStretch(1)
        nav_scroll.setWidget(nav_box)
        side_layout.addWidget(nav_scroll, 1)
        return sidebar


    @staticmethod
    def _add_nav_button(name: str, css_class: str, callback, layout):
        icon_kind = "global" if name == "全局" else ("settings" if name == "设置" else "profile")
        btn = NavItemBtn(name, icon_kind)
        btn.setProperty("class", css_class)
        btn.clicked.connect(callback)
        layout.addWidget(btn)
        return btn

    def _rebuild_nav(self):
        """按 nav 重建侧栏：分组为纯容器（点击展开/收起，无箭头），子项为脚本页"""
        while self.groups_layout.count():
            item = self.groups_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)  # 立即从侧栏移除，避免空态提示残影
                widget.deleteLater()
        for key in [k for k in self.nav_buttons if k not in ("全局", "设置")]:
            self.nav_buttons.pop(key, None)
        self.group_widgets = {}
        expanded_map = self.nav.setdefault("expanded", {})
        self.nav["daily_expanded"] = bool(expanded_map.get("日常", False))
        self._daily_expanded = self.nav["daily_expanded"]
        self.btn_daily = None
        self.daily_box = None
        self.daily_layout = None
        groups = config.nav_groups(self.nav)
        current = self.stacked.currentWidget() if hasattr(self, "stacked") else None
        if not groups:
            hint = QLabel("还没有分组\n右键空白处「新增分组」，\n或到「设置」导入配置包")
            hint.setProperty("role", "empty")
            hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            hint.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            hint.setWordWrap(True)
            hint.setContentsMargins(6, 18, 6, 6)
            self.groups_layout.addWidget(hint)
        for group in groups:
            is_daily = group == "日常"
            children = [n for n in config.nav_children(self.nav, group) if n in self.pages]
            expanded = bool(expanded_map.get(group, False))
            btn = _NavItemButton(
                "group", group, group, "GroupBtn", self,
                lambda _checked=False, g=group: self.toggle_group(g),
                self.groups_layout,
            )
            btn.setChecked(expanded)
            btn.setToolTip(f"点击展开 / 收起「{group}」；右键管理分组，拖动调整顺序")

            # 必须先挂到父对象与侧栏布局再设置显隐，否则展开分组时
            # setHidden(False) 会让无 parent 的容器短暂作为顶层窗口闪现
            child_box = QWidget(self)
            child_layout = QVBoxLayout(child_box)
            child_layout.setContentsMargins(0, 0, 0, 0)
            child_layout.setSpacing(0)
            for child in children:
                cbtn = _NavItemButton(
                    "profile", child, child, "SubBtn", self,
                    lambda _checked=False, n=child: self.select_page(n),
                    child_layout,
                )
                cbtn.setToolTip(f"右键管理脚本「{child}」，拖动可排序或移动到其他分组")
                self.nav_buttons[child] = cbtn
            self.groups_layout.addWidget(child_box)
            child_box.setHidden(not expanded)
            self.group_widgets[group] = (btn, child_box, child_layout)
            if is_daily:
                self.btn_daily = btn
                self.daily_box = child_box
                self.daily_layout = child_layout

        for name, b in self.nav_buttons.items():
            target = (
                self.global_detect_page if name == "全局"
                else self.settings_page if name == "设置"
                else self.pages.get(name)
            )
            b.setChecked(target is not None and target is current)

    def _rebuild_daily_sidebar(self):
        self._rebuild_nav()

    def _rebuild_top_nav(self):
        self._rebuild_nav()

    def _add_top_nav_button(self, name: str):
        self._rebuild_nav()

    # --- 侧栏右键菜单与拖放 ---
    def _show_group_menu(self, group: str, btn, pos: QPoint):
        menu = QMenu(self)
        menu_action(menu, "重命名分组", "rename", lambda: self.rename_group(group))
        menu_action(menu, "在此新增脚本", "add", lambda: self._prompt_new_profile(group))
        can_paste = bool(self._script_clipboard and self._script_clipboard in self.profiles)
        menu_action(
            menu, "粘贴脚本", "paste", lambda: self._paste_profile_to_group(group),
            enabled=can_paste,
            tooltip="" if can_paste else "请先右键某个脚本选择「复制脚本」",
        )
        menu.addSeparator()
        children = [n for n in config.nav_children(self.nav, group) if n in self.profiles]
        menu_action(menu, "导出本组脚本...", "export",
                    lambda: self.export_group_profiles(group), enabled=bool(children))
        menu_action(menu, "导入脚本到本组...", "import",
                    lambda: self.import_bundle_to_group(group))
        menu.addSeparator()
        menu_action(menu, "删除分组", "delete", lambda: self.remove_group(group))
        menu.exec(btn.mapToGlobal(pos))

    def _show_profile_menu(self, name: str, btn, pos: QPoint):
        menu = QMenu(self)
        menu_action(menu, "重命名脚本", "rename", lambda: self.rename_profile(name))
        menu_action(menu, "复制脚本", "copy", lambda: self._copy_profile_to_clipboard(name))
        menu.addSeparator()
        menu_action(menu, "删除脚本", "delete", lambda: self.delete_profile(name))
        menu.exec(btn.mapToGlobal(pos))

    def _show_sidebar_blank_menu(self, pos: QPoint):
        widget = self.sender() if isinstance(self.sender(), QWidget) else self
        menu = QMenu(self)
        menu_action(menu, "新增分组", "add", lambda: self.add_group())
        menu_action(menu, "新增脚本", "add", lambda: self._prompt_new_profile())
        menu.addSeparator()
        menu_action(menu, "整理识别图", "tidy", self._reconcile_templates_dialog)
        menu_action(menu, "清理未引用识别图", "clean", self._cleanup_unused_templates_dialog)
        menu.exec(widget.mapToGlobal(pos))

    def _reconcile_templates_dialog(self):
        report = config.reconcile_orphan_templates()
        if not report:
            QMessageBox.information(self, "整理识别图", "没有需要归位的历史识别图。")
            return
        detail = "\n".join(f"• {src} → {dst}（{cnt} 张）" for src, dst, cnt in report[:12])
        QMessageBox.information(
            self, "整理识别图", f"已按规则引用整理 {len(report)} 处历史识别图：\n{detail}"
        )
        self.statusBar().showMessage(f"已整理 {len(report)} 处历史识别图")

    def _cleanup_unused_templates_dialog(self):
        unused = config.find_unused_template_images()
        action_only = config.find_action_only_templates()
        if not unused:
            QMessageBox.information(
                self, "清理未引用识别图",
                "没有未被引用的识别图。"
                + (f"（另有 {len(action_only)} 张「点击图片」动作目标图已自动保留）" if action_only else ""),
            )
            return
        base = config.templates_root()
        preview = "\n".join(str(p.relative_to(base)) for p in unused[:8])
        reply = QMessageBox.question(
            self, "清理未引用识别图",
            f"发现 {len(unused)} 张未被任何脚本识别或动作引用的图片：\n{preview}"
            + ("\n…" if len(unused) > 8 else "")
            + (f"\n\n另有 {len(action_only)} 张动作目标图已自动排除。" if action_only else "")
            + "\n\n确定归档并删除这些图片吗？原图会先存入 backups/deleted_templates/。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        with config.backup_context("批量清理未引用识别图", high_risk=True):
            removed = config.cleanup_unused_templates()
        self.statusBar().showMessage(f"已归档并清理 {removed} 张未引用识别图")

    def _prompt_new_profile(self, group: str = ""):
        name, ok = QInputDialog.getText(self, "新增脚本", "脚本名称：")
        if not ok:
            return
        name = str(name).strip()
        if not name:
            return
        if not group:
            groups = config.nav_groups(self.nav)
            if not groups:
                QMessageBox.warning(self, "新增脚本", "请先新增一个分组。")
                return
            default = "日常" if "日常" in groups else groups[0]
            target, ok2 = QInputDialog.getItem(
                self, "新增脚本", "所属分组：", groups, groups.index(default), False
            )
            if not ok2:
                return
            group = target
        self.add_profile(name, group)

    def _copy_profile_to_clipboard(self, name: str):
        if name not in self.profiles:
            return
        page = self.pages.get(name)
        if page is not None:
            self.save_profile(name, page.current_config())
        self._script_clipboard = name
        self.statusBar().showMessage(f"已复制脚本「{name}」，可在任意分组右键粘贴")

    def _unique_copy_name(self, src: str) -> str:
        base = f"{src} 副本"
        if base not in self.profiles and base not in config.nav_all_listed(self.nav):
            return base
        i = 2
        while (f"{base}{i}" in self.profiles
               or f"{base}{i}" in config.nav_all_listed(self.nav)):
            i += 1
        return f"{base}{i}"

    def _paste_profile_to_group(self, group: str):
        src = self._script_clipboard
        if not src or src not in self.profiles:
            self._script_clipboard = ""
            QMessageBox.information(
                self, "粘贴脚本", "剪贴板中没有可粘贴的脚本，请先右键某个脚本选择「复制脚本」。"
            )
            return
        dst = self._unique_copy_name(src)
        self.clone_profile(src, dst, group)

    def export_group_profiles(self, group: str):
        children = [n for n in config.nav_children(self.nav, group) if n in self.profiles]
        if not children:
            QMessageBox.information(self, "导出脚本", f"分组「{group}」中没有脚本可导出。")
            return
        for name in children:
            page = self.pages.get(name)
            if page is not None:
                self.save_profile(name, page.current_config())
        default = f"ShiYang_{group}_{datetime.now():%Y%m%d}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出分组脚本", default, "ShiYang 配置包 (*.zip)")
        if not path:
            return
        try:
            manifest = config.export_config_bundle(Path(path), children, False)
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))
            return
        self.statusBar().showMessage(
            f"已导出「{group}」分组 {len(manifest['profiles'])} 个脚本 -> {path}"
        )

    def import_bundle_to_group(self, group: str):
        path, _ = QFileDialog.getOpenFileName(self, "导入脚本", "", "ShiYang 配置包 (*.zip)")
        if not path:
            return
        reply = QMessageBox.question(
            self, "导入脚本",
            f"包内脚本将归入「{group}」分组；与现有脚本重名时自动另存为副本，不覆盖原脚本。\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            with config.backup_context("导入脚本到分组", high_risk=True):
                config.create_high_risk_snapshot("导入脚本前")
                result = config.import_config_bundle(
                    Path(path), import_global=False, rename_conflicts=True, restore_nav=False
                )
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            QMessageBox.warning(self, "导入失败", str(e))
            return
        # 脚本已落盘：后续归入分组/迁移识别图目录是独立阶段，失败不能再误报“导入失败”。
        # 先在导航副本上安置并保存，成功后才提交到内存导航，避免内存与磁盘不一致。
        try:
            new_nav = copy.deepcopy(self.nav)
            for name in result["profiles"]:
                _kind, parent = config.nav_place(new_nav, name, group)
                config.move_profile_template_dir(name, parent, nav=new_nav)
            config.save_nav(new_nav)
        except (ValueError, OSError) as e:
            self.apply_import_result(result)
            QMessageBox.warning(
                self, "分组归位失败",
                f"脚本已成功导入，但归入「{group}」分组时出错：\n{e}\n\n"
                "脚本已保留，可在左侧导航栏中手动拖动到目标分组。",
            )
            self.statusBar().showMessage(
                f"已导入 {len(result['profiles'])} 个脚本，但分组归位失败"
            )
            return
        self.nav = new_nav
        self.apply_import_result(result)
        self.statusBar().showMessage(
            f"已导入 {len(result['profiles'])} 个脚本、{result['templates']} 张识别图到「{group}」分组"
        )

    def _handle_nav_drop(self, src_kind: str, src_name: str,
                         dst_kind: str, dst_name: str, before: bool):
        nav = self.nav
        if src_kind == "group":
            if dst_kind != "group" or src_name not in config.nav_groups(nav):
                return
            if config.nav_move_group_to(nav, src_name, dst_name, before):
                config.save_nav(nav)
                self._rebuild_nav()
                self.statusBar().showMessage(f"已将分组「{src_name}」拖动排序")
            return
        if src_kind != "profile" or src_name not in self.profiles:
            return
        if dst_kind == "group":
            target_group, target_name = dst_name, ""
        elif dst_kind == "profile":
            _kind, target_group = config.nav_owner(nav, dst_name, prefer_child=True)
            if not target_group:
                return
            target_name = dst_name
        else:
            return
        old_kind, old_group = config.nav_owner(nav, src_name, prefer_child=True)
        if not config.nav_move_child_to(nav, src_name, target_group, target_name, before):
            return
        config.save_nav(nav)
        if old_kind == "child" and old_group != target_group:
            config.move_profile_template_dir(src_name, target_group, nav=nav)
        self._rebuild_nav()
        self.statusBar().showMessage(
            f"已将脚本「{src_name}」移动到「{target_group}」分组"
            if old_group != target_group
            else f"已调整脚本「{src_name}」在「{target_group}」中的顺序"
        )

    # --- 侧栏导航 ---
    def toggle_group(self, group: str):
        """展开 / 收起指定分组的脚本列表"""
        expanded_map = self.nav.setdefault("expanded", {})
        state = not bool(expanded_map.get(group, False))
        expanded_map[group] = state
        if group == "日常":
            self.nav["daily_expanded"] = state
            self._daily_expanded = state
        config.save_nav(self.nav)
        entry = self.group_widgets.get(group)
        if entry:
            btn, child_box, _layout = entry
            btn.setChecked(state)
            child_box.setHidden(not state)

    def toggle_daily(self):
        self.toggle_group("日常")

    def add_profile(self, name: str, group="") -> bool:
        """新增脚本：group 为分组名（兼容旧 daily / child:xxx 写法）；没有分组时先提示新建"""
        groups = config.nav_groups(self.nav)
        if not groups:
            QMessageBox.warning(self, "新增脚本", "请先新增一个分组。")
            return False
        if name in config.SYSTEM_NAMES or name in groups:
            QMessageBox.warning(self, "名称不可用", f"「{name}」为系统或分组保留名称，请换一个。")
            return False
        if name in self.profiles or name in config.nav_all_listed(self.nav):
            QMessageBox.warning(self, "已存在", f"「{name}」已存在。")
            return False
        if not config.valid_profile_name(name):
            QMessageBox.warning(self, "名称不可用", "脚本名不能包含 \\ / : * ? \" < > | 等字符。")
            return False
        self.profiles[name] = config.new_profile()
        self.pages[name] = ProfilePage(name, self.profiles[name], self)
        self.stacked.addWidget(self.pages[name])
        _kind, parent = config.nav_place(self.nav, name, group)
        self.profiles = config.save_profiles_merged({name: self.profiles[name]})
        config.save_nav(self.nav)
        config.profile_template_dir(name, nav=self.nav)
        config.move_profile_template_dir(name, parent, nav=self.nav)
        self._rebuild_nav()
        self.refresh_bind_status()
        self.refresh_run_profile_combos()
        self.select_page(name)
        self.statusBar().showMessage(f"已新增脚本「{name}」，归属「{parent}」分组")
        return True

    def add_daily_item(self, name: str):
        self.add_profile(name, "日常")

    def remove_daily_item(self, name: str):
        """仅从当前分组移出脚本，保留脚本配置与识别图（识别图移入 _未分组 目录）"""
        kind, parent = config.nav_remove(self.nav, name, prefer_child=True)
        if kind == "":
            return
        config.save_nav(self.nav)
        config.move_profile_template_dir(name, config.UNGROUPED_GROUP, nav=self.nav)
        self._rebuild_nav()
        self.statusBar().showMessage(
            f"已从「{parent}」分组移出脚本「{name}」（脚本配置保留）"
        )

    def rename_profile(self, old: str, new: str = "") -> bool:
        """脚本改名：先落盘当前编辑，再事务同步配置/识别图/导航/跨脚本引用"""
        if old not in self.profiles:
            return False
        page = self.pages.get(old)
        if page is not None and page.is_running():
            QMessageBox.warning(self, "无法改名", f"脚本「{old}」正在运行，请先停止后再改名。")
            return False
        if not new:
            new, ok = QInputDialog.getText(self, "重命名脚本", "新名称：", text=old)
            if not ok:
                return False
            new = str(new).strip()
            if not new or new == old:
                return False
        if page is not None:
            self.save_profile(old, page.current_config())
        ok, err, refs = config.rename_profile(old, new)
        if not ok:
            QMessageBox.warning(self, "重命名失败", err)
            return False
        self.profiles = config.load_profiles()
        for other in self.pages.values():
            if other is not page and other.name in self.profiles:
                other.apply_profile_refs(self.profiles[other.name])
        self.nav = config.load_nav()
        if page is not None:
            self.pages.pop(old, None)
            page.on_renamed(new)
            self.pages[new] = page
        btn = self.nav_buttons.pop(old, None)
        if btn is not None:
            btn.setText(new)
            self.nav_buttons[new] = btn
        self._rebuild_nav()
        self.refresh_run_profile_combos()
        self.statusBar().showMessage(
            f"脚本「{old}」已改名为「{new}」"
            + (f"，同步更新 {refs} 处跨脚本引用" if refs else "")
        )
        if page is not None:
            page.log(f"脚本「{old}」已改名为「{new}」"
                     + (f"，同步更新 {refs} 处跨脚本引用" if refs else ""))
        return True

    # --- 分组容器管理 ---
    def _refresh_after_group_change(self, msg: str):
        config.save_nav(self.nav)
        self._rebuild_nav()
        self.statusBar().showMessage(msg)

    def add_group(self, name: str = "") -> bool:
        if not name:
            name, ok = QInputDialog.getText(self, "新增分组", "分组名称：")
            if not ok:
                return False
            name = str(name).strip()
            if not name:
                return False
        try:
            config.nav_add_group(self.nav, name)
        except ValueError as e:
            QMessageBox.warning(self, "新增分组失败", str(e))
            return False
        self._refresh_after_group_change(f"已新增分组「{name}」，可在其中新增或移入脚本")
        return True

    def rename_group(self, old: str, new: str = "") -> bool:
        if not new:
            new, ok = QInputDialog.getText(self, "重命名分组", "新分组名：", text=old)
            if not ok:
                return False
            new = str(new).strip()
            if not new or new == old:
                return False
        try:
            children = list(config.nav_children(self.nav, old))
            config.nav_rename_group(self.nav, old, new)
        except ValueError as e:
            QMessageBox.warning(self, "重命名分组失败", str(e))
            return False
        for child in children:
            if child in self.profiles:
                config.move_profile_template_dir(child, new, nav=self.nav)
        try:
            (config.templates_root() / old).rmdir()  # 旧分组目录空了才删除
        except OSError:
            pass
        self._refresh_after_group_change(f"分组「{old}」已改名为「{new}」")
        return True

    def remove_group(self, name: str) -> bool:
        children = list(config.nav_children(self.nav, name))
        if children:
            QMessageBox.warning(
                self, "无法删除分组",
                f"分组「{name}」中还有 {len(children)} 个脚本：\n"
                + "、".join(children)
                + "\n\n请先移出或删除这些脚本，再删除分组。",
            )
            return False
        try:
            config.nav_remove_group(self.nav, name)
        except ValueError as e:
            QMessageBox.warning(self, "删除分组失败", str(e))
            return False
        self._refresh_after_group_change(f"已删除空分组「{name}」")
        return True

    def move_group(self, name: str, delta: int) -> bool:
        if not config.nav_move_group(self.nav, name, delta):
            return False
        self._refresh_after_group_change(f"已将分组「{name}」{'上移' if delta < 0 else '下移'}一位")
        return True

    def remove_hidden_profiles(self) -> int:
        """一键清理旧版只从导航移出、配置却仍残留的脚本（运行中脚本跳过）"""
        listed = set(config.nav_all_listed(self.nav))
        hidden = [n for n in self.profiles if n not in listed]
        if not hidden:
            return 0
        box = QMessageBox(self)
        box.setWindowTitle("清理未显示脚本")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"发现 {len(hidden)} 个未显示在导航中的脚本：")
        box.setInformativeText(
            "、".join(hidden)
            + "\n\n这些脚本此前只被移出了侧栏，配置仍保留在程序中。"
            + "确定彻底删除它们的配置与识别图吗？"
        )
        btn_del = box.addButton("全部删除", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_del)
        box.exec()
        if box.clickedButton() is not btn_del:
            return 0
        removed = 0
        for name in hidden:
            # 运行中脚本跳过；允许清空到 0 脚本（与首启空态一致）
            page = self.pages.get(name)
            if page is not None and page.is_running():
                continue
            if self.delete_profile(name, confirm=False, remove_templates=True):
                removed += 1
        if removed:
            self.statusBar().showMessage(f"已清理 {removed} 个未显示脚本及其识别图")
        return removed

    # --- 脚本继承/复制与配置包导入 ---
    def _ensure_profile_page(self, name: str, cfg: dict, group=""):
        """增量更新页面，不重建正在运行的 worker"""
        if name in self.pages:
            self.pages[name].load_config(cfg)
        else:
            page = ProfilePage(name, cfg, self)
            self.pages[name] = page
            self.stacked.addWidget(page)
        self.profiles[name] = cfg
        if config.nav_owner(self.nav, name, prefer_child=True) == ("", ""):
            _kind, target = config.parse_nav_target(self.nav, group)
            if target:
                config.nav_place(self.nav, name, target)
                config.save_nav(self.nav)
                self._rebuild_nav()
        self.refresh_bind_status()

    def clone_profile_dialog(self, src: str):
        if not config.nav_groups(self.nav):
            QMessageBox.warning(self, "复制脚本", "请先新增一个分组，再复制脚本。")
            return
        kind, parent = config.nav_owner(self.nav, src, prefer_child=True)
        groups = config.nav_groups(self.nav)
        default = parent if kind == "child" else ("日常" if "日常" in groups else groups[0])
        dlg = CloneProfileDialog(src, default, self, options=nav_target_options(self.nav))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        dst = dlg.edit_name.text().strip()
        if dst:
            self.clone_profile(src, dst, dlg.combo_group.currentData())

    def clone_profile(self, src: str, dst: str, group="") -> bool:
        if not config.nav_groups(self.nav):
            QMessageBox.warning(self, "复制脚本", "请先新增一个分组，再复制脚本。")
            return False
        try:
            if src in self.pages:
                self.save_profile(src, self.pages[src].current_config())
            _kind, target_group = config.parse_nav_target(self.nav, group)
            cfg, copied = config.clone_profile(src, dst, group=target_group)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "复制脚本失败", str(e))
            return False
        self._ensure_profile_page(dst, cfg, group)
        self.select_page(dst)
        _kind, parent = config.parse_nav_target(self.nav, group)
        self.statusBar().showMessage(
            f"已从「{src}」继承创建「{parent}」分组下的脚本「{dst}」，复制 {copied} 张识别图"
        )
        return True

    def apply_import_result(self, result: dict):
        self.profiles = config.load_profiles()
        self.nav = config.load_nav()
        for name in result["profiles"]:
            if name in self.profiles:
                self._ensure_profile_page(name, self.profiles[name])
                kind, owner = config.nav_owner(self.nav, name, prefer_child=True)
                if kind == "child":
                    config.move_profile_template_dir(name, owner, nav=self.nav)
        if result["global"]:
            self.global_detect_cfg = config.load_global_detect()
            self.global_detect_page.load_config(self.global_detect_cfg)
        self._rebuild_nav()

