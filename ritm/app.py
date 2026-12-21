"""Главное окно, трей, единый таймер, профили."""
import os
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox

from . import APP_ID, APP_NAME, VERSION, outage_ua, storage, theme, ui, winutil
from .comfy import ComfyHub
from .desktop import DesktopKeeper
from .dialogs import ScheduleEditor, SettingsDialog
from .sysmon import SystemMonitor
from .theme import UI, px
from .widgets import TYPE_INFO, WIDGET_TYPES

SNAP = 14
GAP = 10

# Глобальное управление виджетами: (ключ настройки, (название, подсказка)).
# Включённое глобальное значение важнее индивидуального, но индивидуальные настройки не перезаписываются.
GLOBAL_ITEMS = [
    ("g_topmost", ("Поверх всех окон", "Все виджеты отображаются поверх других приложений")),
    ("g_locked", ("Закрепить все виджеты", "Запрещает перемещение и изменение размеров")),
    ("g_clickthrough", ("Сквозные клики", "Клики проходят к окнам под виджетами. Выключить — здесь или в трее")),
    ("g_game_mode", ("Игровой режим", "Скрывает виджеты, пока на их мониторе открыто полноэкранное приложение, "
                                      "включая безрамочный режим")),
    ("g_hidden", ("Скрыть все виджеты", "Временно убирает виджеты с экрана, ничего не удаляя")),
]
GLOBAL_NOTES = {"g_topmost": "поверх окон", "g_locked": "закреплены", "g_clickthrough": "сквозные клики",
                "g_game_mode": "игровой режим", "g_hidden": "скрыты"}


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return os.path.join(base, "assets", name)


class Tray:
    """Значок в области уведомлений (pystray в своём потоке; команды передаются в поток Tk)."""

    def __init__(self, app):
        self.app = app
        self.icon = None
        try:
            import pystray
            from PIL import Image
        except Exception:
            return
        try:
            image = Image.open(resource_path("icon.png"))
        except Exception:
            image = Image.new("RGBA", (64, 64), UI.accent)
        call = self._call
        M, I = pystray.Menu, pystray.MenuItem

        def profiles_menu():
            items = [I(p["name"], call(lambda n=p["name"]: app.load_profile(n))) for p in storage.list_profiles()]
            return items or [I("Профилей пока нет", None, enabled=False)]

        def global_item(key):
            text = dict(GLOBAL_ITEMS)[key][0]
            return I(text, call(lambda: app.toggle_global(key)), checked=lambda item: bool(app.settings.get(key)))

        menu = M(
            I("Открыть «Ритм»", call(app.show_main), default=True),
            M.SEPARATOR,
            *(global_item(key) for key, _ in GLOBAL_ITEMS),
            M.SEPARATOR,
            I("Каждый виджет", M(
                I("Показать все виджеты", call(lambda: app.set_all_visible(True))),
                I("Скрыть все виджеты", call(lambda: app.set_all_visible(False))),
                I("Закрепить все", call(lambda: app.set_all_locked(True))),
                I("Открепить все и отключить сквозные клики", call(app.unlock_all)),
            )),
            I("Профили", M(profiles_menu)),
            M.SEPARATOR,
            I("Выход", call(app.quit)),
        )
        self.icon = pystray.Icon(APP_ID, image, APP_NAME, menu)
        try:
            self.icon.run_detached()
        except Exception:
            self.icon = None

    def _call(self, fn):
        def handler(icon=None, item=None):
            try:
                self.app.root.after(0, fn)
            except RuntimeError:
                pass
        return handler

    def notify(self, title, msg):
        if self.icon:
            try:
                self.icon.notify(msg, title)
                return True
            except Exception:
                pass
        return False

    def update_menu(self):
        """Обновить отметки глобальных переключателей в меню трея."""
        if self.icon:
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass


