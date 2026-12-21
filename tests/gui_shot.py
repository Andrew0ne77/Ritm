"""Снимки окон для проверок интерфейса (папка — в RITM_SHOTS)."""
import os
import time


def shot(app, name, win):
    out = os.environ.get("RITM_SHOTS")
    if not out:
        return
    from PIL import ImageGrab
    os.makedirs(out, exist_ok=True)
    win.lift()
    end = time.time() + 0.4
    while time.time() < end:
        app.root.update()
        time.sleep(0.02)
    x, y = win.winfo_rootx(), win.winfo_rooty()
    ImageGrab.grab((max(0, x - 8), max(0, y - 36), x + win.winfo_width() + 8, y + win.winfo_height() + 8)
                   ).save(os.path.join(out, name + ".png"))
