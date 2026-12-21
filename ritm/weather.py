"""Погода: поиск города, прогноз на 7 дней, кеш и иконки. Данные — Open-Meteo.com (без ключа, CC BY 4.0)."""
import base64
import io
import json
import math
import os
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import storage

SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SITE_URL = "https://open-meteo.com/"
USER_AGENT = "Ritm-desktop-widget"
DAYS = 7
REFRESH_MIN = 30
DEFAULT_CITY = {"name": "Киев", "region": "Украина", "lat": 50.45466, "lon": 30.5238}

# код WMO → (иконка, описание)
_CODES = {
    0: ("clear", "Ясно"), 1: ("partly", "Малооблачно"), 2: ("partly", "Переменная облачность"),
    3: ("cloud", "Пасмурно"), 45: ("fog", "Туман"), 48: ("fog", "Туман с изморозью"),
    51: ("drizzle", "Слабая морось"), 53: ("drizzle", "Морось"), 55: ("rain", "Сильная морось"),
    56: ("sleet", "Ледяная морось"), 57: ("sleet", "Ледяная морось"),
    61: ("drizzle", "Небольшой дождь"), 63: ("rain", "Дождь"), 65: ("rain", "Сильный дождь"),
    66: ("sleet", "Ледяной дождь"), 67: ("sleet", "Ледяной дождь"),
    71: ("snow", "Небольшой снег"), 73: ("snow", "Снег"), 75: ("snow", "Сильный снег"), 77: ("snow", "Снежная крупа"),
    80: ("drizzle", "Небольшой ливень"), 81: ("rain", "Ливень"), 82: ("rain", "Сильный ливень"),
    85: ("snow", "Снегопад"), 86: ("snow", "Сильный снегопад"),
    95: ("thunder", "Гроза"), 96: ("thunder", "Гроза с градом"), 99: ("thunder", "Гроза с градом"),
}


def describe(code, is_day=True):
    """(иконка, описание); у ясной и переменной погоды есть ночной вариант с луной."""
    icon, text = _CODES.get(code, ("cloud", "—"))
    return (icon + "-night" if not is_day and icon in ("clear", "partly") else icon), text


def fmt_temp(t):
    return "—" if t is None else f"{round(t)}°".replace("-", "−")


