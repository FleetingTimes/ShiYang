"""Windows 键鼠模拟（纯用户态，无需驱动）

两种注入方式：
- sendinput（默认）：SetCursorPos 定位 + SendInput 按键，作用于真实前台窗口；
- message：PostMessage 直接投递到绑定窗口，适用于不接受 SendInput 的窗口化程序。
"""
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", INPUT_UNION)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MK_LBUTTON = 0x0001

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
user32.ScreenToClient.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

# 按键名 -> 虚拟键码（录制按键与执行动作共用同一张表）
VK_MAP = {
    "space": 0x20, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
    "backspace": 0x08, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "win": 0x5B, "caps": 0x14,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "ins": 0x2D, "del": 0x2E,
    "printscreen": 0x2C, "pause": 0x13, "scrolllock": 0x91, "apps": 0x5D,
    "-": 0xBD, "=": 0xBB, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    ";": 0xBA, "'": 0xDE, "[": 0xDB, "]": 0xDD, "\\": 0xDC, "`": 0xC0,
}
for _i in range(1, 25):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    VK_MAP[_c.lower()] = ord(_c)
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)
for _n in range(10):
    VK_MAP[f"num{_n}"] = 0x60 + _n
VK_MAP.update({"numadd": 0x6B, "numsub": 0x6D, "nummul": 0x6A,
               "numdiv": 0x6F, "numdec": 0x6E, "numlock": 0x90,
               "rwin": 0x5C})
# 左右修饰键的独立虚拟键码（录制时统一归一到 ctrl/shift/alt/win）
MODIFIER_NAMES = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")
VK_TO_MODIFIER = {
    0x10: "shift", 0xA0: "shift", 0xA1: "shift",
    0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl",
    0x12: "alt", 0xA4: "alt", 0xA5: "alt",
    0x5B: "win", 0x5C: "win",
}
EXTENDED_VKS = {0xA3, 0xA5, 0x5C, 0x5D, 0x2C}  # 右 Ctrl/Alt、右 Win、菜单键、PrintScreen

VK_NAMES = {}
for _name, _vk in VK_MAP.items():
    VK_NAMES.setdefault(_vk, _name)
# 优先展示常见别名
VK_NAMES[0x1B] = "esc"
VK_NAMES[0x0D] = "enter"
VK_NAMES[0x20] = "space"
VK_NAMES[0x10] = "shift"
VK_NAMES[0x11] = "ctrl"
VK_NAMES[0x12] = "alt"
VK_NAMES[0x5B] = "win"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def vk_from_name(name: str):
    return VK_MAP.get(str(name).strip().lower())


def name_from_vk(vk: int):
    return VK_NAMES.get(int(vk))


def combo_from_vks(mod_vks, main_vk: int) -> str:
    """把修饰键 VK 集合 + 主键 VK 规范成 'ctrl+shift+f1' 形式。"""
    mods = {VK_TO_MODIFIER[int(vk)] for vk in mod_vks if int(vk) in VK_TO_MODIFIER}
    ordered = [name for name in MODIFIER_ORDER if name in mods]
    main = name_from_vk(main_vk)
    if not main:
        return ""
    return "+".join(ordered + [main])


def parse_key_combo(name):
    """解析单键或组合键名，返回 (修饰键 VK 列表, 主键 VK)；非法返回 None。"""
    text = str(name or "").strip().lower().replace(" ", "").replace("＋", "+")
    if not text:
        return None
    parts = [p for p in text.split("+") if p]
    if not parts:
        return None
    main_vk = VK_MAP.get(parts[-1])
    if main_vk is None:
        return None
    mods = set()
    for part in parts[:-1]:
        vk = VK_MAP.get(part)
        canon = VK_TO_MODIFIER.get(vk) if vk is not None else None
        if canon is None:
            return None
        mods.add(canon)
    mod_vks = [MODIFIER_NAMES[n] for n in MODIFIER_ORDER if n in mods]
    return mod_vks, main_vk


def _last_error() -> int:
    return int(kernel32.GetLastError() or 0)


def _send(*inputs) -> tuple[bool, int]:
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    ok = sent == len(inputs)
    return ok, (0 if ok else _last_error())


def _mouse(flags: int, dx: int = 0, dy: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        union=INPUT_UNION(mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)),
    )


def cursor_pos():
    p = POINT()
    if not user32.GetCursorPos(ctypes.byref(p)):
        return None
    return int(p.x), int(p.y)


def move_to(x: int, y: int):
    """把指针移动到物理屏幕坐标；SetCursorPos 优先，校验失败则用 SendInput 虚拟屏兜底"""
    x, y = int(x), int(y)
    user32.SetCursorPos(x, y)
    actual = cursor_pos()
    if actual == (x, y):
        return True, "SetCursorPos", ""

    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) - 1, 1)
    vh = max(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) - 1, 1)
    ax = max(0, min(65535, int((x - vx) * 65535 / vw)))
    ay = max(0, min(65535, int((y - vy) * 65535 / vh)))
    ok, err = _send(_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, ax, ay))
    actual = cursor_pos()
    msg = "" if ok else f"SendInput 失败(GetLastError={err})"
    return (actual == (x, y)), f"SendInput(abs+virtualdesk {ax},{ay})", msg


