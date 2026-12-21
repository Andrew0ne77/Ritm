import base64
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["RITM_DATA_DIR"] = tempfile.mkdtemp(prefix="ritm_test_")

from ritm import comfy, outage_ua, power, sensors, storage, sysmon, weather  # noqa: E402


class PowerTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(power.parse_intervals("08:00-12:00, 16-20"), [(480, 720), (960, 1200)])
        self.assertEqual(power.parse_intervals("8.30 – 9.45; 9:00—10:00"), [(510, 600)])
        self.assertEqual(power.parse_intervals("22:00-02:00"), [(1320, 1560)])
        self.assertEqual(power.parse_intervals("00:00-24:00"), [(0, 1440)])
        self.assertEqual(power.parse_intervals(""), [])
        self.assertEqual(power.parse_intervals([["08:00", "10:00"], "12-14"]), [(480, 600), (720, 840)])
        for bad in ("8-8", "25:00-26:00", "abc", "10:61-11:00"):
            with self.assertRaises(ValueError):
                power.parse_intervals(bad)

    def test_format(self):
        self.assertEqual(power.format_intervals([(1320, 1560), (0, 1440)]), "22:00–02:00, 00:00–24:00")

    def sched(self):
        s = power.empty_schedule()
        s["weekly"] = {str(i): "08:00-12:00, 22:00-02:00" for i in range(7)}
        return s

    def test_status(self):
        s = self.sched()
        now = datetime(2026, 12, 21, 10, 30)
        tl = power.timeline(s, now)
        st = power.status(tl, now)
        self.assertTrue(st["off"])
        self.assertEqual(st["until"], datetime(2026, 12, 21, 12, 0))
        now = datetime(2026, 12, 21, 13, 0)
        st = power.status(power.timeline(s, now), now)
        self.assertFalse(st["off"])
        self.assertEqual(st["next"], datetime(2026, 12, 21, 22, 0))
        # через полночь: интервал прошлого дня ещё действует
        now = datetime(2026, 12, 22, 1, 0)
        st = power.status(power.timeline(s, now), now)
        self.assertTrue(st["off"])
        self.assertEqual(st["until"], datetime(2026, 12, 22, 2, 0))

    def test_dates_override(self):
        s = self.sched()
        s["dates"] = {"2026-12-21": ""}
        now = datetime(2026, 12, 21, 10, 30)
        st = power.status(power.timeline(s, now), now)
        self.assertFalse(st["off"])

    def test_merge_adjacent(self):
        s = power.empty_schedule()
        s["weekly"] = {str(i): "20:00-24:00" for i in range(7)}
        s["weekly"]["1"] = "00:00-03:00, 20:00-24:00"
        now = datetime(2026, 12, 21, 21, 0)  # понедельник
        st = power.status(power.timeline(s, now), now)
        self.assertEqual(st["until"], datetime(2026, 12, 22, 3, 0))

    def test_day_segments(self):
        s = self.sched()
        now = datetime(2026, 12, 21, 9, 0)
        segs = power.day_segments(power.timeline(s, now), now.date())
        self.assertEqual(segs, [(0, 120), (480, 720), (1320, 1440)])

    def test_dates_text(self):
        d = power.parse_dates_text("24.12.2026: 10-14\n2026-12-25: \n# комментарий\n31.12: 08:00-09:00",
                                   today=date(2026, 12, 21))
        self.assertEqual(d, {"2026-12-24": "10:00–14:00", "2026-12-25": "", "2026-12-31": "08:00–09:00"})
        self.assertIn("24.12.2026: 10:00–14:00", power.format_dates_text(d))
        with self.assertRaises(ValueError):
            power.parse_dates_text("завтра: 10-12")

    def test_from_json(self):
        s = power.schedule_from_json({"weekly": {"mon": "08-12", "6": ["10:00-11:00"]}, "dates": {"24.12.2026": "1-2"}})
        self.assertEqual(s["weekly"]["0"], "08:00–12:00")
        self.assertEqual(s["weekly"]["6"], "10:00–11:00")
        self.assertEqual(s["dates"]["2026-12-24"], "01:00–02:00")
        g = power.schedule_from_json({"groups": {"1": {"weekly": {"0": "1-2"}}, "2": {"weekly": {"0": "3-4"}}}}, "2")
        self.assertEqual(g["weekly"]["0"], "03:00–04:00")
        with self.assertRaises(ValueError):
            power.schedule_from_json({"groups": {"1": {}, "2": {}}}, "")

    def test_humanize(self):
        self.assertEqual(power.humanize(timedelta(hours=1, minutes=5)), "1 ч 05 мин")
        self.assertEqual(power.humanize(timedelta(minutes=3, seconds=7)), "3 мин 07 с")
        self.assertEqual(power.humanize(timedelta(minutes=45)), "45 мин")


