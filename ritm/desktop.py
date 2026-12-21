"""Виджеты остаются на рабочем столе после «Свернуть все окна» (Win+D, кнопка в углу панели задач).

Windows при этом не сворачивает виджеты, а поднимает окно рабочего стола (Progman/WorkerW) над всеми
обычными окнами. Пока стол поднят, держим виджеты над ним; когда окна вернулись — ставим каждый виджет
на прежнее место среди них, чтобы он не оказался поверх чужих окон.
"""
import sys
import time

IS_WIN = sys.platform == "win32"
DESKTOP_CLASSES = {"Progman", "WorkerW"}
# панель задач, «Пуск», поиск, меню трея: стол при этом остаётся поднятым, виджеты не опускаем
SHELL_CLASSES = DESKTOP_CLASSES | {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                                   "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow", "#32768"}
GW_HWNDPREV = 3
GWL_EXSTYLE, WS_EX_TOPMOST = -20, 0x8
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP = 0x1 | 0x2 | 0x10 | 0x200  # NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _u = ctypes.WinDLL("user32")
    _u.GetForegroundWindow.restype = wintypes.HWND
    _u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _u.GetWindow.restype = wintypes.HWND
    _u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
    _u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    for _fn in (_u.IsWindow, _u.IsWindowVisible):
        _fn.argtypes = [wintypes.HWND]


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    _u.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _windows_above(hwnd, limit=5000):
    """Окна над hwnd, от ближайшего к верхнему."""
    h = _u.GetWindow(hwnd, GW_HWNDPREV)
    while h and limit:
        yield h
        h = _u.GetWindow(h, GW_HWNDPREV)
        limit -= 1


def _is_topmost(hwnd):
    return bool(_u.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)


class DesktopKeeper:
    """update() вызывается часто: в обычном состоянии это один-два вызова WinAPI."""

    def __init__(self):
        self.desktop = None
        self.raised = {}  # hwnd виджета → обычное окно, которое было прямо над ним (или None)
        self.pending = {}  # hwnd виджета → (прежний сосед, до какого времени ждать, пока стол опустится)

    def update(self, hwnds):
        """hwnds — видимые виджеты без «поверх всех окон»."""
        if not IS_WIN:
            return
        hwnds = set(hwnds)
        for h in [h for h in self.raised if h not in hwnds]:
            del self.raised[h]  # скрыт, удалён или стал «поверх всех окон» — окном управляет программа
        if not hwnds:
            return
        fg = _u.GetForegroundWindow()
        if not fg:
            return
        if self.pending:
            self._settle(hwnds)
        cls = _class(fg)
        if cls in DESKTOP_CLASSES:
            for h in hwnds.difference(self.raised):
                above = list(_windows_above(h))
                if fg in above:  # стол поднят над виджетом
                    self.desktop = fg
                    self.pending.pop(h, None)
                    below_desktop = above[:above.index(fg)]
                    self.raised[h] = next((a for a in below_desktop if a not in hwnds and _u.IsWindowVisible(a)),
                                          None)
            for h in self.raised:
                if not _is_topmost(h):
                    _u.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP)
        elif self.raised and fg not in hwnds and cls not in SHELL_CLASSES:
            self._lower(fg)

    def _lower(self, fg):
        """Окна вернулись: виджеты сразу под активное окно, затем (_settle) — на прежнее место."""
        for h, prev in self.raised.items():
            _u.SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, SWP)
            if not _is_topmost(fg):
                _u.SetWindowPos(h, fg, 0, 0, 0, 0, SWP)
            if prev:
                self.pending[h] = (prev, time.monotonic() + 2)
        self.raised.clear()

    def _settle(self, hwnds):
        # стол опускается с анимацией; если он так и остался поднят (открыли новое окно), место не меняем
        for h, (prev, deadline) in list(self.pending.items()):
            if h not in hwnds or not _u.IsWindow(prev) or _is_topmost(prev) or time.monotonic() > deadline:
                del self.pending[h]
            elif self.desktop not in _windows_above(prev):
                _u.SetWindowPos(h, prev, 0, 0, 0, 0, SWP)
                del self.pending[h]
