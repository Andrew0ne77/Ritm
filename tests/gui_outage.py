"""Проверка онлайн-графиков в живом приложении (нужна сеть): python tests\\gui_outage.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_outage_")

from ritm import outage_ua, power  # noqa: E402
from ritm.app import RhythmApp  # noqa: E402

app = RhythmApp()
app.clear_widgets()
notes, errors, results = [], [], []
app.notify = lambda title, msg, force=False: notes.append((title, msg))
app.root.report_callback_exception = lambda *a: errors.append(a)


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("OK   " if cond else "FAIL ") + name + (f" — {info}" if info else ""))


def wait(pred, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        app.root.update()
        app._do_tick()
        if pred():
            return True
        time.sleep(0.1)
    return False


# 1. новый виджет: онлайн, Киевская область, GPV3.1, 10 минут, загрузка сразу при запуске
w = app._create({"type": "power", "x": 50, "y": 50})
check("новый виджет — онлайн по умолчанию", w.o["mode"] == "online" and w.o["region"] == "kyiv-region"
      and w.o["ua_group"] == "GPV3.1" and w.o["ua_minutes"] == 10)
check("загрузка при запуске", wait(lambda: w._parsed is not None), w.source_line())
check("кеш записан на диск", outage_ua.load_cache("kyiv-region")[0] is not None)
check("первая загрузка без уведомлений", not notes, notes)

# 2. уведомление об изменении: подменяем запомненный отпечаток «старым» графиком
today = outage_ua.kyiv_now().date().isoformat()
sig = dict(w.o["ua_sig"])
sig[today] = "1" * 48  # будто раньше на сегодня отключений не было
w.o["ua_sig"] = sig
w.fetch_now()
check("уведомление об изменении графика", wait(lambda: notes), notes[-1] if notes else "")

# 3. ошибка сети: показывается сохранённый график и текст ошибки, данные не теряются
real_fetch = outage_ua.fetch
outage_ua.fetch = lambda region, **kw: (_ for _ in ()).throw(ValueError("нет связи (тест)"))
w.fetch_now()
check("ошибка сети не стирает график", wait(lambda: w._ua_error) and w._parsed is not None, w.source_line())
check("в строке источника видно ошибку и кеш", "показан сохранённый график" in w.source_line())
outage_ua.fetch = real_fetch

# 4. смена региона и очереди
w.configure_source("online", "poltava", "GPV2.2", 30)
check("смена региона грузит новый регион", wait(lambda: w._parsed and w._parsed["region"] == "poltava"),
      w.title_text())
check("интервал и очередь сохранены", w.o["ua_minutes"] == 30 and w.title_text().endswith("2.2"))
before = len(notes)
app._do_tick()
check("смена региона не шлёт уведомлений", len(notes) == before)

# 5. ручной режим сохраняет прежний механизм
sched = power.empty_schedule()
sched["weekly"]["0"] = "08:00-10:00"
w.o["schedule"] = sched
w.configure_source("manual", "poltava", "GPV2.2", 30)
app.root.update()
w.refresh(__import__("datetime").datetime.now())
check("ручной режим", not w.online and w.canvas.itemcget(w.items["status"], "text") in
      ("Свет есть", "Отключение"))

# 6. старые виджеты: заполненный график → ручной, пустой → онлайн
old_manual = app._create({"type": "power", "opts": {"schedule": sched, "group": "3.1"}})
old_empty = app._create({"type": "power", "opts": {"group": "3.1"}})
check("миграция старых виджетов", old_manual.o["mode"] == "manual" and old_empty.o["mode"] == "online")

# 7. повторный запуск: график из кеша доступен мгновенно, ещё до сети
outage_ua.fetch = lambda region, **kw: (_ for _ in ()).throw(ValueError("offline"))
again = app._create({"type": "power"})
check("кеш показывается сразу при запуске без сети", again._parsed is not None and again._parsed["region"] ==
      "kyiv-region")
app.root.update()
again.refresh(__import__("datetime").datetime.now())
st = again.canvas.itemcget(again.items["status"], "text")
check("статус из кеша", st in ("Свет есть", "Отключение", "Возможно отключение", "График не опубликован"), st)
outage_ua.fetch = real_fetch

# 8. редактор открывается в обоих режимах
for wid in (w, again):
    app.open_schedule_editor(wid)
    app.root.update()
    d = app.dialogs[("schedule", wid.cfg["id"])]
    d.mode_cb.set(d.MODE_MANUAL if wid.online else d.MODE_ONLINE)
    d._apply_mode()
    app.root.update()
    d.close()
check("переключение режимов в редакторе", not errors, errors)

app.quit()
failed = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} проверок пройдено", "| ошибки:", failed or "нет")
sys.exit(1 if failed or errors else 0)