class StorageTests(unittest.TestCase):
    def test_profiles_roundtrip(self):
        storage.ensure_dirs()
        widgets = [{"type": "clock", "x": 1, "y": 2, "w": 300, "h": 150, "opts": {"seconds": False}}]
        name = storage.save_profile('Рабочий: "стол"', widgets)
        self.assertEqual(name, "Рабочий_ _стол_")
        self.assertEqual(storage.load_profile(name), widgets)
        self.assertTrue(any(p["name"] == name and p["count"] == 1 for p in storage.list_profiles()))
        self.assertTrue(storage.delete_profile(name))
        self.assertIsNone(storage.load_profile(name))

    def test_legacy_format(self):
        storage.ensure_dirs()
        legacy = [{"type": "system", "x": 5, "y": 5, "w": 300, "h": 180, "bg": "#1e1e1e", "fg": "#ffffff",
                   "alpha": 0.92}, {"type": "unknown"}]
        with open(storage.profile_path("old"), "w", encoding="utf-8") as f:
            json.dump(legacy, f)
        self.assertEqual(len(storage.load_profile("old")), 1)

    def test_bom_and_broken_config(self):
        storage.ensure_dirs()
        with open(storage.CONFIG_PATH, "w", encoding="utf-8-sig") as f:
            json.dump({"layout": [{"type": "clock"}]}, f)
        self.assertEqual(len(storage.load_config()["layout"]), 1)
        with open(storage.CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write("{broken")
        self.assertEqual(storage.load_config()["layout"], [])
        self.assertTrue(os.path.exists(storage.CONFIG_PATH + ".broken"))
        os.remove(storage.CONFIG_PATH)

    def test_config_defaults(self):
        cfg = storage.load_config()
        self.assertIn("snap", cfg["settings"])


# --------------------------------------------------------------------- outage-data-ua
def _ua_raw(days):
    """days: {date: {"GPV3.1": {"1": "yes", ...}}} → JSON в формате outage-data-ua."""
    data = {}
    for d, groups in days.items():
        ts = int(datetime.combine(d, datetime.min.time()).replace(tzinfo=outage_ua.KYIV).timestamp())
        data[str(ts)] = groups
    return {"regionId": "kyiv-region", "regionAffiliation": "Київська обл.",
            "lastUpdated": "2026-12-21T16:21:06.518Z",
            "fact": {"data": data, "update": "21.12.2026 16:31", "today": 0},
            "preset": {"sch_names": {"GPV1.1": "Черга 1.1", "GPV3.1": "Черга 3.1", "GPV10.1": "Черга 10.1"}},
            "attention": {"text": "  Тест  "}, "lastUpdateStatus": {"ok": True}}


def _hours(**over):
    h = {str(i): "yes" for i in range(1, 25)}
    h.update({k.lstrip("h"): v for k, v in over.items()})
    return h


class OutageUaTests(unittest.TestCase):
    D = date(2026, 12, 21)
    TZ = timezone(timedelta(hours=2))  # компьютер в Киеве (зима)

    def raw(self):
        return _ua_raw({self.D: {"GPV3.1": _hours(h13="second", h14="no", h15="no", h16="no", h17="no",
                                                  h24="no", h8="first", h10="maybe", h11="mfirst",
                                                  h12="msecond", h20="weird")}})

    def test_parse_codes_and_half_hours(self):
        p = outage_ua.parse(self.raw())
        self.assertEqual(p["groups"], ["GPV1.1", "GPV3.1", "GPV10.1"])
        self.assertEqual(p["source_update"], "21.12.2026 16:31")
        self.assertEqual(p["attention"], "Тест")
        s = outage_ua.day_slots(p, "GPV3.1", self.D)
        self.assertEqual(outage_ua.runs(s, outage_ua.OFF), [(420, 450), (750, 1020), (1380, 1440)])
        self.assertEqual(outage_ua.runs(s, outage_ua.MAYBE), [(540, 630), (690, 720), (1140, 1200)])
        self.assertIn("07:00–07:30, 12:30–17:00, 23:00–24:00", outage_ua.day_text(p, "GPV3.1", self.D))

    def test_missing_data_is_not_no_outage(self):
        p = outage_ua.parse(self.raw())
        tm = self.D + timedelta(days=1)
        self.assertIsNone(outage_ua.day_slots(p, "GPV3.1", tm))
        self.assertEqual(outage_ua.day_text(p, "GPV3.1", tm), "график не опубликован")
        self.assertIsNone(outage_ua.day_slots(p, "GPV1.1", self.D))  # группа есть в списке, но графика нет
        empty = outage_ua.parse({"regionId": "x", "fact": None})
        self.assertEqual(empty["days"], {})
        tl = outage_ua.timeline(empty, "GPV3.1", datetime(2026, 12, 21, 10), self.TZ)
        self.assertEqual(outage_ua.status(tl, datetime(2026, 12, 21, 10))["kind"], "unknown")

    def test_status(self):
        p = outage_ua.parse(self.raw())
        now = datetime(2026, 12, 21, 13, 0)
        tl = outage_ua.timeline(p, "GPV3.1", now, self.TZ)
        st = outage_ua.status(tl, now)
        self.assertEqual((st["kind"], st["until"], st["until_known"]), ("off", datetime(2026, 12, 21, 17), True))
        now = datetime(2026, 12, 21, 23, 30)  # отключение до полуночи, завтра не опубликован
        st = outage_ua.status(outage_ua.timeline(p, "GPV3.1", now, self.TZ), now)
        self.assertEqual((st["kind"], st["until_known"]), ("off", False))
        now = datetime(2026, 12, 21, 18, 0)
        st = outage_ua.status(outage_ua.timeline(p, "GPV3.1", now, self.TZ), now)
        self.assertEqual((st["kind"], st["next"], st["horizon"]),
                         ("on", datetime(2026, 12, 21, 23), datetime(2026, 12, 22)))
        now = datetime(2026, 12, 21, 9, 15)
        st = outage_ua.status(outage_ua.timeline(p, "GPV3.1", now, self.TZ), now)
        self.assertEqual(st["kind"], "maybe")

    def test_timezone(self):
        p = outage_ua.parse(self.raw())
        now = datetime(2026, 12, 21, 11, 0)  # компьютер в UTC: 11:00 UTC = 13:00 Киев
        tl = outage_ua.timeline(p, "GPV3.1", now, timezone.utc)
        self.assertIn((datetime(2026, 12, 21, 10, 30), datetime(2026, 12, 21, 15, 0)), tl["off"])
        rule = outage_ua._KyivRule()
        self.assertEqual(datetime(2026, 1, 10, 12, tzinfo=rule).utcoffset(), timedelta(hours=2))
        self.assertEqual(datetime(2026, 7, 10, 12, tzinfo=rule).utcoffset(), timedelta(hours=3))
        utc = datetime(2026, 3, 29, 1, 0, tzinfo=timezone.utc)  # момент перехода на летнее время
        self.assertEqual(utc.astimezone(rule).hour, 4)
        self.assertEqual((utc - timedelta(minutes=1)).astimezone(rule).hour, 2)

    def test_changes(self):
        p1 = outage_ua.parse(self.raw())
        tm = self.D + timedelta(days=1)
        raw2 = _ua_raw({self.D: {"GPV3.1": _hours(h1="no")}, tm: {"GPV3.1": _hours()}})
        p2 = outage_ua.parse(raw2)
        s1, s2 = outage_ua.signature(p1, "GPV3.1"), outage_ua.signature(p2, "GPV3.1")
        self.assertEqual(outage_ua.describe_changes(s1, s2, self.D),
                         ["изменён график на сегодня", "опубликован график на завтра"])
        self.assertEqual(outage_ua.describe_changes(s2, s2, self.D), [])
        # наступил следующий день: вчерашние изменения не важны, а новый день — впервые опубликован
        self.assertEqual(outage_ua.describe_changes(s1, s2, tm), ["опубликован график на сегодня"])
        self.assertEqual(outage_ua.describe_changes(s2, s1, self.D), ["изменён график на сегодня",
                                                                     f"график на {tm:%d.%m} снят с публикации"])

    def test_fetch_cache_and_etag(self):
        region = "test-region"
        body = json.dumps(self.raw()).encode()
        calls = []

        class Resp:
            def __init__(self, data, etag):
                self.data, self.headers = data, {"ETag": etag}

            def read(self):
                return self.data

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout):
            calls.append(req.get_header("If-none-match"))
            mode = opener.mode
            if mode == "ok":
                return Resp(body, '"v1"')
            if mode == "304":
                raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)
            if mode == "bad":
                return Resp(b"<html>WAF</html>", "")
            raise urllib.error.URLError("offline")
        opener.mode = "ok"
        raw, meta = outage_ua.fetch(region, opener=opener)
        self.assertFalse(meta["not_modified"])
        opener.mode = "304"
        raw2, meta = outage_ua.fetch(region, opener=opener)
        self.assertTrue(meta["not_modified"])
        self.assertEqual(raw2, raw)
        self.assertEqual(calls, [None, '"v1"'])
        for mode in ("bad", "net"):
            opener.mode = mode
            with self.assertRaises(ValueError):
                outage_ua.fetch(region, opener=opener)
        cached, _ = outage_ua.load_cache(region)  # испорченный ответ не затёр кеш
        self.assertEqual(cached, raw)
        with self.assertRaises(ValueError):
            outage_ua.fetch("../evil", opener=opener)

    def test_manual_import_of_ua_file(self):
        sched = power.schedule_from_json(self.raw(), "3.1")
        self.assertEqual(sched["dates"], {"2026-12-21": "07:00–07:30, 12:30–17:00, 23:00–24:00"})
        with self.assertRaises(ValueError):
            power.schedule_from_json(self.raw(), "1.1")


