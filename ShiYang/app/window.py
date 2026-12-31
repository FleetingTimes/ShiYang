"""Win32 游戏窗口绑定：枚举、客户区坐标、激活置前、权限判断"""
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32

SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG), ("top", wintypes.LONG),
        ("right", wintypes.LONG), ("bottom", wintypes.LONG),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetFocus.argtypes = [wintypes.HWND]
user32.SetFocus.restype = wintypes.HWND
user32.keybd_event.argtypes = [
    wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t
]
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
advapi32.OpenProcessToken.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
]
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
]
advapi32.GetTokenInformation.restype = wintypes.BOOL


def title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid(hwnd: int) -> int:
    value = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(value))
    return int(value.value)


def process_name(hwnd: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid(hwnd))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
    finally:
        kernel32.CloseHandle(handle)
    return ""


def is_valid(hwnd: int) -> bool:
    return bool(hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


def matches_pid(hwnd: int, expected_pid: int = 0) -> bool:
    """窗口有效且仍属于绑定时的进程；expected_pid=0（旧配置未记录）时只校验窗口有效性。

    目标进程退出后 Windows 可能把同一 HWND 复用给别的窗口，仅查 IsWindow/可见性
    会让脚本继续对新窗口截图并注入输入。
    """
    if not is_valid(hwnd):
        return False
    if not expected_pid:
        return True
    try:
        return pid(hwnd) == int(expected_pid)
    except (TypeError, ValueError):
        return False


def client_rect(hwnd: int):
    """客户区屏幕矩形 (left, top, width, height)，DPI 感知开启时为物理像素"""
    rc = RECT()
    origin = POINT(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise OSError("GetClientRect 失败")
    if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        raise OSError("ClientToScreen 失败")
    return origin.x, origin.y, rc.right - rc.left, rc.bottom - rc.top


def window_rect(hwnd: int):
    """整个窗口（含标题栏与边框）的屏幕矩形 (left, top, width, height)"""
    rc = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        raise OSError("GetWindowRect 失败")
    return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top


def set_client_size(hwnd: int, width: int, height: int) -> bool:
    """把窗口客户区调整为指定物理像素大小（保留位置与 Z 序，不抢焦点）"""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0 or not is_valid(hwnd):
        return False
    win = window_rect(hwnd)
    cli = client_rect(hwnd)
    frame_w = max(0, win[2] - cli[2])
    frame_h = max(0, win[3] - cli[3])
    ok = user32.SetWindowPos(
        hwnd, 0, 0, 0,
        width + frame_w, height + frame_h,
        SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE,
    )
    return bool(ok)


def ensure_client_size(hwnd: int, width: int, height: int):
    """确保客户区为指定大小；返回 (是否达标, 当前客户区)。游戏限制最小尺寸时会如实返回未达标"""
    if not is_valid(hwnd):
        return False, (0, 0, 0, 0)
    current = client_rect(hwnd)
    if abs(current[2] - int(width)) <= 1 and abs(current[3] - int(height)) <= 1:
        return True, current
    set_client_size(hwnd, width, height)
    actual = client_rect(hwnd)
    return (abs(actual[2] - int(width)) <= 1 and abs(actual[3] - int(height)) <= 1), actual


def set_client_pos(hwnd: int, x: int, y: int) -> bool:
    """把窗口客户区左上角移到指定屏幕坐标（不改大小、不抢焦点、不改 Z 序）"""
    x, y = int(x), int(y)
    if not is_valid(hwnd):
        return False
    win = window_rect(hwnd)
    cli = client_rect(hwnd)
    ok = user32.SetWindowPos(
        hwnd, 0,
        win[0] + (x - cli[0]), win[1] + (y - cli[1]), 0, 0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    )
    return bool(ok)


def ensure_client_pos(hwnd: int, x: int, y: int, tolerance: int = 2):
    """确保客户区原点位于指定屏幕坐标；返回 (是否达标, 当前客户区)"""
    if not is_valid(hwnd):
        return False, (0, 0, 0, 0)
    current = client_rect(hwnd)
    if abs(current[0] - int(x)) <= tolerance and abs(current[1] - int(y)) <= tolerance:
        return True, current
    set_client_pos(hwnd, x, y)
    actual = client_rect(hwnd)
    ok = abs(actual[0] - int(x)) <= tolerance and abs(actual[1] - int(y)) <= tolerance
    return ok, actual


def list_windows():
    """返回所有可见且客户区非空的顶层窗口"""
    result = []

    @EnumWindowsProc
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        name = title(hwnd)
        try:
            left, top, w, h = client_rect(hwnd)
        except OSError:
            return True
        cls = class_name(hwnd)
        if not name or w <= 0 or h <= 0:
            return True
        # 过滤桌面外壳与输入法浮动栏等非游戏系统窗口
        if cls == "Progman" or name == "TF_FloatingLangBar_WndTitle":
            return True
        result.append({
            "hwnd": int(hwnd), "title": name, "class_name": cls,
            "process": process_name(hwnd), "rect": (left, top, w, h),
        })
        return True

    user32.EnumWindows(_cb, 0)
    return result


def foreground_hwnd() -> int:
    return int(user32.GetForegroundWindow() or 0)


def is_foreground(hwnd: int) -> bool:
    return foreground_hwnd() == int(hwnd)


def activate(hwnd: int, allow_alt_tap: bool = False) -> bool:
    """恢复并置前目标窗口，处理 Windows 前台锁；返回目标是否已真正位于前台。

    allow_alt_tap=True 时才启用最后的「Alt 轻触」兜底：该技巧能绕过部分前台锁，
    但按下的 Alt 会发给当时的前台窗口，可能触发游戏菜单栏，因此默认关闭，由设置项显式开启。
    """
    if not is_valid(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if is_foreground(hwnd):
        return True

    user32.BringWindowToTop(hwnd)
    if user32.SetForegroundWindow(hwnd) and is_foreground(hwnd):
        return True

    # 附着输入线程队列后再次置前（后台进程绕过前台锁的常规做法）
    fg = foreground_hwnd()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
    attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and user32.AttachThreadInput(cur_tid, tgt_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
    finally:
        if attached_tgt:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    if is_foreground(hwnd):
        return True

    # 解除前台锁 + SwitchToThisWindow；仍失败且用户允许时才用 Alt 轻触兜底
    try:
        user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass
    if is_foreground(hwnd):
        return True
    if not allow_alt_tap:
        return False

    try:
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        pass
    return is_foreground(hwnd)


def target_is_elevated(hwnd: int) -> bool:
    """目标窗口所属进程是否以管理员权限运行（用于检测 UIPI 输入拦截风险）"""
    try:
        proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid(hwnd))
        if not proc:
            return False
        try:
            token = wintypes.HANDLE()
            if not advapi32.OpenProcessToken(proc, TOKEN_QUERY, ctypes.byref(token)):
                return False
            try:
                elevation = wintypes.DWORD()
                needed = wintypes.DWORD()
                ok = advapi32.GetTokenInformation(
                    token, TokenElevation, ctypes.byref(elevation),
                    ctypes.sizeof(elevation), ctypes.byref(needed),
                )
                return bool(ok and elevation.value)
            finally:
                kernel32.CloseHandle(token)
        finally:
            kernel32.CloseHandle(proc)
    except Exception:
        return False
