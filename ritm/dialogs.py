"""Окна настроек виджета и редактора графика отключений."""
import json
import threading
import tkinter as tk
import webbrowser
from datetime import date, timedelta
from tkinter import filedialog, ttk

from . import outage_ua, power, storage, theme, ui, weather
from .theme import UI, px


class _Dialog(tk.Toplevel):
    def __init__(self, app, title, width=None):
        super().__init__(app.root)
        self.app = app
        self.withdraw()
        self.title(title)
        self.configure(bg=UI.bg)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        self.body = tk.Frame(self, bg=UI.bg, padx=px(18), pady=px(14))
        self.body.pack(fill="both", expand=True)

    def finish(self, ref=None):
        ui.center_on(self, ref)
        self.deiconify()
        ui.dark_window(self)
        self.lift()
        self.focus_force()

    def close(self):
        self.destroy()

    def section(self, text):
        f = tk.Frame(self.body, bg=UI.bg)
        f.pack(fill="x", pady=(px(10), px(4)))
        ui.label(f, text, "muted", 9, "bold").pack(anchor="w")
        card = tk.Frame(self.body, bg=UI.surface, padx=px(14), pady=px(8),
                        highlightthickness=1, highlightbackground=UI.border)
        card.pack(fill="x")
        return card

    def row(self, card, text, widget_factory, hint=None):
        r = tk.Frame(card, bg=UI.surface)
        r.pack(fill="x", pady=px(5))
        left = tk.Frame(r, bg=UI.surface)
        left.pack(side="left", fill="x", expand=True)
        ui.label(left, text, size=10).pack(anchor="w")
        if hint:
            ui.label(left, hint, "faint", 8, wraplength=px(260), justify="left").pack(anchor="w")
        w = widget_factory(r)
        w.pack(side="right", padx=(px(12), 0))
        return w


