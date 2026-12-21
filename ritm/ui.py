"""Небольшой набор современных элементов управления поверх tkinter."""
import tkinter as tk
from tkinter import colorchooser, ttk

from . import theme, winutil
from .theme import UI, px


class Button(tk.Label):
    KINDS = {
        "primary": (lambda: UI.accent, lambda: "#ffffff", lambda: UI.accent_hover),
        "secondary": (lambda: UI.surface2, lambda: UI.text, lambda: UI.hover),
        "danger": (lambda: "#3a2227", lambda: UI.danger, lambda: "#4b2a30"),
        "ghost": (None, lambda: UI.muted, lambda: UI.hover),
    }

    def __init__(self, master, text="", command=None, kind="secondary", icon=None, size=10,
                 padx=14, pady=6, tooltip=None, **kw):
        bg_f, fg_f, hov_f = self.KINDS[kind]
        self._bg = bg_f() if bg_f else master.cget("bg")
        self._hover = hov_f()
        self._fg = fg_f()
        self._command = command
        self._enabled = True
        if icon and not text:
            font = (theme.ICONS, size)
        else:
            font = theme.font(size, "bold" if kind == "primary" else "normal")
        label = text
        if icon and text:
            label = text
        super().__init__(master, text=label if not (icon and not text) else theme.ICON.get(icon, icon),
                         bg=self._bg, fg=self._fg, font=font, padx=px(padx), pady=px(pady),
                         cursor="hand2", **kw)
        self.bind("<Enter>", lambda e: self._enabled and self.configure(bg=self._hover))
        self.bind("<Leave>", lambda e: self.configure(bg=self._bg))
        self.bind("<ButtonRelease-1>", self._click)
        if tooltip:
            Tooltip(self, tooltip)

    def _click(self, e):
        if not self._enabled or not self._command:
            return
        w = e.widget
        if 0 <= e.x < w.winfo_width() and 0 <= e.y < w.winfo_height():
            self._command()

    def set_enabled(self, on):
        self._enabled = on
        self.configure(fg=self._fg if on else UI.faint, cursor="hand2" if on else "arrow")


class IconButton(Button):
    def __init__(self, master, icon, command=None, tooltip=None, kind="ghost", size=11, **kw):
        super().__init__(master, icon=icon, command=command, kind=kind, size=size, padx=6, pady=4,
                         tooltip=tooltip, **kw)


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.tip, self._job = widget, text, None, None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e):
        self._job = self.widget.after(550, self._show)

    def _show(self):
        if self.tip or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + px(4)
        self.tip = tk.Toplevel(self.widget)
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=self.text, bg="#0c0d10", fg=UI.text, font=theme.font(9),
                 padx=px(8), pady=px(4)).pack()
        self.tip.update_idletasks()
        self.tip.geometry(f"+{x - self.tip.winfo_width() // 2}+{y}")

    def _hide(self, _e=None):
        if self._job:
            self.widget.after_cancel(self._job)
            self._job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Toggle(tk.Canvas):
    """Переключатель в стиле Windows 11."""

    def __init__(self, master, value=False, command=None):
        self.W, self.H = px(40), px(22)
        super().__init__(master, width=self.W, height=self.H, bg=master.cget("bg"),
                         highlightthickness=0, bd=0, cursor="hand2")
        self.value = bool(value)
        self.command = command
        self.bind("<ButtonRelease-1>", self._toggle)
        self._draw()

    def _draw(self):
        self.delete("all")
        W, H = self.W, self.H
        r = H / 2
        on = self.value
        color = UI.accent if on else UI.surface2
        self.create_line(r, r, W - r, r, width=H - 1, capstyle="round", fill=color if on else UI.border)
        if not on:
            self.create_line(r, r, W - r, r, width=H - 3, capstyle="round", fill=UI.surface2)
        k = H - px(8)
        cx = W - r if on else r
        self.create_oval(cx - k / 2, r - k / 2, cx + k / 2, r + k / 2, fill="#ffffff" if on else UI.muted,
                         outline="")

    def _toggle(self, _e=None):
        self.set(not self.value)
        if self.command:
            self.command(self.value)

    def set(self, value):
        self.value = bool(value)
        self._draw()


class Swatch(tk.Canvas):
    def __init__(self, master, color, command=None, size=26, title="Цвет"):
        s = px(size)
        super().__init__(master, width=s, height=s, bg=master.cget("bg"), highlightthickness=0, bd=0,
                         cursor="hand2")
        self.s, self.color, self.command, self.title = s, color, command, title
        self.bind("<ButtonRelease-1>", self._pick)
        self._draw()

    def _draw(self):
        self.delete("all")
        s = self.s
        self.create_oval(1, 1, s - 1, s - 1, fill=self.color, outline=UI.border, width=px(2))

    def set(self, color):
        self.color = color
        self._draw()

    def _pick(self, _e):
        res = colorchooser.askcolor(color=self.color, title=self.title, parent=self.winfo_toplevel())
        if res and res[1]:
            self.set(res[1])
            if self.command:
                self.command(res[1])


