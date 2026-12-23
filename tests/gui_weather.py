"""Виджеты «Погода» и «Сеть», «Система» без диска и сети: python -m tests.gui_weather [--live]

По умолчанию ответы сервиса подставные; --live — настоящие запросы к Open-Meteo.
RITM_SHOTS=<папка> — сохранить снимки.
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_weather_")
LIVE = "--live" in sys.argv

from ritm import storage, weather  # noqa: E402
from ritm.app import RhythmApp  # noqa: E402
from tests.gui_shot import shot  # noqa: E402
from tests.test_core import weather_raw  # noqa: E402

real_get = weather._get
mode = {"fail": False}


def fake_get(url, params, opener, timeout=15):
    if mode["fail"]:
        raise ValueError("нет связи с сервисом погоды")
    if LIVE:
        return real_get(url, params, opener, timeout)
    if url == weather.SEARCH_URL:
        return {"results": [
            {"name": "Львов", "latitude": 49.83826, "longitude": 24.02324, "admin1": "Львовская область",
             "country": "Украина"},
            {"name": "Львово", "latitude": 46.8, "longitude": 33.1, "admin1": "Херсонская область",
             "country": "Украина"}]} if params["name"].lower().startswith("льв") else {}
    raw = weather_raw((datetime.now(timezone.utc) + timedelta(hours=2)).date())
    if params["latitude"] > 50:
        return raw
    raw["current"].update(temperature_2m=-12.4, weather_code=2, is_day=0)
    return raw


weather._get = fake_get
app = RhythmApp()
app.clear_widgets()
fails, errors = [], []
app.root.report_callback_exception = lambda *a: errors.append(a)


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def pump(sec=0.3, pred=None):
    end = time.time() + sec
    while time.time() < end:
        app.root.update()
        if pred:
            app._do_tick()
            if pred():
                break
        time.sleep(0.02)
    return bool(pred and pred())


def texts(w):
    c = w.canvas
    return [c.itemcget(i, "text") for i in c.find_all() if c.type(i) == "text"]


def inside(w):
    c, W, H = w.canvas, w.win.winfo_width(), w.win.winfo_height()
    boxes = [(i, c.bbox(i)) for i in c.find_all() if c.type(i) in ("text", "image")]
    return all(b[0] >= 0 and b[1] >= 0 and b[2] <= W + 1 and b[3] <= H + 1 for _, b in boxes)


def overlaps(w):
    """Пары текстов, которые налезли друг на друга."""
    c = w.canvas
    t = [(c.itemcget(i, "text"), c.bbox(i)) for i in c.find_all() if c.type(i) == "text" and c.itemcget(i, "text")]
    m = 3  # поля шрифта сверху и снизу
    return [(a, b) for n, (a, p) in enumerate(t) for b, q in t[n + 1:]
            if p[0] + 1 < q[2] and q[0] + 1 < p[2] and p[1] + m < q[3] - m and q[1] + m < p[3] - m]


def run():
    w = app.add_widget("weather")
    check(w.o["city"]["name"] == "Киев", "по умолчанию Киев")
    check(pump(20, lambda: w._data is not None), "погода загружена")
    pump()
    app._do_tick()
    tx = texts(w)
    print("     ", tx)
    check("Киев" in tx and "°C" in tx, "город и температура")
    days = [t for t in tx if t in ("Сег", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")]
    check(len(days) == 7 and days[0] == "Сег", f"прогноз на 7 дней: {days}")
    check(sum(t.endswith("%") for t in tx) >= 6 and sum(t.endswith("°") for t in tx) == 14, "максимум, минимум, осадки")
    first = weather.city_today(w._data)
    from ritm.widgets import MONTHS_SHORT
    want = [first + timedelta(days=i) for i in range(7)]
    check(all(f"{x.day} {MONTHS_SHORT[x.month - 1]}" in tx or f"{x:%d.%m}" in tx for x in want),
          "под каждым днём число и месяц")
    check(inside(w) and not overlaps(w), f"ничего не обрезано и не налезает {overlaps(w)}")
    shot(app, "weather", w.win)
    for W, H in ((220, 100), (260, 200), (340, 220), (560, 420), (700, 260)):
        for scale in (1.0, 1.6):
            w.cfg["scale"] = scale
            w.win.geometry(f"{W}x{H}+30+60")
            pump(0.15)
            check(inside(w) and not overlaps(w), f"размер {W}x{H}, текст {scale}: всё помещается {overlaps(w)[:2]}")
            if scale == 1.0:
                shot(app, f"weather_{W}x{H}", w.win)
    w.cfg["scale"] = 1.0
    w.win.geometry("340x290+30+60")
    pump()

    check(all(len(weather.icon_png(k, z)) > 50 for z in range(8, 130, 3) for k in (
        "clear", "clear-night", "partly", "partly-night", "cloud", "fog", "drizzle", "rain", "snow", "sleet",
        "thunder", "drop")), "все иконки рисуются в любом размере")

    check(any("." in t or t.split()[-1:] and t.split()[-1] in MONTHS_SHORT for t in texts(w)),
          "даты видны и в виджете прежнего размера 340x290")

    # город через диалог
    app.open_settings(w)
    d = app.dialogs[("settings", w.cfg["id"])]
    d.city_entry.set("яяяяыыыы")
    d.city_find()
    check(pump(10, lambda: "Ничего" in d.city_status.cget("text")), "неизвестный город — понятное сообщение")
    d.city_entry.set("Львов")
    d.city_find()
    check(pump(10, lambda: len(d.city_results.winfo_children()) >= 1), "поиск города нашёл варианты")
    shot(app, "weather_settings", d)
    first = d.city_results.winfo_children()[0]
    first.event_generate("<Enter>")
    first.event_generate("<ButtonPress-1>", x=5, y=5)
    first.event_generate("<ButtonRelease-1>", x=5, y=5)
    pump()
    check(w.o["city"]["name"] == "Львов", "щелчок по варианту меняет город")
    check(pump(20, lambda: w._data is not None and not w._fetching and w._result is None), "погода нового города загружена")
    pump()
    app._do_tick()
    check("Львов" in texts(w), "название города на виджете")
    d.close()
    shot(app, "weather_night", w.win)
    app.save_now()
    saved = [x for x in storage.load_config()["layout"] if x["type"] == "weather"][0]
    check(saved["opts"]["city"]["name"] == "Львов", "город сохранён")

    # без сети: прогноз из кеша, устаревший — с пометкой
    mode["fail"] = True
    again = app._create(dict(saved, id="", x=500))
    check(again._data is not None, "после перезапуска без сети прогноз берётся из кеша")
    pump(5, lambda: again._error)
    again._data["fetched_at"] -= 5 * 3600
    again.refresh(None)
    check(any("данные от" in t for t in texts(again)), "старые данные помечены временем")
    new = app._create({"type": "weather", "x": 500, "y": 400,
                       "opts": {"city": {"name": "Тест", "region": "", "lat": 1.0, "lon": 2.0}}})
    check(pump(5, lambda: any("Нет связи" in t for t in texts(new))), "нет сети и кеша — понятная ошибка")
    mode["fail"] = False
    for x in (again, new, w):
        app.remove_widget(x)

    # сеть и система
    n = app.add_widget("net")
    s = app._create({"type": "system", "x": 60, "y": 500, "opts": {"disk": True, "net": True, "disk_path": "C:\\"}})
    for i in range(60):
        app.sysmon.net_hist.append(((i % 13) * 90000, (i % 7) * 40000))
    pump(1.2)
    app._do_tick()
    check(texts(n)[2].startswith("↓") and texts(n)[4].startswith("↑"), f"скорость сети: {texts(n)}")
    check(len(n.canvas.coords(n.items["g_down"])) > 20 and inside(n) and not overlaps(n), "график сети нарисован")
    check(not any(("Диск" in t or "Сеть" in t) for t in texts(s)), f"в «Системе» больше нет диска и сети: {texts(s)}")
    check("v_gpu" not in s.items or s._gpu_seen, "без карты NVIDIA её строк нет")
    app.remove_widget(s)
    gpu = {"load": 34, "used": 4.63 * 1024 ** 3, "total": 12 * 1024 ** 3, "temp": 88}
    app.sysmon.gpu.read = lambda: gpu
    app.sysmon.cpu_temp.read = lambda: 56.5
    s = app._create({"type": "system", "x": 60, "y": 500, "w": 300, "h": 120})
    pump(0.3)
    app._do_tick()
    pump()
    app._do_tick()
    tx = texts(s)
    check(all(t in tx for t in ("34%", "88°C", "56°C", "4,6 / 12 ГБ")), f"видеокарта и температуры: {tx}")
    check(s.cfg["h"] > 200 and inside(s) and not overlaps(s), f"окно выросло под строки, ничего не налезает {overlaps(s)}")
    check(s.canvas.itemcget(s.items["t_gpu"], "fill") == s.status_color("danger"), "перегрев подсвечен")
    app.sysmon.cpu_temp.read = lambda: None
    app._do_tick()
    check(s.canvas.itemcget(s.items["t_cpu"], "text") == "", "нет источника — температуры процессора просто нет")
    app.sysmon.cpu_temp.read = lambda: 56.5
    app._do_tick()
    app.open_settings(s)
    pump()
    shot(app, "system_settings", app.dialogs[("settings", s.cfg["id"])])
    app.dialogs[("settings", s.cfg["id"])].close()
    shot(app, "net", n.win)
    shot(app, "system", s.win)
    app.show_main()
    app.select_tab("widgets")
    pump()
    shot(app, "main", app.root)
    app.quit()


def safe_run():
    try:
        run()
    except Exception as e:
        import traceback
        traceback.print_exc()
        fails.append(repr(e))
        app.quit()


app.root.after(400, safe_run)
app.run()
check(not errors, f"нет исключений в обработчиках ({len(errors)}) {errors[:1]}")
print("ALL PASSED" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