def weather_raw(first):
    """Ответ Open-Meteo на 7 дней начиная с first."""
    return {"utc_offset_seconds": 7200,
            "current": {"temperature_2m": 5.6, "apparent_temperature": 2.4, "weather_code": 45, "is_day": 1,
                        "wind_speed_10m": 1.66},
            "daily": {"time": [(first + timedelta(days=i)).isoformat() for i in range(7)],
                      "weather_code": [3, 63, 71, 0, 2, 95, 66],
                      "temperature_2m_max": [8.4, 4.8, -0.2, -3.5, 4.2, 17.4, 6.8],
                      "temperature_2m_min": [4.3, 1.8, -13.0, -12.7, 2.5, 13.9, 2.4],
                      "precipitation_probability_max": [33, 90, 100, 0, 16, None, 28]}}


class WeatherTests(unittest.TestCase):
    CITY = {"name": "Тест", "region": "", "lat": 46.48572, "lon": 30.74383}

    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def test_fetch_and_cache(self):
        body = json.dumps(weather_raw(date(2026, 12, 22))).encode()
        urls = []
        w = weather.fetch(self.CITY, opener=lambda r, timeout: urls.append(r.full_url) or self.Resp(body))
        self.assertIn("latitude=46.4857", urls[0])
        self.assertEqual((w["temp"], len(w["days"]), w["days"][5]["precip"]), (5.6, 7, None))
        for bad in (b"<html>", b"[]", b'{"current": {}}'):  # плохой ответ не портит кеш
            with self.assertRaises(ValueError):
                weather.fetch(self.CITY, opener=lambda r, timeout: self.Resp(bad))

        def offline(r, timeout):
            raise urllib.error.URLError("offline")
        with self.assertRaisesRegex(ValueError, "нет связи"):
            weather.fetch(self.CITY, opener=offline)
        self.assertEqual(weather.load_cache(self.CITY), w)
        self.assertIsNone(weather.load_cache(dict(self.CITY, lat=1.0)))

    def test_days_by_city_time(self):
        w = weather.parse(weather_raw(date(2026, 12, 22)), 0)
        ts = datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc).timestamp()  # в городе (UTC+2) уже 23-е
        self.assertEqual(weather.upcoming(w, ts)[0]["date"], date(2026, 12, 23))
        self.assertEqual(len(weather.upcoming(w, ts)), 6)

    def test_text(self):
        self.assertEqual([weather.fmt_temp(t) for t in (5.6, -0.2, -12.7, None)], ["6°", "0°", "−13°", "—"])
        self.assertEqual(weather.describe(0, False)[0], "clear-night")
        self.assertEqual(weather.describe(63, False), ("rain", "Дождь"))
        self.assertEqual(weather.describe(12345)[0], "cloud")

    def test_search(self):
        body = json.dumps({"results": [{"name": "Одесса", "latitude": 46.5, "longitude": 30.7, "country": "Украина",
                                        "admin1": "Одесская область"}, {"name": "без координат"}]}).encode()
        res = weather.search("одесса", opener=lambda r, timeout: self.Resp(body))
        self.assertEqual(res, [{"name": "Одесса", "region": "Одесская область, Украина", "lat": 46.5, "lon": 30.7}])
        self.assertEqual(weather.search("б"), [])


