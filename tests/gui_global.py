"""Глобальное управление виджетами на настоящих окнах: python -m tests.gui_global

Игровой режим проверяется по-настоящему: отдельный процесс на несколько секунд открывает окно
во весь экран (полноэкранное, безрамочное, развёрнутое обычное).
"""
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_global_")

from ritm import storage, winutil  # noqa: E402
from ritm.app import GLOBAL_ITEMS, RhythmApp  # noqa: E402

app = RhythmApp()
app.clear_widgets()
fails, errors = [], []
app.root.report_callback_exception = lambda *a: errors.append(a)


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.root.update()
        time.sleep(0.02)


def topmost(w):
    return bool(int(w.win.attributes("-topmost")))


def transparent(w):
    return bool(winutil._GetWL(winutil.hwnd_of(w.win), winutil.GWL_EXSTYLE) & winutil.WS_EX_TRANSPARENT)


def on_screen(w):
    return w.win.state() != "withdrawn"


def drag(w, x0, y0, dx, dy):
    cv = w.canvas
    rx, ry = w.win.winfo_x() + x0, w.win.winfo_y() + y0
    cv.event_generate("<ButtonPress-1>", x=x0, y=y0, rootx=rx, rooty=ry)
    for k in range(1, 6):
        cv.event_generate("<B1-Motion>", x=x0, y=y0, rootx=rx + dx * k // 5, rooty=ry + dy * k // 5)
    cv.event_generate("<ButtonRelease-1>", x=x0, y=y0, rootx=rx + dx, rooty=ry + dy)
    pump(0.1)


HELPER = r'''
import sys, threading, tkinter as tk
mode = sys.argv[1]
root = tk.Tk(); root.configure(bg="#203040"); root.title("ritm-fullscreen-test")
sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
if mode == "fullscreen":
    root.attributes("-fullscreen", True)
elif mode == "borderless":
    root.overrideredirect(True); root.geometry(f"{sw}x{sh}+0+0")
elif mode == "zoomed":
    root.geometry("800x600+100+100"); root.state("zoomed")
cmds = []
threading.Thread(target=lambda: [cmds.append(l.strip()) for l in sys.stdin], daemon=True).start()
def bring():
    import ctypes
    u = ctypes.windll.user32
    hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
    u.keybd_event(0x12, 0, 0, 0); u.keybd_event(0x12, 0, 2, 0)   # Alt: разрешает смену активного окна
    u.SetForegroundWindow(hwnd)
def poll():
    while cmds:
        c = cmds.pop(0)
        if c == "iconify":  # как Win+D / кнопка «Свернуть»; работает и для безрамочного окна
            import ctypes
            ctypes.windll.user32.ShowWindow(ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id(), 6)
        elif c == "quit": root.destroy(); return
    root.after(50, poll)
root.after(300, bring); root.after(50, poll); root.after(20000, root.destroy)
root.mainloop()
'''


def run_helper(mode):
    return subprocess.Popen([sys.executable, "-c", HELPER, mode], stdin=subprocess.PIPE, text=True)


def wait_game(expect_rect, timeout=6):
    end = time.time() + timeout
    while time.time() < end:
        pump(0.2)
        app._poll_game_mode()
        if (app._game_rect is not None) == expect_rect:
            return True
    return False


def run():
    a = app._create({"type": "clock", "x": 120, "y": 140, "w": 300, "h": 150})
    b = app._create({"type": "clock", "x": 460, "y": 140, "w": 300, "h": 150, "topmost": True, "locked": True})
    hidden = app._create({"type": "clock", "x": 120, "y": 330, "w": 300, "h": 150, "visible": False})
    pump()
    check(not a.cfg["topmost"] and not topmost(a), "новый виджет по умолчанию не поверх окон")
    check(topmost(b), "виджет со своей настройкой «поверх окон» поверх окон")

    # --- поверх всех окон
    app.set_global("g_topmost", True)
    pump()
    check(topmost(a) and topmost(b), "глобально «поверх окон» включает для всех")
    check(a.cfg["topmost"] is False, "индивидуальная настройка не перезаписана")
    n = app._create({"type": "clock", "x": 120, "y": 520, "w": 300, "h": 150})
    pump()
    check(topmost(n) and n.cfg["topmost"] is False, "новый виджет сразу подчиняется глобальной настройке")
    app.set_global("g_topmost", False)
    pump()
    check(not topmost(a) and topmost(b) and not topmost(n), "после выключения вернулись индивидуальные значения")

    # --- сквозные клики
    app.set_global("g_clickthrough", True)
    pump()
    check(transparent(a) and transparent(b), "глобальные сквозные клики у всех окон")
    check(a.cfg["clickthrough"] is False, "индивидуальные сквозные клики не тронуты")
    app.set_global("g_clickthrough", False)
    pump()
    check(not transparent(a) and not transparent(b), "сквозные клики сняты после выключения")

    # --- закрепить все
    app.set_global("g_locked", True)
    x0, y0, w0, h0 = a.cfg["x"], a.cfg["y"], a.cfg["w"], a.cfg["h"]
    drag(a, 40, 40, 80, 60)
    check((a.cfg["x"], a.cfg["y"]) == (x0, y0), "закреплённый виджет не перетаскивается")
    drag(a, w0 - 4, h0 - 4, 60, 40)
    check((a.cfg["w"], a.cfg["h"]) == (w0, h0), "закреплённый виджет не меняет размер")
    check(a.cfg["locked"] is False, "индивидуальное «закреплён» не перезаписано")
    app.set_global("g_locked", False)
    drag(a, 40, 40, 80, 60)
    check(a.cfg["x"] != x0, "после выключения виджет снова перетаскивается")
    drag(b, 40, 40, 80, 60)
    check(b.cfg["x"] == 460, "индивидуально закреплённый виджет остался закреплённым")

    # --- скрыть все
    pos = (a.cfg["x"], a.cfg["y"])
    app.set_global("g_hidden", True)
    pump()
    check(not on_screen(a) and not on_screen(b) and not on_screen(n), "все виджеты убраны с экрана")
    check(a.cfg["visible"] and b.cfg["visible"], "у виджетов сохранено «видим»")
    m = app._create({"type": "clock", "x": 460, "y": 330, "w": 300, "h": 150})
    pump()
    check(not on_screen(m), "новый виджет при глобальном скрытии тоже скрыт")
    app.set_global("g_hidden", False)
    pump()
    check(on_screen(a) and on_screen(b) and on_screen(m), "виджеты вернулись")
    check((a.cfg["x"], a.cfg["y"]) == pos, "положение сохранилось")
    check(not on_screen(hidden), "индивидуально скрытый виджет остался скрытым")
    app.set_global("g_hidden", True)
    app.set_all_visible(True)
    pump()
    check(not app.settings["g_hidden"] and on_screen(a) and on_screen(hidden),
          "«Показать все виджеты» снимает и глобальное скрытие")
    app.set_widget_visible(hidden, False)

    # --- трей и вкладка «Настройки» синхронны
    tray_items = {}
    if app.tray.icon:
        for item in app.tray.icon.menu.items:
            tray_items[str(item.text)] = item
    check(all(t in tray_items for t in (dict(GLOBAL_ITEMS)[k][0] for k, _ in GLOBAL_ITEMS)),
          "в меню трея есть все глобальные переключатели")
    item = tray_items.get("Закрепить все виджеты")
    if item:
        item(app.tray.icon)  # щелчок по пункту меню трея
        pump()
        check(app.settings["g_locked"] and app.global_toggles["g_locked"].value and item.checked,
              "переключатель в трее меняет настройку и переключатель в «Настройках»")
        item(app.tray.icon)
        pump()
        check(not app.settings["g_locked"] and not item.checked, "повторный щелчок в трее выключает")

    # --- сохранение между запусками
    app.set_global("g_topmost", True)
    app.set_global("g_game_mode", True)
    app.save_now()
    saved = json.load(open(storage.CONFIG_PATH, encoding="utf-8"))["settings"]
    check(saved["g_topmost"] and saved["g_game_mode"] and not saved["g_hidden"], "глобальные настройки сохранены")
    layout = {w["id"]: w for w in json.load(open(storage.CONFIG_PATH, encoding="utf-8"))["layout"]}
    check(layout[a.cfg["id"]]["topmost"] is False, "в файл записана индивидуальная настройка, а не глобальная")
    check(storage.load_config()["settings"]["g_game_mode"], "настройки читаются при следующем запуске")
    app.set_global("g_topmost", False)

    # --- игровой режим на настоящем полноэкранном окне (в CI пропускается: RITM_SKIP_FULLSCREEN=1)
    modes = () if os.environ.get("RITM_SKIP_FULLSCREEN") else (("fullscreen", True), ("borderless", True),
                                                               ("zoomed", False))
    if modes:
        check(winutil.foreground_fullscreen_monitor() is None, "без полноэкранного окна игровой режим молчит")
    else:
        print("SKIP игровой режим на настоящих окнах (RITM_SKIP_FULLSCREEN)")
    for mode, expect in modes:
        p = run_helper(mode)
        try:
            got = wait_game(expect)
            check(got, f"{mode}: {'виджеты скрыты' if expect else 'обычное развёрнутое окно не считается игрой'}")
            if expect and got:
                check(not on_screen(a) and not on_screen(b), f"{mode}: виджеты на этом мониторе убраны")
                check(a.cfg["visible"], f"{mode}: собственная видимость не изменена")
                p.stdin.write("iconify\n")
                p.stdin.flush()
                check(wait_game(False) and on_screen(a) and on_screen(b), f"{mode}: после сворачивания вернулись")
        finally:
            try:
                p.stdin.write("quit\n")
                p.stdin.flush()
            except OSError:
                pass
            p.wait(10)
        wait_game(False)
    app.set_global("g_game_mode", False)
    check(on_screen(a), "выключение игрового режима возвращает виджеты")

    app.quit()


app.root.after(400, run)
app.run()
check(not errors, f"нет исключений в обработчиках ({len(errors)})")
print("ALL PASSED" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
