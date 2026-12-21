"""Видеокарта и температуры.

Видеокарта NVIDIA — через nvml.dll, она ставится вместе с драйвером. Температуру процессора Windows обычным
программам не отдаёт (датчик читается только драйвером ядра), поэтому берём её у программы мониторинга, если
та запущена: Core Temp, MSI Afterburner или LibreHardwareMonitor с включённым веб-сервером. Свой драйвер не ставим.
"""
import ctypes
import json
import math
import os
import re
import struct
import sys
import threading
import time
import urllib.request

IS_WIN = sys.platform == "win32"
LHM_URL = "http://127.0.0.1:8085/data.json"
RETRY = 30  # с: как часто искать источник, которого пока нет


# ============================================================ NVIDIA
class _Util(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Mem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _Mem2(ctypes.Structure):  # v2 не считает служебный резерв драйвера занятым — как nvidia-smi
    _fields_ = [("version", ctypes.c_uint), ("total", ctypes.c_ulonglong), ("reserved", ctypes.c_ulonglong),
                ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class Nvidia:
    def __init__(self):
        self._lib = self._dev = None
        self._retry_at = 0.0

    def _open(self):
        self._retry_at = time.monotonic() + RETRY
        if not IS_WIN:
            return
        paths = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll"),
                 os.path.join(os.environ.get("ProgramW6432", r"C:\Program Files"), "NVIDIA Corporation", "NVSMI",
                              "nvml.dll")]
        path = next((p for p in paths if os.path.exists(p)), None)
        if not path:
            return
        lib = ctypes.WinDLL(path)
        if lib.nvmlInit_v2():
            return
        lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
        lib.nvmlDeviceGetUtilizationRates.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Util)]
        lib.nvmlDeviceGetMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Mem)]
        if hasattr(lib, "nvmlDeviceGetMemoryInfo_v2"):
            lib.nvmlDeviceGetMemoryInfo_v2.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Mem2)]
        lib.nvmlDeviceGetTemperature.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
        n, best = ctypes.c_uint(), 0
        lib.nvmlDeviceGetCount_v2(ctypes.byref(n))
        for i in range(n.value):  # если карт несколько — та, у которой больше памяти
            dev, mem = ctypes.c_void_p(), _Mem()
            if not lib.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(dev)) and \
                    not lib.nvmlDeviceGetMemoryInfo(dev, ctypes.byref(mem)) and mem.total > best:
                best, self._lib, self._dev = mem.total, lib, dev

    def _memory(self):
        if hasattr(self._lib, "nvmlDeviceGetMemoryInfo_v2"):
            m = _Mem2(version=ctypes.sizeof(_Mem2) | 2 << 24)
            if not self._lib.nvmlDeviceGetMemoryInfo_v2(self._dev, ctypes.byref(m)):
                return m
        m = _Mem()
        if self._lib.nvmlDeviceGetMemoryInfo(self._dev, ctypes.byref(m)):
            raise OSError("драйвер перезапущен")
        return m

    def read(self):
        """{'load', 'used', 'total', 'temp'} или None, если карты NVIDIA нет."""
        try:
            if self._dev is None:
                if time.monotonic() >= self._retry_at:
                    self._open()
                if self._dev is None:
                    return None
            lib, u, t, m = self._lib, _Util(), ctypes.c_uint(), self._memory()
            load = None if lib.nvmlDeviceGetUtilizationRates(self._dev, ctypes.byref(u)) else u.gpu
            temp = None if lib.nvmlDeviceGetTemperature(self._dev, 0, ctypes.byref(t)) else t.value
            return {"load": load, "used": m.used, "total": m.total, "temp": temp}
        except (OSError, AttributeError):  # обновление драйвера: откроем заново позже
            self._dev, self._retry_at = None, time.monotonic() + RETRY
            return None


# ============================================================ температура процессора
def _sane(t):
    return t if isinstance(t, (int, float)) and math.isfinite(t) and 1 < t < 130 else None


