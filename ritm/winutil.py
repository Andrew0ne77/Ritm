"""Тонкая обёртка над WinAPI: стили окон, мониторы, автозапуск, единственный экземпляр."""
import ctypes
import os
import sys

IS_WIN = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
LWA_ALPHA = 0x2
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
MONITOR_DEFAULTTONULL, MONITOR_DEFAULTTONEAREST = 0, 2
ERROR_ALREADY_EXISTS = 183

if IS_WIN:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:  # pragma: no cover
        dwmapi = None

    if ctypes.sizeof(ctypes.c_void_p) == 8:
        _GetWL, _SetWL = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
    else:  # pragma: no cover
        _GetWL, _SetWL = user32.GetWindowLongW, user32.SetWindowLongW
    _GetWL.restype = ctypes.c_ssize_t
    _GetWL.argtypes = [wintypes.HWND, ctypes.c_int]
    _SetWL.restype = ctypes.c_ssize_t
    _SetWL.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    for _fn in (user32.IsWindowVisible, user32.IsIconic, user32.IsZoomed):
        _fn.argtypes = [wintypes.HWND]
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    if dwmapi:
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def set_dpi_awareness():
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def hwnd_of(win):
    """HWND внешнего окна-обёртки Tk."""
    win.update_idletasks()
    child = win.winfo_id()
    if not IS_WIN:
        return child
    return user32.GetParent(child) or child


def _set_ex_style(hwnd, add=0, remove=0):
    style = _GetWL(hwnd, GWL_EXSTYLE)
    new = (style | add) & ~remove
    if new != style:
        _SetWL(hwnd, GWL_EXSTYLE, new)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)


def style_widget_window(hwnd, alpha, clickthrough):
    """Окно без кнопки на панели задач и в Alt+Tab, полупрозрачное, опционально «сквозное» для мыши."""
    if not IS_WIN:
        return
    add = WS_EX_TOOLWINDOW | WS_EX_LAYERED
    remove = WS_EX_APPWINDOW
    if clickthrough:
        add |= WS_EX_TRANSPARENT
    else:
        remove |= WS_EX_TRANSPARENT
    _set_ex_style(hwnd, add, remove)
    user32.SetLayeredWindowAttributes(hwnd, 0, max(25, min(255, int(alpha * 255))), LWA_ALPHA)


def _dwm(hwnd, attr, value):
    if not (IS_WIN and dwmapi):
        return False
    v = ctypes.c_int(value)
    try:
        return dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0
    except Exception:
        return False


def round_corners(hwnd):
    """Скруглённые углы Windows 11 (на Windows 10 просто ничего не происходит)."""
    return _dwm(hwnd, 33, 2)


def border_color(hwnd, hex_color):
    r, g, b = int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)
    return _dwm(hwnd, 34, r | (g << 8) | (b << 16))


def dark_title_bar(hwnd):
    return _dwm(hwnd, 20, 1) or _dwm(hwnd, 19, 1)


def work_area_at(x, y, fallback=(0, 0, 1920, 1080)):
    if not IS_WIN:
        return fallback
    mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return fallback
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def rect_visible(x, y, w, h):
    """Достаточная ли часть прямоугольника лежит на каком-либо мониторе."""
    if not IS_WIN:
        return True
    # проверяем внутренний кусок, чтобы окно не «висело» на краю за пределами экрана
    m = 30
    r = wintypes.RECT(int(x) + m, int(y) + m, int(x + w) - m, int(y + h) - m)
    if r.right <= r.left or r.bottom <= r.top:
        r = wintypes.RECT(int(x), int(y), int(x + w), int(y + h))
    return bool(user32.MonitorFromRect(ctypes.byref(r), MONITOR_DEFAULTTONULL))


# --- игровой режим: полноэкранное окно переднего плана -----------------------------------------
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
# рабочий стол и панель задач на весь экран, но это не «полноэкранное приложение»
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def is_fullscreen_rect(win_rect, mon_rect, zoomed=False, has_caption=False):
    """Окно закрывает монитор целиком? Обычное развёрнутое окно с заголовком полноэкранным не считается
    (при автоскрытии панели задач оно тоже занимает весь монитор)."""
    l, t, r, b = win_rect
    ml, mt, mr, mb = mon_rect
    if not (l <= ml and t <= mt and r >= mr and b >= mb):
        return False
    return not (zoomed and has_caption)


def foreground_fullscreen_monitor():
    """Прямоугольник монитора, который занят полноэкранным окном переднего плана (игра, видео,
    презентация — в т.ч. безрамочный полноэкранный режим), или None."""
    if not IS_WIN:
        return None
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():  # наши собственные окна
            return None
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value in _SHELL_CLASSES:
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return None
        m = info.rcMonitor
        mon_rect = (m.left, m.top, m.right, m.bottom)
        style = _GetWL(hwnd, GWL_STYLE)
        if is_fullscreen_rect((rect.left, rect.top, rect.right, rect.bottom), mon_rect,
                              bool(user32.IsZoomed(hwnd)), (style & WS_CAPTION) == WS_CAPTION):
            return mon_rect
    except Exception:
        pass
    return None


_mutex = None


def acquire_single_instance(name):
    """True — мы первый экземпляр."""
    global _mutex
    if not IS_WIN:
        return True
    _mutex = kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


# --- автозапуск -------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    main = os.path.abspath(sys.argv[0])
    return f'"{exe}" "{main}" --tray'


def get_autostart(name):
    if not IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, name)
            return True
    except OSError:
        return False


def set_autostart(name, enabled):
    if not IS_WIN:
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
    return True