# ============================================================ сеть
def _get(url, params, opener, timeout=15):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": USER_AGENT})
    try:
        with opener(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ValueError(f"сервис погоды ответил {e.code}") from None
    except OSError:  # URLError, таймаут, обрыв
        raise ValueError("нет связи с сервисом погоды") from None
    except ValueError:
        raise ValueError("сервис погоды прислал непонятный ответ") from None
    if not isinstance(data, dict):
        raise ValueError("сервис погоды прислал непонятный ответ")
    return data


def search(query, opener=urllib.request.urlopen):
    """Города по названию: [{'name', 'region', 'lat', 'lon'}]."""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    data = _get(SEARCH_URL, {"name": query, "count": 6, "language": "ru", "format": "json"}, opener)
    res = []
    for r in data.get("results") or []:
        try:
            res.append({"name": str(r["name"]), "lat": float(r["latitude"]), "lon": float(r["longitude"]),
                        "region": ", ".join(str(r[k]) for k in ("admin1", "country") if r.get(k))})
        except (KeyError, TypeError, ValueError):
            continue
    return res


def valid_city(c):
    return (isinstance(c, dict) and isinstance(c.get("name"), str) and
            all(isinstance(c.get(k), (int, float)) for k in ("lat", "lon")))


def city_key(city):
    return f"{city['lat']:.3f}_{city['lon']:.3f}"


def _cache_path(city):
    return os.path.join(storage.DATA_DIR, "weather-cache", storage.safe_name(city_key(city)) + ".json")


def load_cache(city):
    c = storage.read_json(_cache_path(city), None)
    try:
        return parse(c["data"], c["fetched_at"])
    except (TypeError, KeyError, ValueError):
        return None


def fetch(city, opener=urllib.request.urlopen):
    raw = _get(FORECAST_URL, {
        "latitude": round(city["lat"], 4), "longitude": round(city["lon"], 4),
        "current": "temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": DAYS, "timezone": "auto", "wind_speed_unit": "ms"}, opener)
    now = _time.time()
    res = parse(raw, now)  # проверка до записи в кеш
    try:
        os.makedirs(os.path.dirname(_cache_path(city)), exist_ok=True)
        storage.write_json(_cache_path(city), {"fetched_at": now, "data": raw})
    except OSError:
        pass
    return res


def parse(raw, fetched_at):
    try:
        cur, daily = raw["current"], raw["daily"]
        days = [{"date": date.fromisoformat(d), "code": daily["weather_code"][i],
                 "max": daily["temperature_2m_max"][i], "min": daily["temperature_2m_min"][i],
                 "precip": (daily.get("precipitation_probability_max") or [None] * DAYS)[i]}
                for i, d in enumerate(daily["time"])]
        return {"temp": cur["temperature_2m"], "feels": cur.get("apparent_temperature"),
                "wind": cur.get("wind_speed_10m"), "code": cur["weather_code"], "is_day": bool(cur.get("is_day", 1)),
                "days": days, "offset": int(raw.get("utc_offset_seconds") or 0), "fetched_at": float(fetched_at)}
    except (KeyError, TypeError, IndexError, ValueError):
        raise ValueError("сервис погоды прислал неполные данные") from None


def city_today(data, now_ts=None):
    """Сегодняшняя дата в выбранном городе, а не на компьютере."""
    ts = _time.time() if now_ts is None else now_ts
    return (datetime.fromtimestamp(ts, timezone.utc) + timedelta(seconds=data["offset"])).date()


def upcoming(data, now_ts=None):
    """Дни начиная с сегодняшнего: из старого кеша вчерашние не показываем."""
    today = city_today(data, now_ts)
    return [d for d in data["days"] if d["date"] >= today]


# ============================================================ иконки
def icon_png(kind, size):
    """PNG с прозрачностью (base64) для tk.PhotoImage. Рисуется в 4 раза крупнее и сглаживается."""
    from PIL import Image, ImageDraw
    k = 4
    n = max(8, int(size)) * k
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))

    def layer(top, bottom, paint):
        """Фигура с вертикальным градиентом: paint рисует маску."""
        mask = Image.new("L", (n, n), 0)
        paint(ImageDraw.Draw(mask))
        grad = Image.new("RGBA", (1, n))
        box = mask.getbbox() or (0, 0, n, n)
        for y in range(n):
            t = min(1, max(0, (y - box[1]) / max(1, box[3] - box[1])))
            grad.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
        img.paste(grad.resize((n, n)), (0, 0), mask)

    def p(*v):
        return [x * n for x in v]

    def pill(d, x0, y0, x1, y1):
        """Прямоугольник с полукруглыми краями (rounded_rectangle в части версий Pillow падает на таком радиусе)."""
        h = y1 - y0
        d.rectangle(p(x0 + h / 2, y0, x1 - h / 2, y1), fill=255)
        d.ellipse(p(x0, y0, x0 + h, y1), fill=255)
        d.ellipse(p(x1 - h, y0, x1, y1), fill=255)

    def sun(cx, cy, r):
        def paint(d):
            d.ellipse(p(cx - r, cy - r, cx + r, cy + r), fill=255)
            for i in range(8):
                a = math.pi * i / 4
                d.line(p(cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35,
                         cx + math.cos(a) * r * 1.75, cy + math.sin(a) * r * 1.75), fill=255, width=int(r * n * 0.22))
        layer((255, 214, 92), (250, 160, 40), paint)

    def moon(cx, cy, r):
        def paint(d):
            d.ellipse(p(cx - r, cy - r, cx + r, cy + r), fill=255)
            d.ellipse(p(cx - r * 0.35, cy - r * 1.25, cx + r * 1.5, cy + r * 0.6), fill=0)
        layer((250, 236, 178), (226, 196, 110), paint)

    def cloud(x, y, w, top=(226, 236, 252), bottom=(126, 160, 220)):
        def paint(d):
            for cx, cy, r in ((0.22, 0.40, 0.18), (0.47, 0.27, 0.25), (0.76, 0.40, 0.20)):
                d.ellipse(p(x + (cx - r) * w, y + (cy - r) * w, x + (cx + r) * w, y + (cy + r) * w), fill=255)
            pill(d, x, y + 0.32 * w, x + w, y + 0.62 * w)
        layer(top, bottom, paint)

    def drops(xs, y, length, slant=0.05):
        def paint(d):
            for i, x in enumerate(xs):
                yy = y + (0.05 if i % 2 else 0)
                d.line(p(x, yy, x - slant, yy + length), fill=255, width=int(0.055 * n))
                for ex, ey in ((x, yy), (x - slant, yy + length)):
                    d.ellipse(p(ex - 0.027, ey - 0.027, ex + 0.027, ey + 0.027), fill=255)
        layer((110, 180, 255), (56, 128, 240), paint)

    def flakes(points):
        def paint(d):
            for x, y in points:
                for i in range(3):
                    a = math.pi * i / 3 + math.pi / 2
                    dx, dy = math.cos(a) * 0.07, math.sin(a) * 0.07
                    d.line(p(x - dx, y - dy, x + dx, y + dy), fill=255, width=int(0.03 * n))
        layer((190, 222, 255), (140, 190, 250), paint)

    if kind == "drop":
        def paint(d):
            d.ellipse(p(0.2, 0.36, 0.8, 0.96), fill=255)
            d.polygon(p(0.5, 0.02, 0.235, 0.52, 0.765, 0.52), fill=255)
        layer((110, 180, 255), (56, 128, 240), paint)
    elif kind == "clear":
        sun(0.5, 0.5, 0.25)
    elif kind == "clear-night":
        moon(0.5, 0.5, 0.34)
    elif kind in ("partly", "partly-night"):
        (sun if kind == "partly" else moon)(0.66, 0.34, 0.17 if kind == "partly" else 0.24)
        cloud(0.06, 0.36, 0.76)
    elif kind == "cloud":
        cloud(0.05, 0.2, 0.9)
    else:
        dark = kind in ("rain", "thunder")
        cloud(0.1, 0.1, 0.8, *(((196, 208, 230), (104, 128, 176)) if dark else ()))
        if kind == "fog":
            def paint(d):
                for y, a, b in ((0.70, 0.12, 0.80), (0.82, 0.22, 0.90), (0.94, 0.14, 0.70)):
                    pill(d, a, y - 0.028, b, y + 0.028)
            layer((176, 190, 214), (146, 164, 194), paint)
        elif kind == "drizzle":
            drops((0.36, 0.64), 0.70, 0.12)
        elif kind == "rain":
            drops((0.27, 0.45, 0.63, 0.81), 0.69, 0.17)
        elif kind == "snow":
            flakes(((0.28, 0.76), (0.52, 0.86), (0.76, 0.76)))
        elif kind == "sleet":
            drops((0.32, 0.74), 0.70, 0.13)
            flakes(((0.52, 0.86),))
        elif kind == "thunder":
            layer((255, 220, 100), (250, 170, 40), lambda d: d.polygon(
                p(0.54, 0.50, 0.34, 0.78, 0.48, 0.78, 0.42, 0.98, 0.68, 0.68, 0.53, 0.68, 0.62, 0.50), fill=255))
    img = img.resize((n // k, n // k), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue())