class Entry(tk.Entry):
    def __init__(self, master, value="", width=24, **kw):
        super().__init__(master, bg=UI.surface2, fg=UI.text, insertbackground=UI.text, relief="flat",
                         font=theme.font(10), width=width, highlightthickness=px(1),
                         highlightbackground=UI.border, highlightcolor=UI.accent,
                         selectbackground=UI.accent, selectforeground="#ffffff", **kw)
        if value:
            self.insert(0, value)

    def set(self, value):
        self.delete(0, "end")
        self.insert(0, value)


class ScrollFrame(tk.Frame):
    """Прокручиваемая область. Содержимое кладётся в .inner."""

    def __init__(self, master, bg=None, **kw):
        bg = bg or master.cget("bg")
        super().__init__(master, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Ritm.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._update)
        self.canvas.bind("<Configure>", self._update)
        self.bind_all_wheel(self.canvas)
        self.bind_all_wheel(self.inner)

    def bind_all_wheel(self, w):
        w.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        w.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120), "units")

    def _update(self, _e=None):
        self.canvas.itemconfigure(self._win, width=self.canvas.winfo_width())
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.inner.winfo_reqheight()))
        need = self.inner.winfo_reqheight() > self.canvas.winfo_height()
        if need and not self.sb.winfo_ismapped():
            self.sb.pack(side="right", fill="y")
        elif not need and self.sb.winfo_ismapped():
            self.sb.pack_forget()
            self.canvas.yview_moveto(0)


def setup_styles(root):
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure("Ritm.Vertical.TScrollbar", background=UI.surface2, troughcolor=UI.bg, bordercolor=UI.bg,
                 arrowcolor=UI.muted, lightcolor=UI.surface2, darkcolor=UI.surface2, gripcount=0,
                 arrowsize=px(10))
    st.map("Ritm.Vertical.TScrollbar", background=[("active", UI.hover)])
    st.configure("Ritm.Horizontal.TScale", background=UI.accent, troughcolor=UI.surface2, bordercolor=UI.surface,
                 lightcolor=UI.accent, darkcolor=UI.accent, sliderlength=px(16), sliderthickness=px(14))
    st.configure("Ritm.TCombobox", fieldbackground=UI.surface2, background=UI.surface2, foreground=UI.text,
                 arrowcolor=UI.text, bordercolor=UI.border, lightcolor=UI.surface2, darkcolor=UI.surface2,
                 selectbackground=UI.surface2, selectforeground=UI.text, padding=px(4))
    st.map("Ritm.TCombobox", fieldbackground=[("readonly", UI.surface2)], foreground=[("readonly", UI.text)],
           selectbackground=[("readonly", UI.surface2)], selectforeground=[("readonly", UI.text)])
    root.option_add("*TCombobox*Listbox.background", UI.surface2)
    root.option_add("*TCombobox*Listbox.foreground", UI.text)
    root.option_add("*TCombobox*Listbox.selectBackground", UI.accent)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", theme.font(10))
    root.option_add("*Menu.font", theme.font(10))


def dark_window(win):
    """Тёмный заголовок окна Windows."""
    try:
        win.update_idletasks()
        winutil.dark_title_bar(winutil.hwnd_of(win))
    except Exception:
        pass


def label(master, text, kind="text", size=10, weight="normal", **kw):
    color = {"text": UI.text, "muted": UI.muted, "faint": UI.faint, "danger": UI.danger,
             "ok": UI.ok, "accent": UI.accent}[kind]
    return tk.Label(master, text=text, bg=master.cget("bg"), fg=color, font=theme.font(size, weight), **kw)


def center_on(win, ref=None):
    win.update_idletasks()
    w, h = win.winfo_reqwidth(), win.winfo_reqheight()
    if ref is not None and ref.winfo_viewable():
        x = ref.winfo_rootx() + (ref.winfo_width() - w) // 2
        y = ref.winfo_rooty() + (ref.winfo_height() - h) // 3
    else:
        x = (win.winfo_screenwidth() - w) // 2
        y = (win.winfo_screenheight() - h) // 3
    l, t, r, b = winutil.work_area_at(x + w // 2, y + 10,
                                      (0, 0, win.winfo_screenwidth(), win.winfo_screenheight()))
    x = max(l, min(x, r - w))
    y = max(t, min(y, b - h))
    win.geometry(f"+{x}+{y}")