class SettingsDialog(_Dialog):
    def __init__(self, app, widget):
        super().__init__(app, f"Настройки — {widget.cfg['title']}")
        self.w = widget
        c = widget.cfg

        # --- оформление
        card = self.section("ОФОРМЛЕНИЕ")
        self.title_entry = self.row(card, "Заголовок", lambda p: ui.Entry(p, c["title"], width=22))
        self.title_entry.bind("<Return>", self._apply_title)
        self.title_entry.bind("<FocusOut>", self._apply_title)
        self.row(card, "Показывать заголовок",
                 lambda p: ui.Toggle(p, c["show_title"], lambda v: widget.set_common("show_title", v)))

        pr = tk.Frame(card, bg=UI.surface)
        pr.pack(fill="x", pady=px(6))
        ui.label(pr, "Готовые темы", size=10).pack(anchor="w", pady=(0, px(6)))
        chips = tk.Frame(pr, bg=UI.surface)
        chips.pack(anchor="w")
        for name, (bg, fg, ac) in theme.PRESETS.items():
            chip = tk.Canvas(chips, width=px(34), height=px(34), bg=UI.surface, highlightthickness=0,
                             cursor="hand2")
            chip.create_oval(px(2), px(2), px(32), px(32), fill=bg, outline=UI.border, width=px(2))
            chip.create_oval(px(12), px(12), px(22), px(22), fill=ac, outline="")
            chip.pack(side="left", padx=(0, px(6)))
            chip.bind("<ButtonRelease-1>", lambda e, n=name: self._preset(n))
            ui.Tooltip(chip, name)

        colors = tk.Frame(card, bg=UI.surface)
        colors.pack(fill="x", pady=px(6))
        self.swatches = {}
        for key, text in (("bg", "Фон"), ("fg", "Текст"), ("accent", "Акцент")):
            cell = tk.Frame(colors, bg=UI.surface)
            cell.pack(side="left", padx=(0, px(18)))
            sw = ui.Swatch(cell, c[key], lambda col, k=key: widget.set_common(k, col), title=text)
            sw.pack(side="left")
            ui.label(cell, text, size=10).pack(side="left", padx=(px(6), 0))
            self.swatches[key] = sw

        self.alpha_var = tk.DoubleVar(value=c["alpha"] * 100)
        self.alpha_lbl = None

        def alpha_row(p):
            f = tk.Frame(p, bg=UI.surface)
            s = ttk.Scale(f, from_=20, to=100, variable=self.alpha_var, length=px(150),
                          style="Ritm.Horizontal.TScale", command=self._alpha)
            s.pack(side="left")
            self.alpha_lbl = ui.label(f, f"{int(c['alpha'] * 100)}%", "muted", 9, width=5)
            self.alpha_lbl.pack(side="left")
            return f
        self.row(card, "Непрозрачность", alpha_row)

        self.scale_var = tk.DoubleVar(value=c["scale"] * 100)

        def scale_row(p):
            f = tk.Frame(p, bg=UI.surface)
            s = ttk.Scale(f, from_=60, to=160, variable=self.scale_var, length=px(150),
                          style="Ritm.Horizontal.TScale", command=self._scale)
            s.pack(side="left")
            self.scale_lbl = ui.label(f, f"{int(c['scale'] * 100)}%", "muted", 9, width=5)
            self.scale_lbl.pack(side="left")
            return f
        self.row(card, "Размер текста", scale_row)

        # --- поведение
        card = self.section("ПОВЕДЕНИЕ")
        g = app.settings
        over = " Сейчас включено глобально в «Настройках» — эта настройка вернётся, когда глобальную выключат."
        self.row(card, "Поверх всех окон", lambda p: ui.Toggle(p, c["topmost"], lambda v: widget.set_common("topmost", v)),
                 over.strip() if g.get("g_topmost") else None)
        self.row(card, "Закрепить на месте", lambda p: ui.Toggle(p, c["locked"], lambda v: widget.set_common("locked", v)),
                 "Запрещает перетаскивание и изменение размера." + (over if g.get("g_locked") else ""))
        self.row(card, "Сквозные клики",
                 lambda p: ui.Toggle(p, c["clickthrough"], lambda v: widget.set_common("clickthrough", v)),
                 "Виджет не мешает работе мыши. Отключить можно в главном окне или в меню трея."
                 + (over if g.get("g_clickthrough") else ""))

        # --- специфичные
        if widget.SETTINGS:
            card = self.section(widget.NAME.upper())
            for spec in widget.SETTINGS:
                self._spec_row(card, spec)

        foot = tk.Frame(self.body, bg=UI.bg)
        foot.pack(fill="x", pady=(px(14), 0))
        ui.Button(foot, "Готово", self.close, "primary").pack(side="right")
        ui.Button(foot, "Удалить виджет", self._remove, "danger").pack(side="left")
        self.finish(app.root if app.root.winfo_viewable() else None)

    def _spec_row(self, card, spec):
        w = self.w
        kind = spec[0]
        if kind == "bool":
            _, key, text = spec
            self.row(card, text, lambda p: ui.Toggle(p, w.o.get(key), lambda v: w.set_opt(key, v)))
        elif kind == "int":
            _, key, text, lo, hi = spec
            var = tk.StringVar(value=str(w.o.get(key, lo)))

            def make(p):
                sp = tk.Spinbox(p, from_=lo, to=hi, textvariable=var, width=5, bg=UI.surface2, fg=UI.text,
                                buttonbackground=UI.surface2, relief="flat", insertbackground=UI.text,
                                font=theme.font(10), highlightthickness=1, highlightbackground=UI.border,
                                command=lambda: commit())
                sp.bind("<FocusOut>", lambda e: commit())
                sp.bind("<Return>", lambda e: commit())
                return sp

            def commit():
                try:
                    v = max(lo, min(hi, int(var.get())))
                except ValueError:
                    v = w.o.get(key, lo)
                var.set(str(v))
                if v != w.o.get(key):
                    w.set_opt(key, v)
            self.row(card, text, make)
        elif kind == "choice":
            _, key, text, values_fn = spec
            values = values_fn()
            cur = w.o.get(key)
            if cur not in values:
                values = [cur] + values

            def make(p):
                cb = ttk.Combobox(p, values=values, state="readonly", width=8, style="Ritm.TCombobox",
                                  font=theme.font(10))
                cb.set(cur)
                cb.bind("<<ComboboxSelected>>", lambda e: w.set_opt(key, cb.get()))
                return cb
            self.row(card, text, make)
        elif kind == "multi":  # несколько значений: None в настройке = «все»
            _, key, text, choices_fn = spec
            choices = choices_fn()
            known = [v for v, _ in choices]
            cur = w.o.get(key)
            choices += [(v, f"{v.rstrip(chr(92))} · не подключён") for v in cur or [] if v not in known]
            ui.label(card, text, "muted", 9).pack(anchor="w", pady=(px(5), 0))
            toggles = {}

            def commit_multi(_v=None):
                on = [v for v, t in toggles.items() if t.value]
                w.set_opt(key, None if all_t.value and set(on) >= set(known) else on)

            def set_all(v):
                if v:
                    for t in toggles.values():
                        t.set(True)
                w.set_opt(key, None if v else [x for x, t in toggles.items() if t.value])

            def one(v):
                if not v:
                    all_t.set(False)  # выбор вручную отменяет «все»
                commit_multi()
            all_t = self.row(card, "Все диски", lambda p: ui.Toggle(p, cur is None, set_all),
                             "Новые диски и флешки появятся сами")
            for v, name in choices:
                toggles[v] = self.row(card, name, lambda p, v=v: ui.Toggle(p, cur is None or v in cur, one))
        elif kind == "note":
            ui.label(card, getattr(w, spec[1])(), "faint", 8, wraplength=px(330), justify="left").pack(
                anchor="w", pady=(0, px(4)))
        elif kind == "city":
            self._city_row(card, spec[1])
        elif kind == "entry":
            _, key, text = spec

            def make(p):
                e = ui.Entry(p, w.o.get(key, ""), width=26)

                def commit(_e=None):
                    v = e.get().strip()
                    if v != w.o.get(key):
                        w.set_opt(key, v)
                        e.set(w.o.get(key))
                e.bind("<Return>", commit)
                e.bind("<FocusOut>", commit)
                return e
            self.row(card, text, make)
        elif kind == "action":
            _, text, method = spec
            r = tk.Frame(card, bg=UI.surface)
            r.pack(fill="x", pady=px(5))
            ui.Button(r, text, getattr(w, method), "secondary").pack(anchor="w")

    def _city_row(self, card, text):
        """Выбор города: поиск по названию в фоне, затем щелчок по нужному варианту."""
        w = self.w

        def full(c):
            return c["name"] + (f", {c['region']}" if c.get("region") else "")
        current = ui.label(card, f"{text}: {full(w.o['city'])}", size=10, wraplength=px(330), justify="left")
        current.pack(anchor="w", pady=(px(5), px(4)))
        r = tk.Frame(card, bg=UI.surface)
        r.pack(fill="x")
        entry = self.city_entry = ui.Entry(r, "", width=24)
        entry.pack(side="left", fill="x", expand=True, ipady=px(2))
        status = self.city_status = ui.label(card, "Введите название и нажмите «Найти». Данные: Open-Meteo.com",
                                             "faint", 8, wraplength=px(330), justify="left")
        status.pack(anchor="w", pady=(px(4), 0))
        box = self.city_results = tk.Frame(card, bg=UI.surface)
        box.pack(fill="x")
        found = {"n": 0, "result": None}

        def resize():
            self.geometry("")
            ui.center_on(self, self.app.root if self.app.root.winfo_viewable() else None)

        def clear():
            for ch in box.winfo_children():
                ch.destroy()
            box.configure(height=1)

        def choose(c):
            clear()
            entry.set("")
            current.configure(text=f"{text}: {full(c)}")
            status.configure(text="Город выбран")
            w.set_city(c)
            resize()

        def poll(n):
            if not self.winfo_exists() or n != found["n"]:
                return
            if found["result"] is None:
                self.after(120, lambda: poll(n))
                return
            cities, error = found["result"]
            if error:
                status.configure(text=f"Не получилось: {error}")
            elif not cities:
                status.configure(text="Ничего не нашлось — проверьте название")
            else:
                status.configure(text="Выберите свой:")
                for c in cities:
                    ui.Button(box, full(c), lambda c=c: choose(c), size=9, padx=10, pady=4).pack(
                        fill="x", pady=(px(4), 0))
            resize()

        def find(_e=None):
            q = entry.get().strip()
            if len(q) < 2:
                status.configure(text="Введите хотя бы две буквы")
                return "break"
            clear()
            status.configure(text="Ищем…")
            found["n"] += 1
            found["result"] = None
            n = found["n"]

            def run():
                try:
                    res = (weather.search(q), "")
                except Exception as e:
                    res = ([], str(e)[:120])
                if n == found["n"]:
                    found["result"] = res
            threading.Thread(target=run, daemon=True).start()
            poll(n)
            return "break"
        entry.bind("<Return>", find)
        self.city_find = find
        ui.Button(r, "Найти", find, size=9, padx=12, pady=4).pack(side="right", padx=(px(8), 0))

    def _apply_title(self, _e=None):
        t = self.title_entry.get().strip() or self.w.NAME
        if t != self.w.cfg["title"]:
            self.w.set_common("title", t)
            self.title(f"Настройки — {t}")

    def _alpha(self, _v):
        v = round(self.alpha_var.get())
        self.alpha_lbl.configure(text=f"{v}%")
        if abs(v / 100 - self.w.cfg["alpha"]) >= 0.01:
            self.w.set_common("alpha", v / 100)

    def _scale(self, _v):
        v = round(self.scale_var.get() / 5) * 5
        self.scale_lbl.configure(text=f"{v}%")
        if abs(v / 100 - self.w.cfg["scale"]) >= 0.01:
            self.w.set_common("scale", v / 100)

    def _preset(self, name):
        self.w.apply_preset(name)
        for k in ("bg", "fg", "accent"):
            self.swatches[k].set(self.w.cfg[k])

    def _remove(self):
        self.close()
        self.app.remove_widget(self.w)

    def close(self):
        if self.winfo_exists():
            self._apply_title()
        self.app.dialogs.pop(("settings", self.w.cfg["id"]), None)
        super().close()


