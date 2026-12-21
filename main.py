"""Ритм — конструктор виджетов рабочего стола."""
import os
import sys


def main():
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
