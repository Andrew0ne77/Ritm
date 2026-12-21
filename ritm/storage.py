"""Хранение настроек, текущей раскладки и профилей в %APPDATA%\\Ritm."""
import json
import os
import re
import shutil
import sys
import time

DATA_DIR = os.environ.get("RITM_DATA_DIR") or os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"), "Ritm")
PROFILES_DIR = os.path.join(DATA_DIR, "profiles")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
SHOW_REQUEST = os.path.join(DATA_DIR, "show.request")

DEFAULT_SETTINGS = {
    "autostart": False,
    "start_hidden": False,
    "notifications": True,
    "snap": True,
    # глобальное управление виджетами: важнее индивидуальных настроек, но не перезаписывает их
    "g_topmost": False,
    "g_locked": False,
    "g_clickthrough": False,
    "g_game_mode": False,
    "g_hidden": False,
}


def ensure_dirs():
    os.makedirs(PROFILES_DIR, exist_ok=True)


def read_json(path, default, backup_broken=False):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:  # -sig: файлы из Блокнота бывают с BOM
            return json.load(f)
    except OSError:
        return default
    except ValueError:
        if backup_broken:  # не затираем молча испорченный файл — сохраняем копию
            try:
                shutil.copy2(path, path + ".broken")
            except OSError:
                pass
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip()).strip(" .")
    return name[:60] or "Профиль"


# --- конфиг ------------------------------------------------------------------
def load_config():
    cfg = read_json(CONFIG_PATH, {}, backup_broken=True)
    if not isinstance(cfg, dict):
        cfg = {}
    settings = dict(DEFAULT_SETTINGS)
    settings.update(cfg.get("settings") or {})
    return {
        "settings": settings,
        "layout": normalize_widgets(cfg.get("layout") or []),
        "last_profile": cfg.get("last_profile") or "",
        "first_run": "layout" not in cfg,
    }


def save_config(settings, layout, last_profile):
    write_json(CONFIG_PATH, {"version": 2, "settings": settings, "layout": layout,
                             "last_profile": last_profile})


# --- профили -----------------------------------------------------------------
def normalize_widgets(data):
    """Поддерживает и старый формат прототипа (список словарей), и новый."""
    if isinstance(data, dict):
        data = data.get("widgets") or []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and item.get("type") in ("clock", "weather", "system", "net", "disks",
                                                                 "power", "comfy"):
            out.append(item)
    return out


def profile_path(name):
    return os.path.join(PROFILES_DIR, safe_name(name) + ".json")


def list_profiles():
    res = []
    try:
        names = os.listdir(PROFILES_DIR)
    except OSError:
        return res
    for fn in names:
        if not fn.lower().endswith(".json"):
            continue
        path = os.path.join(PROFILES_DIR, fn)
        widgets = normalize_widgets(read_json(path, []))
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0
        res.append({"name": fn[:-5], "count": len(widgets), "mtime": mtime})
    res.sort(key=lambda p: p["name"].lower())
    return res


def save_profile(name, widgets):
    write_json(profile_path(name), {"version": 2, "saved": time.time(), "widgets": widgets})
    return safe_name(name)


def load_profile(name):
    path = profile_path(name)
    if not os.path.exists(path):
        return None
    return normalize_widgets(read_json(path, []))


def delete_profile(name):
    try:
        os.remove(profile_path(name))
        return True
    except OSError:
        return False


def rename_profile(old, new):
    src, dst = profile_path(old), profile_path(new)
    if src == dst or os.path.exists(dst):
        return False
    os.replace(src, dst)
    return True


def migrate_legacy():
    """Переносит профили прототипа из ./profiles рядом с программой."""
    candidates = {os.path.join(os.getcwd(), "profiles")}
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0]))
    candidates.add(os.path.join(base, "profiles"))
    for d in candidates:
        if os.path.abspath(d) == os.path.abspath(PROFILES_DIR) or not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if fn.lower().endswith(".json"):
                dst = os.path.join(PROFILES_DIR, fn)
                if not os.path.exists(dst):
                    try:
                        shutil.copy2(os.path.join(d, fn), dst)
                    except OSError:
                        pass