class SensorsTests(unittest.TestCase):
    @staticmethod
    def core_temp(temps, fahrenheit=0, delta=0, tj=95):
        return (bytes(1024) + struct.pack("<128I", *[tj] * 128) + struct.pack("<II", len(temps), 1)
                + struct.pack("<256f", *temps, *[0.0] * (256 - len(temps))) + bytes(116) + bytes([fahrenheit, delta])
                + bytes(66))

    @staticmethod
    def afterburner(entries):
        buf = struct.pack("<8I", 0x4D41484D, 0x20000, 32, len(entries), 1324, 0, 1, 0)
        for name, v in entries:
            buf += name.encode().ljust(1300, b"\0") + struct.pack("<3f3I", v, 0, 100, 0, 0, 0)
        return buf

    def test_core_temp(self):
        self.assertEqual(sensors.parse_core_temp(self.core_temp([51.0, 56.5, 0.0])), 56.5)
        self.assertAlmostEqual(sensors.parse_core_temp(self.core_temp([122.0], fahrenheit=1)), 50.0, 3)
        self.assertEqual(sensors.parse_core_temp(self.core_temp([40.0, 30.0], delta=1)), 65.0)
        self.assertIsNone(sensors.parse_core_temp(b"123"))
        self.assertIsNone(sensors.parse_core_temp(None))

    def test_afterburner(self):
        self.assertEqual(sensors.parse_afterburner(self.afterburner([("GPU temperature", 48), ("CPU temperature", 61.5)])),
                         61.5)
        self.assertIsNone(sensors.parse_afterburner(self.afterburner([("CPU temperature", 3.4e38)])))
        self.assertIsNone(sensors.parse_afterburner(self.afterburner([("CPU1 temperature", 50)])))
        self.assertIsNone(sensors.parse_afterburner(bytes(64)))

    def test_lhm(self):
        def s(sid, text, value):
            return {"Text": text, "Value": value, "SensorId": sid, "Children": []}
        tree = {"Children": [{"Text": "Ryzen", "Children": [{"Text": "Temperatures", "Children": [
            s("/amdcpu/0/temperature/2", "Core (Tctl/Tdie)", "54,3 °C"), s("/amdcpu/0/temperature/3", "CCD1", "57.0 °C"),
            s("/amdcpu/0/load/0", "CPU Total", "99 %")]}]}, s("/gpu-nvidia/0/temperature/0", "GPU Core", "80,0 °C")]}
        self.assertEqual(sensors.parse_lhm(tree), 54.3)
        self.assertEqual(sensors.parse_lhm(s("/intelcpu/0/temperature/0", "CPU Package", "140,0 °F")), 60.0)
        self.assertIsNone(sensors.parse_lhm({"Children": None}))

    @unittest.skipUnless(sys.platform == "win32", "общая память Windows")
    def test_shared_memory(self):
        import mmap
        data = self.core_temp([51.0, 56.5])
        with mmap.mmap(-1, len(data), tagname="RitmTestMapping") as m:
            m.write(data)
            self.assertEqual(sensors.parse_core_temp(sensors.read_mapping("RitmTestMapping")), 56.5)
        self.assertIsNone(sensors.read_mapping("RitmTestMappingНет"))


