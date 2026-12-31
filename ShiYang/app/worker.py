import copy
import random
import time
from dataclasses import dataclass
from pathlib import Path
from PyQt6.QtCore import QThread, pyqtSignal
from . import config, input_sim, window
from .capture import ScreenCapture
from .detector import find_template, load_template
from .runlog import RunLogger


def _is_pure_not_condition(rule: dict) -> bool:
    """判断规则是否为纯 NOT 条件（所有条件项均为 neg，无需正向识别图）。"""
    if str(rule.get("match_mode", "any") or "any").strip().lower() != "expr":
        return False
    cond = rule.get("condition")
    if not isinstance(cond, dict):
        return False

    def _walk(node):
        if not isinstance(node, dict):
            return False
        op = str(node.get("op", "")).strip().upper()
        if op in ("AND", "OR") and isinstance(node.get("terms"), list):
            terms = [t for t in node["terms"] if isinstance(t, dict)]
            return bool(terms) and all(_walk(t) for t in terms)
        return bool(node.get("neg", False))

    return _walk(cond)


@dataclass
class _ActionContext:
    """一次命中后执行动作所需的只读现场；动作处理器不应直接改流程游标"""
    cfg: dict
    rule: dict
    action: dict
    atype: str
    hit_text: str
    cap: ScreenCapture
    hwnd: int
    client: tuple
    region: tuple
    hit: tuple          # (score, x, y, w, h, tpl_idx)
    names: list
    thresholds: list
    action_tpl: object
    action_tpl_name: str
    orig_pos: int
    depth: int
    deadline: object


