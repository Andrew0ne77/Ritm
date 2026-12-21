"""Проверка взаимодействия: перетаскивание, прилипание, ресайз, сквозные клики, кнопки, профили, сохранение."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_int_")

from tests.test_core import FakeComfy, wait_for  # noqa: E402
from ritm import storage, winutil  # noqa: E402
from ritm.app import RhythmApp  # noqa: E402

fake = FakeComfy()
app = RhythmApp()
app.clear_widgets()
fails, errors = [], []
app.root.report_callback_exception = lambda *a: errors.append(a)


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def drag(w, x0, y0, dx, dy):
    cv = w.canvas
    rx, ry = w.win.winfo_x() + x0, w.win.winfo_y() + y0
    cv.event_generate("<ButtonPress-1>", x=x0, y=y0, rootx=rx, rooty=ry)
    for k in range(1, 6):
        cv.event_generate("<B1-Motion>", x=x0, y=y0, rootx=rx + dx * k // 5, rooty=ry + dy * k // 5)
    cv.event_generate("<ButtonRelease-1>", x=x0, y=y0, rootx=rx + dx, rooty=ry + dy)
    app.root.update()


def run():
    l, t, r, b = winutil.work_area_at(200, 200)
    a = app._create({"type": "clock", "x": l + 300, "y": t + 300, "w": 300, "h": 150})
    c = app._create({"type": "comfy", "x": l + 700, "y": t + 300, "opts": {"url": f"127.0.0.1:{fake.port}"}})
    app.root.update()

    # перемещение
    drag(a, 50, 50, 100, -237)
    check((a.cfg["x"], a.cfg["y"]) == (l + 400, t + 63), f"перемещение: {a.cfg['x'] - l},{a.cfg['y'] - t}")
    # прилипание к левому краю рабочей области
    drag(a, 50, 50, -(a.cfg["x"] - l) + 9, 0)
    check(a.cfg["x"] == l, f"прилипание к краю: x={a.cfg['x'] - l}")
    # прилипание к соседнему виджету: ставим левее comfy с зазором ~ 15px → должен встать на GAP
    target = c.cfg["x"] - a.cfg["w"] - 15
    drag(a, 50, 50, target - a.cfg["x"], c.cfg["y"] - a.cfg["y"] + 3)
    check(a.cfg["x"] == c.cfg["x"] - a.cfg["w"] - 10 and a.cfg["y"] == c.cfg["y"],
          f"прилипание к виджету: dx={c.cfg['x'] - a.cfg['x'] - a.cfg['w']} dy={a.cfg['y'] - c.cfg['y']}")
    # ресайз за уголок
    W, H = a.win.winfo_width(), a.win.winfo_height()
    drag(a, W - 4, H - 4, 60, 40)
    check((a.cfg["w"], a.cfg["h"]) == (W + 60, H + 40), f"ресайз: {a.cfg['w']}x{a.cfg['h']}")
    # минимальный размер
    drag(a, a.cfg["w"] - 4, a.cfg["h"] - 4, -2000, -2000)
    check(a.cfg["w"] >= 140 and a.cfg["h"] >= 70, f"минимальный размер: {a.cfg['w']}x{a.cfg['h']}")
    # закреплённый не двигается
    a.set_common("locked", True)
    x0 = a.cfg["x"]
    drag(a, 30, 30, 120, 0)
    check(a.cfg["x"] == x0, "закреплённый виджет не перемещается")
    # сквозные клики
    a.set_common("clickthrough", True)
    ex = winutil._GetWL(a.hwnd, winutil.GWL_EXSTYLE)
    check(bool(ex & winutil.WS_EX_TRANSPARENT) and bool(ex & winutil.WS_EX_TOOLWINDOW), "сквозные клики включены")
    app.unlock_all()
    ex = winutil._GetWL(a.hwnd, winutil.GWL_EXSTYLE)
    check(not ex & winutil.WS_EX_TRANSPARENT and not a.cfg["locked"], "unlock_all снимает блокировки")
    # скрыть/показать с сохранением позиции
    pos = (a.cfg["x"], a.cfg["y"])
    app.set_widget_visible(a, False)
    check(not a.win.winfo_viewable(), "скрытие")
    app.set_widget_visible(a, True)
    app.root.update()
    check(a.win.winfo_viewable() and (a.win.winfo_x(), a.win.winfo_y()) == pos, "показ на прежнем месте")
    # смена опций перерисовывает без ошибок
    for k in ("seconds", "h24", "date", "weekday", "year"):
        a.set_opt(k, not a.o[k])
    a.apply_preset("Светлая")
    a.set_common("scale", 1.5)
    a.set_common("show_title", False)
    check(not errors, "изменение настроек без исключений")
    # ComfyUI кнопки и смена адреса
    check(wait_for(lambda: (app.root.update() or True) and c.client.snapshot()["online"]), "ComfyUI в сети")
    c.on_button("stop")
    check(fake.interrupted.wait(5), "кнопка «Стоп» отправляет /interrupt")
    old = c.client
    c.set_opt("url", "127.0.0.1:1")
    check(c.client is not old and c.client.url == "http://127.0.0.1:1", "смена адреса переподключает клиента")
    check(old.url not in app.comfy.clients, "старый клиент освобождён")
    # дублирование, удаление
    n = len(app.widgets)
    app.duplicate_widget(a)
    check(len(app.widgets) == n + 1 and app.widgets[-1].cfg["id"] != a.cfg["id"], "дублирование")
    app.remove_widget(app.widgets[-1])
    check(len(app.widgets) == n, "удаление")
    # сохранение конфигурации и восстановление
    app.save_now()
    conf = storage.load_config()
    check(len(conf["layout"]) == 2 and conf["layout"][0]["bg"] == "#f6f7f9", "раскладка сохраняется в config.json")
    # настройки-диалог открывается дважды → одно окно
    app.open_settings(a)
    app.open_settings(a)
    check(len([d for d in app.dialogs.values() if d.winfo_exists()]) == 1, "один диалог на виджет")
    app.remove_widget(a)
    check(not app.dialogs, "удаление виджета закрывает его диалоги")
    # таймер не падает при отсутствии виджетов
    app._do_tick()
    check(not errors, f"нет исключений в обработчиках ({len(errors)})")
    app.quit()


app.root.after(500, run)
app.run()
fake.stop()
for e in errors:
    import traceback
    traceback.print_exception(*e)
print("FAILED:" if fails else "ALL PASSED", fails)
sys.exit(1 if fails or errors else 0)