class DisksTests(unittest.TestCase):
    def test_drive_name(self):
        self.assertEqual(sysmon.drive_name("C:\\"), "C:")
        self.assertIsInstance(sysmon.volume_label("C:\\"), str)
        self.assertEqual(sysmon.volume_label("нет такого диска"), "")

    def test_layout_keeps_disks_widget(self):
        self.assertEqual(len(storage.normalize_widgets([{"type": "disks", "opts": {"disks": ["D:\\"]}}])), 1)


class GameModeTests(unittest.TestCase):
    def test_fullscreen_rect(self):
        from ritm import winutil
        mon = (0, 0, 1920, 1080)
        self.assertTrue(winutil.is_fullscreen_rect((0, 0, 1920, 1080), mon))                 # безрамочное
        self.assertTrue(winutil.is_fullscreen_rect((-8, -8, 1928, 1088), mon))               # с запасом
        self.assertFalse(winutil.is_fullscreen_rect((0, 0, 1920, 1040), mon))                # над панелью задач
        self.assertFalse(winutil.is_fullscreen_rect((100, 100, 900, 700), mon))
        self.assertFalse(winutil.is_fullscreen_rect((-8, -8, 1928, 1088), mon, zoomed=True, has_caption=True))
        self.assertTrue(winutil.is_fullscreen_rect((0, 0, 1920, 1080), mon, zoomed=True, has_caption=False))
        self.assertTrue(winutil.is_fullscreen_rect((1920, 0, 4480, 1440), (1920, 0, 4480, 1440)))  # второй монитор

    def test_global_defaults(self):
        for k in ("g_topmost", "g_locked", "g_clickthrough", "g_game_mode", "g_hidden"):
            self.assertIs(storage.DEFAULT_SETTINGS[k], False)
        from ritm import widgets
        self.assertFalse(widgets.COMMON_DEFAULTS["topmost"])  # новые виджеты не поверх окон