class AutomationWorker(QThread):
    """顺序执行多步骤规则：命中即动作，未命中达重复检查上限则跳到下一规则，跑完自动停止"""

    log = pyqtSignal(str)
    error = pyqtSignal(str)
    status = pyqtSignal(str)

    MAX_STEPS = 10000  # 跳转形成环时的硬保护

    def __init__(self, cfg: dict, rule_items=None, global_detect=None, parent=None,
                 dry_run: bool = False, profile_name: str = "", profiles_snapshot=None):
        super().__init__(parent)
        self.cfg = cfg                             # 全局字段：hwnd / activate_before_action / interval_ms
        # [(rule_dict, [template_path, ...]), ...]，按界面原始顺序（含禁用项以便跳转定位）
        self.rule_items = list(rule_items or [])
        self.global_detect = global_detect or {}    # 抢占式全局检测配置（含 _template_paths）
        self.dry_run = bool(dry_run)               # 试运行：照常识别与跳转，不置前、不注入输入
        self.profile_name = str(profile_name or "")
        self.profiles_snapshot = copy.deepcopy(profiles_snapshot) if profiles_snapshot else None
        self._runlog = RunLogger(
            enabled=cfg.get("save_logs", True),
            keep_days=cfg.get("log_keep_days", 7),
            profile=self.profile_name,
        )
        self.step_stats = []                       # [{step, name, entered, hits, checks, executed, skipped, bypassed, duration_ms}]
        self.global_stats = {"takeovers": 0, "rules": {}}
        self._running = False
        self._paused = False
        self._log_prefix = ""                      # 子流程日志层级前缀
        self._sub_depth = 0                        # 调用栈深度（一期仅允许 0 -> 1）
        self._steps = 0                            # 整条调用链的总执行步数
        self._global_rules = []                    # [(rule, [模板数组], [文件名]), ...]
        self._global_neg_states = {}               # id(全局规则) -> NOT 连续未出现确认计时状态
        self._missing_by_id = {}                   # id(规则) -> 声明在规则里但本次未能加载的识别图名
        self._last_clamp_warn = 0.0                # 点击点越界夹取提示节流
        self._cooldown_ms = 0
        self._cooldown_until = 0.0
        self._last_act_warn = 0.0
        self._started = 0.0
        self._ended = 0.0
        self._paused_total = 0.0
        self._pause_started = None

    @staticmethod
    def format_elapsed(seconds: float) -> str:
        total = max(0, int(seconds))
        hours, rem = divmod(total, 3600)
        minutes, secs = divmod(rem, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

    def elapsed_seconds(self) -> float:
        """本次有效运行秒数，暂停期间不计时"""
        if not self._started:
            return 0.0
        end = self._ended if self._ended else time.monotonic()
        paused = self._paused_total
        if self._pause_started is not None:
            paused += max(0.0, min(end, time.monotonic()) - self._pause_started)
        return max(0.0, end - self._started - paused)

    def _active_mono(self) -> float:
        """扣除累计暂停时长后的单调时钟，用于按步有效耗时统计"""
        now = time.monotonic()
        paused = self._paused_total
        if self._pause_started is not None:
            paused += max(0.0, now - self._pause_started)
        return now - paused

    def _log(self, text: str):
        """同时推送到界面日志与磁盘日志文件（子流程自动带层级前缀）"""
        line = f"{self._log_prefix}{text}" if self._log_prefix else text
        self.log.emit(line)
        self._runlog.write(line)

    def _error(self, text: str):
        self.error.emit(text)
        self._runlog.write(f"错误：{text}")

    def pause(self):
        if not self._paused:
            self._pause_started = time.monotonic()
        self._paused = True

    def resume(self):
        if self._pause_started is not None:
            self._paused_total += max(0.0, time.monotonic() - self._pause_started)
            self._pause_started = None
        self._paused = False

    def is_paused(self) -> bool:
        return bool(self._paused)

    def _wait_if_paused(self):
        """暂停期间原地等待，不推进步骤、检查次数或延时进度"""
        while self._running and self._paused:
            self.msleep(50)

    def _sleep_interruptible(self, ms: int, deadline=None):
        """分段等待：可随时被停止打断，暂停时冻结剩余等待时间；deadline 为有效单调时钟超时点"""
        waited = 0
        while self._running and waited < ms:
            if deadline is not None and self._active_mono() >= deadline:
                return False
            if self._paused:
                self._wait_if_paused()
                continue
            chunk = min(50, ms - waited)
            self.msleep(chunk)
            waited += chunk
        return not (deadline is not None and self._active_mono() >= deadline)

    def resolve_target(self):
        """按已绑定句柄解析客户区；窗口关闭、最小化或句柄被复用给其他进程后返回 None"""
        hwnd = int(self.cfg.get("hwnd", 0) or 0)
        expected_pid = int(self.cfg.get("hwnd_pid", 0) or 0)
        if not hwnd or not window.matches_pid(hwnd, expected_pid):
            return None
        try:
            client = window.client_rect(hwnd)
        except OSError:
            return None
        if client[2] <= 0 or client[3] <= 0:
            return None
        return hwnd, window.title(hwnd), client

    @staticmethod
    def _remap_after_delay(old_client, old_region, hit, new_client):
        """命中延时结束后按新客户区重映射限制区域与命中框，返回 (region, hit)。

        窗口尺寸未变：保持原偏移与尺寸（按新客户区夹取），与原行为一致；
        窗口被缩放：区域与命中框按新/旧客户区比例同比缩放并夹到新客户区内，
        避免沿用旧宽高导致点击点落到限制区域或窗口之外。
        """
        ocx, ocy, ocw, och = (int(v) for v in old_client)
        ncx, ncy, ncw, nch = (int(v) for v in new_client)
        if ncw <= 0 or nch <= 0:
            return old_region, hit
        scale = ocw > 0 and och > 0 and (ncw != ocw or nch != och)
        if scale:
            sx, sy = ncw / ocw, nch / och
            rx = int(round((old_region[0] - ocx) * sx))
            ry = int(round((old_region[1] - ocy) * sy))
            rw = max(1, int(round(old_region[2] * sx)))
            rh = max(1, int(round(old_region[3] * sy)))
        else:
            sx = sy = 1.0
            rx = int(old_region[0] - ocx)
            ry = int(old_region[1] - ocy)
            rw = int(old_region[2])
            rh = int(old_region[3])
        rx = max(0, min(rx, ncw - 1))
        ry = max(0, min(ry, nch - 1))
        rw = max(1, min(rw, ncw - rx))
        rh = max(1, min(rh, nch - ry))
        region = (ncx + rx, ncy + ry, rw, rh)
        score, hx, hy, hw, hh, tpl_idx = hit
        if scale and (hw > 0 or hh > 0):
            nx = int(round(hx * sx))
            ny = int(round(hy * sy))
            nw = max(1, int(round(hw * sx)))
            nh = max(1, int(round(hh * sy)))
        else:
            nx, ny, nw, nh = int(hx), int(hy), int(hw), int(hh)
        if nw > 0 or nh > 0:
            nx = max(0, min(nx, rw - 1))
            ny = max(0, min(ny, rh - 1))
            nw = max(0, min(nw, rw - nx))
            nh = max(0, min(nh, rh - ny))
        return region, (score, nx, ny, nw, nh, tpl_idx)

    @staticmethod
    def _fixed_client_point(action):
        """取动作里显式配置的客户区固定点击点 [x, y]；未配置或非法返回 None"""
        point = action.get("click_point") if isinstance(action, dict) else None
        if not (isinstance(point, (list, tuple)) and len(point) == 2):
            return None
        try:
            return int(point[0]), int(point[1])
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _client_region(region, cw, ch):
        """把相对客户区的 [x,y,w,h] 归一化并裁剪到客户区内；宽高 0 表示剩余全部"""
        x, y, w, h = (max(0, int(v)) for v in (region or [0, 0, 0, 0]))
        x = min(x, cw - 1)
        y = min(y, ch - 1)
        w = cw - x if w <= 0 else min(w, cw - x)
        h = ch - y if h <= 0 else min(h, ch - y)
        return x, y, max(1, w), max(1, h)

    @staticmethod
    def _crop_client(full, client, cfg_region):
        """从整块客户区截图中裁出某条规则的限制区域，避免重复抓屏"""
        cx, cy, _cw, _ch = client
        rx, ry, rw, rh = AutomationWorker._client_region(cfg_region, client[2], client[3])
        return full[ry:ry + rh, rx:rx + rw], (cx + rx, cy + ry, rw, rh)

    @staticmethod
    def _match_rule(full, client, rule, templates, names, thresholds,
                    neg_state=None, neg_confirm_ms=0, log_fn=None, now=None,
                    unavailable=None):
        """逐图按各自限制区域裁剪并匹配，返回 (命中, 命中图对应的屏幕区域)

        命中元组中的 x/y 为该图限制区域内的坐标；缺省区域的图使用整个客户区。
        match_mode: any=任一命中(默认) / all=全部命中 / expr=按 condition 的 AND/OR/NOT 组合。
        每帧每张图只匹配一次并缓存；纯 NOT 条件成立时返回虚拟命中 (1.0, 0,0,0,0, -1)。
        unavailable: 声明在规则里但本次加载失败的图名集合——缺失图不能当作“未出现”让 NOT 成立。
        """
        overrides = rule.get("template_regions") or {}
        default_region = [0, 0, 0, 0]
        default_thr = float(rule.get("threshold", 0.85))
        full_region = (client[0], client[1], client[2], client[3])
        cache = {}  # 图名 -> (带图序号的命中或 None, 屏幕区域, 阈值)
        for idx, tpl in enumerate(templates):
            name = names[idx]
            cfg_region = overrides.get(name) if isinstance(overrides, dict) else None
            screen, region = AutomationWorker._crop_client(full, client, cfg_region or default_region)
            thr = thresholds[idx] if idx < len(thresholds) else default_thr
            hit = find_template(screen, tpl, thr)
            cache[name] = ((*hit, idx) if hit else None, region, thr)
        best, best_region = None, full_region
        detail = ""

        def _best_of(pairs):
            chosen, chosen_region = None, full_region
            for score_hit, reg in pairs:
                if score_hit and (chosen is None or score_hit[0] > chosen[0]):
                    chosen, chosen_region = score_hit, reg
            return chosen, chosen_region

        mode = str(rule.get("match_mode", "any") or "any").strip().lower()
        if mode == "all" and templates:
            pairs = [(cache[names[i]][0], cache[names[i]][1]) for i in range(len(templates))]
            if all(p[0] for p in pairs):
                best, best_region = _best_of(pairs)
            detail = "全部命中(AND)"
        elif mode == "expr" and isinstance(rule.get("condition"), dict):
            now = time.monotonic() if now is None else now
            state = neg_state if isinstance(neg_state, dict) else {}

            def _eval(node):
                if not isinstance(node, dict):
                    return False, None, "", full_region
                op = str(node.get("op", "")).strip().upper()
                if op in ("AND", "OR") and isinstance(node.get("terms"), list):
                    results = [_eval(t) for t in node["terms"] if isinstance(t, dict)]
                    if not results:
                        return False, None, "", full_region
                    matched = (
                        all(r[0] for r in results) if op == "AND"
                        else any(r[0] for r in results)
                    )
                    positives = [(r[1], r[3]) for r in results if r[0] and r[1] is not None]
                    b, r = _best_of(positives) if positives else (None, full_region)
                    return matched, b, f"{op}(" + " / ".join(r_[2] for r_ in results) + ")", r
                name = str(node.get("name", "")).strip()
                neg = bool(node.get("neg", False))
                if unavailable and name in unavailable:
                    # 声明在规则里但本次没能加载的识别图：缺失不等同于“未出现”，NOT 也不成立
                    return False, None, f"{name}(图片缺失)", full_region
                in_cache = name in cache
                if in_cache:
                    score_hit, region, thr = cache[name]
                else:
                    score_hit, region, thr = None, full_region, default_thr
                absent = score_hit is None
                ok = not absent
                if neg and neg_confirm_ms > 0:
                    if not absent:
                        state.pop(name, None)
                        ok = False
                    elif name not in state:
                        state[name] = now
                        ok = False
                    else:
                        ok = (now - state[name]) * 1000 >= neg_confirm_ms
                elif neg:
                    ok = absent
                if not in_cache:
                    base = f"{name}(无图)"
                elif score_hit:
                    base = f"{name} {score_hit[0]:.3f}≥{thr:.2f}"
                else:
                    base = f"{name} <{thr:.2f}"
                if neg:
                    return ok, None, f"{base} {'✓' if ok else '✗'}(NOT)", region
                return ok, score_hit, f"{base} {'✓' if ok else '✗'}", region

            node = rule["condition"]
            op = str(node.get("op", "AND")).strip().upper()
            results = [_eval(t) for t in node.get("terms", []) if isinstance(t, dict)]
            if results:
                matched = (
                    all(r[0] for r in results) if op == "AND"
                    else any(r[0] for r in results)
                )
                positives = [(r[1], r[3]) for r in results if r[0] and r[1] is not None]
                best, best_region = _best_of(positives) if positives else (None, full_region)
                detail = f"{op}(" + " / ".join(r[2] for r in results) + ")"
                if not matched:
                    best = None
                elif best is None:
                    best = (1.0, 0, 0, 0, 0, -1)  # 纯 NOT 条件成立：虚拟命中
        else:
            pairs = [(cache[names[i]][0], cache[names[i]][1]) for i in range(len(templates))]
            best, best_region = _best_of(pairs)
        if log_fn and detail and best is not None:
            log_fn(f"组合判定 {detail} → 命中")
        return best, best_region

    def _load_action_image(self, action: dict, profile: str, prefix: str = ""):
        """加载 click_image 动作的目标图片；返回 (模板数组, 文件名) 或 (None, '')"""
        if str(action.get("type", "")) != "click_image":
            return None, ""
        name = str(action.get("action_template") or "").strip()
        if not name:
            self._log(f"{prefix}动作设为「点击图片」，但尚未设置目标图片")
            return None, ""
        try:
            path = config.resolve_template(name, profile)
            return load_template(path), Path(path).name
        except Exception as e:
            self._log(f"{prefix}动作目标图片「{name}」加载失败：{e}")
            return None, ""

    @staticmethod
    def resolve_action_image_point(region, x, y, w, h, action: dict):
        """以命中动作目标图左上角为基准，取目标图内点击点（未设为图中心）+ 固定/随机偏移"""
        point = action.get("action_click_point")
        base_x = base_y = None
        if isinstance(point, (list, tuple)) and len(point) == 2:
            try:
                base_x, base_y = int(point[0]), int(point[1])
            except (TypeError, ValueError):
                pass
        if base_x is None:
            base_x, base_y = w // 2, h // 2
        try:
            fix_x = int(action.get("offset_x", 0) or 0)
            fix_y = int(action.get("offset_y", 0) or 0)
        except (TypeError, ValueError):
            fix_x = fix_y = 0
        dx, dy = AutomationWorker._random_offset(action)
        return region[0] + x + base_x + fix_x + dx, region[1] + y + base_y + fix_y + dy

    def _find_action_target(self, cap, action: dict, action_tpl, allow_global: bool = True,
                            step_no: int = 0, deadline=None):
        """在动作专属限制区域内查找要点击的目标图片，最长等待 action_wait_ms。

        返回 (score, x, y, w, h, screen_region, client) 或 None；
        x/y/w/h 为裁剪区域内的命中矩形，screen_region 为该区域在屏幕上的位置。
        """
        if action_tpl is None:
            return None
        try:
            thr = float(action.get("action_threshold", 0.85) or 0.85)
        except (TypeError, ValueError):
            thr = 0.85
        try:
            wait_ms = max(0, min(60000, int(action.get("action_wait_ms", 3000) or 0)))
        except (TypeError, ValueError):
            wait_ms = 3000
        try:
            poll_ms = max(30, min(200, int(self.cfg.get("interval_ms", 200))))
        except (TypeError, ValueError):
            poll_ms = 100
        action_deadline = self._active_mono() + wait_ms / 1000.0
        while self._running:
            if deadline is not None and self._active_mono() >= deadline:
                return None
            if self._paused:
                self._wait_if_paused()
                continue
            target = self.resolve_target()
            if target is None:
                return None
            hwnd, _title, client = target
            full = cap.grab((client[0], client[1], client[2], client[3]))
            if allow_global and self._try_global(full, client, hwnd, step_no, cap=cap):
                # 被全局抢占后重新计时，避免弹窗遮挡期间误判目标图超时
                action_deadline = self._active_mono() + wait_ms / 1000.0
                continue
            screen, region = self._crop_client(full, client, action.get("action_region"))
            hit = find_template(screen, action_tpl, thr)
            if hit:
                return (*hit, region, client)
            now = self._active_mono()
            if now >= action_deadline:
                return None
            self.msleep(min(poll_ms, max(20, int((action_deadline - now) * 1000))))
        return None

    def _load_global_rules(self):
        """加载启用中的全局检测规则与识别图（全部来自 assets/templates/_global/）"""
        gd = self.global_detect or {}
        try:
            self._cooldown_ms = max(0, min(60000, int(gd.get("cooldown_ms", 800) or 0)))
        except (TypeError, ValueError):
            self._cooldown_ms = 800
        self._cooldown_until = 0.0
        self._global_rules = []
        self._global_neg_states = {}
        self._missing_by_id = {}
        if not gd.get("enabled", True):
            return
        resolved_paths = gd.get("_template_paths") or []
        for rule in gd.get("rules", []):
            if not rule.get("enabled", True):
                continue
            loaded, names, thresholds = [], [], []
            default_thr = float(rule.get("threshold", 0.90))
            overrides = rule.get("template_thresholds") or {}
            for idx, name in enumerate(rule.get("templates", [])):
                path = resolved_paths[idx] if idx < len(resolved_paths) else None
                if not path:
                    try:
                        path = config.resolve_template(name, config.GLOBAL_TEMPLATE_DIR)
                    except (FileNotFoundError, OSError):
                        self._log(f"[全局] 找不到识别图「{name}」，已跳过该图")
                        continue
                try:
                    loaded.append(load_template(path))
                    fname = Path(path).name
                    names.append(fname)
                    try:
                        thresholds.append(float(overrides.get(fname, default_thr)))
                    except (TypeError, ValueError):
                        thresholds.append(default_thr)
                except Exception as e:
                    self._log(f"[全局] 识别图「{Path(path).name}」加载失败：{e}")
            pure_not = _is_pure_not_condition(rule)
            missing = {
                str(n) for n in (rule.get("templates") or [])
                if Path(str(n)).name not in set(names)
            }
            if missing:
                self._missing_by_id[id(rule)] = missing
            if loaded or pure_not:
                if pure_not and not loaded:
                    self._log(
                        f"[全局] 规则「{rule.get('name', '') or '未命名'}」为纯 NOT 条件，"
                        "无需识别图即可生效"
                    )
                action_tpl, action_tpl_name = self._load_action_image(
                    rule.get("action", {}), config.GLOBAL_TEMPLATE_DIR, "[全局] "
                )
                self._global_rules.append((rule, loaded, names, thresholds, action_tpl, action_tpl_name))
        if self._global_rules:
            self._log(
                f"[全局] 已启用 {len(self._global_rules)} 条规则，"
                f"命中后冷却 {self._cooldown_ms}ms，执行完返回原步骤继续"
            )

    def _can_inject(self, hwnd, cfg: dict, method: str, action_word: str = "本次点击"):
        """注入前校验（普通步骤与全局接管共用）：返回 (是否允许注入, 需记录的警告文本)。

        开启「动作前置」时要求置前成功；关闭时 SendInput 仍作用于真实前台窗口，
        要求目标窗口就是前台窗口，否则跳过以免误点到其他窗口。message 直投目标句柄不受限。
        警告按 2 秒节流，避免每个轮询周期刷屏。
        """
        if cfg.get("activate_before_action", True):
            # 未开启 Alt 兜底时按单参数调用，保持与外部/测试替身 window.activate(hwnd) 的兼容
            activated = (
                window.activate(hwnd, allow_alt_tap=True)
                if cfg.get("activate_alt_tap", False)
                else window.activate(hwnd)
            )
            if activated:
                return True, ""
            if time.monotonic() - self._last_act_warn > 2.0:
                self._last_act_warn = time.monotonic()
                return False, (
                    f"警告：游戏窗口置前失败，已跳过{action_word}（避免误点到其他窗口）。"
                    "请右键以管理员身份运行本工具，或先手动点一下游戏窗口。"
                )
            return False, ""
        if method == "sendinput" and not window.is_foreground(hwnd):
            if time.monotonic() - self._last_act_warn > 2.0:
                self._last_act_warn = time.monotonic()
                return False, (
                    f"警告：已关闭「执行动作前自动置前」且游戏窗口当前不在前台，已跳过{action_word}"
                    "（避免误点到其他窗口）；请先切回游戏窗口，或重新开启自动置前。"
                )
            return False, ""
        return True, ""

    @staticmethod
    def _clamp_to_client(x, y, client):
        """把最终屏幕点击点夹取到目标窗口客户区内，返回 (x, y, 是否发生夹取)"""
        try:
            cx, cy, cw, ch = (int(v) for v in client)
        except (TypeError, ValueError):
            return x, y, False
        if cw <= 0 or ch <= 0:
            return x, y, False
        nx = max(cx, min(cx + cw - 1, int(x)))
        ny = max(cy, min(cy + ch - 1, int(y)))
        return nx, ny, (nx != int(x) or ny != int(y))

    def _resolve_action_click(self, client, region, hit, names, action, action_tpl,
                              action_tpl_name, cap, step_no: int, deadline=None, prefix: str = ""):
        """解析动作的最终点击点（普通步骤与全局接管共用的唯一入口）。

        返回 (abs_x, abs_y, target_desc, skip_reason)；skip_reason 非空表示跳过本次点击。
        所有点击坐标都会夹取到目标窗口客户区内，避免偏移/随机量过大或窗口部分移出屏幕时
        把点击落到任务栏、桌面或其它窗口上。
        """
        score, x, y, w, h, tpl_idx = hit
        tpl_name = names[tpl_idx] if 0 <= tpl_idx < len(names) else ""
        atype = str(action.get("type", "click"))
        target_desc = ""
        if atype == "click_image":
            # 先识别动作专属的目标图片，再点击目标图片（可带独立限制区域与等待）
            if cap is None:
                with ScreenCapture() as own_cap:
                    found = self._find_action_target(
                        own_cap, action, action_tpl, allow_global=False, step_no=step_no,
                        deadline=deadline,
                    )
            else:
                found = self._find_action_target(
                    cap, action, action_tpl, allow_global=False, step_no=step_no,
                    deadline=deadline,
                )
            if found is None:
                return None, None, "", (
                    "未找到动作目标图片"
                    f"「{action_tpl_name or action.get('action_template', '') or '未设置'}」，"
                    "跳过本次点击"
                )
            score2, ax, ay, aw, ah, a_region, _found_client = found
            abs_x, abs_y = self.resolve_action_image_point(a_region, ax, ay, aw, ah, action)
            try:
                thr2 = float(action.get("action_threshold", 0.85) or 0.85)
            except (TypeError, ValueError):
                thr2 = 0.85
            target_desc = f"点击图片「{action_tpl_name}」({score2:.3f} ≥ {thr2:.2f})"
        else:
            point_action = action
            if tpl_idx < 0 and atype == "click":
                # 纯 NOT 命中没有识别图可作基准：必须显式配置客户区固定点击点，否则跳过
                if self._fixed_client_point(action) is None:
                    return None, None, "", (
                        "纯 NOT 条件没有命中识别图，且未配置固定点击点，已跳过本次点击"
                        "（请把动作坐标改为「固定窗口」并选取点击位置）"
                    )
                point_action = {**action, "click_basis": "client"}
            abs_x, abs_y = self.resolve_action_point(
                client, region, x, y, w, h, point_action, tpl_name
            )
        if atype in ("click", "click_image"):
            abs_x, abs_y, clamped = self._clamp_to_client(abs_x, abs_y, client)
            if clamped:
                now = time.monotonic()
                last = getattr(self, "_last_clamp_warn", 0.0)
                if now - last > 2.0:
                    self._last_clamp_warn = now
                    self._log(
                        f"{prefix}提示：计算出的点击点超出游戏客户区，已夹取到客户区内 "
                        f"@ ({abs_x}, {abs_y})（请检查点击偏移/随机范围是否过大）"
                    )
        return abs_x, abs_y, target_desc, ""

    def _try_global(self, full, client, hwnd, step_no: int, cap=None) -> bool:
        """用同一张客户区截图优先匹配全局规则；命中即执行动作并进入冷却，返回是否接管。

        与普通步骤共用同一套保护：纯 NOT 点击基准校验、注入前前台校验、延时后窗口几何重映射。
        """
        if not self._global_rules or self._active_mono() < self._cooldown_until or not self._running:
            return False
        states = getattr(self, "_global_neg_states", None)
        if states is None:
            states = self._global_neg_states = {}
        missing_map = getattr(self, "_missing_by_id", {})
        for rule, templates, names, thresholds, action_tpl, action_tpl_name in self._global_rules:
            try:
                g_confirm_ms = max(0, min(60000, int(rule.get("not_confirm_ms", 0) or 0)))
            except (TypeError, ValueError):
                g_confirm_ms = 0
            hit, g_region = self._match_rule(
                full, client, rule, templates, names, thresholds,
                neg_state=states.setdefault(id(rule), {}),
                neg_confirm_ms=g_confirm_ms,
                unavailable=missing_map.get(id(rule)),
                log_fn=self._log, now=self._active_mono(),
            )
            if not hit:
                continue
            score, x, y, w, h, tpl_idx = hit
            gname = str(rule.get("name", "") or "全局规则")
            has_tpl = 0 <= tpl_idx < len(names)
            tpl_label = names[tpl_idx] if has_tpl else "纯 NOT 条件"
            thr = thresholds[tpl_idx] if 0 <= tpl_idx < len(thresholds) else 1.0
            hit_desc = (
                f"命中「{tpl_label}」({score:.3f} ≥ {thr:.2f})" if has_tpl
                else f"纯 NOT 条件成立({score:.3f})"
            )

            def _count_takeover():
                self.global_stats["takeovers"] += 1
                self.global_stats["rules"][gname] = self.global_stats["rules"].get(gname, 0) + 1

            self._log(
                f"[全局] {hit_desc}，"
                f"接管第 {step_no} 步（当前步骤上下文已冻结）"
            )
            try:
                delay_ms = max(0, min(60000, int(rule.get("delay_ms", 0) or 0)))
            except (TypeError, ValueError):
                delay_ms = 0
            if delay_ms > 0:
                old_client, old_region = client, g_region
                self._sleep_interruptible(delay_ms)
                if not self._running:
                    return True
                target = self.resolve_target()
                if target is None:
                    self._log("[全局] 命中延时后已绑定的游戏窗口失效，跳过本次全局动作")
                    # 与其它跳过分支口径一致：进入冷却并返回“已接管”，避免每轮立即重复命中
                    if self._cooldown_ms > 0:
                        self._cooldown_until = self._active_mono() + self._cooldown_ms / 1000.0
                        self._log(f"[全局] 冷却 {self._cooldown_ms}ms，返回第 {step_no} 步继续")
                    return True
                hwnd, _title, client = target
                # 延时期间窗口可能被移动/缩放：按新客户区重映射限制区域与命中框
                g_region, hit = self._remap_after_delay(old_client, old_region, hit, client)
                score, x, y, w, h, tpl_idx = hit
            action = rule.get("action", {})
            atype = str(action.get("type", "click"))
            delay_text = f"（延时 {delay_ms}ms）" if delay_ms > 0 else ""
            if atype != "none":
                method = str(action.get("injection") or "").strip().lower()
                if method not in ("sendinput", "message"):
                    method = self.cfg.get("input_method", "sendinput")
                abs_x, abs_y, target_desc, skip_reason = self._resolve_action_click(
                    client, g_region, hit, names, action, action_tpl, action_tpl_name,
                    cap, step_no, None, prefix="[全局] ",
                )
                if skip_reason:
                    self._log(f"[全局] {hit_desc}，但{skip_reason}")
                elif self.dry_run:
                    _count_takeover()
                    self._log(
                        f"[全局·试运行] 拟执行 {target_desc or atype}{delay_text}"
                        f" @ ({abs_x}, {abs_y}) [{method}]（未注入）"
                    )
                else:
                    allowed, warn = self._can_inject(hwnd, self.cfg, method, "本次全局动作")
                    if warn:
                        self._log("[全局] " + warn)
                    if allowed:
                        _count_takeover()
                        result = self._execute(action, abs_x, abs_y, hwnd, method)
                        self._log(
                            f"[全局] 执行 {target_desc or atype}{delay_text}"
                            f" @ ({abs_x}, {abs_y}) [{method}]"
                        )
                        if isinstance(result, dict) and not result.get("ok", True):
                            self._log("[全局] 警告：输入注入失败 " + str(result.get("error", "")))
            else:
                _count_takeover()
            if self._cooldown_ms > 0:
                self._cooldown_until = self._active_mono() + self._cooldown_ms / 1000.0
            self._log(
                f"[全局] 冷却 {self._cooldown_ms}ms，返回第 {step_no} 步继续"
            )
            return True
        return False

    def _global_poll(self, cap, step_no: int) -> bool:
        """命中延时期间轮询全局规则，避免弹窗在等待中遮挡接下来的点击"""
        if not self._global_rules or self._active_mono() < self._cooldown_until or not self._running:
            return False
        target = self.resolve_target()
        if target is None:
            return False
        hwnd, _title, client = target
        full = cap.grab((client[0], client[1], client[2], client[3]))
        return self._try_global(full, client, hwnd, step_no, cap=cap)

    def _sleep_with_global(self, ms: int, cap, step_no: int, deadline=None):
        """等待 step 的命中延时，期间可被全局检测抢占；全局命中后重新等待完整延时"""
        waited = 0
        while self._running:
            if deadline is not None and self._active_mono() >= deadline:
                return
            if self._paused:
                self._wait_if_paused()
                continue
            if self._global_poll(cap, step_no):
                waited = 0
                continue
            if waited >= ms:
                return
            self.msleep(50)
            waited += 50

    def run(self):
        self._running = True
        self._last_act_warn = 0.0
        self._started = time.monotonic()
        self._ended = 0.0
        self._paused_total = 0.0
        self._pause_started = None
        self._steps = 0
        self._sub_depth = 0
        self._log_prefix = ""
        self.step_stats = []
        self.global_stats = {"takeovers": 0, "rules": {}}
        self._perf_hint_done = False
        self._log(
            f"===== 开始{'试运行' if self.dry_run else '运行'}"
            f"{f'（{self.profile_name}）' if self.profile_name else ''} ====="
        )
        if self.dry_run:
            self._log("[试运行] 仅识别与记录日志，不会置前窗口或注入任何点击/按键")
        self._load_global_rules()
        self._run_flow(self.cfg, self.rule_items, self.profile_name, depth=0)

    def _maybe_log_perf_hint(self, client, active):
        """大屏（≥2K）且多张识别图未限定区域时提示一次性能优化方向，不改变识别逻辑"""
        if getattr(self, "_perf_hint_done", False):
            return
        self._perf_hint_done = True
        try:
            cw, ch = int(client[2]), int(client[3])
        except (TypeError, ValueError, IndexError):
            return
        if cw * ch < 2560 * 1440:
            return
        total = full_frame = 0
        for _orig, rule, _tpls, names, *_rest in active:
            total += len(names)
            regions = rule.get("template_regions") or {}
            for name in names:
                if not (isinstance(regions, dict) and regions.get(name)):
                    full_frame += 1
        if total < 4 or full_frame == 0:
            return
        self._log(
            f"[性能提示] 客户区 {cw}x{ch} 较大，{full_frame}/{total} 张识别图未设置「限制识别区域」，"
            "每轮都在整块客户区上匹配；大屏多图时较占 CPU，建议为规则框选限制区域或调大检查间隔。"
        )

    def _prepare_active(self, rule_items: list, profile_name: str):
        """按界面原始序号加载启用规则的多张识别图，返回 (active, enabled_pos, stats)"""
        active = []       # [(原始序号, rule, [模板数组...], [模板文件名...]), ...]
        enabled_pos = {}  # 原始序号 -> active 下标，用于跳转到指定步骤
        for orig_pos, (rule, paths) in enumerate(rule_items):
            if not rule.get("enabled", True):
                continue
            path_list = [paths] if isinstance(paths, (str, Path)) else list(paths or [])
            loaded = []
            names = []
            failed = []
            for path in path_list:
                try:
                    loaded.append(load_template(path))
                    names.append(Path(path).name)
                except Exception as e:
                    failed.append(f"{Path(path).name}: {e}")
            if failed:
                self._log(f"规则「{rule.get('name', '')}」识别图加载失败：{'; '.join(failed)}")
            if not loaded and not rule.get("jump_only", False) and not _is_pure_not_condition(rule):
                self._log(f"规则「{rule.get('name', '')}」没有可用的识别图，已跳过该规则")
                continue
            missing_map = getattr(self, "_missing_by_id", None)
            if missing_map is None:
                missing_map = self._missing_by_id = {}
            loaded_names = set(names)
            missing = {
                str(n) for n in (rule.get("templates") or [])
                if Path(str(n)).name not in loaded_names
            }
            if missing:
                missing_map[id(rule)] = missing
            else:
                missing_map.pop(id(rule), None)
            default_thr = float(rule.get("threshold", 0.85))
            overrides = rule.get("template_thresholds") or {}
            thresholds = []
            for n in names:
                try:
                    thresholds.append(float(overrides.get(n, default_thr)))
                except (TypeError, ValueError):
                    thresholds.append(default_thr)
            action_tpl, action_tpl_name = self._load_action_image(
                rule.get("action", {}), profile_name,
                f"[{rule.get('name', '') or f'步骤{orig_pos + 1}'}] "
            )
            enabled_pos[orig_pos] = len(active)
            active.append((orig_pos, rule, loaded, names, thresholds, action_tpl, action_tpl_name))
        stats = {
            orig_pos: {
                "step": orig_pos + 1,
                "name": str(rule.get("name", "") or f"步骤{orig_pos + 1}"),
                "entered": 0,
                "hits": 0,
                "checks": 0,
                "executed": 0,
                "skipped": 0,
                "bypassed": 0,
                "duration_ms": 0,
            }
            for orig_pos, rule, *_rest in active
        }
        return active, enabled_pos, stats

    def _run_flow(self, cfg: dict, rule_items: list, profile_name: str,
                  depth: int = 0, deadline=None) -> dict:
        """执行一层副本流程；run_profile 动作会在同一线程内挂起本层并调用子流程"""
        timed_out = False
        ended_by_jump = False
        finished_loops = 0
        active, enabled_pos, stats = self._prepare_active(rule_items, profile_name)
        if not active:
            self._error("没有可用的规则识别图，请先为启用规则截取识别图片。")
            return {"stats": {}, "loops": 0, "executed": 0, "skipped": 0,
                    "ended_by_jump": False, "timed_out": False}

        interval = max(50, int(cfg.get("interval_ms", 200))) / 1000.0
        force_size = bool(cfg.get("force_window_size", False))
        target_w = int(cfg.get("game_width", 0) or 0)
        target_h = int(cfg.get("game_height", 0) or 0)
        loop_enabled = bool(cfg.get("loop_enabled", False))
        loops = max(1, int(cfg.get("loop_count", 1) or 1)) if loop_enabled else 1
        last_sig = None
        checked_elevation = False
        resize_fail = 0
        resize_warned = False
        total_skipped = 0
        total_executed = 0
        step_started = None
        stat = None

        def _close_step():
            nonlocal step_started
            if stat is not None and step_started is not None:
                stat["duration_ms"] += int(max(0.0, self._active_mono() - step_started) * 1000)
                step_started = self._active_mono()

        try:
            with ScreenCapture() as cap:
                for loop_idx in range(loops):
                    if not self._running or (deadline is not None and self._active_mono() >= deadline):
                        timed_out = deadline is not None and self._active_mono() >= deadline
                        break
                    self._wait_if_paused()
                    if not self._running:
                        break
                    pos = 0
                    entered_by_jump = False
                    while self._running and pos < len(active):
                        if deadline is not None and self._active_mono() >= deadline:
                            timed_out = True
                            break
                        self._wait_if_paused()
                        if not self._running:
                            break
                        self._steps += 1
                        if self._steps > self.MAX_STEPS:
                            self._error(
                                f"执行步数超过 {self.MAX_STEPS} 步，已自动停止（请检查跳转设置是否形成循环）。"
                            )
                            self._running = False
                            break
                        _orig_pos, rule, templates, names, thresholds, action_tpl, action_tpl_name = active[pos]
                        stat = stats[_orig_pos]
                        step_started = self._active_mono()
                        # 「仅跳转进入」的步骤不参与顺序流程，避免顺序跑到分支处理时停在无限等待
                        if rule.get("jump_only", False) and not entered_by_jump:
                            total_skipped += 1
                            stat["bypassed"] += 1
                            _close_step()
                            pos += 1
                            continue
                        entered_by_jump = False
                        stat["entered"] += 1
                        # 识别前等待：进入本步后先等画面稳定，不消耗检查上限次数
                        try:
                            pre_wait_ms = max(0, min(60000, int(rule.get("pre_check_delay_ms", 0) or 0)))
                        except (TypeError, ValueError):
                            pre_wait_ms = 0
                        if pre_wait_ms > 0:
                            self._log(f"[{rule.get('name', '')}] 识别前等待 {pre_wait_ms}ms")
                            self._sleep_with_global(pre_wait_ms, cap, _orig_pos + 1, deadline=deadline)
                            if not self._running:
                                break
                        try:
                            limit = max(0, min(9999, int(rule.get("repeat_limit", 0) or 0)))
                        except (TypeError, ValueError):
                            limit = 0
                        # 未勾选上限或上限为 0：一直重复检查直到命中（或用户停止）
                        checks = limit if rule.get("repeat_check", True) and limit > 0 else None
                        try:
                            step_interval = max(0, min(60000, int(rule.get("check_interval_ms", 0) or 0)))
                        except (TypeError, ValueError):
                            step_interval = 0
                        wait_ms = step_interval if step_interval > 0 else int(interval * 1000)
                        hit = None
                        attempt = 0
                        neg_state = {}
                        try:
                            neg_confirm_ms = max(0, min(60000, int(rule.get("not_confirm_ms", 0) or 0)))
                        except (TypeError, ValueError):
                            neg_confirm_ms = 0
                        if not templates and not _is_pure_not_condition(rule):
                            # 仅跳转进入且未配识别图的处理步骤：进入后直接执行本步动作
                            # （零模板的纯 NOT 规则不走这里，需按条件真实判定）
                            target = self.resolve_target()
                            if target is None:
                                if last_sig != "waiting":
                                    self.status.emit("未找到已绑定的游戏窗口，请重新绑定...")
                                    last_sig = "waiting"
                                self._sleep_interruptible(1000, deadline)
                                _close_step()
                                continue
                            hwnd, title, client = target
                            full = cap.grab((client[0], client[1], client[2], client[3]))
                            if self._try_global(full, client, hwnd, _orig_pos + 1, cap=cap):
                                self._sleep_interruptible(wait_ms, deadline)
                                _close_step()
                                continue
                            region = (client[0], client[1], client[2], client[3])
                            hit = (1.0, 0, 0, 0, 0, -1)
                        while (self._running and (checks is None or attempt < checks) and hit is None
                               and (deadline is None or self._active_mono() < deadline)):
                            target = self.resolve_target()
                            if target is None:
                                if last_sig != "waiting":
                                    self.status.emit("未找到已绑定的游戏窗口，请重新绑定...")
                                    last_sig = "waiting"
                                self._sleep_interruptible(1000, deadline)
                                _close_step()
                                continue  # 窗口不可用时不消耗检查次数
                            hwnd, title, client = target
                            if not checked_elevation:
                                checked_elevation = True
                                if (not self.dry_run and window.target_is_elevated(hwnd)
                                        and not input_sim.is_admin()):
                                    self._error(
                                        "游戏以管理员权限运行，本工具未以管理员启动，Windows 会拦截鼠标/键盘注入。"
                                        "请右键「以管理员身份运行」重新打开本工具。"
                                    )
                                    self._running = False
                                    break
                            if force_size and target_w > 0 and target_h > 0:
                                ok, client = window.ensure_client_size(hwnd, target_w, target_h)
                                if not ok:
                                    resize_fail += 1
                                    if resize_fail >= 3:
                                        if not resize_warned:
                                            resize_warned = True
                                            self._log(
                                                f"警告：无法把游戏窗口固定为 {target_w}x{target_h}"
                                                f"（当前 {client[2]}x{client[3]}），已按实际客户区继续识别；"
                                                "若识别图是按目标尺寸截取的，请关闭「强制固定游戏窗口大小」。"
                                            )
                                    else:
                                        if last_sig != "resizing":
                                            self.status.emit(
                                                f"固定窗口 {target_w}x{target_h} 未生效，当前 {client[2]}x{client[3]}"
                                            )
                                            last_sig = "resizing"
                                        self._sleep_interruptible(300, deadline)
                                        _close_step()
                                        continue  # 尺寸暂未达标，不消耗检查次数
                            sig = (hwnd, client)
                            if sig != last_sig:
                                self.status.emit(
                                    f"已绑定: {title} | 客户区 {client[2]}x{client[3]} @ ({client[0]},{client[1]})"
                                )
                                last_sig = sig
                                self._maybe_log_perf_hint(client, active)
                            full = cap.grab((client[0], client[1], client[2], client[3]))
                            # 全局检测优先于当前副本步骤：命中则执行全局动作，不消耗本步检查次数
                            if self._try_global(full, client, hwnd, _orig_pos + 1, cap=cap):
                                self._sleep_interruptible(wait_ms, deadline)
                                _close_step()
                                continue
                            hit, region = self._match_rule(
                                full, client, rule, templates, names, thresholds,
                                neg_state=neg_state, neg_confirm_ms=neg_confirm_ms,
                                unavailable=getattr(self, "_missing_by_id", {}).get(id(rule)),
                                log_fn=self._log, now=self._active_mono(),
                            )
                            attempt += 1
                            stat["checks"] += 1
                            if hit or (checks is not None and attempt >= checks) or not self._running:
                                break
                            self._sleep_interruptible(wait_ms, deadline)

                        if not self._running or (deadline is not None and self._active_mono() >= deadline):
                            break
                        if hit is None:
                            total_skipped += 1
                            stat["skipped"] += 1
                            _close_step()
                            pos += 1
                            continue

                        stat["hits"] += 1
                        score, x, y, w, h, tpl_idx = hit
                        try:
                            delay_ms = max(0, min(60000, int(rule.get("delay_ms", 0) or 0)))
                        except (TypeError, ValueError):
                            delay_ms = 0
                        if delay_ms > 0:
                            # 命中延时期间仍响应全局检测；若被全局抢占则重新等完完整延时
                            old_client, old_region = client, region
                            self._sleep_with_global(delay_ms, cap, _orig_pos + 1, deadline=deadline)
                            if not self._running or (deadline is not None and self._active_mono() >= deadline):
                                break
                            target = self.resolve_target()
                            if target is None:
                                self.status.emit("未找到已绑定的游戏窗口，请重新绑定...")
                                _close_step()
                                continue
                            hwnd, title, client = target
                            # 保持命中时限制区域相对客户区的偏移；窗口缩放时同比缩放并夹取，避免点击点越界
                            region, hit = self._remap_after_delay(old_client, old_region, hit, client)
                        self._wait_if_paused()
                        if not self._running:
                            break
                        action = rule.get("action", {})
                        atype = str(action.get("type", "click"))
                        delay_text = f"（延时 {delay_ms}ms）" if delay_ms > 0 else ""
                        hit_text = (
                            f"命中「{names[tpl_idx]}」{score:.3f} ≥ {thresholds[tpl_idx]:.2f}{delay_text}"
                            if 0 <= tpl_idx < len(names) and tpl_idx < len(thresholds)
                            else (
                                f"纯 NOT 条件成立{delay_text}"
                                if _is_pure_not_condition(rule)
                                else f"直接进入{delay_text}"
                            )
                        )
                        ctx = _ActionContext(
                            cfg=cfg, rule=rule, action=action, atype=atype,
                            hit_text=hit_text, cap=cap, hwnd=hwnd, client=client,
                            region=region, hit=hit, names=names, thresholds=thresholds,
                            action_tpl=action_tpl, action_tpl_name=action_tpl_name,
                            orig_pos=_orig_pos, depth=depth, deadline=deadline,
                        )
                        counters = {"total_executed": total_executed, "stat": stat}
                        action_res = self._execute_action(ctx, counters)
                        total_executed = counters["total_executed"]
                        if action_res.get("stop_chain"):
                            ended_by_jump = True
                            self._running = False
                            pos = len(active)
                        if action_res.get("skip_jump"):
                            # 本次点击被跳过（未找到目标/无固定点/前台校验未通过）：只前进到下一步，
                            # 不再按命中的跳转规则结束运行或跳转，避免“没点成却结束了脚本”
                            pos, jump_entered, jump_ended = pos + 1, False, False
                        else:
                            pos, jump_entered, jump_ended = self._apply_jump(
                                pos, rule, names, tpl_idx, enabled_pos, len(active), depth,
                                action_jump=action_res.get("jump"), total_steps=len(rule_items),
                            )
                        entered_by_jump = jump_entered
                        ended_by_jump = ended_by_jump or jump_ended
                        _close_step()
                    finished_loops += 1
                    if loop_idx + 1 < loops and self._running:
                        self._sleep_interruptible(int(interval * 1000), deadline)
        except Exception as e:
            self._error(f"{type(e).__name__}: {e}")
        finally:
            timed_out = self._finish_summary(
                stats, depth, loops, finished_loops, total_executed,
                total_skipped, ended_by_jump, deadline, _close_step,
            )
        return {
            "stats": stats,
            "loops": finished_loops,
            "executed": total_executed,
            "skipped": total_skipped,
            "ended_by_jump": ended_by_jump,
            "timed_out": timed_out,
        }

    # 动作类型 -> 处理器方法名；未知类型按输入类动作处理（与旧版 else 分支一致）
    ACTION_HANDLERS = {
        "none": "_act_none",
        "run_profile": "_act_run_profile",
        "click_image": "_act_input",
        "click": "_act_input",
        "key": "_act_input",
    }

    def _execute_action(self, ctx: _ActionContext, counters: dict) -> dict:
        """按动作类型分派执行；counters 由处理器原地累加执行次数，返回流程控制意图"""
        handler = getattr(self, self.ACTION_HANDLERS.get(ctx.atype, "_act_input"))
        return handler(ctx, counters)

    def _act_none(self, ctx: _ActionContext, counters: dict) -> dict:
        # 纯分流步骤：不置前、不注入输入、不计入执行次数，仅按跳转继续
        prefix = "[试运行] " if self.dry_run else ""
        self._log(f"{prefix}[{ctx.rule.get('name', '')}] {ctx.hit_text}（纯分流，不执行动作）")
        return {"stop_chain": False, "jump": None}

    def _act_run_profile(self, ctx: _ActionContext, counters: dict) -> dict:
        counters["total_executed"] += 1
        counters["stat"]["executed"] += 1
        action = ctx.action
        prefix = "[试运行] " if self.dry_run else ""
        target_label = str(action.get("run_profile") or "未设置")
        if action.get("run_variant"):
            target_label += f" / {action.get('run_variant')}"
        self._log(
            f"{prefix}[{ctx.rule.get('name', '')}] {ctx.hit_text} -> "
            f"执行脚本方案「{target_label}」"
            + ("（试运行不进入子流程）" if self.dry_run else "")
        )
        if self.dry_run:
            return {"stop_chain": False, "jump": None}
        ok = self._invoke_sub_profile(
            action, str(ctx.rule.get("name", "") or f"步骤{ctx.orig_pos + 1}")
        )
        return {"stop_chain": not ok, "jump": None}

    def _act_input(self, ctx: _ActionContext, counters: dict) -> dict:
        cfg, rule, action = ctx.cfg, ctx.rule, ctx.action
        prefix = f"[{rule.get('name', '')}] "
        abs_x, abs_y, target_desc, skip_reason = self._resolve_action_click(
            ctx.client, ctx.region, ctx.hit, ctx.names, action, ctx.action_tpl,
            ctx.action_tpl_name, ctx.cap, ctx.orig_pos + 1, ctx.deadline,
        )
        if skip_reason:
            self._log(
                f"{'[试运行] ' if self.dry_run else ''}{prefix}{ctx.hit_text}，但{skip_reason}"
            )
            return {"stop_chain": False, "jump": None, "skip_jump": True}
        method = cfg.get("input_method", "sendinput")
        action_text = target_desc or ctx.atype
        if self.dry_run:
            counters["total_executed"] += 1
            counters["stat"]["executed"] += 1
            self._log(
                f"[试运行] 第 {counters['total_executed']} 次拟执行：{prefix}"
                f"{ctx.hit_text} -> {action_text} @ ({abs_x}, {abs_y}) [{method}]（未注入）"
            )
            return {"stop_chain": False, "jump": None}
        allowed, warn = self._can_inject(ctx.hwnd, cfg, method)
        if warn:
            self._log(warn)
        if not allowed:
            # 前台/置前校验未通过：本次点击被跳过，同样不按规则跳转
            return {"stop_chain": False, "jump": None, "skip_jump": True}
        result = self._execute(action, abs_x, abs_y, ctx.hwnd, method)
        self.matched(rule, abs_x, abs_y)
        counters["total_executed"] += 1
        counters["stat"]["executed"] += 1
        self._log(
            f"第 {counters['total_executed']} 次执行：{prefix}"
            f"{ctx.hit_text} -> {action_text} @ ({abs_x}, {abs_y})"
        )
        if isinstance(result, dict) and not result.get("ok", True):
            self._log("警告：输入注入失败 " + str(result.get("error", "")))
        return {"stop_chain": False, "jump": None}

    def _apply_jump(self, pos, rule, names, tpl_idx, enabled_pos, active_len, depth,
                    action_jump=None, total_steps=0):
        """统一计算命中后的流程走向，返回 (pos, entered_by_jump, ended_by_jump)"""
        # 命中后跳转：动作自带跳转 > 识别图单独配的跳转 > 规则默认跳转
        img_jump = None
        tpl_jumps = rule.get("template_jumps") or {}
        if isinstance(tpl_jumps, dict) and 0 <= tpl_idx < len(names):
            img_jump = tpl_jumps.get(names[tpl_idx])
        raw_jump = action_jump if action_jump is not None else img_jump
        try:
            jump = int(raw_jump if raw_jump is not None else (rule.get("jump_to", 0) or 0))
        except (TypeError, ValueError):
            jump = 0
        target_text = (
            "结束运行" if jump == -2
            else "结束本遍" if jump == -1
            else f"跳转到第 {jump} 步" if jump > 0
            else "下一步"
        )
        if img_jump is not None:
            self._log(f"分支：命中「{names[tpl_idx]}」-> {target_text}")
        ended_by_jump = False
        entered_by_jump = False
        if jump == -2:
            ended_by_jump = True
            self._running = False
            pos = active_len  # 结束运行：不再执行后续步骤与轮转
            self._log(
                f"[{rule.get('name', '')}] 命中后 {target_text}，"
                + ("结束子流程" if depth > 0 else "立即停止")
            )
        elif jump == -1:
            pos = active_len  # 结束本遍
        elif jump > 0 and (jump - 1) in enabled_pos:
            pos = enabled_pos[jump - 1]
            entered_by_jump = True
        else:
            if jump > 0:
                reason = (
                    "超出步骤范围" if (total_steps and jump > total_steps)
                    else "已禁用或无可加载识别图"
                )
                self._log(
                    f"分支：跳转目标第 {jump} 步不可用（{reason}），按顺序继续下一步"
                )
            return pos + 1, False, ended_by_jump
        return pos, entered_by_jump, ended_by_jump

    def _finish_summary(self, stats, depth, loops, finished_loops, total_executed,
                        total_skipped, ended_by_jump, deadline, close_step):
        """收尾计时与分层统计，返回是否超时"""
        close_step()
        timed_out = deadline is not None and self._active_mono() >= deadline
        if depth == 0:
            self.step_stats = list(stats.values())
            self._ended = time.monotonic()
            self.status.emit("已停止")
        elapsed_text = self.format_elapsed(self.elapsed_seconds())
        if depth == 0 and finished_loops:
            prefix = "命中「结束运行」，已提前停止" if ended_by_jump else (
                "试运行完成" if self.dry_run else "流程已完成"
            )
            count_text = "拟执行" if self.dry_run else "执行"
            self._log(
                f"{prefix}：{finished_loops}/{loops} 遍，"
                f"{count_text} {total_executed} 次，跳过 {total_skipped} 步，"
                f"用时 {elapsed_text}（不含暂停）"
            )
        if stats:
            self._log("按步统计（命中 / 执行 / 检查 / 跳过 / 用时，不含暂停）：")
            for item in stats.values():
                self._log(
                    f"  {item['step']}. {item['name']}｜命中 {item['hits']}｜执行 {item['executed']}"
                    f"｜检查 {item['checks']}｜跳过 {item['skipped']}"
                    f"｜用时 {self.format_elapsed(item['duration_ms'] / 1000.0)}"
                )
            if depth == 0 and self.global_stats["takeovers"]:
                detail = "、".join(f"{k} {v} 次" for k, v in self.global_stats["rules"].items())
                self._log(f"  全局抢占 {self.global_stats['takeovers']} 次（{detail}）")
        if depth == 0:
            self._log(f"工作线程已结束（用时 {elapsed_text}）")
        else:
            self._log(
                f"子流程结束：{finished_loops}/{loops} 遍，执行 {total_executed} 次，"
                f"跳过 {total_skipped} 步，用时 {elapsed_text}"
            )
        return timed_out

    def _invoke_sub_profile(self, action: dict, step_label: str) -> bool:
        """执行 run_profile 动作：挂起当前层，调用目标副本的指定方案指定遍数，结束后返回。
        返回 True 表示主流程可继续；False 表示需要停止整条调用链。
        """
        target = str(action.get("run_profile") or "").strip()
        variant = str(action.get("run_variant") or "").strip()
        on_error = str(action.get("run_on_error") or "skip").strip().lower()
        end_scope = str(action.get("run_end_scope") or "chain").strip().lower()
        try:
            loops = max(1, min(9999, int(action.get("run_loops", 1) or 1)))
        except (TypeError, ValueError):
            loops = 1
        try:
            timeout_ms = max(0, min(3600000, int(action.get("run_timeout_ms", 0) or 0)))
        except (TypeError, ValueError):
            timeout_ms = 0
        label = target + (f" / {variant}" if variant else "")

        def _fail(reason: str) -> bool:
            self._log(
                f"[{step_label}] 无法执行子流程「{label}」：{reason}"
                + ("，按策略停止整条链" if on_error == "stop" else "，按策略跳过并继续主流程")
            )
            return on_error != "stop"

        self._log(
            f"[{step_label}] 调用子流程「{label}」×{loops} 遍"
            + (f"，超时 {timeout_ms}ms" if timeout_ms else "")
        )
        if self._sub_depth >= 1 or (target and target == self.profile_name):
            return _fail("一期不支持嵌套或自调用")
        profiles = self.profiles_snapshot if self.profiles_snapshot is not None else config.load_profiles()
        sub_cfg, chosen, err = config.resolve_sub_profile(profiles, target, variant)
        if err:
            return _fail(err)

        items = []
        for rule in sub_cfg["rules"]:
            if not rule.get("enabled", True):
                items.append((rule, []))
                continue
            paths = []
            for name in rule.get("templates", []):
                try:
                    paths.append(str(config.resolve_template(name, target)))
                except (FileNotFoundError, OSError) as e:
                    self._log(f"[子:{label}] 找不到识别图「{name}」：{e}")
                    paths.append("")
            items.append((rule, paths))
        run_cfg = dict(self.cfg)
        run_cfg["interval_ms"] = sub_cfg["interval_ms"]
        run_cfg["loop_enabled"] = True
        run_cfg["loop_count"] = loops
        deadline = self._active_mono() + timeout_ms / 1000.0 if timeout_ms > 0 else None
        old_prefix = self._log_prefix
        self._sub_depth += 1
        self._log_prefix = f"[子:{label}] "
        try:
            self._log(
                f"子流程开始：{len([r for r, _ in items if r.get('enabled', True)])} 条启用规则，"
                f"{loops} 遍" + (f"，实际方案「{chosen}」" if chosen else "，默认参数")
            )
            res = self._run_flow(run_cfg, items, target, depth=self._sub_depth, deadline=deadline)
        finally:
            self._sub_depth -= 1
            self._log_prefix = old_prefix

        if res.get("timed_out"):
            self._log(
                f"[{step_label}] 子流程「{label}」超时（{timeout_ms}ms）"
                + ("，按策略停止整条链" if on_error == "stop" else "，按策略跳过并返回主流程")
            )
            return on_error != "stop"
        if res.get("ended_by_jump") and end_scope == "sub":
            self._running = True  # 仅结束子流程，恢复主流程继续
            self._log(f"[{step_label}] 子流程「{label}」命中「结束运行」，仅结束子流程，返回主流程继续")
            return True
        if not self._running:
            return False
        self._log(f"[{step_label}] 子流程「{label}」执行完毕，返回主流程继续")
        return True

    @staticmethod
    def _random_offset(action: dict):
        """X/Y 方向各自在 [-范围, +范围] 内取随机整数（系统熵源，避免固定偏移）"""
        rng = random.SystemRandom()
        result = []
        for axis in ("offset_range_x", "offset_range_y"):
            try:
                span = max(0, int(action.get(axis, 0) or 0))
            except (TypeError, ValueError):
                span = 0
            result.append(rng.randint(-span, span) if span > 0 else 0)
        return result[0], result[1]

    @staticmethod
    def resolve_action_point(client, region, x, y, w, h, action: dict, tpl_name: str = ""):
        """计算最终屏幕点击坐标。

        click_basis="template"（默认）：以命中识别图左上角为基准，取该图专属点击点
        （template_click_points[tpl_name]），未设则取识别图中心；图片移动时点击点一起移动。
        click_basis="client"：使用相对游戏窗口客户区的固定点击点 click_point，兼容旧配置；未设退回识别图中心。
        两种基准都先叠加固定偏移 offset_x/offset_y，再叠加 ±随机偏移 offset_range_x/y。
        """
        cx, cy, _cw, _ch = client
        try:
            fix_x = int(action.get("offset_x", 0) or 0)
            fix_y = int(action.get("offset_y", 0) or 0)
        except (TypeError, ValueError):
            fix_x = fix_y = 0

        basis = action.get("click_basis")
        if basis not in ("template", "client"):
            # 未显式指定基准时：有旧版客户区点击点则沿用固定窗口，否则跟随识别图
            point = action.get("click_point")
            basis = "client" if isinstance(point, (list, tuple)) and len(point) == 2 else "template"
        point = None
        if basis == "template":
            tcp = action.get("template_click_points")
            if isinstance(tcp, dict) and tpl_name:
                point = tcp.get(tpl_name)
        elif basis == "client":
            point = action.get("click_point")

        has_point = False
        if isinstance(point, (list, tuple)) and len(point) == 2:
            try:
                base_x, base_y = int(point[0]), int(point[1])
                has_point = True
            except (TypeError, ValueError):
                has_point = False

        if has_point and basis == "client":
            rel_x, rel_y = base_x + fix_x, base_y + fix_y
        elif has_point:
            # 命中识别图左上角（换算回客户区）+ 图内相对点击点
            rel_x = region[0] - cx + x + base_x + fix_x
            rel_y = region[1] - cy + y + base_y + fix_y
        else:
            # 未选取点击位置时，以识别图命中中心为基准
            rel_x = region[0] - cx + x + w // 2 + fix_x
            rel_y = region[1] - cy + y + h // 2 + fix_y

        dx, dy = AutomationWorker._random_offset(action)
        return cx + rel_x + dx, cy + rel_y + dy

    def matched(self, rule: dict, x: int, y: int):
        """预留钩子：需要记录命中规则与坐标时在此扩展"""
        pass

    def _execute(self, action: dict, x: int, y: int, hwnd=None, method: str = "sendinput"):
        action_type = action.get("type", "click")
        if action_type == "none":
            return {"ok": True}
        if action_type in ("click", "click_image"):
            return input_sim.click(x, y, hwnd=hwnd, method=method)
        if action_type == "key":
            parsed = input_sim.parse_key_combo(action.get("key", "f1"))
            if parsed is None:
                raise ValueError(f"不支持的按键名: {action.get('key')}")
            mods, main_vk = parsed
            vk = main_vk if not mods else mods + [main_vk]
            return input_sim.press_key(vk, hwnd=hwnd, method=method)
        raise ValueError(f"不支持的动作类型: {action_type}")

    def stop(self):
        self.resume()  # 闭合暂停计时段，避免停止时把暂停时长算进运行时间
        self._running = False
