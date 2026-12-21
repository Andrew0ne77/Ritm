"""Виджет «Диски» и «Свернуть все окна» на настоящих окнах: python -m tests.gui_disks

RITM_SHOTS=<папка> — сохранить снимки. RITM_SKIP_FULLSCREEN=1 — не считать ошибкой, если
рабочий стол на этой машине не поднимается (раннер CI).
"""
import os
import subprocess
import sys
import tempfile
import time
from collections import namedtuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_disks_")

from ritm import desktop, storage, sysmon  # noqa: E402
from ritm.app import RhythmApp  # noqa: E402

# одинаковый набор дисков на любой машине
GB = 1024 ** 3
Usage = namedtuple("Usage", "total used free percent")
FAKE = {"C:\\": ("Windows", Usage(237 * GB, 236.7 * GB, 0.3 * GB, 99.9)),
        "D:\\": ("Игры", Usage(931 * GB, 730 * GB, 201 * GB, 78.4)),
        "E:\\": ("", Usage(1863 * GB, 400 * GB, 1463 * GB, 21.5)),
        "F:\\": ("Очень длинное название архива", Usage(3726 * GB, 1000 * GB, 2726 * GB, 26.8))}
real_drives, real_label = sysmon.list_drives(), sysmon.volume_label
drives = list(FAKE)
sysmon.list_drives = lambda: list(drives)
sysmon.volume_label = lambda d: FAKE.get(d, ("",))[0]
sysmon.psutil.disk_usage = lambda d: FAKE[d][1] if d in drives else (_ for _ in ()).throw(OSError())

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


def shot(name, win):
    out = os.environ.get("RITM_SHOTS")
    if out:
        from PIL import ImageGrab
        os.makedirs(out, exist_ok=True)
        win.lift()
        pump(0.4)
        x, y = win.winfo_rootx(), win.winfo_rooty()
        ImageGrab.grab((x - 8, max(0, y - 36), x + win.winfo_width() + 8, y + win.winfo_height() + 8)
                       ).save(os.path.join(out, name + ".png"))


def text(w, key):
    return w.canvas.itemcget(w.items[key], "text")


def names(w):
    return [text(w, f"l{i}").split()[0] for i in range(len(w.paths()))]


def toggle_desktop():
    subprocess.run(["powershell", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).ToggleDesktop()"])


def under_desktop(w):
    return any(desktop._class(h) in desktop.DESKTOP_CLASSES and desktop._u.IsWindowVisible(h)
               for h in desktop._windows_above(w.hwnd))


def run():
    global drives
    check(bool(real_drives) and isinstance(real_label(real_drives[0]), str), f"настоящие диски читаются: {real_drives}")
    w = app.add_widget("disks")
    pump()
    app._do_tick()
    check(w.shown and names(w) == ["C:", "D:", "E:", "F:"], "новый виджет показывает все диски")
    check(text(w, "v0").startswith("своб. 307,2 МБ из 237 ГБ"), "свободно и общий объём: " + text(w, "v0"))
    check(text(w, "v2") == "своб. 1,4 ТБ из 1,8 ТБ", "терабайты не округляются до целых: " + text(w, "v2"))
    last = w.canvas.bbox(w.items["b3_track"])
    check(last[3] <= w.win.winfo_height(), "все строки помещаются в окно")
    for i in range(4):
        left, right = w.canvas.bbox(w.items[f"l{i}"]), w.canvas.bbox(w.items[f"v{i}"])
        check(left[2] <= right[0], f"строка {i}: название не наезжает на цифры ({text(w, f'l{i}')})")
    shot("disks", w.win)

    # выбор нескольких дисков в диалоге настроек
    app.open_settings(w)
    d = app.dialogs[("settings", w.cfg["id"])]
    pump()
    shot("disks_settings", d)
    from ritm import ui

    def toggle_for(label):
        def walk(x):
            yield x
            for c in x.winfo_children():
                yield from walk(c)
        for r in walk(d):
            kids = r.winfo_children()
            t = [k for k in kids if isinstance(k, ui.Toggle)]
            if t and any(getattr(x, "cget", None) and x.winfo_class() == "Label" and x.cget("text").startswith(label)
                         for x in walk(kids[0])):
                return t[0]
    toggle_for("D:")._toggle()
    pump()
    check(w.o["disks"] == ["C:\\", "E:\\", "F:\\"] and not toggle_for("Все диски").value, "снят D: — выбраны остальные")
    toggle_for("C:")._toggle()
    pump()
    app._do_tick()
    check(names(w) == ["E:", "F:"], "на виджете только выбранные диски")
    app.save_now()
    saved = [x for x in storage.load_config()["layout"] if x["type"] == "disks"][0]
    check(saved["opts"]["disks"] == ["E:\\", "F:\\"], "выбор сохранён в настройках")
    h = w.cfg["h"]
    copy = app._create(dict(saved, id="", h=90))
    check(copy.paths() == ["E:\\", "F:\\"] and copy.cfg["h"] < h, "после перезапуска выбор и размер окна сохраняются")
    app.remove_widget(copy)
    toggle_for("E:")._toggle()
    toggle_for("F:")._toggle()
    pump()
    check("empty" in w.items, "ничего не выбрано — подсказка вместо пустого окна")
    toggle_for("Все диски")._toggle()
    pump()
    check(w.o["disks"] is None and len(names(w)) == 4, "«Все диски» возвращает полный список")
    d.close()

    # диск отключили / флешку вынули
    w.set_opt("disks", ["D:\\", "E:\\"])
    drives = ["C:\\", "D:\\", "F:\\"]
    w._scan_at = -100
    app.sysmon._disk_cache.clear()
    app._do_tick()
    app._do_tick()
    check(text(w, "v1") == "не подключён", "отключённый диск помечен")
    w.set_opt("disks", None)
    drives = list(FAKE)
    w._scan_at = -100
    app._do_tick()
    pump()
    check(len(names(w)) == 4, "новый диск появился сам")

    app.show_main()
    app.select_tab("widgets")
    pump()
    shot("main", app.root)
    app.hide_main()
    pump()

    # «Свернуть все окна»
    if desktop.IS_WIN:
        top = app._create({"type": "clock", "x": 100, "y": 100, "topmost": True})
        pump(0.5)
        toggle_desktop()
        try:
            pump(1.5)
            shown = desktop._class(desktop._u.GetForegroundWindow()) in desktop.DESKTOP_CLASSES
            if shown or not os.environ.get("RITM_SKIP_FULLSCREEN"):
                check(shown, "рабочий стол поднят")
            else:
                print("SKIP рабочий стол на этой машине не поднимается")
            check(not under_desktop(w) and not under_desktop(top), "виджеты остались на рабочем столе")
        finally:
            toggle_desktop()
        pump(1.5)
        check(not desktop._is_topmost(w.hwnd), "после возврата окон виджет снова обычный, не поверх окон")
        check(desktop._is_topmost(top.hwnd), "виджет «поверх всех окон» таким и остался")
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