class ScheduleEditor(_Dialog):
    def __init__(self, app, widget):
        super().__init__(app, "График отключений")
        self.w = widget
        o = widget.o
        sched = o.get("schedule") or power.empty_schedule()
        self._regions = outage_ua.known_regions()
        self._preview = {}       # регион → разобранный график (для списка очередей и предпросмотра)
        self._pending = {}       # регион → результат фоновой загрузки
        self._loading = set()
        self._closed = False
        self._errors = {}
        if widget._parsed is not None:
            self._preview[o["region"]] = widget._parsed

        # ---------------- источник
        card = self.section("ИСТОЧНИК ГРАФИКА")
        self.mode_cb = self.row(card, "Откуда брать график", lambda p: ttk.Combobox(
            p, values=[self.MODE_ONLINE, self.MODE_MANUAL], state="readonly", width=30, style="Ritm.TCombobox",
            font=theme.font(10)))
        self.mode_cb.set(self.MODE_ONLINE if o.get("mode") == "online" else self.MODE_MANUAL)
        self.mode_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_mode())

        mark = set(self.body.winfo_children())
        card = self.section("ГРАФИКИ OUTAGE-DATA-UA")
        self.region_cb = self.row(card, "Регион", lambda p: ttk.Combobox(
            p, state="readonly", width=24, style="Ritm.TCombobox", font=theme.font(10)))
        self.group_cb = self.row(card, "Очередь (группа)", lambda p: ttk.Combobox(
            p, state="readonly", width=10, style="Ritm.TCombobox", font=theme.font(10)),
            "Номер очереди — в квитанции, приложении или на сайте вашего поставщика")
        self.ua_min = self.row(card, "Проверять обновления, мин", lambda p: tk.Spinbox(
            p, from_=1, to=1440, width=6, bg=UI.surface2, fg=UI.text, buttonbackground=UI.surface2,
            relief="flat", insertbackground=UI.text, font=theme.font(10)),
            "Обновление также выполняется при каждом запуске программы")
        self.ua_min.delete(0, "end")
        self.ua_min.insert(0, str(o.get("ua_minutes") or outage_ua.DEFAULT_MINUTES))
        self._fill_regions(o["region"])
        self.region_cb.bind("<<ComboboxSelected>>", lambda e: self._on_region())
        self.group_cb.bind("<<ComboboxSelected>>", lambda e: self._update_preview())
        self.preview = ui.label(card, "", size=9, wraplength=px(460), justify="left")
        self.preview.pack(anchor="w", pady=(px(6), 0))
        self.ua_status = ui.label(card, widget.source_line() if widget.online else "", "muted", 8,
                                  wraplength=px(460), justify="left")
        self.ua_status.pack(anchor="w", pady=(px(4), 0))
        self.attention = ui.label(card, "", "faint", 8, wraplength=px(460), justify="left")
        self.attention.pack(anchor="w", pady=(px(4), 0))
        tools = tk.Frame(card, bg=UI.surface)
        tools.pack(fill="x", pady=(px(6), 0))
        ui.Button(tools, "Обновить сейчас", self._refresh_now, size=9, padx=10, pady=4).pack(side="left")
        ui.Button(tools, "Скопировать в ручной график", self._copy_to_manual, size=9, padx=10, pady=4).pack(
            side="left", padx=px(6))
        ui.Button(tools, "О проекте", lambda: webbrowser.open(outage_ua.PROJECT_URL), "ghost", size=9,
                  padx=10, pady=4).pack(side="right")
        self._online_parts = [c for c in self.body.winfo_children() if c not in mark]

        mark = set(self.body.winfo_children())
        card = self.section("ГРУППА / ОЧЕРЕДЬ")
        self.group = self.row(card, "Название группы", lambda p: ui.Entry(p, o.get("group", ""), width=14),
                              "Показывается в заголовке. Нужна, если источник содержит несколько групп")

        card = self.section("ЕЖЕНЕДЕЛЬНЫЙ ГРАФИК")
        ui.label(card, "Интервалы через запятую, например: 08:00-12:00, 16:00-20:00. "
                       "Интервал 22:00-02:00 переходит через полночь.",
                 "faint", 9, wraplength=px(460), justify="left").pack(anchor="w", pady=(0, px(6)))
        self.day_entries, self.day_errors = [], {}
        grid = tk.Frame(card, bg=UI.surface)
        grid.pack(fill="x")
        weekly = sched.get("weekly") or {}
        for i in range(7):
            ui.label(grid, power.DAY_NAMES[i], size=10, anchor="w", width=12).grid(row=i, column=0, sticky="w",
                                                                                pady=px(2))
            e = ui.Entry(grid, weekly.get(str(i), ""), width=40)
            e.grid(row=i, column=1, sticky="ew", pady=px(2), ipady=px(2))
            e.bind("<KeyRelease>", lambda ev, n=i: self._validate_day(n))
            self.day_entries.append(e)
        grid.columnconfigure(1, weight=1)
        self.week_err = ui.label(card, "", "danger", 8, wraplength=px(460), justify="left")
        self.week_err.pack(anchor="w")
        tools = tk.Frame(card, bg=UI.surface)
        tools.pack(fill="x", pady=(px(6), 0))
        ui.Button(tools, "Понедельник → во все дни", self._copy_monday, size=9, padx=10, pady=4).pack(side="left")
        ui.Button(tools, "Будни → Пн, выходные → Сб", self._copy_weekdays, size=9, padx=10, pady=4).pack(
            side="left", padx=px(6))
        ui.Button(tools, "Очистить", self._clear, "ghost", size=9, padx=10, pady=4).pack(side="right")

        card = self.section("ОСОБЫЕ ДАТЫ")
        ui.label(card, "Важнее еженедельного графика. По строке на дату: «24.12.2026: 10:00-14:00». "
                       "Пустой список после двоеточия — без отключений.",
                 "faint", 9, wraplength=px(460), justify="left").pack(anchor="w", pady=(0, px(6)))
        self.dates = tk.Text(card, height=3, bg=UI.surface2, fg=UI.text, insertbackground=UI.text, relief="flat",
                             font=theme.font(10), highlightthickness=1, highlightbackground=UI.border,
                             highlightcolor=UI.accent, wrap="none", padx=px(6), pady=px(4))
        self.dates.pack(fill="x")
        self.dates.insert("1.0", power.format_dates_text(power.prune_dates(sched.get("dates"), date.today())))
        self.dates_err = ui.label(card, "", "danger", 8)
        self.dates_err.pack(anchor="w")

        card = self.section("АВТООБНОВЛЕНИЕ (НЕОБЯЗАТЕЛЬНО)")
        ui.label(card, "Ссылка на JSON вида {\"weekly\": {\"0\": \"08:00-12:00\"}, \"dates\": {…}} "
                       "или {\"groups\": {\"3.1\": {…}}}. Загруженный график заменяет ручные правки.",
                 "faint", 9, wraplength=px(460), justify="left").pack(anchor="w", pady=(0, px(6)))
        src = tk.Frame(card, bg=UI.surface)
        src.pack(fill="x")
        self.src = ui.Entry(src, o.get("source_url", ""), width=36)
        self.src.pack(side="left", fill="x", expand=True, ipady=px(2))
        ui.label(src, " каждые ", "muted", 9).pack(side="left")
        self.src_min = tk.Spinbox(src, from_=5, to=1440, width=5, bg=UI.surface2, fg=UI.text,
                                  buttonbackground=UI.surface2, relief="flat", insertbackground=UI.text,
                                  font=theme.font(10))
        self.src_min.delete(0, "end")
        self.src_min.insert(0, str(o.get("source_minutes") or 60))
        self.src_min.pack(side="left")
        ui.label(src, " мин", "muted", 9).pack(side="left")
        self.src_status = ui.label(card, o.get("source_status", ""), "muted", 8)
        self.src_status.pack(anchor="w", pady=(px(4), 0))
        self._manual_parts = [c for c in self.body.winfo_children() if c not in mark]

        self.foot = foot = tk.Frame(self.body, bg=UI.bg)
        foot.pack(fill="x", pady=(px(14), 0))
        ui.Button(foot, "Сохранить", self.save, "primary").pack(side="right")
        ui.Button(foot, "Отмена", self.close, "ghost").pack(side="right", padx=px(6))
        ui.Button(foot, "Импорт…", self._import, size=9).pack(side="left")
        ui.Button(foot, "Экспорт…", self._export, size=9).pack(side="left", padx=px(6))
        self._pack_info = {c: c.pack_info() for c in self._online_parts + self._manual_parts}
        self._apply_mode(initial=True)
        self._update_preview()
        if o["region"] not in self._preview:
            self._load_region(o["region"])
        threading.Thread(target=self._discover, daemon=True).start()
        self.after(250, self._poll)
        self.finish(app.root if app.root.winfo_viewable() else None)

    MODE_ONLINE = "Автоматически — outage-data-ua"
    MODE_MANUAL = "Вручную / своя ссылка на JSON"

    # ---------------- источник outage-data-ua
    def _mode(self):
        return "online" if self.mode_cb.get() == self.MODE_ONLINE else "manual"

    def _apply_mode(self, initial=False):
        online = self._mode() == "online"
        show, hide = (self._online_parts, self._manual_parts) if online else (self._manual_parts,
                                                                               self._online_parts)
        for c in hide:
            c.pack_forget()
        for c in show:
            info = dict(self._pack_info[c])
            info.pop("in", None)
            c.pack(in_=self.body, before=self.foot, **info)
        if not initial:
            self.geometry("")  # пересчитать размер окна под видимые разделы
            ui.center_on(self, self.app.root if self.app.root.winfo_viewable() else None)

    def _fill_regions(self, current):
        self._region_ids = sorted(self._regions, key=lambda r: (r != outage_ua.DEFAULT_REGION, self._regions[r]))
        if current and current not in self._region_ids:
            self._region_ids.insert(0, current)
        self.region_cb.configure(values=[outage_ua.region_name(r) for r in self._region_ids])
        self.region_cb.set(outage_ua.region_name(current))

    def _region(self):
        names = [outage_ua.region_name(r) for r in self._region_ids]
        cur = self.region_cb.get()
        return self._region_ids[names.index(cur)] if cur in names else outage_ua.DEFAULT_REGION

    def _group(self):
        g = self.group_cb.get().strip()
        return f"GPV{g}" if g and not g.upper().startswith("GPV") else (g or outage_ua.DEFAULT_GROUP)

    def _on_region(self):
        region = self._region()
        if region not in self._preview:
            self._load_region(region)
        self._update_preview()

    def _load_region(self, region, force=False):
        if region in self._loading:
            return
        if not force:
            raw, _ = outage_ua.load_cache(region)
            if raw is not None:
                try:
                    self._preview[region] = outage_ua.parse(raw)
                except ValueError:
                    pass
        self._loading.add(region)

        def run():
            try:
                raw, _ = outage_ua.fetch(region)
                self._pending[region] = (True, outage_ua.parse(raw))
            except Exception as e:
                self._pending[region] = (False, str(e)[:140])
        threading.Thread(target=run, daemon=True).start()

    def _discover(self):
        try:
            found = outage_ua.discover_regions()
        except Exception:
            return
        self._pending["#regions"] = (True, found)

    def _poll(self):
        if self._closed or not self.winfo_exists():
            return
        changed = False
        for key in list(self._pending):
            ok, payload = self._pending.pop(key)
            if key == "#regions":
                if ok and set(payload) - set(self._regions):
                    cur = self._region()
                    self._regions = outage_ua.known_regions()
                    self._fill_regions(cur)
                continue
            self._loading.discard(key)
            if ok:
                self._preview[key] = payload
                self._errors.pop(key, None)
            else:
                self._errors[key] = payload
            changed = True
        if changed:
            self._update_preview()
        self.after(250, self._poll)

    def _update_preview(self):
        region = self._region()
        p = self._preview.get(region)
        groups = (p or {}).get("groups") or outage_ua.STD_GROUPS
        labels = [outage_ua.group_label(g) for g in groups]
        cur = self.group_cb.get() or outage_ua.group_label(self.w.o.get("ua_group") or outage_ua.DEFAULT_GROUP)
        if cur not in labels:
            want = outage_ua.group_label(outage_ua.DEFAULT_GROUP)
            cur = want if want in labels else labels[0]
        self.group_cb.configure(values=labels)
        self.group_cb.set(cur)
        g = self._group()
        if p is None:
            err = self._errors.get(region)
            self.preview.configure(text=f"Не удалось загрузить: {err}" if err else "Загрузка графика…")
            self.attention.configure(text="")
            return
        today = outage_ua.kyiv_now().date()
        tm = today + timedelta(days=1)
        lines = [f"Сегодня, {today:%d.%m}: {outage_ua.day_text(p, g, today)}",
                 f"Завтра, {tm:%d.%m}: {outage_ua.day_text(p, g, tm)}"]
        src, chk = outage_ua.fmt_source_time(p), outage_ua.fmt_checked(p)
        if src:
            lines.append(f"График опубликован поставщиком: {src} (Киев)" + (f" · проверен проектом: {chk}"
                                                                          if chk else ""))
        if region in self._errors:
            lines.append(f"Ошибка обновления: {self._errors[region]} — показан сохранённый график")
        self.preview.configure(text="\n".join(lines))
        att = p.get("attention") or ""
        self.attention.configure(text=("Сообщение поставщика: " + att) if att else "")

    def _refresh_now(self):
        region = self._region()
        if region == self.w.o.get("region") and self.w.online:
            self.w.fetch_now()
        self._load_region(region, force=True)
        self.preview.configure(text="Обновление…")

    def _copy_to_manual(self):
        p = self._preview.get(self._region())
        if not p:
            return
        dates = outage_ua.to_manual_dates(p, self._group())
        cur = {}
        try:
            cur = power.parse_dates_text(self.dates.get("1.0", "end"))
        except ValueError:
            pass
        cur.update(dates)
        self.dates.delete("1.0", "end")
        self.dates.insert("1.0", power.format_dates_text(cur))
        self.group.set(outage_ua.group_label(self._group()))
        self.mode_cb.set(self.MODE_MANUAL)
        self._apply_mode()

    def _validate_day(self, i):
        entry = self.day_entries[i]
        try:
            power.parse_intervals(entry.get())
            self.day_errors.pop(i, None)
            ok = True
        except ValueError as e:
            self.day_errors[i] = f"{power.DAY_NAMES[i]}: {e}"
            ok = False
        entry.configure(highlightbackground=UI.border if ok else UI.danger)
        self.week_err.configure(text="\n".join(self.day_errors[k] for k in sorted(self.day_errors)))
        return ok

    def _copy_monday(self):
        v = self.day_entries[0].get()
        for i in range(1, 7):
            self.day_entries[i].set(v)
            self._validate_day(i)

    def _copy_weekdays(self):
        wd, we = self.day_entries[0].get(), self.day_entries[5].get()
        for i in range(1, 5):
            self.day_entries[i].set(wd)
        self.day_entries[6].set(we)
        for i in range(7):
            self._validate_day(i)

    def _clear(self):
        for i, e in enumerate(self.day_entries):
            e.set("")
            self._validate_day(i)
        self.dates.delete("1.0", "end")

    def collect(self):
        ok = all([self._validate_day(i) for i in range(7)])
        weekly = {}
        if ok:
            for i in range(7):
                weekly[str(i)] = power.format_intervals(power.parse_intervals(self.day_entries[i].get()))
        try:
            dates = power.parse_dates_text(self.dates.get("1.0", "end"))
            self.dates_err.configure(text="")
        except ValueError as e:
            self.dates_err.configure(text=str(e))
            ok = False
            dates = {}
        return ok, {"weekly": weekly, "dates": dates}

    def save(self):
        mode = self._mode()
        ok, sched = self.collect()
        if not ok and mode == "manual":
            return
        o = self.w.o
        url_changed = False
        if ok:  # в онлайн-режиме ошибочные ручные поля просто не сохраняются
            o["group"] = self.group.get().strip()
            o["schedule"] = sched
            url = self.src.get().strip()
            try:
                minutes = max(5, min(1440, int(self.src_min.get())))
            except ValueError:
                minutes = 60
            url_changed = url != o.get("source_url")
            o["source_url"], o["source_minutes"] = url, minutes
            if not url:
                o["source_status"] = ""
        try:
            ua_minutes = max(1, min(1440, int(self.ua_min.get())))
        except ValueError:
            ua_minutes = outage_ua.DEFAULT_MINUTES
        self.w.configure_source(mode, self._region(), self._group(), ua_minutes)
        if mode == "manual" and o.get("source_url") and url_changed:
            self.w.fetch_now()
        self.close()

    def _import(self):
        path = filedialog.askopenfilename(parent=self, title="Импорт графика",
                                          filetypes=[("JSON", "*.json"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                sched = power.schedule_from_json(json.load(f), self.group.get().strip())
        except Exception as e:
            self.dates_err.configure(text=f"Импорт не удался: {e}")
            if self._mode() != "manual":
                self.preview.configure(text=f"Импорт не удался: {e}")
            return
        if self._mode() != "manual":  # импорт файла — это ручной график
            self.mode_cb.set(self.MODE_MANUAL)
            self._apply_mode()
        for i in range(7):
            self.day_entries[i].set(sched["weekly"].get(str(i), ""))
            self._validate_day(i)
        self.dates.delete("1.0", "end")
        self.dates.insert("1.0", power.format_dates_text(sched["dates"]))
        self.dates_err.configure(text="")

    def _export(self):
        if self._mode() == "online":  # текущий онлайн-график → файл, понятный ручному импорту
            p = self._preview.get(self._region())
            if not p:
                return
            ok, sched = True, {"weekly": {str(i): "" for i in range(7)},
                               "dates": outage_ua.to_manual_dates(p, self._group())}
        else:
            ok, sched = self.collect()
        if not ok:
            return
        path = filedialog.asksaveasfilename(parent=self, title="Экспорт графика", defaultextension=".json",
                                            initialfile="график.json", filetypes=[("JSON", "*.json")])
        if path:
            storage.write_json(path, sched)

    def set_status(self, text):
        if not self.winfo_exists():
            return
        if self.w.online:
            self.ua_status.configure(text=text)
            region = self.w.o.get("region")
            if self.w._parsed is not None:  # свежие данные виджета — и в предпросмотр
                self._preview[region] = self.w._parsed
                self._errors.pop(region, None)
                self._update_preview()
        else:
            self.src_status.configure(text=text)

    def close(self):
        self._closed = True
        self.app.dialogs.pop(("schedule", self.w.cfg["id"]), None)
        super().close()
