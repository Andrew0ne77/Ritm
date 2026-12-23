"""Виджеты рабочего стола. Каждый — окно без рамки с одним Canvas.

Перерисовка целиком происходит только при изменении размера/оформления;
ежесекундное обновление меняет лишь изменившиеся элементы.
"""
import copy
import json
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timedelta

from . import outage_ua, power, sysmon, theme, weather, winutil
from .theme import UI, blend

MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
              "сентября", "октября", "ноября", "декабря"]
MONTHS_SHORT = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

COMMON_DEFAULTS = dict(
    id="", type="", x=None, y=None, w=None, h=None, title="", show_title=True,
    bg="#1c1d22", fg="#f2f3f5", accent="#7c9cff", alpha=0.94, scale=1.0,
    topmost=False, locked=False, clickthrough=False, visible=True,
)
STYLE_KEYS = {"alpha", "topmost", "clickthrough"}
GRIP = 16


class BaseWidget:
    TYPE = "base"
    NAME = "Виджет"
    SIZE = (280, 150)
    MIN = (150, 80)
    OPTS = {}
    SETTINGS = []

    def __init__(self, app, cfg=None):
        self.app = app
        cfg = copy.deepcopy(cfg or {})
        c = dict(COMMON_DEFAULTS)
        c.update({k: v for k, v in cfg.items() if k != "opts" and k in COMMON_DEFAULTS})
        c["type"] = self.TYPE
        c["id"] = c.get("id") or uuid.uuid4().hex[:10]
        c["title"] = c.get("title") or self.NAME
        for key, default in (("bg", "#1c1d22"), ("fg", "#f2f3f5"), ("accent", "#7c9cff")):
            c[key] = theme.normalize_color(c[key], default)
        try:
            c["alpha"] = max(0.2, min(1.0, float(c["alpha"])))
            c["scale"] = max(0.6, min(1.6, float(c["scale"])))
        except (TypeError, ValueError):
            c["alpha"], c["scale"] = 0.94, 1.0
        opts = copy.deepcopy(self.OPTS)
        opts.update(cfg.get("opts") or {})
        c["opts"] = opts
        self.cfg, self.o = c, opts
        self.destroyed = False
        self.fonts, self.items, self.cache = {}, {}, {}
        self.drag = None
        self.hover = False
        self._cursor = ""
        self._size = (0, 0)
        self._redraw_job = None
        self.hwnd = None
        # cfg["visible"] — желание пользователя; shown — виджет действительно на экране
        # (его может временно убрать глобальное «Скрыть все» или игровой режим)
        self.shown = False

        self.win = tk.Toplevel(app.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.title(c["title"])
        self.win.configure(bg=c["bg"])
        self.canvas = tk.Canvas(self.win, bg=c["bg"], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        cv = self.canvas
        cv.bind("<ButtonPress-1>", self._press)
        cv.bind("<B1-Motion>", self._motion)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<Motion>", self._hover_motion)
        cv.bind("<Enter>", self._enter)
        cv.bind("<Leave>", self._leave)
        cv.bind("<Button-3>", self._menu)
        cv.bind("<Double-Button-1>", self._double)
        cv.bind("<Configure>", self._configure)
        self._place_initial()
        self.on_create()
        self.sync_visibility()

    # ------------------------------------------------------------ жизненный цикл
    def on_create(self):
        pass

    def on_destroy(self):
        pass

    def destroy(self):
        if self.destroyed:
            return
        self.destroyed = True
        self.on_destroy()
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def export(self):
        self.remember_geometry()
        return copy.deepcopy(self.cfg)

    def _place_initial(self):
        c, S = self.cfg, theme.S
        try:
            w = int(c["w"] or self.SIZE[0] * S)
            h = int(c["h"] or self.SIZE[1] * S)
        except (TypeError, ValueError):
            w, h = int(self.SIZE[0] * S), int(self.SIZE[1] * S)
        w, h = max(w, int(self.MIN[0] * S)), max(h, int(self.MIN[1] * S))
        x, y = c["x"], c["y"]
        if not isinstance(x, int) or not isinstance(y, int) or not winutil.rect_visible(x, y, w, h):
            x, y = self.app.next_position(w, h)
        c.update(x=x, y=y, w=w, h=h)
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def remember_geometry(self):
        if self.destroyed or not self.shown:
            return
        try:
            self.win.update_idletasks()
            self.cfg.update(x=self.win.winfo_x(), y=self.win.winfo_y(),
                            w=self.win.winfo_width(), h=self.win.winfo_height())
        except tk.TclError:
            pass

    def show(self):
        self.cfg["visible"] = True
        self.sync_visibility()

    def hide(self):
        self.remember_geometry()
        self.cfg["visible"] = False
        self.sync_visibility()

    def sync_visibility(self):
        """Показывает или убирает окно по cfg["visible"] и глобальным правилам программы."""
        if self.destroyed:
            return
        want = bool(self.cfg["visible"]) and self.app.widget_allowed(self)
        if want == self.shown:
            return
        if want:
            self.shown = True
            self.win.deiconify()
            self.win.geometry(f"{self.cfg['w']}x{self.cfg['h']}+{self.cfg['x']}+{self.cfg['y']}")
            self.win.update_idletasks()
            self.apply_style()
            self.redraw()
        else:
            self.remember_geometry()
            self.shown = False
            self.win.withdraw()

    # действующие значения: глобальное включение важнее, индивидуальное при этом не меняется
    @property
    def eff_topmost(self):
        return bool(self.cfg["topmost"] or self.app.settings.get("g_topmost"))

    @property
    def eff_locked(self):
        return bool(self.cfg["locked"] or self.app.settings.get("g_locked"))

    @property
    def eff_clickthrough(self):
        return bool(self.cfg["clickthrough"] or self.app.settings.get("g_clickthrough"))

    def on_global_changed(self, key):
        """Глобальная настройка изменилась — применяем без перерисовки там, где можно."""
        if key in ("g_topmost", "g_clickthrough"):
            if self.shown:
                self.apply_style()
        elif key == "g_locked":
            if self.drag and self.drag[0] in ("move", "resize") and self.eff_locked:
                self.drag = None
            self._update_cursor(None)
            self._draw_grip()

    def apply_style(self):
        c = self.cfg
        self.win.configure(bg=c["bg"])
        self.canvas.configure(bg=c["bg"])
        self.win.attributes("-topmost", self.eff_topmost)
        if winutil.IS_WIN:
            self.hwnd = winutil.hwnd_of(self.win)
            winutil.style_widget_window(self.hwnd, c["alpha"], self.eff_clickthrough)
            winutil.round_corners(self.hwnd)
            winutil.border_color(self.hwnd, blend(c["bg"], c["fg"], 0.14))
        else:
            self.win.attributes("-alpha", c["alpha"])

    def set_common(self, key, value):
        self.cfg[key] = value
        if key in STYLE_KEYS:
            self.apply_style()
        elif key == "title":
            self.win.title(value)
            self.redraw()
        elif key in ("locked",):
            self._update_cursor(None)
            self.redraw()
        else:
            if key in ("bg", "fg", "accent"):
                self.apply_style()
            self.redraw()
        self.app.on_widget_changed(self)

    def set_opt(self, key, value):
        self.o[key] = value
        self.on_opt_changed(key)
        self.redraw()
        self.app.on_widget_changed(self)

    def on_opt_changed(self, key):
        pass

    def apply_preset(self, name):
        bg, fg, accent = theme.PRESETS[name]
        self.cfg.update(bg=bg, fg=fg, accent=accent)
        self.apply_style()
        self.redraw()
        self.app.on_widget_changed(self)

    # ------------------------------------------------------------ цвета и шрифты
    @property
    def fg(self):
        return self.cfg["fg"]

    @property
    def bg(self):
        return self.cfg["bg"]

    @property
    def accent(self):
        return self.cfg["accent"]

    @property
    def muted(self):
        return blend(self.cfg["fg"], self.cfg["bg"], 0.42)

    @property
    def track(self):
        return blend(self.cfg["fg"], self.cfg["bg"], 0.86)

    def status_color(self, kind):
        light = theme.luminance(self.bg) > 0.5
        return {
            "ok": "#16a34a" if light else "#4ade80",
            "danger": "#dc2626" if light else "#f87171",
            "warn": "#d97706" if light else "#fbbf24",
        }[kind]

    def font(self, key, px_size, weight="normal", family=None):
        px_size = max(7, int(px_size))
        f = self.fonts.get(key)
        family = family or theme.FONT
        if f is None:
            f = self.fonts[key] = tkfont.Font(root=self.win, family=family, size=-px_size, weight=weight)
        else:
            f.configure(family=family, size=-px_size, weight=weight)
        return f

    def fit_font(self, key, sample, max_px, max_w, weight="normal", family=None):
        f = self.font(key, max_px, weight, family)
        w = f.measure(sample)
        if w > max_w > 0:
            f.configure(size=-max(7, int(max_px * max_w / w)))
        return f

    # ------------------------------------------------------------ элементы canvas
    def set(self, key, **kw):
        """Меняет свойства элемента, только если они действительно изменились."""
        item = self.items.get(key)
        if item is None:
            return
        cached = self.cache.get(key)
        if cached == kw:
            return
        self.cache[key] = dict(kw)
        self.canvas.itemconfigure(item, **kw)

    def set_coords(self, key, *coords):
        item = self.items.get(key)
        if item is None:
            return
        coords = tuple(round(c, 1) for c in coords)
        ck = key + "#xy"
        if self.cache.get(ck) == coords:
            return
        self.cache[ck] = coords
        self.canvas.coords(item, *coords)

    def bar(self, key, x0, y, x1, thickness, color=None):
        """Полоса-индикатор: подложка + заполнение (линии со скруглёнными концами)."""
        cv = self.canvas
        t = max(2, thickness)
        self.items[key + "_track"] = cv.create_line(x0, y, x1, y, width=t, capstyle="round", fill=self.track)
        self.items[key] = cv.create_line(x0, y, x0, y, width=t, capstyle="round", fill=color or self.accent,
                                         state="hidden")
        self.items[key + "#geom"] = (x0, y, x1)

    def set_bar(self, key, frac, color=None):
        geom = self.items.get(key + "#geom")
        if not geom:
            return
        x0, y, x1 = geom
        frac = max(0.0, min(1.0, frac or 0.0))
        if frac < 0.005:
            self.set(key, state="hidden")
            return
        self.set_coords(key, x0, y, x0 + (x1 - x0) * frac, y)
        kw = {"state": "normal"}
        if color:
            kw["fill"] = color
        self.set(key, **kw)

    def button(self, name, x0, y0, x1, y1, text, kind="normal"):
        cv = self.canvas
        tag = "btn:" + name
        fill = self.accent if kind == "primary" else blend(self.fg, self.bg, 0.88)
        fg = "#ffffff" if kind == "primary" else self.fg
        r = min(8 * theme.S, (y1 - y0) / 2)
        self.items["btnbg:" + name] = rounded_rect(cv, x0, y0, x1, y1, r, fill=fill, outline="", tags=(tag,))
        f = self.font("btn", (y1 - y0) * 0.42)
        self.items["btntx:" + name] = cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=text, font=f, fill=fg,
                                                     tags=(tag,))
        self.items["btnfill:" + name] = fill

    def set_button_enabled(self, name, on):
        self.set("btntx:" + name, fill=self.fg if on else self.muted)

    # ------------------------------------------------------------ отрисовка
    def header(self, W, H):
        """Рисует заголовок. Возвращает (pad, y_top_контента)."""
        s = self.cfg["scale"]
        pad = max(8, int(min(W, H) * 0.075))
        if not self.cfg["show_title"]:
            return pad, pad
        size = max(9, min(H * 0.075, 13 * theme.S) * s)
        f = self.font("title", size, "bold")
        self.items["title"] = self.canvas.create_text(pad, pad, text=self.title_text(), font=f,
                                                      fill=self.muted, anchor="nw")
        return pad, pad + size * 1.75

    def title_text(self):
        return self.cfg["title"]

    def redraw(self):
        self._redraw_job = None
        if self.destroyed or not self.shown:
            return
        W, H = self.canvas.winfo_width(), self.canvas.winfo_height()
        if W < 20 or H < 20:
            W, H = self.cfg["w"], self.cfg["h"]
        self._size = (W, H)
        self.canvas.delete("all")
        self.items.clear()
        self.cache.clear()
        self.draw(W, H)
        self.refresh(datetime.now())
        self._draw_grip()
        if self.cfg["clickthrough"] or self.cfg["locked"]:
            pass

    def draw(self, W, H):
        raise NotImplementedError

    def refresh(self, now):
        pass

    def _draw_grip(self):
        cv = self.canvas
        cv.delete("grip")
        if not self.hover or self.eff_locked:
            return
        W, H = self._size
        g = GRIP * theme.S
        col = self.muted
        for i in range(3):
            d = (i + 1) * g / 4
            cv.create_line(W - d - 3, H - 3, W - 3, H - d - 3, fill=col, width=max(1, theme.S), tags=("grip",))

    # ------------------------------------------------------------ мышь
    def _btn_at(self):
        for t in self.canvas.gettags("current"):
            if t.startswith("btn:"):
                return t[4:]
        return None

    def _in_grip(self, x, y):
        W, H = self.win.winfo_width(), self.win.winfo_height()
        g = GRIP * theme.S
        return x >= W - g and y >= H - g

    def _press(self, e):
        btn = self._btn_at()
        if btn:
            self.drag = ("btn", btn)
            fill = self.items.get("btnfill:" + btn)
            if fill:
                self.canvas.itemconfigure(self.items["btnbg:" + btn], fill=blend(fill, self.fg, 0.15))
            return
        if self.eff_locked:
            self.drag = None
            return
        if self._in_grip(e.x, e.y):
            self.drag = ("resize", e.x_root, e.y_root, self.cfg["w"], self.cfg["h"])
        else:
            self.drag = ("move", e.x_root - self.cfg["x"], e.y_root - self.cfg["y"])

    def _motion(self, e):
        d = self.drag
        if not d:
            return
        if d[0] == "move":
            x, y = e.x_root - d[1], e.y_root - d[2]
            if self.app.settings.get("snap", True):
                x, y = self.app.snap(self, x, y, self.cfg["w"], self.cfg["h"], e.x_root, e.y_root)
            self.cfg.update(x=int(x), y=int(y))
            self.win.geometry(f"+{x}+{y}")
        elif d[0] == "resize":
            S = theme.S
            w = max(int(self.MIN[0] * S), d[3] + e.x_root - d[1])
            h = max(int(self.MIN[1] * S), d[4] + e.y_root - d[2])
            self.cfg.update(w=int(w), h=int(h))
            self.win.geometry(f"{w}x{h}")

    def _release(self, e):
        d, self.drag = self.drag, None
        if not d:
            return
        if d[0] == "btn":
            fill = self.items.get("btnfill:" + d[1])
            if fill:
                self.canvas.itemconfigure(self.items["btnbg:" + d[1]], fill=fill)
            if self._btn_at() == d[1]:
                self.on_button(d[1])
            return
        # координаты уже записаны в _motion: winfo_* здесь может вернуть устаревшее значение
        self.app.on_widget_changed(self, structural=False)

    def _double(self, e):
        if self._btn_at():
            return
        self.on_double()

    def on_double(self):
        self.app.open_settings(self)

    def on_button(self, name):
        pass

    def _update_cursor(self, e):
        if e is None:
            cur = "arrow" if self.eff_locked else "fleur"
        elif self._btn_at():
            cur = "hand2"
        elif self.eff_locked:
            cur = "arrow"
        elif self._in_grip(e.x, e.y):
            cur = "size_nw_se"
        else:
            cur = "fleur"
        if cur != self._cursor:
            self._cursor = cur
            self.canvas.configure(cursor=cur)

    def _hover_motion(self, e):
        if not self.drag:
            self._update_cursor(e)

    def _enter(self, _e):
        self.hover = True
        self._draw_grip()

    def _leave(self, _e):
        if self.drag:
            return
        self.hover = False
        self._draw_grip()

    def _configure(self, e):
        if (e.width, e.height) != self._size and self.shown and e.width > 1:
            if not self.drag:
                self.cfg.update(w=e.width, h=e.height)
            if self._redraw_job:
                self.win.after_cancel(self._redraw_job)
            self._redraw_job = self.win.after(15, self.redraw)

    # ------------------------------------------------------------ контекстное меню
    def extra_menu(self):
        return []

    def _menu(self, e):
        c = self.cfg
        m = tk.Menu(self.win, tearoff=0, bg=UI.surface, fg=UI.text, activebackground=UI.accent,
                    activeforeground="#ffffff", bd=0, relief="flat", selectcolor=UI.text)
        m.add_command(label="Настроить…", command=lambda: self.app.open_settings(self))
        for lbl, cmd in self.extra_menu():
            m.add_command(label=lbl, command=cmd)
        m.add_separator()
        top = tk.BooleanVar(value=self.eff_topmost)
        lock = tk.BooleanVar(value=self.eff_locked)
        title = tk.BooleanVar(value=c["show_title"])
        g = self.app.settings
        # при глобальном включении пункт показывает действующее состояние и недоступен
        m.add_checkbutton(label="Поверх всех окон" + (" (глобально)" if g.get("g_topmost") else ""),
                          variable=top, state="disabled" if g.get("g_topmost") else "normal",
                          command=lambda: self.set_common("topmost", top.get()))
        m.add_checkbutton(label="Закрепить на месте" + (" (глобально)" if g.get("g_locked") else ""),
                          variable=lock, state="disabled" if g.get("g_locked") else "normal",
                          command=lambda: self.set_common("locked", lock.get()))
        m.add_checkbutton(label="Показывать заголовок", variable=title,
                          command=lambda: self.set_common("show_title", title.get()))
        am = tk.Menu(m, tearoff=0, bg=UI.surface, fg=UI.text, activebackground=UI.accent, selectcolor=UI.text)
        av = tk.IntVar(value=int(round(c["alpha"] * 100 / 10) * 10))
        for p in (100, 90, 80, 70, 60, 50, 40):
            am.add_radiobutton(label=f"{p}%", value=p, variable=av,
                               command=lambda p=p: self.set_common("alpha", p / 100))
        m.add_cascade(label="Непрозрачность", menu=am)
        tm = tk.Menu(m, tearoff=0, bg=UI.surface, fg=UI.text, activebackground=UI.accent)
        for name in theme.PRESETS:
            tm.add_command(label=name, command=lambda n=name: self.apply_preset(n))
        m.add_cascade(label="Оформление", menu=tm)
        m.add_separator()
        m.add_command(label="Дублировать", command=lambda: self.app.duplicate_widget(self))
        m.add_command(label="Скрыть", command=lambda: self.app.set_widget_visible(self, False))
        m.add_command(label="Удалить", command=lambda: self.app.remove_widget(self))
        self._menu_vars = (top, lock, title, av)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()


def rounded_rect(cv, x0, y0, x1, y1, r, **kw):
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


# =============================================================================
class ClockWidget(BaseWidget):
    TYPE = "clock"
    NAME = "Часы"
    SIZE = (300, 150)
    MIN = (140, 70)
    OPTS = dict(seconds=True, h24=True, date=True, weekday=True, year=False)
    SETTINGS = [
        ("bool", "seconds", "Показывать секунды"),
        ("bool", "h24", "24-часовой формат"),
        ("bool", "date", "Показывать дату"),
        ("bool", "weekday", "День недели в дате"),
        ("bool", "year", "Год в дате"),
    ]

    def time_text(self, now):
        o = self.o
        if o["h24"]:
            return now.strftime("%H:%M:%S" if o["seconds"] else "%H:%M")
        h = now.hour % 12 or 12
        return f"{h}:{now.minute:02d}" + (f":{now.second:02d}" if o["seconds"] else "")

    def date_text(self, now):
        o = self.o
        s = f"{now.day} {MONTHS_GEN[now.month - 1]}"
        if o["year"]:
            s += f" {now.year}"
        if o["weekday"]:
            s = f"{WEEKDAYS[now.weekday()].capitalize()}, {s}"
        return s

    def draw(self, W, H):
        cv = self.canvas
        s = self.cfg["scale"]
        pad, top = self.header(W, H)
        avail = H - top - pad
        date_on = self.o["date"]
        sample = "00:00:00" if self.o["seconds"] else "00:00"
        ampm_w = 0
        tsize = avail * (0.62 if date_on else 0.85) * s
        if not self.o["h24"]:
            ampm_w = tsize * 0.6
        tf = self.fit_font("time", sample, tsize, W - 2 * pad - ampm_w, "bold", theme.FONT_DISPLAY)
        tpx = -tf.cget("size")
        dpx = max(9, min(tpx * 0.3, avail * 0.26)) if date_on else 0
        df = self.fit_font("date", "Воскресенье, 30 сентября 2026", dpx, W - 2 * pad) if date_on else None
        dpx = -df.cget("size") if df else 0
        block = tpx * 1.05 + (dpx * 1.5 if date_on else 0)
        y0 = top + (avail - block) / 2
        cx = W / 2 - ampm_w / 2
        self.items["time"] = cv.create_text(cx, y0 + tpx * 0.55, text="", font=tf, fill=self.fg, anchor="center")
        if not self.o["h24"]:
            af = self.font("ampm", tpx * 0.3, "bold")
            self.items["ampm"] = cv.create_text(cx, y0 + tpx * 0.25, text="", font=af, fill=self.accent, anchor="w")
            self._tf = tf
        if date_on:
            self.items["date"] = cv.create_text(W / 2, y0 + tpx * 1.05 + dpx * 0.85, text="", font=df,
                                                fill=self.muted, anchor="center")

    def refresh(self, now):
        t = self.time_text(now)
        self.set("time", text=t)
        if not self.o["h24"] and "ampm" in self.items:
            W = self._size[0]
            tw = self._tf.measure(t)
            x = self.canvas.coords(self.items["time"])[0] + tw / 2 + 4 * theme.S
            self.set_coords("ampm", x, self.canvas.coords(self.items["ampm"])[1])
            self.set("ampm", text="AM" if now.hour < 12 else "PM")
        if "date" in self.items:
            self.set("date", text=self.date_text(now))


# =============================================================================
class SystemWidget(BaseWidget):
    TYPE = "system"
    NAME = "Система"
    SIZE = (300, 250)
    MIN = (180, 90)
    # диски и сеть — отдельные виджеты («Диски», «Сеть»)
    OPTS = dict(cpu=True, ram=True, gpu=True, vram=True, temps=True, battery=False, graph=True, nrows=0)
    TEMPS_URL = "https://github.com/Andrew0ne77/Ritm#температура-процессора"
    SETTINGS = [
        ("bool", "cpu", "Процессор"),
        ("bool", "graph", "График загрузки процессора"),
        ("bool", "ram", "Оперативная память"),
        ("bool", "gpu", "Видеокарта (NVIDIA)"),
        ("bool", "vram", "Видеопамять (NVIDIA)"),
        ("bool", "temps", "Температуры"),
        ("note", "temp_note"),
        ("action", "Как включить температуру процессора", "open_temps_help"),
        ("bool", "battery", "Батарея (ноутбук)"),
    ]
    LABELS = {"cpu": "Процессор", "ram": "Память", "gpu": "Видеокарта", "vram": "Видеопамять", "battery": "Батарея"}

    def rows(self):
        """Строки, которые сейчас рисуются: без карты NVIDIA её строк нет."""
        has_gpu = self._gpu_seen
        return [k for k in ("cpu", "ram", "gpu", "vram", "battery")
                if self.o.get(k) and (has_gpu or k not in ("gpu", "vram"))]

    def on_create(self):
        self._gpu_seen = False
        if self.o["gpu"] or self.o["vram"]:
            self._gpu_seen = self.app.sysmon.gpu.read() is not None
        self._drawn = None
        self._grow()

    def on_opt_changed(self, key):
        self._grow()

    def _grow(self):
        """Строк стало больше, чем помещается, — увеличиваем высоту (один раз, дальше размер за пользователем)."""
        n = len(self.rows())
        if n <= (self.o.get("nrows") or 0):
            return
        self.o["nrows"] = n
        need = int((54 + n * 31 * self.cfg["scale"] + (50 if self.o["graph"] and self.o["cpu"] else 0)) * theme.S)
        if self.cfg["h"] < need:
            self.cfg["h"] = need
            self.win.geometry(f"{self.cfg['w']}x{need}")

    def temp_note(self):
        src = self.app.sysmon.cpu_temp.source
        if src:
            return f"Температура процессора: берётся из {src}."
        return ("Температура видеокарты читается сама. Температуру процессора Windows не отдаёт: она появится, если "
                "запущены LibreHardwareMonitor, Core Temp или MSI Afterburner.")

    def open_temps_help(self):
        webbrowser.open(self.TEMPS_URL)

    def title_text(self):
        return self.cfg["title"]

    def draw(self, W, H):
        cv = self.canvas
        s = self.cfg["scale"]
        pad, top = self.header(W, H)
        rows = self.rows()
        self._drawn = tuple(rows)
        avail = H - top - pad
        graph = self.o["graph"] and self.o["cpu"]
        gh = avail * ((0.36 if len(rows) < 3 else 0.26) if rows else 1) if graph else 0
        n = max(1, len(rows))
        rh = (avail - gh - (pad * 0.5 if graph else 0)) / n
        fs = max(9, min(rh * 0.36, 15 * theme.S) * s)
        lf = self.font("lbl", fs)
        vf = self.font("val", fs, "bold")
        bt = max(3, min(rh * 0.14, 7 * theme.S))
        y = top
        for k in rows:
            lbl = self.LABELS[k]
            self.items["l_" + k] = cv.create_text(pad, y + fs * 0.1, text=lbl, font=lf, fill=self.muted, anchor="nw")
            self.items["v_" + k] = cv.create_text(W - pad, y + fs * 0.1, text="—", font=vf, fill=self.fg, anchor="ne")
            if k in ("cpu", "gpu") and self.o["temps"]:  # температура — рядом с названием
                self.items["t_" + k] = cv.create_text(pad + lf.measure(lbl) + fs * 0.7, y + fs * 0.1, text="", font=lf,
                                                      fill=self.muted, anchor="nw")
            self.bar("b_" + k, pad + bt / 2, y + fs * 1.55 + bt / 2, W - pad - bt / 2, bt)
            y += rh
        if graph:
            gy0, gy1 = H - pad - gh, H - pad
            self._graph = (pad, gy0, W - pad, gy1)
            self.items["g_base"] = cv.create_line(pad, gy1, W - pad, gy1, fill=self.track)
            self.items["g_fill"] = cv.create_polygon(0, 0, 0, 0, 0, 0, fill=blend(self.accent, self.bg, 0.78),
                                                     outline="")
            self.items["g_line"] = cv.create_line(0, 0, 0, 0, fill=self.accent, width=max(1.5, 1.6 * theme.S))
            gf = self.font("glbl", max(8, fs * 0.75))
            self.items["g_lbl"] = cv.create_text(W - pad, gy0, text="ЦП · 60 с", font=gf, fill=self.muted,
                                                 anchor="ne")

    def level_color(self, pct):
        if pct >= 90:
            return self.status_color("danger")
        if pct >= 75:
            return self.status_color("warn")
        return self.accent

    def set_temp(self, key, t, warn, danger):
        if t is None:
            self.set("t_" + key, text="", fill=self.muted)
        else:
            col = self.status_color("danger") if t >= danger else self.status_color("warn") if t >= warn else self.muted
            self.set("t_" + key, text=f"{t:.0f}°C", fill=col)

    def refresh(self, now):
        d = self.app.sysmon.data
        if not d:
            return
        g = d.get("gpu")
        if g and not self._gpu_seen:  # драйвер появился после запуска
            self._gpu_seen = True
            self._grow()
        if self._drawn != tuple(self.rows()):
            self.redraw()
            return
        self.set_temp("cpu", d.get("cpu_temp"), 80, 90)
        self.set_temp("gpu", g["temp"] if g else None, 80, 87)
        if "v_gpu" in self.items:
            load = g["load"] if g else None
            self.set("v_gpu", text="—" if load is None else f"{load}%")
            self.set_bar("b_gpu", (load or 0) / 100, self.level_color(load or 0))
        if "v_vram" in self.items:
            if g:
                p = g["used"] * 100 / g["total"]
                self.set("v_vram", text=f"{g['used'] / 1024 ** 3:.1f} / {g['total'] / 1024 ** 3:.0f} ГБ".replace(".", ","))
                self.set_bar("b_vram", p / 100, self.level_color(p))
            else:
                self.set("v_vram", text="—")
                self.set_bar("b_vram", 0)
        if self.o["cpu"]:
            v = d["cpu"]
            self.set("v_cpu", text=f"{v:.0f}%")
            self.set_bar("b_cpu", v / 100, self.level_color(v))
        if self.o["ram"]:
            p = d["ram_pct"]
            used = d["ram_used"] / 1024 ** 3
            total = d["ram_total"] / 1024 ** 3
            self.set("v_ram", text=f"{used:.1f} / {total:.0f} ГБ".replace(".", ","))
            self.set_bar("b_ram", p / 100, self.level_color(p))
        if self.o["battery"]:
            b = d.get("battery")
            if b is None:
                self.set("v_battery", text="нет батареи")
            else:
                extra = " · заряд" if b.power_plugged else ""
                self.set("v_battery", text=f"{b.percent:.0f}%{extra}")
                self.set_bar("b_battery", b.percent / 100,
                             self.status_color("danger") if b.percent < 15 and not b.power_plugged else self.accent)
        if "g_line" in self.items:
            hist = list(self.app.sysmon.cpu_hist)
            x0, y0, x1, y1 = self._graph
            top = y0 + (y1 - y0) * 0.22
            if len(hist) >= 2:
                n = sysmon.SystemMonitor.HISTORY - 1
                step = (x1 - x0) / n
                start = x1 - step * (len(hist) - 1)
                pts = []
                for i, v in enumerate(hist):
                    pts += [start + i * step, y1 - (y1 - top) * min(100, v) / 100]
                self.canvas.coords(self.items["g_line"], *pts)
                self.canvas.coords(self.items["g_fill"], start, y1, *pts, x1, y1)


# =============================================================================
class NetWidget(BaseWidget):
    """Скорость сети: приём и отдача с графиком за минуту."""
    TYPE = "net"
    NAME = "Сеть"
    SIZE = (300, 160)
    MIN = (190, 80)
    OPTS = dict(graph=True, peak=True)
    SETTINGS = [
        ("bool", "graph", "График за минуту"),
        ("bool", "peak", "Показывать максимум на графике"),
    ]
    FLOOR = 50 * 1024  # масштаб графика не мельче 50 КБ/с, иначе фоновый шум выглядит как нагрузка

    @property
    def up_color(self):
        return self.status_color("ok")

    def draw(self, W, H):
        cv = self.canvas
        pad, top = self.header(W, H)
        avail = H - top - pad
        graph = self.o["graph"] and avail > 50 * theme.S
        vs = max(9, min(avail * (0.2 if graph else 0.42), 19 * theme.S) * self.cfg["scale"])
        half = (W - 2 * pad) / 2
        vf = self.fit_font("val", "↓ 888,8 МБ/с", vs, half - 6 * theme.S, "bold")
        lf = self.font("lbl", max(8, vs * 0.68))
        for i, (key, name, col) in enumerate((("down", "Приём", self.accent), ("up", "Отдача", self.up_color))):
            x = pad + i * half
            cv.create_text(x, top, text=name, font=lf, fill=self.muted, anchor="nw")
            self.items["v_" + key] = cv.create_text(x, top + vs * 0.95, text="—", font=vf, fill=col, anchor="nw")
        if graph:
            gy0, gy1 = top + vs * 2.7, H - pad
            self._graph = (pad, gy0, W - pad, gy1)
            cv.create_line(pad, gy1, W - pad, gy1, fill=self.track)
            self.items["g_fill"] = cv.create_polygon(0, 0, 0, 0, 0, 0, outline="",
                                                     fill=blend(self.accent, self.bg, 0.78))
            for key, col in (("up", self.up_color), ("down", self.accent)):
                self.items["g_" + key] = cv.create_line(0, 0, 0, 0, fill=col, width=max(1.5, 1.6 * theme.S))
            if self.o["peak"]:
                self.items["g_lbl"] = cv.create_text(W - pad, gy0, text="", font=self.font("glbl", max(8, vs * 0.6)),
                                                     fill=self.muted, anchor="ne")

    def refresh(self, now):
        d = self.app.sysmon.data
        if not d or "down" not in d:
            return
        self.set("v_down", text="↓ " + sysmon.fmt_rate(d["down"]))
        self.set("v_up", text="↑ " + sysmon.fmt_rate(d["up"]))
        hist = list(self.app.sysmon.net_hist)
        if "g_down" not in self.items or len(hist) < 2:
            return
        x0, y0, x1, y1 = self._graph
        real = max(max(p) for p in hist)
        peak = max(self.FLOOR, real)
        self.set("g_lbl", text=f"макс. {sysmon.fmt_rate(real)}")
        top = y0 + (y1 - y0) * 0.22
        step = (x1 - x0) / (sysmon.SystemMonitor.HISTORY - 1)
        start = x1 - step * (len(hist) - 1)
        for i, key in enumerate(("down", "up")):
            pts = []
            for n, p in enumerate(hist):
                pts += [start + n * step, y1 - (y1 - top) * p[i] / peak]
            self.canvas.coords(self.items["g_" + key], *pts)
            if key == "down":
                self.canvas.coords(self.items["g_fill"], start, y1, *pts, x1, y1)


# =============================================================================
class WeatherWidget(BaseWidget):
    """Погода сейчас и прогноз на 7 дней для выбранного города."""
    TYPE = "weather"
    NAME = "Погода"
    SIZE = (340, 300)
    MIN = (200, 90)
    OPTS = dict(city=None, details=True, precip=True)
    SETTINGS = [
        ("city", "Город"),
        ("bool", "details", "Ощущается и ветер"),
        ("bool", "precip", "Вероятность осадков"),
    ]
    STALE = 3 * 3600  # старше — честно пишем, на какое время данные

    def on_create(self):
        if not weather.valid_city(self.o.get("city")):
            self.o["city"] = dict(weather.DEFAULT_CITY)
        self._data = weather.load_cache(self.o["city"])
        self._error = ""
        self._next = 0.0
        self._fetching = False
        self._result = None
        self._drawn = None
        self._images = {}

    def title_text(self):
        title, city = self.cfg["title"], self.o["city"]["name"]
        return city if title == self.NAME else f"{title} · {city}"

    def extra_menu(self):
        return [("Обновить погоду", self.fetch_now),
                ("Сменить город…", lambda: self.app.open_settings(self)),
                ("Данные: Open-Meteo.com", lambda: webbrowser.open(weather.SITE_URL))]

    def set_city(self, city):
        self.o["city"] = dict(city)
        self._data, self._error = weather.load_cache(city), ""
        self.fetch_now()
        self.redraw()
        self.app.on_widget_changed(self)

    def fetch_now(self):
        self._next = 0.0
        self.poll()

    def poll(self):
        """Вызывается раз в секунду; сеть — раз в полчаса, после ошибки — через 2 минуты."""
        if self._result is not None:
            key, data, error = self._result
            self._result = None
            if key == weather.city_key(self.o["city"]):
                self._error = error
                if data:
                    self._data = data
                else:
                    self._next = min(self._next, time.monotonic() + 120)
            else:
                self._next = 0.0  # город сменили во время загрузки
        if self._fetching or time.monotonic() < self._next:
            return
        self._fetching = True
        self._next = time.monotonic() + weather.REFRESH_MIN * 60
        city = dict(self.o["city"])

        def run():
            data, error = None, ""
            try:
                data = weather.fetch(city)
            except Exception as e:
                error = str(e)[:120]
            self._result = (weather.city_key(city), data, error)
            self._fetching = False
        threading.Thread(target=run, daemon=True).start()

    def _icon(self, kind, size, x, y, anchor="center"):
        size = max(8, int(size))
        img = self._images.get((kind, size))
        if img is None:
            img = self._images[(kind, size)] = tk.PhotoImage(master=self.win, data=weather.icon_png(kind, size))
        self.canvas.create_image(x, y, image=img, anchor=anchor)

    def _state(self):
        """Всё, от чего зависит картинка: меняется — перерисовываем."""
        d = self._data
        if not d:
            return None, self._error, False, None
        stale = time.time() - d["fetched_at"] > self.STALE
        return d["fetched_at"], self._error if stale else "", stale, weather.city_today(d)

    def draw(self, W, H):
        cv, S = self.canvas, theme.S
        pad, top = self.header(W, H)
        avail = H - top - pad
        d = self._data
        self._drawn = self._state()
        if len(self._images) > 40:  # размеры при растягивании окна
            self._images.clear()
        if not d:
            cv.create_text(pad, top, anchor="nw", width=W - 2 * pad, font=self.font("small", 13 * S), fill=self.muted,
                           text=(self._error[:1].upper() + self._error[1:]) or "Загружаем погоду…")
            return
        days = weather.upcoming(d)
        col_w = (W - 2 * pad) / weather.DAYS
        f = max(8, min(col_w * 0.31, avail * 0.066, 15 * S) * self.cfg["scale"])
        # что из прогноза помещается по высоте: день, иконка, максимум, минимум, осадки
        ic = min(col_w * 0.8, avail * 0.17, 44 * S)
        head_min = min(avail, 48 * S)
        need = f * 3.1 + ic
        show_days = bool(days) and avail - head_min >= need
        show_min = show_days and avail - head_min >= need + f * 1.45
        show_rain = show_min and self.o["precip"] and avail - head_min >= need + f * 2.9
        # дата под днём недели — если после остальных строк ещё есть место
        extra = f * 1.45 * (show_min + show_rain)
        show_date = show_days and avail - head_min >= need + extra + f * 1.2
        fh = need + extra + f * 1.2 * show_date if show_days else 0
        head = min(avail - fh, max(92 * S, avail * 0.38))
        # сейчас
        big = min(head, W * 0.24)
        cy = top + head / 2 - (head * 0.06 if show_days else 0)
        icon, text = weather.describe(d["code"], d["is_day"])
        self._icon(icon, big, pad, cy, "w")
        tf = self.font("temp", big * 0.5, "bold", theme.FONT_DISPLAY)
        tx = pad + big * 1.12
        cv.create_text(tx, cy, text=weather.fmt_temp(d["temp"]).rstrip("°"), font=tf, fill=self.fg, anchor="w")
        tx += tf.measure(weather.fmt_temp(d["temp"]).rstrip("°"))
        cf = self.font("unit", big * 0.21)
        cv.create_text(tx + 2 * S, cy - big * 0.13, text="°C", font=cf, fill=self.fg, anchor="w")
        tx += cf.measure("°C") + 14 * S
        lines = [text]
        if self._drawn[2]:
            lines.append((self._error + " · " if self._error else "") + "данные от "
                         + time.strftime("%d.%m %H:%M", time.localtime(d["fetched_at"])))
        elif self.o["details"]:
            lines += [f"Ощущается {weather.fmt_temp(d['feels'])}"] if d["feels"] is not None else []
            lines += [f"Ветер {round(d['wind'])} м/с"] if d["wind"] is not None else []
        room = W - pad - tx
        if room > 50 * S:
            sf = self.font("small", max(8, min(head * 0.17, 13 * S) * self.cfg["scale"]))
            cv.create_text(W - pad, cy, text="\n".join(lines), font=sf, fill=self.fg, anchor="e", justify="right",
                           width=room)
        if not show_days:
            return
        # прогноз
        nf, hf = self.font("day", f), self.font("max", f * 1.08, "bold")
        lf, rf = self.font("min", f), self.font("rain", f * 0.86)
        df = self.font("date", f * 0.82)

        def short_date(d):
            return f"{d.day} {MONTHS_SHORT[d.month - 1]}"
        # «24 дек», а в узком окне «24.12» — одинаково для всех дней
        if any(df.measure(short_date(x["date"])) > col_w - 4 * S for x in days):
            def short_date(d):
                return f"{d:%d.%m}"
        y0 = H - pad - fh
        today = weather.city_today(d)
        for i, day in enumerate(days[:weather.DAYS]):
            x = pad + col_w * (i + 0.5)
            y = y0
            name = "Сег" if day["date"] == today else power.DAY_SHORT[day["date"].weekday()]
            cv.create_text(x, y, text=name, font=nf, fill=self.accent if day["date"] == today else self.fg, anchor="n")
            y += f * 1.6
            if show_date:
                cv.create_text(x, y - f * 0.12, text=short_date(day["date"]), font=df, fill=self.muted, anchor="n")
                y += f * 1.2
            self._icon(weather.describe(day["code"])[0], ic, x, y + ic / 2)
            y += ic + f * 0.1
            cv.create_text(x, y, text=weather.fmt_temp(day["max"]), font=hf, fill=self.fg, anchor="n")
            if show_min:
                y += f * 1.45
                cv.create_text(x, y, text=weather.fmt_temp(day["min"]), font=lf, fill=self.muted, anchor="n")
            if show_rain and day["precip"] is not None:
                y += f * 1.5
                txt = f"{round(day['precip'])}%"
                tw, dw = rf.measure(txt), f * 0.75
                self._icon("drop", dw, x - tw / 2, y + f * 0.62)
                cv.create_text(x - tw / 2 + dw * 0.75, y, text=txt, font=rf, fill=self.fg, anchor="nw")

    def refresh(self, now):
        if self._drawn != self._state():
            self.redraw()


# =============================================================================
class DisksWidget(BaseWidget):
    """Свободное место на нескольких дисках. disks=None — все подключённые, иначе список выбранных."""
    TYPE = "disks"
    NAME = "Диски"
    SIZE = (320, 170)
    MIN = (190, 80)
    ROW = 34  # высота строки, при которой текст читается; под неё окно растёт само
    OPTS = dict(disks=None, labels=True, total=True, rows=0)
    SETTINGS = [
        ("multi", "disks", "Какие диски показывать", lambda: DisksWidget.drive_choices()),
        ("bool", "labels", "Показывать названия дисков"),
        ("bool", "total", "Показывать общий объём"),
    ]

    @staticmethod
    def drive_choices():
        res = []
        for d in sysmon.list_drives():
            label = sysmon.volume_label(d)
            res.append((d, sysmon.drive_name(d) + (f" · {label}" if label else "")))
        return res

    def on_create(self):
        if self.o["disks"] is not None and not isinstance(self.o["disks"], list):
            self.o["disks"] = None
        self._drives, self._labels, self._scan_at = [], {}, 0.0
        self._drawn = None
        self._scan()
        self._grow()

    def _scan(self):
        """Список подключённых дисков обновляется раз в 30 с: флешки появляются и исчезают сами."""
        self._drives = sysmon.list_drives()
        self._labels = {d: sysmon.volume_label(d) for d in self._drives}
        self._scan_at = time.monotonic()

    def paths(self):
        chosen = self.o["disks"]
        return list(self._drives) if chosen is None else [d for d in chosen if isinstance(d, str)]

    def _grow(self):
        """Если выбранные диски не помещаются — увеличиваем высоту (уменьшить её можно вручную)."""
        head = 40 if self.cfg["show_title"] else 24
        rows = len(self.paths())
        if rows <= (self.o.get("rows") or 0):  # высоту под столько дисков уже подбирали — размер выбирает пользователь
            return
        self.o["rows"] = rows
        need = int((head + 14 + rows * self.ROW * self.cfg["scale"]) * theme.S)
        if self.cfg["h"] < need:
            self.cfg["h"] = need
            self.win.geometry(f"{self.cfg['w']}x{need}")

    def on_opt_changed(self, key):
        if key == "disks":
            self._scan()
            self._grow()

    def draw(self, W, H):
        cv = self.canvas
        pad, top = self.header(W, H)
        paths = self.paths()
        self._drawn = (tuple(paths), tuple(self._labels.items()))
        if not paths:
            self.items["empty"] = cv.create_text(pad, top, text="Выберите диски в настройках виджета", anchor="nw",
                                                 font=self.font("lbl", 12 * theme.S), fill=self.muted,
                                                 width=W - 2 * pad)
            return
        rh = (H - top - pad) / len(paths)
        fs = max(9, min(rh * 0.4, 14 * theme.S) * self.cfg["scale"])
        lf, vf = self.font("lbl", fs), self.font("val", fs, "bold")
        bt = max(3, min(rh * 0.16, 7 * theme.S))
        self._left = {}
        for i, d in enumerate(paths):
            y = top + i * rh
            label = self._labels.get(d, "") if self.o["labels"] else ""
            self._left[i] = sysmon.drive_name(d) + (f"  {label}" if label else "")
            self.items[f"l{i}"] = cv.create_text(pad, y, text=self._left[i], font=lf, fill=self.muted, anchor="nw")
            self.items[f"v{i}"] = cv.create_text(W - pad, y, text="—", font=vf, fill=self.fg, anchor="ne")
            self.bar(f"b{i}", pad + bt / 2, y + fs * 1.5 + bt / 2, W - pad - bt / 2, bt)

    def _fit(self, text, max_w):
        """Обрезает название диска многоточием, чтобы оно не наезжало на цифры."""
        f = self.fonts["lbl"]
        if f.measure(text) <= max_w:
            return text
        while len(text) > 2 and f.measure(text + "…") > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def level_color(self, pct):
        return self.status_color("danger" if pct >= 90 else "warn") if pct >= 75 else self.accent

    def refresh(self, now):
        if time.monotonic() - self._scan_at > 30:
            self._scan()
        paths = self.paths()
        if self._drawn != (tuple(paths), tuple(self._labels.items())):
            self._grow()
            self.redraw()  # набор дисков изменился; redraw сам вызовет refresh
            return
        usage = (self.app.sysmon.data or {}).get("disks") or {}
        W = self._size[0]
        for i, d in enumerate(paths):
            if d not in usage:
                continue  # первый опрос ещё впереди
            u = usage[d]
            if u is None:
                text, frac, col = "не подключён", 0, None
            else:
                text = f"своб. {sysmon.fmt_bytes(u.free)}"
                if self.o["total"]:
                    text += f" из {sysmon.fmt_bytes(u.total, 1 if u.total >= 1024 ** 4 else 0)}"
                frac, col = u.percent / 100, self.level_color(u.percent)
            if (self.cache.get(f"v{i}") or {}).get("text") != text:
                self.set(f"v{i}", text=text, fill=self.muted if u is None else self.fg)
                room = W - 2 * max(8, self.canvas.coords(self.items[f"l{i}"])[0]) - self.fonts["val"].measure(text)
                self.set(f"l{i}", text=self._fit(self._left[i], room - 8 * theme.S))
            self.set_bar(f"b{i}", frac, col)


# =============================================================================
class PowerWidget(BaseWidget):
    TYPE = "power"
    NAME = "Отключения"
    SIZE = (360, 260)
    MIN = (220, 120)
    # mode: online — графики outage-data-ua (по умолчанию), manual — ручной график / своя ссылка на JSON
    OPTS = dict(mode=None, region=outage_ua.DEFAULT_REGION, ua_group=outage_ua.DEFAULT_GROUP,
                ua_minutes=outage_ua.DEFAULT_MINUTES, ua_status="", ua_sig=None, ua_sig_key="",
                notify_changes=True,
                group="", schedule=None, notify_before=15, notify_restore=True,
                source_url="", source_minutes=60, source_status="")
    SETTINGS = [
        ("action", "Источник и график…", "open_editor"),
        ("int", "notify_before", "Предупреждать до отключения, мин (0 — нет)", 0, 240),
        ("bool", "notify_restore", "Сообщать о включении света по графику"),
        ("bool", "notify_changes", "Сообщать об изменении и публикации графика"),
    ]

    def on_create(self):
        if not isinstance(self.o.get("schedule"), dict):
            self.o["schedule"] = power.empty_schedule()
        if self.o.get("mode") not in ("online", "manual"):
            # старые виджеты с заполненным графиком или своей ссылкой остаются ручными
            legacy = not power.is_empty(self.o["schedule"]) or bool(self.o.get("source_url"))
            self.o["mode"] = "manual" if legacy else "online"
        self.o["region"] = self.o.get("region") or outage_ua.DEFAULT_REGION
        self.o["ua_group"] = self.o.get("ua_group") or outage_ua.DEFAULT_GROUP
        self._tl = {"off": [], "maybe": [], "unknown": []}
        self._tl_key = None
        self._ver = 0
        self._notified = set()
        self._prev_off = None
        self._next_fetch = 0.0
        self._fetching = False
        self._fetch_result = None
        # онлайн-источник
        self._parsed = None
        self._ua_meta = {}
        self._ua_error = ""
        self._ua_error_at = None
        self._ua_next = 0.0  # 0 — загрузить сразу при запуске
        self._ua_fetching = False
        self._ua_result = None
        self._load_ua_cache()

    @property
    def online(self):
        return self.o.get("mode") == "online"

    def title_text(self):
        if self.online:
            return f"{self.cfg['title']} · {outage_ua.group_label(self.o['ua_group'])}"
        g = self.o.get("group")
        return f"{self.cfg['title']} · {g}" if g else self.cfg["title"]

    def extra_menu(self):
        if self.online:
            return [("Обновить график сейчас", self.fetch_now),
                    ("Источник и график…", self.open_editor),
                    ("Открыть проект outage-data-ua", lambda: webbrowser.open(outage_ua.PROJECT_URL))]
        items = [("Источник и график…", self.open_editor)]
        if self.o.get("source_url"):
            items.append(("Обновить из источника", self.fetch_now))
        return items

    def open_editor(self):
        self.app.open_schedule_editor(self)

    def on_double(self):
        self.open_editor()

    def schedule_changed(self):
        self._ver += 1
        self._tl_key = None
        self.redraw()
        self.app.on_widget_changed(self)

    # --- онлайн-источник outage-data-ua ---
    def _load_ua_cache(self):
        """Показываем последний сохранённый график сразу, ещё до ответа сети."""
        raw, meta = outage_ua.load_cache(self.o["region"])
        self._parsed, self._ua_meta = None, {}
        if raw is not None:
            try:
                self._parsed, self._ua_meta = outage_ua.parse(raw), meta
            except ValueError:
                pass
        self._ver += 1
        self._tl_key = None

    def configure_source(self, mode, region, group, minutes):
        """Вызывается редактором: смена режима, региона, очереди или интервала."""
        o = self.o
        region_changed = region != o.get("region")
        mode_changed = mode != o.get("mode")
        o["mode"], o["region"], o["ua_group"] = mode, region, group
        o["ua_minutes"] = max(1, min(1440, int(minutes)))
        self._ua_next = min(self._ua_next, time.monotonic() + o["ua_minutes"] * 60)
        if region_changed:
            self._ua_error = ""
            self._load_ua_cache()
        if self.online:
            self._remember_signature(notify=False)
            o["ua_status"] = self.source_line()
            if region_changed or mode_changed or self._parsed is None:
                self.fetch_now()
        self.schedule_changed()

    def _remember_signature(self, notify=True):
        """Сравнивает график очереди с прошлым и сообщает о публикации/изменениях."""
        if self._parsed is None:
            return
        o = self.o
        key = f"{o['region']}|{o['ua_group']}"
        new = outage_ua.signature(self._parsed, o["ua_group"])
        old = o.get("ua_sig")
        if notify and o.get("ua_sig_key") == key and isinstance(old, dict) and o.get("notify_changes", True):
            today = outage_ua.kyiv_now().date()
            msgs = outage_ua.describe_changes(old, new, today)
            if msgs:
                text = "; ".join(msgs)
                text = text[0].upper() + text[1:] + ". Сегодня: " + \
                    outage_ua.day_text(self._parsed, o["ua_group"], today)
                tm = today + timedelta(days=1)
                if outage_ua.day_slots(self._parsed, o["ua_group"], tm) is not None:
                    text += ". Завтра: " + outage_ua.day_text(self._parsed, o["ua_group"], tm)
                self.app.notify(f"График отключений · очередь {outage_ua.group_label(o['ua_group'])}", text)
        o["ua_sig"], o["ua_sig_key"] = new, key

    def source_line(self):
        """Строка состояния источника: время публикации графика, последней проверки, ошибки."""
        p = self._parsed
        parts = []
        if self._ua_error:
            at = self._ua_error_at.strftime("%H:%M") if self._ua_error_at else ""
            parts.append(f"ошибка {at}: {self._ua_error}")
        if p:
            src = outage_ua.fmt_source_time(p)
            if src:
                parts.append(f"график от {src}")
            fetched = self._ua_meta.get("fetched_at")
            if fetched:
                lt = time.localtime(fetched)
                same_day = time.strftime("%Y%m%d", lt) == time.strftime("%Y%m%d")
                parts.append("проверено " + time.strftime("%H:%M" if same_day else "%d.%m %H:%M", lt))
            if self._ua_error:
                parts.append("показан сохранённый график")
            if not p.get("source_ok", True):
                parts.append("источник сообщает о сбое у поставщика")
        elif not self._ua_error:
            parts.append("загрузка графика…")
        return " · ".join(parts)

    def _poll_online(self, force=False):
        if self._ua_result is not None:
            ok, region, payload = self._ua_result
            self._ua_result = None
            if region == self.o["region"]:
                if ok:
                    raw, meta = payload
                    try:
                        self._parsed, self._ua_meta = outage_ua.parse(raw), meta
                        self._ua_error = ""
                    except ValueError as e:
                        ok, payload = False, str(e)
                if ok:
                    self._remember_signature(notify=True)
                    self._ver += 1
                    self._tl_key = None
                else:
                    self._ua_error, self._ua_error_at = payload, datetime.now()
                    # при ошибке пробуем снова через 2 минуты, но не чаще заданного интервала
                    self._ua_next = min(self._ua_next, time.monotonic() + 120)
                self.o["ua_status"] = self.source_line()
                self.app.on_widget_changed(self, structural=False)
                self.app.on_source_status(self)
            else:
                self._ua_next = 0.0  # регион сменили во время загрузки — сразу грузим новый
        if self._ua_fetching:
            return
        if not force and time.monotonic() < self._ua_next:
            return
        self._ua_fetching = True
        minutes = max(1, min(1440, int(self.o.get("ua_minutes") or outage_ua.DEFAULT_MINUTES)))
        self._ua_next = time.monotonic() + minutes * 60
        region = self.o["region"]

        def run():
            try:
                self._ua_result = (True, region, outage_ua.fetch(region))
            except Exception as e:
                self._ua_result = (False, region, str(e)[:140])
            finally:
                self._ua_fetching = False
        threading.Thread(target=run, daemon=True).start()

    # --- удалённый источник ---
    def fetch_now(self):
        if self.online:
            self._ua_next = 0.0
            self._poll_online(force=True)
            return
        self._next_fetch = 0.0
        self.poll_source(force=True)

    def poll_source(self, force=False):
        if self.online:
            self._poll_online(force)
            return
        if self._fetch_result is not None:
            ok, payload = self._fetch_result
            self._fetch_result = None
            stamp = datetime.now().strftime("%d.%m %H:%M")
            if ok:
                self.o["schedule"] = payload
                self.o["source_status"] = f"обновлено {stamp}"
                self.schedule_changed()
            else:
                self.o["source_status"] = f"ошибка {stamp}: {payload}"
                self.app.on_widget_changed(self, structural=False)
            self.app.on_source_status(self)
        url = (self.o.get("source_url") or "").strip()
        if not url or self._fetching:
            return
        if not force and time.monotonic() < self._next_fetch:
            return
        self._fetching = True
        self._next_fetch = time.monotonic() + max(5, int(self.o.get("source_minutes") or 60)) * 60
        group = self.o.get("group") or ""

        def run():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Ritm"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = json.loads(r.read().decode("utf-8-sig"))
                self._fetch_result = (True, power.schedule_from_json(data, group))
            except Exception as e:
                self._fetch_result = (False, str(e)[:120])
            finally:
                self._fetching = False
        threading.Thread(target=run, daemon=True).start()

    # --- отрисовка ---
    def draw(self, W, H):
        cv = self.canvas
        s = self.cfg["scale"]
        pad, top = self.header(W, H)
        avail = H - top - pad
        big = max(12, min(avail * 0.2, 30 * theme.S) * s)
        small = max(9, min(avail * 0.085, 13 * theme.S) * s)
        bf = self.font("status", big, "bold", theme.FONT_DISPLAY)
        sf = self.font("small", small)
        tf = self.font("tick", max(7, small * 0.8))
        y = top
        self.items["status"] = cv.create_text(pad, y, text="", font=bf, fill=self.fg, anchor="nw")
        y += big * 1.35
        self.items["count"] = cv.create_text(pad, y, text="", font=sf, fill=self.fg, anchor="nw")
        y += small * 1.9
        # таймлайны суток: сегодня и, если хватает места, завтра
        bh = max(6, min(avail * 0.09, 14 * theme.S))
        tick_h = small * 1.3
        line_h = small * 1.45
        two = H - pad - (y + bh + 2 + tick_h) >= bh + small * 0.7 + line_h * 2
        lab_w = tf.measure("Завт") + small * 0.5 if two else 0
        bx0, bx1 = pad + lab_w, W - pad
        self._bars = []
        for i in range(2 if two else 1):
            rounded_rect(cv, bx0, y, bx1, y + bh, bh / 2, fill=self.track, outline="")
            if two:
                cv.create_text(pad, y + bh / 2, text="Сег" if i == 0 else "Завт", font=tf, fill=self.muted,
                               anchor="w")
            self._bars.append((bx0, y, bx1, y + bh))
            if i == 0:
                self.items["now"] = cv.create_line(bx0, y - 3, bx0, y + bh + 3, fill=self.fg,
                                                   width=max(2, 2 * theme.S))
            y += bh + small * 0.7
        y -= small * 0.7
        ty = y + 2
        if H - pad - ty > small * 2.8:
            for hr in (0, 6, 12, 18, 24):
                x = bx0 + (bx1 - bx0) * hr / 24
                anchor = "nw" if hr == 0 else ("ne" if hr == 24 else "n")
                cv.create_text(x, ty, text=f"{hr}", font=tf, fill=self.muted, anchor=anchor)
            ty += tick_h
        self._lines_y = ty + small * 0.4
        rest = H - pad - self._lines_y
        self._n_lines = max(0, min(3, int((rest + small * 0.45) // line_h)))
        for i in range(self._n_lines):
            self.items[f"line{i}"] = cv.create_text(pad, self._lines_y + i * line_h, text="", font=sf,
                                                    fill=self.muted, anchor="nw", width=W - 2 * pad)
        self._seg_key = None

    def _timeline(self, now):
        key = (now.date(), now.hour, now.minute, self._ver)
        if key != self._tl_key:
            if self.online:
                self._tl = outage_ua.timeline(self._parsed, self.o["ua_group"], now)
            else:
                self._tl = {"off": power.timeline(self.o["schedule"], now), "maybe": [], "unknown": []}
            self._tl_key = key
        return self._tl

    def _status(self, tl, now):
        """Единый статус для обоих режимов: kind = off | on | maybe | unknown | empty | loading."""
        if self.online:
            if self._parsed is None:
                return {"kind": "loading"}
            return outage_ua.status(tl, now)
        if power.is_empty(self.o["schedule"]):
            return {"kind": "empty"}
        st = power.status(tl["off"], now)
        if st["off"]:
            return {"kind": "off", "since": st["since"], "until": st["until"], "until_known": True}
        return {"kind": "on", "next": st["next"], "next_end": st.get("next_end"), "horizon": None}

    def _day_lines(self, now):
        if self.online:
            today = outage_ua.kyiv_now(now).date()
            tm = today + timedelta(days=1)
            g = self.o["ua_group"]
            if self._parsed is None:
                return ["Сегодня: нет данных", "Завтра: нет данных"]
            return ["Сегодня: " + outage_ua.day_text(self._parsed, g, today),
                    "Завтра: " + outage_ua.day_text(self._parsed, g, tm)]
        sched = self.o["schedule"]
        today = power.intervals_for(sched, now.date())
        tomorrow = power.intervals_for(sched, now.date() + timedelta(days=1))
        return ["Сегодня: " + (power.format_intervals(today) or "без отключений"),
                "Завтра: " + (power.format_intervals(tomorrow) or "без отключений")]

    def refresh(self, now):
        tl = self._timeline(now)
        st = self._status(tl, now)
        kind = st["kind"]
        danger, warn, ok = (self.status_color(k) for k in ("danger", "warn", "ok"))
        if kind == "empty":
            self.set("status", text="График не задан", fill=self.muted)
            self.set("count", text="Двойной щелчок — открыть редактор", fill=self.muted)
        elif kind == "loading":
            self.set("status", text="Загрузка…" if not self._ua_error else "Нет данных", fill=self.muted)
            self.set("count", text=self._ua_error or "Получаем график отключений", fill=self.muted)
        elif kind == "unknown":
            self.set("status", text="График не опубликован", fill=self.muted)
            src = outage_ua.fmt_source_time(self._parsed)
            self.set("count", text=f"Данных на сейчас нет · источник от {src}" if src else
                     "Данных на сейчас нет", fill=self.muted)
        elif kind == "off":
            self.set("status", text="Отключение", fill=danger)
            if st["until_known"]:
                txt = f"Свет через {power.humanize(st['until'] - now)} · {power.when_label(st['until'], now)}"
            else:
                txt = f"Без света до {st['until']:%H:%M}+ · дальше график не опубликован"
            self.set("count", text=txt, fill=self.fg)
        else:
            nxt = st.get("next")
            if nxt:
                soon = nxt - now <= timedelta(minutes=max(1, int(self.o.get("notify_before") or 0) or 30))
                col = warn if soon or kind == "maybe" else ok
                txt = f"Отключение через {power.humanize(nxt - now)} · {power.when_label(nxt, now)}"
                tfill = self.fg
            elif st.get("horizon"):
                col = warn if kind == "maybe" else ok
                txt, tfill = "До конца опубликованного графика отключений нет", self.muted
            else:
                col = warn if kind == "maybe" else ok
                txt, tfill = "Отключений не запланировано", self.muted
            if kind == "maybe" and not nxt:
                txt, tfill = f"Возможно отключение до {st['maybe_until']:%H:%M}", self.fg
            self.set("status", text="Возможно отключение" if kind == "maybe" else "Свет есть", fill=col)
            self.set("count", text=txt, fill=tfill)
        # сегменты таймлайнов: отключение / возможно / нет данных
        unk = blend(self.muted, self.bg, 0.55)
        layers = ((tl["unknown"], unk), (tl["maybe"], warn), (tl["off"], danger))
        segs = [tuple(tuple(power.day_segments(iv, now.date() + timedelta(days=i))) for iv, _ in layers)
                for i in range(len(self._bars))]
        seg_key = (tuple(segs), self._size)
        if seg_key != self._seg_key:
            self._seg_key = seg_key
            self.canvas.delete("seg")
            for (x0, y0, x1, y1), day in zip(self._bars, segs):
                r = (y1 - y0) / 2
                for (_, col), lst in zip(layers, day):
                    for a, b in lst:
                        xa, xb = x0 + (x1 - x0) * a / 1440, x0 + (x1 - x0) * b / 1440
                        rounded_rect(self.canvas, xa, y0, max(xb, xa + 2), y1, min(r, (xb - xa) / 2), fill=col,
                                     outline="", tags=("seg",))
            self.canvas.tag_raise(self.items["now"])
        x0, y0, x1, y1 = self._bars[0]
        minute = now.hour * 60 + now.minute + now.second / 60
        nx = x0 + (x1 - x0) * minute / 1440
        self.set_coords("now", nx, y0 - 3, nx, y1 + 3)
        if self._n_lines:
            lines = self._day_lines(now)
            if self.online:
                lines.append("Источник: " + self.source_line())
            for i in range(self._n_lines):
                fill = self.fg if i < 2 and "не опубликован" not in lines[i] else self.muted
                self.set(f"line{i}", text=lines[i] if i < len(lines) else "", fill=fill)
        if kind in ("off", "on", "maybe"):
            self._notify({"off": kind == "off", "until": st.get("until"), "next": st.get("next")}, now)
        else:
            self._prev_off = None  # нет данных — не выдумываем «свет появился/пропал»

    def _notify(self, st, now):
        if self.online:
            where = f" (очередь {outage_ua.group_label(self.o['ua_group'])})"
        else:
            group = self.o.get("group")
            where = f" (группа {group})" if group else ""
        before = int(self.o.get("notify_before") or 0)
        if not st["off"] and st.get("next") and before > 0:
            left = st["next"] - now
            key = ("pre", st["next"])
            if timedelta(0) < left <= timedelta(minutes=before) and key not in self._notified:
                self._notified.add(key)
                self.app.notify("Скоро отключение света",
                                f"Через {power.humanize(left)}, {power.when_label(st['next'], now)}{where}")
        if self._prev_off is not None and self._prev_off != st["off"]:
            if st["off"]:
                self.app.notify("Отключение света по графику",
                                f"До {st['until']:%H:%M}{where}")
            elif self.o.get("notify_restore"):
                self.app.notify("Свет должен появиться", f"По графику отключение закончилось{where}")
        self._prev_off = st["off"]
        if len(self._notified) > 50:
            self._notified = {k for k in self._notified if k[1] > now}


# =============================================================================
class ComfyWidget(BaseWidget):
    TYPE = "comfy"
    NAME = "ComfyUI"
    SIZE = (300, 210)
    MIN = (200, 120)
    OPTS = dict(url="http://127.0.0.1:8188", notify_done=True)
    SETTINGS = [
        ("entry", "url", "Адрес сервера ComfyUI"),
        ("bool", "notify_done", "Уведомлять о завершении генерации"),
    ]

    def on_create(self):
        self.client = self.app.comfy.acquire(self.o["url"])

    def on_destroy(self):
        self.app.comfy.release(self.client)
        self.client = None

    def on_opt_changed(self, key):
        if key == "url":
            from .comfy import normalize_url
            self.o["url"] = normalize_url(self.o["url"])
            if self.client is None or self.client.url != self.o["url"]:
                self.app.comfy.release(self.client)
                self.client = self.app.comfy.acquire(self.o["url"])

    def extra_menu(self):
        return [("Открыть ComfyUI в браузере", lambda: webbrowser.open(self.o["url"])),
                ("Прервать генерацию", lambda: self.client and self.client.interrupt()),
                ("Очистить очередь", lambda: self.client and self.client.clear_queue())]

    def on_button(self, name):
        if not self.client:
            return
        if name == "open":
            webbrowser.open(self.o["url"])
        elif name == "stop":
            self.client.interrupt()
        elif name == "clear":
            self.client.clear_queue()

    def draw(self, W, H):
        cv = self.canvas
        s = self.cfg["scale"]
        pad, top = self.header(W, H)
        avail = H - top - pad
        big = max(11, min(avail * 0.14, 22 * theme.S) * s)
        small = max(8, min(avail * 0.08, 12.5 * theme.S) * s)
        bf = self.font("status", big, "bold", theme.FONT_DISPLAY)
        sf = self.font("small", small)
        y = top
        r = big * 0.28
        self.items["dot"] = cv.create_oval(pad, y + big * 0.62 - r, pad + 2 * r, y + big * 0.62 + r,
                                           fill=self.muted, outline="")
        self.items["status"] = cv.create_text(pad + 2 * r + big * 0.4, y, text="", font=bf, fill=self.fg,
                                              anchor="nw")
        y += big * 1.45
        self.items["detail"] = cv.create_text(pad, y, text="", font=sf, fill=self.muted, anchor="nw",
                                              width=W - 2 * pad)
        y += small * 1.7
        bt = max(4, min(avail * 0.05, 8 * theme.S))
        self.bar("prog", pad + bt / 2, y + bt / 2, W - pad - bt / 2, bt)
        y += bt + small * 0.5
        self.items["prog_t"] = cv.create_text(pad, y, text="", font=sf, fill=self.fg, anchor="nw")
        self.items["queue"] = cv.create_text(W - pad, y, text="", font=sf, fill=self.muted, anchor="ne")
        y += small * 1.6
        btn_h = max(20, min(avail * 0.17, 30 * theme.S))
        room = H - pad - y
        self._show_vram = room >= btn_h + small * 2.2
        if self._show_vram:
            self.items["vram_t"] = cv.create_text(pad, y, text="", font=sf, fill=self.muted, anchor="nw")
            self.bar("vram", pad + bt / 2, y + small * 1.55, W - pad - bt / 2, max(3, bt * 0.7))
            y += small * 2.2
        if H - pad - y >= btn_h * 0.9:
            by1 = H - pad
            by0 = by1 - btn_h
            gap = 6 * theme.S
            bw = (W - 2 * pad - 2 * gap) / 3
            for i, (name, text) in enumerate((("open", "Открыть"), ("stop", "Стоп"), ("clear", "Очистить"))):
                bx = pad + i * (bw + gap)
                self.button(name, bx, by0, bx + bw, by1, text, "primary" if name == "open" else "normal")

    def refresh(self, now):
        if not self.client:
            return
        st = self.client.snapshot()
        if not st["online"]:
            self.set("dot", fill=self.status_color("danger"))
            self.set("status", text="Не в сети")
            err = st["error"] or "подключение…"
            self.set("detail", text=f"{self.o['url'].split('://')[-1]} · {err}")
            self.set_bar("prog", 0)
            self.set("prog_t", text="")
            self.set("queue", text="")
            if self._show_vram:
                self.set("vram_t", text="")
                self.set_bar("vram", 0)
            for b in ("stop", "clear"):
                self.set_button_enabled(b, False)
            return
        busy = st["busy"]
        self.set("dot", fill=self.accent if busy else self.status_color("ok"))
        self.set("status", text="Генерация" if busy else "Готов")
        detail = st["device"] or "сервер доступен"
        if st["version"]:
            detail += f" · v{st['version']}"
        self.set("detail", text=detail)
        if busy and st["max"]:
            frac = st["value"] / st["max"]
            self.set_bar("prog", frac)
            self.set("prog_t", text=f"Шаг {st['value']} / {st['max']} · {frac * 100:.0f}%")
        elif busy:
            self.set_bar("prog", 0)
            el = time.monotonic() - st["job_started"] if st["job_started"] else 0
            self.set("prog_t", text=f"Выполняется… {int(el)} с" if el else "Выполняется…")
        else:
            self.set_bar("prog", 0)
            if st["last_duration"] is not None and st["last_done_at"]:
                ago = int(time.time() - st["last_done_at"])
                ago_s = f"{ago} с" if ago < 60 else (f"{ago // 60} мин" if ago < 3600 else f"{ago // 3600} ч")
                self.set("prog_t", text=f"Последняя: {st['last_duration']:.0f} с, {ago_s} назад")
            else:
                self.set("prog_t", text="Ожидание задач")
        q = st["queue"]
        self.set("queue", text=f"Очередь: {q}" if q else "Очередь пуста")
        if self._show_vram:
            tot, free = st["vram_total"], st["vram_free"]
            if tot:
                used = tot - free
                self.set("vram_t", text=f"Видеопамять {used / 1024 ** 3:.1f} / {tot / 1024 ** 3:.1f} ГБ".replace(".", ","))
                self.set_bar("vram", used / tot)
            else:
                self.set("vram_t", text="Видеопамять: нет данных")
        self.set_button_enabled("stop", busy)
        self.set_button_enabled("clear", q > 0)


WIDGET_TYPES = {cls.TYPE: cls for cls in (ClockWidget, WeatherWidget, SystemWidget, NetWidget, DisksWidget, PowerWidget,
                                     ComfyWidget)}
TYPE_INFO = {
    "clock": ("clock", "Часы", "Время и дата"),
    "weather": ("weather", "Погода", "Прогноз на 7 дней"),
    "system": ("system", "Система", "ЦП, память, видеокарта"),
    "net": ("net", "Сеть", "Скорость и график"),
    "disks": ("disks", "Диски", "Свободное место"),
    "power": ("power", "Отключения", "График и обратный отсчёт"),
    "comfy": ("comfy", "ComfyUI", "Прогресс и очередь"),
}
