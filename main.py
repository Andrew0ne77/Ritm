"""Ритм — конструктор виджетов рабочего стола."""
import os
import sys


def selftest(report_path):
    """Самопроверка собранной программы без участия пользователя: Ritm.exe --selftest отчёт.json

    Запускает настоящее приложение, создаёт все виджеты, прогоняет таймер, проверяет часовой пояс и
    зависимости, сохраняет настройки и выходит. Код выхода 0 — всё работает, 1 — есть ошибки (см. отчёт).
    Сеть не требуется. Папку данных задаёт переменная окружения RITM_DATA_DIR.
    """
    import json
    import threading
    import traceback
    from datetime import datetime, timedelta

    result = {"ok": False, "version": None, "checks": {}, "errors": []}
    checks, errors = result["checks"], result["errors"]

    def finish(code):
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
        finally:
            os._exit(code)

    def timeout():
        errors.append("превышено время самопроверки (90 с)")
        finish(1)
    watchdog = threading.Timer(90, timeout)
    watchdog.daemon = True
    watchdog.start()

    try:
        from ritm import VERSION, outage_ua, storage
        result["version"] = VERSION
        result["data_dir"] = storage.DATA_DIR
        kyiv = outage_ua.KYIV
        checks["tz_database"] = type(kyiv).__name__ == "ZoneInfo"
        checks["tz_kyiv_offsets"] = (datetime(2026, 1, 15, 12, tzinfo=kyiv).utcoffset() == timedelta(hours=2)
                                     and datetime(2026, 7, 15, 12, tzinfo=kyiv).utcoffset() == timedelta(hours=3))
        import PIL.Image  # noqa: F401
        import psutil
        import pystray  # noqa: F401
        from ritm import weather
        checks["weather_icons"] = all(len(weather.icon_png(k, 32)) > 100 for k in ("clear", "rain", "snow", "drop"))
        from ritm import sensors
        sensors.Nvidia().read()  # не должно падать и без видеокарты NVIDIA
        checks["dependencies"] = psutil.cpu_count() is not None

        from ritm.app import RhythmApp
        app = RhythmApp(start_hidden=True)
        app.root.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))
        app.clear_widgets()
        for t in ("clock", "weather", "system", "net", "disks", "power", "comfy"):
            app._create({"type": t})
        checks["widgets_created"] = sorted(w.TYPE for w in app.widgets) == [
            "clock", "comfy", "disks", "net", "power", "system", "weather"]

        def run_checks():
            try:
                for _ in range(3):
                    app._do_tick()
                    app.root.update()
                checks["timer_ticks"] = True
                power = next(w for w in app.widgets if w.TYPE == "power")
                checks["power_online_default"] = (power.o["mode"] == "online" and power.o["region"] ==
                                                  outage_ua.DEFAULT_REGION and power.o["ua_group"] ==
                                                  outage_ua.DEFAULT_GROUP)
                app.save_now()
                checks["config_saved"] = os.path.exists(storage.CONFIG_PATH)
            except Exception:
                errors.append(traceback.format_exc())
            app.quit()
        app.root.after(1500, run_checks)
        app.run()
        result["ok"] = not errors and all(checks.values())
    except Exception:
        errors.append(traceback.format_exc())
    finish(0 if result["ok"] else 1)


def main():
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        report = sys.argv[i + 1] if len(sys.argv) > i + 1 else "ritm-selftest.json"
        return selftest(os.path.abspath(report))

    from ritm import APP_ID, storage, winutil

    storage.ensure_dirs()
    if not winutil.acquire_single_instance(f"Local\\{APP_ID}.SingleInstance"):
        # уже запущено — просим открыть главное окно и выходим
        if "--tray" not in sys.argv:
            try:
                open(storage.SHOW_REQUEST, "w").close()
            except OSError:
                pass
        return 0
    if sys.stderr is None or sys.stdout is None:  # pythonw / EXE без консоли
        log = open(os.path.join(storage.DATA_DIR, "ritm.log"), "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log

    from ritm.app import RhythmApp
    app = RhythmApp(start_hidden="--tray" in sys.argv)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
