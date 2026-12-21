"""Визуальная проверка: запускает приложение, создаёт виджеты, снимает скриншоты, выходит."""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
OUT = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_gui_")

from PIL import ImageGrab  # noqa: E402

from tests.test_core import FakeComfy  # noqa: E402
from ritm import power  # noqa: E402
from ritm.app import RhythmApp  # noqa: E402

fake = FakeComfy()
app = RhythmApp()
app.clear_widgets()
errors = []
sys_excepthook = app.root.report_callback_exception


def report(exc, val, tb):
    import traceback
    errors.append("".join(traceback.format_exception(exc, val, tb)))
app.root.report_callback_exception = report

l, t = 40, 60
c = app._create({"type": "clock", "x": l, "y": t})
s = app._create({"type": "system", "x": l, "y": t + 170, "opts": {"battery": True}})
sched = power.empty_schedule()
sched["weekly"] = {str(i): "08:00-12:00, 16:00-20:00" for i in range(7)}
p = app._create({"type": "power", "x": l + 330, "y": t, "opts": {"schedule": sched, "group": "3.1"}})
k = app._create({"type": "comfy", "x": l + 330, "y": t + 240, "opts": {"url": f"127.0.0.1:{fake.port}"}})
lt = app._create({"type": "clock", "x": l + 720, "y": t, "bg": "#f6f7f9", "fg": "#1f2328", "accent": "#2563eb",
                  "opts": {"h24": False, "year": True}})
po = app._create({"type": "power", "x": l + 720, "y": t + 170})  # новый виджет → онлайн, Киевская обл., 3.1
app.refresh_lists()


def grab(name, bbox=None):
    app.root.update()
    img = ImageGrab.grab(bbox=bbox, all_screens=True)
    img.save(os.path.join(OUT, name))


def step1():
    fake.queue = 1
    fake.send({"type": "execution_start", "data": {"prompt_id": "x"}})
    fake.send({"type": "progress", "data": {"value": 12, "max": 30}})
    app.root.after(2500, step2)


def step2():
    grab("widgets.png", (0, 0, 1150, 560))
    app.show_main()
    app.root.after(600, step3)


def step3():
    r = app.root
    grab("main.png", (r.winfo_rootx() - 10, r.winfo_rooty() - 40, r.winfo_rootx() + r.winfo_width() + 10,
                      r.winfo_rooty() + r.winfo_height() + 10))
    app.open_settings(p)
    app.root.after(700, step4)


def step4():
    d = app.dialogs[("settings", p.cfg["id"])]
    grab("settings.png", (d.winfo_rootx() - 10, d.winfo_rooty() - 40, d.winfo_rootx() + d.winfo_width() + 10,
                          d.winfo_rooty() + d.winfo_height() + 10))
    d.close()
    app.open_schedule_editor(p)
    app.root.after(700, step5)


def step5():
    d = app.dialogs[("schedule", p.cfg["id"])]
    grab("schedule.png", (d.winfo_rootx() - 10, d.winfo_rooty() - 40, d.winfo_rootx() + d.winfo_width() + 10,
                          d.winfo_rooty() + d.winfo_height() + 10))
    d.close()
    app.open_schedule_editor(po)
    app.root.after(2500, step5b)


def step5b():
    d = app.dialogs[("schedule", po.cfg["id"])]
    grab("schedule_online.png", (d.winfo_rootx() - 10, d.winfo_rooty() - 40, d.winfo_rootx() + d.winfo_width() + 10,
                                 d.winfo_rooty() + d.winfo_height() + 10))
    print("online editor regions:", d.region_cb.cget("values"))
    print("online editor groups:", d.group_cb.cget("values"), "selected:", d.group_cb.get())
    print("online preview:", d.preview.cget("text").replace("\n", " | "))
    d.close()
    print("online widget:", po.o["mode"], po.o["region"], po.o["ua_group"], po.o["ua_minutes"])
    print("online status:", po.canvas.itemcget(po.items["status"], "text"), "/",
          po.canvas.itemcget(po.items["count"], "text"))
    print("online lines:", [po.canvas.itemcget(po.items[f"line{i}"], "text") for i in range(po._n_lines)])
    print("manual widget mode:", p.o["mode"])
    app.select_tab("profiles")
    app.profile_entry.set("Тест")
    app.save_profile()
    app.load_profile("Тест")
    app.root.after(700, step6)


def step6():
    r = app.root
    grab("profiles.png", (r.winfo_rootx() - 10, r.winfo_rooty() - 40, r.winfo_rootx() + r.winfo_width() + 10,
                          r.winfo_rooty() + r.winfo_height() + 10))
    app.select_tab("settings")
    app.root.after(400, step7)


def step7():
    r = app.root
    grab("settings_tab.png", (r.winfo_rootx() - 10, r.winfo_rooty() - 40, r.winfo_rootx() + r.winfo_width() + 10,
                              r.winfo_rooty() + r.winfo_height() + 10))
    print("widgets after reload:", len(app.widgets), [w.TYPE for w in app.widgets])
    app.quit()


app.root.after(1500, step1)
app.run()
fake.stop()
print("errors:", len(errors))
for e in errors:
    print(e)
print("out:", OUT)
