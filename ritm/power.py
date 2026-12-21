"""Логика графика отключений электроэнергии (без интерфейса — легко тестируется).

Формат графика:
    {"weekly": {"0": "08:00-12:00, 16:00-20:00", ..., "6": ""},   # 0 = понедельник
     "dates":  {"2026-12-21": "10:00-14:00"}}                      # особые даты важнее недели
Интервал «22:00-02:00» переходит через полночь.
"""
import re
from datetime import date, datetime, time, timedelta

DAY_NAMES = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
DAY_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
_DAY_KEYS = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "пн": 0, "вт": 1, "ср": 2, "чт": 3, "пт": 4, "сб": 5, "вс": 6,
}

_T = r"(\d{1,2})(?:[:.](\d{2}))?"
_RANGE = re.compile(rf"^\s*{_T}\s*(?:-|–|—|до|to)\s*{_T}\s*$", re.I)


def _to_min(h, m):
    h, m = int(h), int(m or 0)
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
        raise ValueError(f"Неверное время {h}:{m:02d}")
    return h * 60 + m


def normalize(intervals):
    iv = sorted((int(s), int(e)) for s, e in intervals if e > s)
    out = []
    for s, e in iv:
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def parse_intervals(value):
    """'08:00-12:00, 16-20' → [(480, 720), (960, 1200)]. Бросает ValueError с понятным текстом."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                parts.append(f"{item[0]}-{item[1]}")
            else:
                parts.append(str(item))
        value = ", ".join(parts)
    res = []
    for p in re.split(r"[,;\n]+", str(value)):
        p = p.strip()
        if not p or p in ("-", "—"):
            continue
        m = _RANGE.match(p)
        if not m:
            raise ValueError(f"Не понимаю «{p}». Пример: 08:00-12:00, 16:00-20:00")
        s, e = _to_min(m[1], m[2]), _to_min(m[3], m[4])
        if s == e:
            raise ValueError(f"Пустой интервал «{p}»")
        if e < s:
            e += 1440  # через полночь
        res.append((s, e))
    return normalize(res)


def fmt_min(m):
    if m == 1440:
        return "24:00"
    m %= 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def format_intervals(intervals):
    return ", ".join(f"{fmt_min(s)}–{fmt_min(e)}" for s, e in intervals)


def empty_schedule():
    return {"weekly": {str(i): "" for i in range(7)}, "dates": {}}


def is_empty(sched):
    sched = sched or {}
    return not any((sched.get("weekly") or {}).values()) and not (sched.get("dates") or {})


def intervals_for(sched, d):
    sched = sched or {}
    dates = sched.get("dates") or {}
    key = d.isoformat()
    txt = dates[key] if key in dates else (sched.get("weekly") or {}).get(str(d.weekday()), "")
    try:
        return parse_intervals(txt)
    except ValueError:
        return []


def timeline(sched, now, back=1, forward=8):
    """Список абсолютных интервалов отключений [(start_dt, end_dt)], объединённых и отсортированных."""
    base = datetime.combine(now.date(), time())
    out = []
    for k in range(-back, forward + 1):
        d0 = base + timedelta(days=k)
        for s, e in intervals_for(sched, d0.date()):
            out.append((d0 + timedelta(minutes=s), d0 + timedelta(minutes=e)))
    out.sort()
    merged = []
    for s, e in out:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def status(tl, now):
    for s, e in tl:
        if s <= now < e:
            return {"off": True, "since": s, "until": e}
        if s > now:
            return {"off": False, "next": s, "next_end": e}
    return {"off": False, "next": None}


def day_segments(tl, day):
    """Отрезки в минутах [0..1440], попадающие на сутки day (для полосы-таймлайна)."""
    d0 = datetime.combine(day, time())
    d1 = d0 + timedelta(days=1)
    res = []
    for s, e in tl:
        if e <= d0 or s >= d1:
            continue
        a, b = max(s, d0), min(e, d1)
        res.append(((a - d0).total_seconds() / 60, (b - d0).total_seconds() / 60))
    return res


def humanize(td):
    sec = max(0, int(td.total_seconds()))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d} д {h} ч"
    if h:
        return f"{h} ч {m:02d} мин"
    if m >= 10:
        return f"{m} мин"
    if m:
        return f"{m} мин {s:02d} с"
    return f"{s} с"


def when_label(dt, now):
    if dt.date() == now.date():
        return f"в {dt:%H:%M}"
    if dt.date() == now.date() + timedelta(days=1):
        return f"завтра в {dt:%H:%M}"
    return f"{DAY_SHORT[dt.weekday()].lower()} {dt:%d.%m} в {dt:%H:%M}"


# --- особые даты: текстовый формат редактора ---------------------------------
_DATE_LINE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)\s*[:=]?\s*(.*)$")


def _parse_date(s, today):
    if "-" in s:
        return date.fromisoformat(s)
    parts = s.split(".")
    d, m = int(parts[0]), int(parts[1])
    y = int(parts[2]) if len(parts) > 2 else today.year
    if y < 100:
        y += 2000
    return date(y, m, d)


def parse_dates_text(text, today=None):
    today = today or date.today()
    res = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = _DATE_LINE.match(line)
        if not m:
            raise ValueError(f"Строка {n}: ожидается «21.12.2026: 08:00-12:00»")
        try:
            d = _parse_date(m[1], today)
        except ValueError:
            raise ValueError(f"Строка {n}: неверная дата «{m[1]}»")
        try:
            iv = parse_intervals(m[2])
        except ValueError as e:
            raise ValueError(f"Строка {n}: {e}")
        res[d.isoformat()] = format_intervals(iv)
    return res


def format_dates_text(dates):
    lines = []
    for k in sorted(dates or {}):
        try:
            d = date.fromisoformat(k)
        except ValueError:
            continue
        lines.append(f"{d:%d.%m.%Y}: {dates[k]}")
    return "\n".join(lines)


def prune_dates(dates, today, keep_days=2):
    """Убирает прошедшие особые даты, чтобы файл не рос бесконечно."""
    limit = today - timedelta(days=keep_days)
    return {k: v for k, v in (dates or {}).items() if _safe_iso(k) and _safe_iso(k) >= limit}


def _safe_iso(k):
    try:
        return date.fromisoformat(k)
    except ValueError:
        return None


# --- импорт из JSON (файл или URL) -------------------------------------------
def schedule_from_json(data, group=""):
    """Принимает {"weekly":…, "dates":…}, либо {"groups": {"3.1": {...}}}. Значения — строки или списки."""
    if not isinstance(data, dict):
        raise ValueError("Ожидался JSON-объект")
    if "fact" in data and "regionId" in data:  # файл проекта outage-data-ua
        from . import outage_ua
        parsed = outage_ua.parse(data)
        g = (group or "").strip()
        g = g if g.upper().startswith("GPV") else (f"GPV{g}" if g else outage_ua.DEFAULT_GROUP)
        g = next((x for x in parsed["groups"] if x.upper() == g.upper()), g)
        dates = outage_ua.to_manual_dates(parsed, g)
        if not dates:
            raise ValueError(f"В файле нет опубликованного графика для очереди {outage_ua.group_label(g)}")
        return {"weekly": {str(i): "" for i in range(7)},
                "dates": {k: format_intervals(parse_intervals(v)) for k, v in dates.items()}}
    if "groups" in data and isinstance(data["groups"], dict):
        groups = data["groups"]
        if group and group in groups:
            data = groups[group]
        elif len(groups) == 1:
            data = next(iter(groups.values()))
        else:
            raise ValueError("В источнике несколько групп — укажите свою группу: " + ", ".join(map(str, groups)))
    weekly_in = data.get("weekly") or {}
    dates_in = data.get("dates") or {}
    if not isinstance(weekly_in, dict) or not isinstance(dates_in, dict):
        raise ValueError("Поля weekly и dates должны быть объектами")
    weekly = {str(i): "" for i in range(7)}
    for k, v in weekly_in.items():
        key = str(k).strip().lower()
        idx = _DAY_KEYS.get(key, int(key) if key.isdigit() else None)
        if idx is None or not 0 <= idx <= 6:
            raise ValueError(f"Неизвестный день недели «{k}»")
        weekly[str(idx)] = format_intervals(parse_intervals(v))
    dates = {}
    for k, v in dates_in.items():
        d = _parse_date(str(k), date.today())
        dates[d.isoformat()] = format_intervals(parse_intervals(v))
    return {"weekly": weekly, "dates": dates}
