"""Готовит папку данных с одним онлайн-виджетом для проверки собранного EXE: python tests\\exe_seed.py <папка>"""
import os
import sys

os.environ["RITM_DATA_DIR"] = sys.argv[1]
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ritm import storage  # noqa: E402

storage.ensure_dirs()
storage.save_config(dict(storage.DEFAULT_SETTINGS, notifications=False),
                    [{"type": "power", "x": 60, "y": 60, "w": 360, "h": 260}], "")
print("seeded", storage.CONFIG_PATH)