def read_mapping(name, size=0):
    """Содержимое именованной общей памяти или None. size=0 — весь блок."""
    if not IS_WIN:
        return None
    k = ctypes.WinDLL("kernel32")
    k.OpenFileMappingW.restype = k.MapViewOfFile.restype = ctypes.c_void_p
    k.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    k.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
    k.UnmapViewOfFile.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    k.VirtualQuery.restype = ctypes.c_size_t
    h = k.OpenFileMappingW(4, False, name)  # FILE_MAP_READ
    if not h:
        return None
    try:
        view = k.MapViewOfFile(h, 4, 0, 0, 0)
        if not view:
            return None
        try:
            info = (ctypes.c_size_t * 6)()  # MEMORY_BASIC_INFORMATION (x64): RegionSize — четвёртое поле
            region = info[3] if k.VirtualQuery(view, info, ctypes.sizeof(info)) else 0
            return ctypes.string_at(view, min(size or region, region))
        finally:
            k.UnmapViewOfFile(view)
    finally:
        k.CloseHandle(h)


def parse_core_temp(buf):
    """CORE_TEMP_SHARED_DATA: load[256], tjmax[128], cores, cpus, temp[256], …, fahrenheit, delta."""
    if not buf or len(buf) < 2686:
        return None
    cores, cpus = struct.unpack_from("<II", buf, 1536)
    n = min(256, cores * max(1, cpus))
    temps = struct.unpack_from(f"<{n}f", buf, 1544)
    if buf[2685]:  # показывает «сколько осталось до предела»
        tj = struct.unpack_from("<I", buf, 1024)[0]
        temps = [tj - t for t in temps]
    elif buf[2684]:
        temps = [(t - 32) / 1.8 for t in temps]
    return max(filter(None, map(_sane, temps)), default=None)


def parse_afterburner(buf):
    """MAHMSharedMemory: заголовок и записи; нужна «CPU temperature»."""
    if not buf or len(buf) < 32:
        return None
    sig, _ver, head, count, size = struct.unpack_from("<5I", buf, 0)
    if sig != 0x4D41484D or size < 1304:
        return None
    for i in range(min(count, 512)):
        off = head + i * size
        if off + 1304 > len(buf):
            break
        if buf[off:off + 260].split(b"\0")[0].strip().lower() == b"cpu temperature":
            return _sane(struct.unpack_from("<f", buf, off + 1300)[0])
    return None


def parse_lhm(tree):
    """data.json LibreHardwareMonitor: общая температура процессора, иначе самая горячая из его датчиков."""
    found, stack = [], [tree]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        stack.extend(node.get("Children") or [])
        if re.match(r"/(amd|intel)cpu/\d+/temperature/", str(node.get("SensorId", ""))):
            m = re.match(r"\s*(-?\d+(?:[.,]\d+)?)\s*°?\s*([CF])", str(node.get("Value", "")))
            text = str(node.get("Text", ""))
            if not m or "distance" in text.lower():
                continue
            t = float(m[1].replace(",", "."))
            t = _sane((t - 32) / 1.8 if m[2] == "F" else t)
            if t is not None:
                found.append(("tctl" in text.lower() or "package" in text.lower(), t))
    return max(found)[1] if found else None


class CpuTemp:
    """read() не блокирует: LibreHardwareMonitor опрашивается в фоне."""

    def __init__(self):
        self.source = ""
        self._lhm = (0.0, None)  # когда получено, температура
        self._lhm_next = 0.0
        self._busy = False
        self._shared_next = 0.0

    def _fetch_lhm(self):
        t = None
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(LHM_URL, timeout=3) as r:
                t = parse_lhm(json.loads(r.read(4_000_000).decode("utf-8", "replace")))
        except (OSError, ValueError):
            pass
        now = time.monotonic()
        self._lhm = (now, t)
        self._lhm_next = now + (2 if t is not None else RETRY)
        self._busy = False

    def read(self):
        now = time.monotonic()
        if self.source in ("Core Temp", "MSI Afterburner") or now >= self._shared_next:
            self._shared_next = now + 5
            for name, mapping, parser in (("Core Temp", "CoreTempMappingObject", parse_core_temp),
                                          ("Core Temp", "CoreTempMappingObjectEx", parse_core_temp),
                                          ("MSI Afterburner", "MAHMSharedMemory", parse_afterburner)):
                try:
                    t = parser(read_mapping(mapping))
                except (OSError, struct.error):
                    t = None
                if t is not None:
                    self.source = name
                    return t
        if not self._busy and now >= self._lhm_next:
            self._busy = True
            threading.Thread(target=self._fetch_lhm, daemon=True).start()
        at, t = self._lhm
        if t is not None and now - at < 10:
            self.source = "LibreHardwareMonitor"
            return t
        self.source = ""
        return None
