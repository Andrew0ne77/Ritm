"""Палитры, шрифты и цветовые утилиты."""
import tkinter.font as tkfont

S = 1.0  # масштаб DPI (1.0 = 96 dpi)
FONT = "Segoe UI"
FONT_DISPLAY = "Segoe UI"
ICONS = "Segoe MDL2 Assets"


class UI:
    bg = "#131418"
    surface = "#1c1d23"
    surface2 = "#25262e"
    hover = "#2e2f39"
    border = "#30323c"
    text = "#eceef3"
    muted = "#8e919c"
    faint = "#5f626d"
    accent = "#7b8cff"
    accent_hover = "#93a1ff"
    danger = "#f26d6d"
    ok = "#4ade80"
    warn = "#fbbf24"


PRESETS = {
    "Графит": ("#1c1d22", "#f2f3f5", "#7c9cff"),
    "Полночь": ("#0f172a", "#e2e8f0", "#38bdf8"),
    "Светлая": ("#f6f7f9", "#1f2328", "#2563eb"),
    "Неон": ("#150b24", "#f5e9ff", "#e879f9"),
    "Лес": ("#0e1c16", "#e6f4ea", "#4ade80"),
    "Янтарь": ("#1f1710", "#fff4e6", "#f59e0b"),
    "Коралл": ("#211416", "#ffeceb", "#fb7185"),
}

ICON = {
    "add": "\uE710", "close": "\uE711", "settings": "\uE713", "delete": "\uE74D",
    "view": "\uE7B3", "hide": "\uED1A", "lock": "\uE72E", "unlock": "\uE785",
    "save": "\uE74E", "folder": "\uE8B7", "refresh": "\uE72C", "clock": "\uE823",
    "system": "\uE9D9", "disks": "\uEDA2", "net": "\uE968", "weather": "\uE753", "power": "\uE945", "comfy": "\uE8B9", "edit": "\uE70F",
    "copy": "\uE8C8", "upload": "\uE898", "download": "\uE896",
}


def init(root):
    global S, FONT, FONT_DISPLAY, ICONS
    try:
        S = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        S = 1.0
    fams = set(tkfont.families(root))
    for f in ("Segoe UI Variable Text", "Segoe UI"):
        if f in fams:
            FONT = f
            break
    for f in ("Segoe UI Variable Display", "Segoe UI"):
        if f in fams:
            FONT_DISPLAY = f
            break
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            ICONS = f
            break


def px(n):
    return int(round(n * S))


def font(size=10, weight="normal"):
    return (FONT, size, weight)


def hex_to_rgb(c):
    c = c.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def rgb_to_hex(r, g, b):
    return "#%02x%02x%02x" % (int(r), int(g), int(b))


def blend(c1, c2, t):
    """t=0 → c1, t=1 → c2."""
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    return rgb_to_hex(*(a[i] + (b[i] - a[i]) * t for i in range(3)))


def luminance(c):
    r, g, b = (v / 255 for v in hex_to_rgb(c))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def normalize_color(c, default):
    try:
        return rgb_to_hex(*hex_to_rgb(c))
    except Exception:
        return default