class SysmonTests(unittest.TestCase):
    def test_sample(self):
        m = sysmon.SystemMonitor()
        m.sample(["C:\\"], battery=True)
        time.sleep(0.3)
        d = m.sample(["C:\\"], battery=True)
        self.assertIn("cpu", d)
        self.assertIn("down", d)
        self.assertIsNotNone(d["disks"]["C:\\"])
        self.assertEqual(sysmon.fmt_bytes(1536 * 1024 ** 2), "1,5 ГБ")


# --------------------------------------------------------------------- поддельный ComfyUI
class FakeComfy:
    def __init__(self):
        self.queue = 0
        self.ws_clients = []
        self.interrupted = threading.Event()
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/system_stats":
                    self._json({"system": {"comfyui_version": "0.3.99"},
                                "devices": [{"name": "cuda:0 NVIDIA GeForce RTX 4070 : cudaMallocAsync",
                                             "vram_total": 12 * 1024 ** 3, "vram_free": 4 * 1024 ** 3}]})
                elif self.path == "/queue":
                    self._json({"queue_running": [[1]] if fake.queue else [], "queue_pending": []})
                elif self.path.startswith("/ws"):
                    key = self.headers["Sec-WebSocket-Key"]
                    acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
                    self.send_response(101)
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", acc.decode())
                    self.end_headers()
                    self.wfile.flush()
                    fake.ws_clients.append(self.connection)
                    while True:  # держим соединение
                        try:
                            if not self.connection.recv(1024):
                                break
                        except OSError:
                            break
                else:
                    self.send_error(404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                if self.path == "/interrupt":
                    fake.interrupted.set()
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def send(self, obj, binary=False, fragmented=False):
        data = obj if binary else json.dumps(obj).encode()
        op = 2 if binary else 1
        for c in list(self.ws_clients):
            if fragmented:
                half = len(data) // 2
                c.sendall(self._frame(op, data[:half], fin=False) + self._frame(0, data[half:]))
            else:
                c.sendall(self._frame(op, data))

    @staticmethod
    def _frame(op, data, fin=True):
        n = len(data)
        b1 = (0x80 if fin else 0) | op
        if n < 126:
            return struct.pack(">BB", b1, n) + data
        if n < 65536:
            return struct.pack(">BBH", b1, 126, n) + data
        return struct.pack(">BBQ", b1, 127, n) + data

    def stop(self):
        self.srv.shutdown()


def wait_for(cond, timeout=8):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


class ComfyTests(unittest.TestCase):
    def test_offline(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        c = comfy.ComfyClient(f"127.0.0.1:{port}")
        c.start()
        self.assertTrue(wait_for(lambda: c.snapshot()["error"] != ""))
        self.assertFalse(c.snapshot()["online"])
        c.stop()

    def test_live_progress(self):
        fake = FakeComfy()
        hub = comfy.ComfyHub()
        c = hub.acquire(f"http://127.0.0.1:{fake.port}/")
        self.assertIs(hub.acquire(f"127.0.0.1:{fake.port}"), c)
        try:
            self.assertTrue(wait_for(lambda: c.snapshot()["online"] and fake.ws_clients))
            st = c.snapshot()
            self.assertEqual(st["device"], "NVIDIA GeForce RTX 4070")
            self.assertEqual(st["version"], "0.3.99")
            fake.queue = 1
            fake.send({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 1}}}})
            fake.send({"type": "execution_start", "data": {"prompt_id": "p1"}})
            fake.send(b"\x00" * 200000, binary=True)  # превью-картинка — должна игнорироваться
            fake.send({"type": "progress", "data": {"value": 7, "max": 20}}, fragmented=True)
            self.assertTrue(wait_for(lambda: c.snapshot()["value"] == 7))
            st = c.snapshot()
            self.assertTrue(st["busy"])
            self.assertEqual(st["max"], 20)
            c.interrupt()
            self.assertTrue(fake.interrupted.wait(5))
            fake.queue = 0
            fake.send({"type": "execution_success", "data": {"prompt_id": "p1"}})
            fake.send({"type": "executing", "data": {"node": None, "prompt_id": "p1"}})
            fake.send({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 0}}}})
            self.assertTrue(wait_for(lambda: not c.snapshot()["busy"]))
            events = c.pop_events()
            self.assertEqual([e[0] for e in events], ["done"])  # ровно одно событие, без дублей
            self.assertIsNotNone(c.snapshot()["last_duration"])
        finally:
            hub.release(c)
            hub.release(c)
            self.assertEqual(hub.clients, {})
            fake.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