def _client_lparam(hwnd: int, x: int, y: int) -> int:
    p = POINT(int(x), int(y))
    if user32.ScreenToClient(hwnd, ctypes.byref(p)):
        x, y = int(p.x), int(p.y)
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def click(x: int, y: int, hold: float = 0.08, hwnd=None, method: str = "sendinput") -> dict:
    """执行鼠标左键点击，返回 {'ok': bool, 'error': str}"""
    x, y = int(x), int(y)
    info = {"x": x, "y": y, "method": method, "ok": False, "error": ""}
    if method == "message":
        if not hwnd:
            info["error"] = "窗口消息模式需要有效窗口句柄"
            return info
        lparam = _client_lparam(hwnd, x, y)
        # 先悬停到位，再按下；按住期间补一条带 MK_LBUTTON 的移动消息（部分控件据此判定拖拽/按压），最后抬起
        moved = bool(user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lparam))
        down_ok = bool(user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam))
        time.sleep(hold)
        held = bool(user32.PostMessageW(hwnd, WM_MOUSEMOVE, MK_LBUTTON, lparam))
        up_ok = bool(user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lparam))
        # 最终以“移动到位 + 按下 + 抬起”都成功为准；按住期间的移动消息只是附加尝试，
        # 个别控件不接受该消息时不应把已完成的点击判为失败。
        info["ok"] = bool(moved and down_ok and up_ok)
        if not info["ok"]:
            info["error"] = f"PostMessage 失败(GetLastError={_last_error()})"
        return info

    moved, _, move_msg = move_to(x, y)
    if not moved:
        # 指针没到目标点就按下，会点在当前光标所在的任意窗口上：直接放弃本次点击
        info["error"] = (
            f"指针未能移动到 ({x},{y})，实际 {cursor_pos()}，已放弃点击"
            + (f"（{move_msg}）" if move_msg else "")
        )
        return info
    time.sleep(0.05)
    down_ok, err_down = _send(_mouse(MOUSEEVENTF_LEFTDOWN))
    time.sleep(hold)
    up_ok, err_up = _send(_mouse(MOUSEEVENTF_LEFTUP))
    if not (down_ok and up_ok):
        info["error"] = f"SendInput 点击被拒绝(GetLastError={err_down}/{err_up})"
    else:
        info["ok"] = True
    return info


def _key_lparam(vk: int, up: bool = False) -> int:
    """构造 WM_KEYDOWN / WM_KEYUP 的 lparam（含扫描码、扩展键与释放标志）"""
    vk = int(vk)
    scan = int(user32.MapVirtualKeyW(vk, 0) or 0)
    flags = (1 << 24) if vk in EXTENDED_VKS else 0
    if up:
        flags |= (1 << 30) | (1 << 31)
    return 1 | (scan << 16) | flags


def _keyboard_input(vk: int, up: bool = False) -> INPUT:
    vk = int(vk)
    flags = (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
    if up:
        flags |= KEYEVENTF_KEYUP
    return INPUT(type=INPUT_KEYBOARD, union=INPUT_UNION(
        ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)))


def press_key(vk, hwnd=None, method: str = "sendinput") -> dict:
    """按下并释放单键或组合键（'ctrl+shift+f1' / [修饰键VK..., 主键VK]）。

    兼容旧调用：vk 为 int 时等价于原来的单键发送；组合键按「修饰键按下 → 主键按下/释放 → 修饰键释放」顺序发出。
    """
    if isinstance(vk, str):
        parsed = parse_key_combo(vk)
        if parsed is None:
            raise ValueError(f"不支持的按键名: {vk}")
        mods, main = parsed
        vk = main if not mods else mods + [main]
    if isinstance(vk, (list, tuple)):
        if not vk:
            raise ValueError("按键组合为空")
        vks = [int(x) for x in vk]
    else:
        vks = [int(vk)]
    main_vk = vks[-1]
    mod_vks = vks[:-1]
    label = "+".join(name_from_vk(v) or f"vk{v}" for v in vks)
    info = {"vk": main_vk, "name": label, "method": method, "ok": False, "error": ""}
    down_vks = list(mod_vks) + [main_vk]
    up_vks = [main_vk] + list(reversed(mod_vks))

    if method == "message":
        if not hwnd:
            info["error"] = "窗口消息模式需要有效窗口句柄"
            return info
        ok = True
        for key in down_vks:
            ok = bool(user32.PostMessageW(hwnd, WM_KEYDOWN, key, _key_lparam(key))) and ok
        time.sleep(0.03)
        for key in up_vks:
            ok = bool(user32.PostMessageW(hwnd, WM_KEYUP, key, _key_lparam(key, up=True))) and ok
        info["ok"] = ok
        if not ok:
            info["error"] = f"PostMessage 失败(GetLastError={_last_error()})"
        return info

    down_ok, err_down = _send(*(_keyboard_input(key) for key in down_vks))
    time.sleep(0.03)
    up_ok, err_up = _send(*(_keyboard_input(key, up=True) for key in up_vks))
    if down_ok and up_ok:
        info["ok"] = True
    else:
        info["error"] = f"SendInput 按键被拒绝(GetLastError={err_down}/{err_up})"
    return info