class RhythmApp:
    def __init__(self, start_hidden=False):
        storage.ensure_dirs()
        storage.migrate_legacy()
        conf = storage.load_config()
        self.settings = conf["settings"]
        self.last_profile = conf["last_profile"]
        self.widgets = []
        self.dialogs = {}
        self._save_job = None
        self._toast_job = None
        self._tick_job = None
        self.quitting = False
        self._game_rect = None  # монитор, занятый полноэкранным приложением (игровой режим)
        self.tray = None

        winutil.set_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()
        theme.init(self.root)
        ui.setup_styles(self.root)
        self.root.title(APP_NAME)
        self.root.configure(bg=UI.bg)
        try:
            self.root.iconbitmap(default=resource_path("icon.ico"))
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide_main)
        self.root.minsize(px(420), px(520))

        self.sysmon = SystemMonitor()
        self.comfy = ComfyHub()
        if winutil.IS_WIN and self.settings.get("autostart") != winutil.get_autostart(APP_ID):
            self.settings["autostart"] = winutil.get_autostart(APP_ID)

        self._build_ui()
        for cfg in conf["layout"]:
            self._create(cfg, save=False)
        if conf["first_run"] and not self.widgets:
            self._create({"type": "clock"}, save=False)
        self.refresh_lists()
        self.tray = Tray(self)

        hidden = (start_hidden or self.settings.get("start_hidden")) and self.tray.icon
        if not hidden:
            self.show_main()
        self._tick()
        self.desktop = DesktopKeeper()
        self._keep_on_desktop()

    # ================================================================ UI
    def _build_ui(self):
        root = self.root
        head = tk.Frame(root, bg=UI.bg, padx=px(20), pady=px(16))
        head.pack(fill="x")
        logo = tk.Canvas(head, width=px(38), height=px(38), bg=UI.bg, highlightthickness=0)
        logo.pack(side="left")
        from .widgets import rounded_rect
        rounded_rect(logo, 1, 1, px(37), px(37), px(10), fill=UI.accent, outline="")
        s = px(38) / 38
        logo.create_line(*(v * s for v in (7, 20, 13, 20, 16, 11, 21, 28, 25, 15, 28, 20, 31, 20)),
                         fill="#ffffff", width=max(2, px(2.4)), capstyle="round", joinstyle="round")
        tf = tk.Frame(head, bg=UI.bg)
        tf.pack(side="left", padx=px(12))
        ui.label(tf, APP_NAME, size=16, weight="bold").pack(anchor="w")
        ui.label(tf, "Виджеты рабочего стола", "muted", 9).pack(anchor="w")

        # вкладки
        tabs = tk.Frame(root, bg=UI.surface, padx=px(4), pady=px(4))
        tabs.pack(fill="x", padx=px(20))
        self.pages = {}
        self.tab_btns = {}
        container = tk.Frame(root, bg=UI.bg)
        container.pack(fill="both", expand=True, padx=px(20), pady=(px(12), 0))
        for key, text in (("widgets", "Виджеты"), ("profiles", "Профили"), ("settings", "Настройки")):
            b = tk.Label(tabs, text=text, bg=UI.surface, fg=UI.muted, font=theme.font(10), pady=px(6),
                         cursor="hand2")
            b.pack(side="left", fill="x", expand=True)
            b.bind("<ButtonRelease-1>", lambda e, k=key: self.select_tab(k))
            self.tab_btns[key] = b
            self.pages[key] = tk.Frame(container, bg=UI.bg)
        self._build_widgets_page(self.pages["widgets"])
        self._build_profiles_page(self.pages["profiles"])
        self._build_settings_page(self.pages["settings"])

        self.toast = tk.Label(root, text="", bg=UI.bg, fg=UI.muted, font=theme.font(9), pady=px(8))
        self.toast.pack(fill="x", side="bottom")
        self.select_tab("widgets")

    def select_tab(self, key):
        for k, page in self.pages.items():
            page.pack_forget()
            self.tab_btns[k].configure(bg=UI.surface, fg=UI.muted, font=theme.font(10))
        self.pages[key].pack(fill="both", expand=True)
        self.tab_btns[key].configure(bg=UI.hover, fg=UI.text, font=theme.font(10, "bold"))
        if key == "profiles":
            self.refresh_profiles()

    def _build_widgets_page(self, page):
        ui.label(page, "ДОБАВИТЬ", "muted", 9, "bold").pack(anchor="w", pady=(0, px(6)))
        grid = tk.Frame(page, bg=UI.bg)
        grid.pack(fill="x")
        for i, (wtype, (icon, name, desc)) in enumerate(TYPE_INFO.items()):
            card = tk.Frame(grid, bg=UI.surface, padx=px(12), pady=px(10), cursor="hand2",
                            highlightthickness=1, highlightbackground=UI.border)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0 if i % 2 == 0 else px(4), 0 if i % 2 else px(4)),
                      pady=px(4))
            ic = tk.Label(card, text=theme.ICON[icon], font=(theme.ICONS, 16), bg=UI.surface, fg=UI.accent)
            ic.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, px(10)))
            t1 = tk.Label(card, text=name, font=theme.font(10, "bold"), bg=UI.surface, fg=UI.text, anchor="w")
            t1.grid(row=0, column=1, sticky="w")
            t2 = tk.Label(card, text=desc, font=theme.font(8), bg=UI.surface, fg=UI.muted, anchor="w")
            t2.grid(row=1, column=1, sticky="w")
            plus = tk.Label(card, text=theme.ICON["add"], font=(theme.ICONS, 10), bg=UI.surface, fg=UI.muted)
            plus.grid(row=0, column=2, rowspan=2, sticky="e")
            card.columnconfigure(1, weight=1)
            parts = (card, ic, t1, t2, plus)

            def enter(e, ps=parts):
                for p in ps:
                    p.configure(bg=UI.hover)

            def leave(e, ps=parts):
                for p in ps:
                    p.configure(bg=UI.surface)
            for p in parts:
                p.bind("<Enter>", enter)
                p.bind("<Leave>", leave)
                p.bind("<ButtonRelease-1>", lambda e, t=wtype: self.add_widget(t))
        grid.columnconfigure(0, weight=1, uniform="c")
        grid.columnconfigure(1, weight=1, uniform="c")

        bar = tk.Frame(page, bg=UI.bg)
        bar.pack(fill="x", pady=(px(16), px(6)))
        self.active_title = ui.label(bar, "НА РАБОЧЕМ СТОЛЕ", "muted", 9, "bold")
        self.active_title.pack(side="left")
        ui.IconButton(bar, "hide", lambda: self.set_all_visible(False), "Скрыть все").pack(side="right")
        ui.IconButton(bar, "view", lambda: self.set_all_visible(True), "Показать все").pack(side="right")
        ui.IconButton(bar, "unlock", self.unlock_all, "Открепить все, отключить сквозные клики").pack(side="right")
        ui.IconButton(bar, "lock", lambda: self.set_all_locked(True), "Закрепить все").pack(side="right")
        self.global_note = ui.label(page, "", "accent", 8, justify="left")
        self.global_note.pack(anchor="w")
        self.active = ui.ScrollFrame(page, bg=UI.bg)
        self.active.pack(fill="both", expand=True)

    def refresh_lists(self):
        inner = self.active.inner
        for ch in inner.winfo_children():
            ch.destroy()
        self.active_title.configure(text=f"НА РАБОЧЕМ СТОЛЕ · {len(self.widgets)}")
        notes = [GLOBAL_NOTES[k] for k, _ in GLOBAL_ITEMS if self.settings.get(k)]
        self.global_note.configure(text=("Глобально: " + ", ".join(notes) + " — меняется в «Настройках»")
                                   if notes else "")
        if not self.widgets:
            ui.label(inner, "Пока пусто — добавьте виджет выше", "faint", 10).pack(pady=px(24))
        for w in self.widgets:
            c = w.cfg
            row = tk.Frame(inner, bg=UI.surface, padx=px(10), pady=px(6))
            row.pack(fill="x", pady=px(2))
            dot = tk.Canvas(row, width=px(14), height=px(14), bg=UI.surface, highlightthickness=0)
            dot.create_oval(px(1), px(1), px(13), px(13), fill=c["bg"], outline=c["accent"], width=px(2))
            dot.pack(side="left")
            txt = tk.Frame(row, bg=UI.surface)
            txt.pack(side="left", padx=px(10), fill="x", expand=True)
            name = c["title"]
            if not c["visible"]:
                name += "  · скрыт"
            tk.Label(txt, text=name, bg=UI.surface, fg=UI.text if c["visible"] else UI.muted,
                     font=theme.font(10), anchor="w").pack(anchor="w")
            type_name = WIDGET_TYPES[c["type"]].NAME
            flags = [type_name] if c["title"] != type_name else []
            if c["type"] == "power" and c["opts"].get("mode") == "online":
                flags.append(f"{outage_ua.region_name(c['opts'].get('region', ''))}, "
                             f"очередь {outage_ua.group_label(c['opts'].get('ua_group'))}")
            elif c["type"] == "power" and c["opts"].get("group"):
                flags.append(f"группа {c['opts']['group']}")
            if c["locked"]:
                flags.append("закреплён")
            if c["clickthrough"]:
                flags.append("сквозные клики")
            if flags:
                tk.Label(txt, text=" · ".join(flags), bg=UI.surface, fg=UI.faint, font=theme.font(8),
                         anchor="w").pack(anchor="w")
            ui.IconButton(row, "delete", lambda w=w: self.remove_widget(w), "Удалить").pack(side="right")
            ui.IconButton(row, "settings", lambda w=w: self.open_settings(w), "Настроить").pack(side="right")
            ui.IconButton(row, "unlock" if c["locked"] else "lock",
                          lambda w=w: w.set_common("locked", not w.cfg["locked"]),
                          "Открепить" if c["locked"] else "Закрепить").pack(side="right")
            ui.IconButton(row, "hide" if c["visible"] else "view",
                          lambda w=w: self.set_widget_visible(w, not w.cfg["visible"]),
                          "Скрыть" if c["visible"] else "Показать").pack(side="right")

    def _build_profiles_page(self, page):
        ui.label(page, "СОХРАНИТЬ ТЕКУЩУЮ РАСКЛАДКУ", "muted", 9, "bold").pack(anchor="w", pady=(0, px(6)))
        f = tk.Frame(page, bg=UI.bg)
        f.pack(fill="x")
        self.profile_entry = ui.Entry(f, self.last_profile or "Мой профиль")
        self.profile_entry.pack(side="left", fill="x", expand=True, ipady=px(4))
        self.profile_entry.bind("<Return>", lambda e: self.save_profile())
        ui.Button(f, "Сохранить", self.save_profile, "primary").pack(side="left", padx=(px(8), 0))
        ui.label(page, "ПРОФИЛИ", "muted", 9, "bold").pack(anchor="w", pady=(px(16), px(6)))
        self.profiles_box = ui.ScrollFrame(page, bg=UI.bg)
        self.profiles_box.pack(fill="both", expand=True)

    def refresh_profiles(self):
        inner = self.profiles_box.inner
        for ch in inner.winfo_children():
            ch.destroy()
        profiles = storage.list_profiles()
        if not profiles:
            ui.label(inner, "Сохранённых профилей нет", "faint", 10).pack(pady=px(24))
        for p in profiles:
            row = tk.Frame(inner, bg=UI.surface, padx=px(12), pady=px(8))
            row.pack(fill="x", pady=px(2))
            txt = tk.Frame(row, bg=UI.surface)
            txt.pack(side="left", fill="x", expand=True)
            mark = "  ●" if p["name"] == self.last_profile else ""
            tk.Label(txt, text=p["name"] + mark, bg=UI.surface, fg=UI.text, font=theme.font(10, "bold"),
                     anchor="w").pack(anchor="w")
            when = datetime.fromtimestamp(p["mtime"]).strftime("%d.%m.%Y %H:%M") if p["mtime"] else ""
            tk.Label(txt, text=f"{_plural(p['count'], 'виджет', 'виджета', 'виджетов')} · {when}", bg=UI.surface,
                     fg=UI.faint, font=theme.font(8), anchor="w").pack(anchor="w")
            ui.IconButton(row, "delete", lambda n=p["name"]: self.delete_profile(n), "Удалить").pack(side="right")
            ui.IconButton(row, "save", lambda n=p["name"]: self.save_profile(n), "Перезаписать текущей раскладкой"
                          ).pack(side="right")
            ui.Button(row, "Загрузить", lambda n=p["name"]: self.load_profile(n), size=9, padx=10, pady=3
                      ).pack(side="right", padx=px(6))

    def _toggle_card(self, parent, items, command, store):
        """Карточка с переключателями в стиле страницы настроек: items = [(ключ, название, подсказка)]."""
        card = tk.Frame(parent, bg=UI.surface, padx=px(14), pady=px(6), highlightthickness=1,
                        highlightbackground=UI.border)
        card.pack(fill="x")
        for key, text, hint in items:
            r = tk.Frame(card, bg=UI.surface)
            r.pack(fill="x", pady=px(6))
            left = tk.Frame(r, bg=UI.surface)
            left.pack(side="left", fill="x", expand=True)
            ui.label(left, text, size=10).pack(anchor="w")
            if hint:
                ui.label(left, hint, "faint", 8, wraplength=px(310), justify="left").pack(anchor="w")
            t = ui.Toggle(r, self.settings.get(key), lambda v, k=key: command(k, v))
            t.pack(side="right", padx=(px(10), 0))
            store[key] = t
        return card

    def _build_settings_page(self, page):
        f2 = tk.Frame(page, bg=UI.bg)
        f2.pack(fill="x", side="bottom", pady=px(8))
        ui.Button(f2, "Выйти из программы", self.quit, "danger").pack(side="right")
        scroll = ui.ScrollFrame(page, bg=UI.bg)
        scroll.pack(fill="both", expand=True)
        body = scroll.inner

        ui.label(body, "ГЛОБАЛЬНОЕ УПРАВЛЕНИЕ ВИДЖЕТАМИ", "muted", 9, "bold").pack(anchor="w", pady=(0, px(2)))
        ui.label(body, "Действует на все виджеты, в том числе новые, и важнее их собственных настроек. "
                       "После выключения у виджетов снова работают их собственные настройки.",
                 "faint", 8, wraplength=px(400), justify="left").pack(anchor="w", pady=(0, px(6)))
        self.global_toggles = {}
        self._toggle_card(body, [(k, t, h) for k, (t, h) in GLOBAL_ITEMS], self.set_global, self.global_toggles)

        ui.label(body, "ПРОГРАММА", "muted", 9, "bold").pack(anchor="w", pady=(px(16), px(6)))
        self.setting_toggles = {}
        items = [
            ("autostart", "Запускать вместе с Windows", None),
            ("start_hidden", "Запускать свёрнутым в трей", "Главное окно не открывается — виджеты сразу на месте"),
            ("notifications", "Уведомления", "Отключения света, завершение генерации ComfyUI"),
            ("snap", "Прилипание к краям", "Виджеты притягиваются к краям экрана и друг к другу"),
        ]
        self._toggle_card(body, items, self.set_setting, self.setting_toggles)
        f = tk.Frame(body, bg=UI.bg)
        f.pack(fill="x", pady=px(12))
        ui.Button(f, "Папка данных", lambda: os.startfile(storage.DATA_DIR) if hasattr(os, "startfile") else None
                  ).pack(side="left")
        ui.Button(f, "Проверить уведомление",
                  lambda: self.notify(APP_NAME, "Уведомления работают", force=True)).pack(side="left", padx=px(6))
        ui.label(body, f"{APP_NAME} {VERSION}\nДанные: {storage.DATA_DIR}", "faint", 8, justify="left"
                 ).pack(anchor="w", pady=(px(8), 0))
        stack = [body]  # колесо мыши над любой частью страницы
        while stack:
            w = stack.pop()
            scroll.bind_all_wheel(w)
            stack.extend(w.winfo_children())

    def set_setting(self, key, value):
        if key == "autostart":
            try:
                winutil.set_autostart(APP_ID, value)
            except OSError as e:
                self.show_toast(f"Не удалось изменить автозапуск: {e}")
                self.setting_toggles[key].set(not value)
                return
        self.settings[key] = value
        self.schedule_save()

    # ================================================================ глобальное управление
    def set_global(self, key, value):
        """Глобальная настройка: применяется сразу ко всем виджетам, cfg виджетов не меняется."""
        value = bool(value)
        self.settings[key] = value
        if key == "g_game_mode" and not value:
            self._game_rect = None
        for w in self.widgets:
            w.on_global_changed(key)
        if key in ("g_hidden", "g_game_mode"):
            self.sync_visibility()
        t = getattr(self, "global_toggles", {}).get(key)
        if t is not None and t.value != value:
            t.set(value)
        if self.tray:
            self.tray.update_menu()
        self.refresh_lists()
        self.schedule_save()
        text = dict(GLOBAL_ITEMS)[key][0]
        self.show_toast(f"{text}: {'включено' if value else 'выключено'} для всех виджетов")

    def toggle_global(self, key):
        self.set_global(key, not self.settings.get(key))

    def widget_allowed(self, w):
        """Можно ли сейчас показывать виджет (глобальное скрытие, игровой режим)."""
        if self.settings.get("g_hidden"):
            return False
        g = self._game_rect
        if g is not None:
            c = w.cfg
            x, y, ww, hh = c["x"] or 0, c["y"] or 0, c["w"] or 0, c["h"] or 0
            if x < g[2] and g[0] < x + ww and y < g[3] and g[1] < y + hh:
                return False  # виджет на мониторе с полноэкранным приложением
        return True

    def sync_visibility(self):
        for w in self.widgets:
            w.sync_visibility()

    def _poll_game_mode(self):
        rect = winutil.foreground_fullscreen_monitor() if self.settings.get("g_game_mode") else None
        if rect != self._game_rect:
            self._game_rect = rect
            self.sync_visibility()

    def show_toast(self, text, ms=2600):
        self.toast.configure(text=text, fg=UI.text)
        if self._toast_job:
            self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(ms, lambda: self.toast.configure(text=""))

    # ================================================================ окно
    def show_main(self):
        self.root.deiconify()
        if not getattr(self, "_placed", False):
            self._placed = True
            self.root.geometry(f"{px(460)}x{min(px(740), self.root.winfo_screenheight() - px(90))}")
            ui.center_on(self.root)
            ui.dark_window(self.root)
        self.root.lift()
        self.root.focus_force()

    def hide_main(self):
        if not self.tray.icon:
            self.quit()
            return
        self.root.withdraw()
        if not self.settings.get("_hint_shown"):
            self.settings["_hint_shown"] = True
            self.notify(APP_NAME, "Программа продолжает работать в трее. Выход — через меню значка.", force=True)
            self.schedule_save()

    # ================================================================ виджеты
    def _create(self, cfg, save=True):
        cls = WIDGET_TYPES.get(cfg.get("type"))
        if not cls:
            return None
        try:
            w = cls(self, cfg)
        except Exception as e:  # повреждённый профиль не должен ронять программу
            print("widget error:", e, file=sys.stderr)
            return None
        self.widgets.append(w)
        if save:
            self.schedule_save()
        return w

    def add_widget(self, wtype):
        w = self._create({"type": wtype})
        self.refresh_lists()
        if w:
            self.show_toast(f"Добавлен виджет «{w.cfg['title']}» — перетащите его куда удобно")
        return w

    def duplicate_widget(self, w):
        cfg = w.export()
        cfg.pop("id", None)
        cfg["x"] += px(24)
        cfg["y"] += px(24)
        self._create(cfg)
        self.refresh_lists()

    def remove_widget(self, w):
        for key in (("settings", w.cfg["id"]), ("schedule", w.cfg["id"])):
            d = self.dialogs.pop(key, None)
            if d and d.winfo_exists():
                d.destroy()
        w.destroy()
        if w in self.widgets:
            self.widgets.remove(w)
        self.refresh_lists()
        self.schedule_save()

    def clear_widgets(self):
        for w in list(self.widgets):
            for key in (("settings", w.cfg["id"]), ("schedule", w.cfg["id"])):
                d = self.dialogs.pop(key, None)
                if d and d.winfo_exists():
                    d.destroy()
            w.destroy()
        self.widgets.clear()

    def set_widget_visible(self, w, visible):
        w.show() if visible else w.hide()
        self.refresh_lists()
        self.schedule_save()

    def set_all_visible(self, visible):
        for w in self.widgets:
            if w.cfg["visible"] != visible:
                w.show() if visible else w.hide()
        if visible and self.settings.get("g_hidden"):
            self.set_global("g_hidden", False)  # «Показать все» снимает и глобальное скрытие
        self.refresh_lists()
        self.schedule_save()

    def set_all_locked(self, locked):
        for w in self.widgets:
            w.cfg["locked"] = locked
            w.redraw()
        self.refresh_lists()
        self.schedule_save()
        self.show_toast("Все виджеты закреплены" if locked else "Все виджеты откреплены")

    def unlock_all(self):
        for w in self.widgets:
            w.cfg["locked"] = False
            if w.cfg["clickthrough"]:
                w.cfg["clickthrough"] = False
                if w.shown:
                    w.apply_style()
            w.redraw()
        self.refresh_lists()
        self.schedule_save()
        self.show_toast("Виджеты откреплены, сквозные клики отключены")

    def on_widget_changed(self, w, structural=True):
        if structural:
            self.refresh_lists()
        self.schedule_save()

    def open_settings(self, w):
        key = ("settings", w.cfg["id"])
        d = self.dialogs.get(key)
        if d and d.winfo_exists():
            d.lift()
            d.focus_force()
            return
        self.dialogs[key] = SettingsDialog(self, w)

    def open_schedule_editor(self, w):
        key = ("schedule", w.cfg["id"])
        d = self.dialogs.get(key)
        if d and d.winfo_exists():
            d.lift()
            d.focus_force()
            return
        self.dialogs[key] = ScheduleEditor(self, w)

    def on_source_status(self, w):
        d = self.dialogs.get(("schedule", w.cfg["id"]))
        if d and d.winfo_exists():
            d.set_status(w.source_line() if w.online else w.o.get("source_status", ""))

    def next_position(self, w, h):
        """Каскадное размещение нового виджета у правого верхнего края рабочей области."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        l, t, r, b = winutil.work_area_at(sw // 2, sh // 2, (0, 0, sw, sh))
        x, y = r - w - px(24), t + px(24)
        taken = {(wd.cfg["x"], wd.cfg["y"]) for wd in self.widgets}
        for _ in range(40):
            if (x, y) not in taken and not any(self._overlaps(x, y, w, h, wd) for wd in self.widgets if wd.shown):
                break
            y += px(30)
            if y + h > b:
                y = t + px(24)
                x -= w + px(GAP)
                if x < l:
                    x = r - w - px(24)
                    break
        return x, y

    @staticmethod
    def _overlaps(x, y, w, h, wd):
        c = wd.cfg
        return x < c["x"] + c["w"] and c["x"] < x + w and y < c["y"] + c["h"] and c["y"] < y + h

    def snap(self, widget, x, y, w, h, px_, py_):
        th = px(SNAP)
        gap = px(GAP)
        l, t, r, b = winutil.work_area_at(px_, py_, (0, 0, self.root.winfo_screenwidth(),
                                                     self.root.winfo_screenheight()))
        xs = [l, r - w]
        ys = [t, b - h]
        for o in self.widgets:
            if o is widget or not o.shown:
                continue
            ox, oy, ow, oh = o.cfg["x"], o.cfg["y"], o.cfg["w"], o.cfg["h"]
            near_y = y < oy + oh + th and oy < y + h + th  # полосы по вертикали пересекаются
            near_x = x < ox + ow + th and ox < x + w + th
            if near_y:  # соседи слева/справа: примыкание по X, выравнивание верх/низ
                xs += [ox + ow + gap, ox - w - gap]
                ys += [oy, oy + oh - h]
            if near_x:  # соседи сверху/снизу: примыкание по Y, выравнивание левых/правых краёв
                ys += [oy + oh + gap, oy - h - gap]
                xs += [ox, ox + ow - w]
        bx = min(xs, key=lambda v: abs(v - x))
        by = min(ys, key=lambda v: abs(v - y))
        if abs(bx - x) <= th:
            x = bx
        if abs(by - y) <= th:
            y = by
        return int(x), int(y)

    # ================================================================ профили
    def export_layout(self):
        return [w.export() for w in self.widgets]

    def save_profile(self, name=None):
        name = name or self.profile_entry.get().strip()
        if not name:
            self.show_toast("Введите название профиля")
            return
        if not self.widgets:
            self.show_toast("На рабочем столе нет виджетов — сохранять нечего")
            return
        exists = os.path.exists(storage.profile_path(name))
        name = storage.save_profile(name, self.export_layout())
        self.last_profile = name
        self.profile_entry.set(name)
        self.refresh_profiles()
        self.schedule_save()
        self.show_toast(f"Профиль «{name}» {'перезаписан' if exists else 'сохранён'}")

    def load_profile(self, name):
        data = storage.load_profile(name)
        if data is None:
            self.show_toast(f"Профиль «{name}» не найден")
            return
        self.clear_widgets()
        for cfg in data:
            self._create(cfg, save=False)
        self.last_profile = name
        if hasattr(self, "profile_entry"):
            self.profile_entry.set(name)
        self.refresh_lists()
        self.refresh_profiles()
        self.schedule_save()
        self.show_toast(f"Загружен профиль «{name}»")

    def delete_profile(self, name):
        if not messagebox.askyesno(APP_NAME, f"Удалить профиль «{name}»?\nВиджеты на рабочем столе останутся.",
                                   parent=self.root):
            return
        storage.delete_profile(name)
        if self.last_profile == name:
            self.last_profile = ""
        self.refresh_profiles()
        self.schedule_save()
        self.show_toast(f"Профиль «{name}» удалён")

    # ================================================================ сохранение
    def schedule_save(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(1200, self.save_now)

    def save_now(self):
        self._save_job = None
        try:
            storage.save_config(self.settings, self.export_layout(), self.last_profile)
        except OSError as e:
            print("save error:", e, file=sys.stderr)

    # ================================================================ таймер
    def _tick(self):
        if self.quitting:
            return
        try:
            self._do_tick()
        except Exception as e:  # таймер не должен останавливаться никогда
            print("tick error:", repr(e), file=sys.stderr)
        delay = 1000 - int((time.time() % 1) * 1000) + 8
        self._tick_job = self.root.after(delay, self._tick)

    def _keep_on_desktop(self):
        """После «Свернуть все окна» виджеты должны остаться на рабочем столе (см. desktop.py)."""
        if self.quitting:
            return
        try:
            self.desktop.update([w.hwnd for w in self.widgets if w.shown and w.hwnd and not w.eff_topmost])
        except Exception as e:
            print("desktop error:", repr(e), file=sys.stderr)
        self._desktop_job = self.root.after(150, self._keep_on_desktop)

    def _do_tick(self):
        now = datetime.now()
        self._poll_game_mode()
        visible = [w for w in self.widgets if w.shown]
        disks, battery, need_sys, gpu, temps = set(), False, False, False, False
        for w in visible:
            if w.TYPE == "system":
                need_sys = True
                battery = battery or w.o.get("battery")
                gpu = gpu or w.o.get("gpu") or w.o.get("vram")
                temps = temps or (w.o.get("cpu") and w.o.get("temps"))
            elif w.TYPE == "disks":
                need_sys = True
                disks.update(w.paths())
            elif w.TYPE == "net":
                need_sys = True
            elif w.TYPE == "weather":
                w.poll()
        if need_sys:
            self.sysmon.sample(disks, battery, gpu, temps)
        for w in self.widgets:
            if w.TYPE == "power":
                w.poll_source()
                if not w.shown:
                    w.refresh(now)  # уведомления работают и у скрытых виджетов
        for w in visible:
            w.refresh(now)
        # события ComfyUI
        for client in list(self.comfy.clients.values()):
            events = client.pop_events()
            if not events:
                continue
            notify = any(w.TYPE == "comfy" and w.client is client and w.o.get("notify_done") for w in self.widgets)
            for kind, payload in events:
                if not notify:
                    continue
                if kind == "done":
                    extra = f" за {payload:.0f} с" if payload else ""
                    self.notify("ComfyUI", f"Генерация завершена{extra}")
                elif kind == "error":
                    self.notify("ComfyUI — ошибка", payload)
                elif kind == "interrupted":
                    self.notify("ComfyUI", "Генерация прервана")
        # запрос «показать окно» от второго экземпляра
        if os.path.exists(storage.SHOW_REQUEST):
            try:
                os.remove(storage.SHOW_REQUEST)
            except OSError:
                pass
            self.show_main()

    def notify(self, title, msg, force=False):
        if not force and not self.settings.get("notifications", True):
            return
        if not self.tray.notify(title, msg):
            self.show_toast(f"{title}: {msg}", 6000)

    # ================================================================ выход
    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self.root.after_cancel(self._desktop_job)
        self.save_now()
        self.comfy.stop_all()
        self.tray.stop()
        self.root.after(50, self.root.destroy)

    def run(self):
        self.root.mainloop()


def _plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        w = one
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        w = few
    else:
        w = many
    return f"{n} {w}"
