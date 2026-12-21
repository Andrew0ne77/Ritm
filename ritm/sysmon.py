"""Единый сборщик системных метрик: один опрос в секунду на все виджеты."""
import time
from collections import deque

import psutil

from . import sensors


def fmt_bytes(n, digits=1):
    units = ["Б", "КБ", "МБ", "ГБ", "ТБ"]
    n = float(n)
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    s = f"{n:.{digits if i >= 2 else 0}f}".replace(".", ",")
    return f"{s} {units[i]}"


def fmt_rate(n):
    return fmt_bytes(n) + "/с"


def list_drives():
    res = []
    try:
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            res.append(p.mountpoint)
    except Exception:
        pass
    return res or ["C:\\"]


def volume_label(path):
    """Метка тома («Windows», «Игры») или пустая строка."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(261)
        root = path if path.endswith("\\") else path + "\\"
        if ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0):
            return buf.value
    except (AttributeError, OSError):
        pass
    return ""


def drive_name(path):
    return path.rstrip("\\") or path


class SystemMonitor:
    HISTORY = 60

    def __init__(self):
        self.cpu_hist = deque(maxlen=self.HISTORY)
        self.net_hist = deque(maxlen=self.HISTORY)  # (приём, отдача), байт/с
        self.data = {}
        self._disk_cache = {}
        self._battery = (0.0, None)
        self._net_prev = None
        self._primed = False
        self.gpu = sensors.Nvidia()
        self.cpu_temp = sensors.CpuTemp()

    def _prime(self):
        psutil.cpu_percent(interval=None)
        try:
            self._net_prev = (time.monotonic(), psutil.net_io_counters())
        except Exception:
            self._net_prev = None
        self._primed = True

    def sample(self, disks=(), battery=False, gpu=False, temps=False):
        if not self._primed:
            self._prime()
        now = time.monotonic()
        d = {}
        d["cpu"] = psutil.cpu_percent(interval=None)
        self.cpu_hist.append(d["cpu"])
        vm = psutil.virtual_memory()
        d["ram_pct"], d["ram_used"], d["ram_total"] = vm.percent, vm.total - vm.available, vm.total
        try:
            net = psutil.net_io_counters()
            if self._net_prev:
                t0, n0 = self._net_prev
                dt = max(0.2, now - t0)
                d["down"] = max(0, (net.bytes_recv - n0.bytes_recv) / dt)
                d["up"] = max(0, (net.bytes_sent - n0.bytes_sent) / dt)
                self.net_hist.append((d["down"], d["up"]))
            self._net_prev = (now, net)
        except Exception:
            pass
        disk_data = {}
        for path in set(disks):
            t, usage = self._disk_cache.get(path, (0, None))
            if now - t > 10:
                try:
                    usage = psutil.disk_usage(path)
                except Exception:
                    usage = None
                self._disk_cache[path] = (now, usage)
            disk_data[path] = usage
        d["disks"] = disk_data
        if battery:
            t, b = self._battery
            if now - t > 20 or t == 0:
                try:
                    b = psutil.sensors_battery()
                except Exception:
                    b = None
                self._battery = (now, b)
            d["battery"] = b
        if gpu:
            d["gpu"] = self.gpu.read()
        if temps:
            d["cpu_temp"] = self.cpu_temp.read()
        self.data = d
        return d
