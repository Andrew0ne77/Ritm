"""Графики отключений из открытого проекта outage-data-ua (github.com/uapowerguardkit/outage-data-ua).

Формат data/<region>.json (проверен на реальных данных):
    fact.data   = {"<unix-время полуночи дня по Киеву>": {"GPV3.1": {"1": "yes", ..., "24": "no"}}}
    fact.update = "21.12.2026 16:31"    — когда график изменил поставщик (время Киева)
    lastUpdated = "2026-12-21T16:21:06Z" — когда проект последний раз проверял поставщика (UTC)
    preset      — недельный шаблон «возможных» отключений; фактом не является и не используется.
Час N (1..24) — интервал (N-1):00–N:00. Значения:
    yes — свет есть; no — света нет; first / second — нет первые / вторые 30 минут;
    maybe / mfirst / msecond — возможно отключение (весь час / первые / вторые 30 минут).
Дня нет в fact.data → график не опубликован. Это НЕ означает «отключений нет».
"""
import json
import os
import re
import threading
import time as _time
import urllib.error
import urllib.request
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from . import storage

RAW_URL = "https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/{}.json"
LIST_URL = "https://api.github.com/repos/uapowerguardkit/outage-data-ua/contents/data"
PROJECT_URL = "https://github.com/uapowerguardkit/outage-data-ua"
USER_AGENT = "Ritm-desktop-widget"

DEFAULT_REGION = "kyiv-region"
DEFAULT_GROUP = "GPV3.1"
DEFAULT_MINUTES = 10

# Регионы, доступные в проекте. Новые подхватываются из GitHub (discover_regions).
REGIONS = {
    "kyiv-region": "Киевская область",
    "kyiv": "Киев",
    "dnipro": "Днепр и область",
    "odesa": "Одесса и область",
    "poltava": "Полтава и область",
}
STD_GROUPS = [f"GPV{a}.{b}" for a in range(1, 7) for b in (1, 2)]

OFF, ON, MAYBE = "off", "on", "maybe"
_CODES = {
    "yes": (ON, ON), "no": (OFF, OFF), "first": (OFF, ON), "second": (ON, OFF),
    "maybe": (MAYBE, MAYBE), "mfirst": (MAYBE, ON), "msecond": (ON, MAYBE),
}
_SIG_CHAR = {ON: "1", OFF: "0", MAYBE: "?", None: "-"}


# ============================================================ часовой пояс Europe/Kyiv
class _KyivRule(tzinfo):
    """Запасной вариант без базы tzdata: UTC+2, летом UTC+3 (последнее вс марта — последнее вс октября, 01:00 UTC)."""

    @staticmethod
    def _bounds(year):
        def last_sunday(month):
            d = date(year, month, 31)
            return d - timedelta(days=(d.weekday() + 1) % 7)
        return (datetime.combine(last_sunday(3), time(1)), datetime.combine(last_sunday(10), time(1)))

    def _is_dst_utc(self, utc_naive):
        a, b = self._bounds(utc_naive.year)
        return a <= utc_naive < b

    def utcoffset(self, dt):
        utc_guess = dt.replace(tzinfo=None) - timedelta(hours=2)
        return timedelta(hours=3 if self._is_dst_utc(utc_guess) else 2)

    def dst(self, dt):
        return self.utcoffset(dt) - timedelta(hours=2)

    def tzname(self, dt):
        return "EEST" if self.dst(dt) else "EET"

    def fromutc(self, dt):
        u = dt.replace(tzinfo=None)
        return (u + timedelta(hours=3 if self._is_dst_utc(u) else 2)).replace(tzinfo=self)


def _load_kyiv():
    try:
        from zoneinfo import ZoneInfo
        for name in ("Europe/Kyiv", "Europe/Kiev"):
            try:
                return ZoneInfo(name)
            except Exception:
                pass
    except ImportError:
        pass
    return _KyivRule()


KYIV = _load_kyiv()


def kyiv_now(now_local=None):
    """Текущее время в Киеве; now_local — наивное локальное время компьютера."""
    if now_local is None:
        return datetime.now(KYIV)
    return now_local.astimezone(KYIV)  # наивное время трактуется как локальное


def kyiv_to_local(d, minutes, local_tz=None):
    """Дата + минуты от полуночи по Киеву → наивное локальное время компьютера."""
    k = (datetime.combine(d, time()) + timedelta(minutes=minutes)).replace(tzinfo=KYIV)
    return k.astimezone(local_tz).replace(tzinfo=None)


def day_of_ts(ts):
    return datetime.fromtimestamp(int(ts), KYIV).date()


# ============================================================ разбор JSON
def group_sort_key(g):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", g)]


def group_label(g):
    return re.sub(r"^GPV", "", g or "") or "?"


def parse(raw):
    """JSON региона → {'days': {'YYYY-MM-DD': {'GPV3.1': [48 состояний или None]}}, ...}."""
    if not isinstance(raw, dict):
        raise ValueError("ожидался JSON-объект")
    if "fact" not in raw and "regionId" not in raw:
        raise ValueError("это не файл outage-data-ua (нет полей regionId/fact)")
    fact = raw.get("fact") if isinstance(raw.get("fact"), dict) else {}
    preset = raw.get("preset") if isinstance(raw.get("preset"), dict) else {}
    days, groups = {}, set()
    data = fact.get("data") if isinstance(fact.get("data"), dict) else {}
    for ts, gmap in data.items():
        try:
            d = day_of_ts(ts)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if not isinstance(gmap, dict):
            continue
        day = days.setdefault(d.isoformat(), {})
        for g, hours in gmap.items():
            if not isinstance(hours, dict):
                continue
            slots = [None] * 48
            for h in range(1, 25):
                v = hours.get(str(h), hours.get(h))
                if v is None:
                    continue
                a, b = _CODES.get(str(v).strip().lower(), (MAYBE, MAYBE))  # незнакомый код — не «свет есть»
                slots[2 * h - 2], slots[2 * h - 1] = a, b
            if any(s is not None for s in slots):
                day[str(g)] = slots
                groups.add(str(g))
        if not day:
            del days[d.isoformat()]
    names = preset.get("sch_names") if isinstance(preset.get("sch_names"), dict) else {}
    groups.update(str(k) for k in names)
    att = raw.get("attention")
    if isinstance(att, dict):
        att = att.get("text")
    st = raw.get("lastUpdateStatus") if isinstance(raw.get("lastUpdateStatus"), dict) else {}
    return {
        "region": raw.get("regionId") or "",
        "name": raw.get("regionAffiliation") or "",
        "groups": sorted(groups, key=group_sort_key),
        "days": days,
        "source_update": fact.get("update") or fact.get("updateFact") or "",
        "checked_at": raw.get("lastUpdated") or "",
        "attention": (att or "").strip() if isinstance(att, str) else "",
        "source_ok": st.get("ok", True) is not False,
        "source_message": st.get("message") or "",
    }


def day_slots(parsed, group, d):
    """48 получасовых состояний на дату (по Киеву) или None, если график не опубликован."""
    if not parsed:
        return None
    return (parsed.get("days", {}).get(d.isoformat()) or {}).get(group)


def runs(slots, kind):
    """Непрерывные отрезки состояния kind в минутах от полуночи: [(0, 90), ...]."""
    res, start = [], None
    for i, s in enumerate(list(slots) + ["#end"]):
        if s == kind and start is None:
            start = i
        elif s != kind and start is not None:
            res.append((start * 30, i * 30))
            start = None
    return res


def fmt_runs(iv):
    def f(m):
        return "24:00" if m == 1440 else f"{m // 60:02d}:{m % 60:02d}"
    return ", ".join(f"{f(a)}–{f(b)}" for a, b in iv)


def day_text(parsed, group, d):
    slots = day_slots(parsed, group, d)
    if slots is None:
        return "график не опубликован"
    parts = []
    off = runs(slots, OFF)
    parts.append(fmt_runs(off) if off else "без отключений")
    maybe = runs(slots, MAYBE)
    if maybe:
        parts.append("возможно " + fmt_runs(maybe))
    if any(s is None for s in slots):
        parts.append("часть часов без данных")
    return " · ".join(parts)


# ============================================================ временная шкала и статус
def _merge(iv):
    iv = sorted(iv)
    out = []
    for s, e in iv:
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def timeline(parsed, group, now, local_tz=None, back=1, forward=2):
    """Абсолютные интервалы в наивном локальном времени: off / maybe / unknown (нет данных)."""
    today = kyiv_now(now).date() if local_tz is None else now.replace(tzinfo=local_tz).astimezone(KYIV).date()
    out = {OFF: [], MAYBE: [], "unknown": []}
    for k in range(-back, forward + 1):
        d = today + timedelta(days=k)
        slots = day_slots(parsed, group, d)
        if slots is None:
            out["unknown"].append((kyiv_to_local(d, 0, local_tz), kyiv_to_local(d, 1440, local_tz)))
            continue
        for kind, key in ((OFF, OFF), (MAYBE, MAYBE), (None, "unknown")):
            for a, b in runs(slots, kind):
                out[key].append((kyiv_to_local(d, a, local_tz), kyiv_to_local(d, b, local_tz)))
    return {k: _merge(v) for k, v in out.items()}


def _find(iv, now):
    for s, e in iv:
        if s <= now < e:
            return s, e
    return None


def status(tl, now):
    """kind: off | maybe | on | unknown. until_known=False — конец неизвестен (дальше нет данных)."""
    unknown_starts = [s for s, _ in tl["unknown"]]
    horizon = min((s for s in unknown_starts if s > now), default=None)
    cur = _find(tl[OFF], now)
    if cur:
        return {"kind": OFF, "since": cur[0], "until": cur[1], "until_known": cur[1] not in unknown_starts}
    if _find(tl["unknown"], now):
        nxt = next((s for s, _ in tl[OFF] if s > now), None)
        return {"kind": "unknown", "next": nxt}
    nxt = next(((s, e) for s, e in tl[OFF] if s > now), None)
    if nxt and horizon and nxt[0] >= horizon:
        nxt = None
    m = _find(tl[MAYBE], now)
    res = {"kind": MAYBE if m else ON, "next": nxt[0] if nxt else None, "next_end": nxt[1] if nxt else None,
           "horizon": horizon}
    if m:
        res["maybe_until"] = m[1]
    return res


# ============================================================ изменения графика
def signature(parsed, group):
    """{дата: строка из 48 символов} — компактный отпечаток графика группы."""
    res = {}
    for d, groups in (parsed or {}).get("days", {}).items():
        slots = groups.get(group)
        if slots:
            res[d] = "".join(_SIG_CHAR.get(s, "?") for s in slots)
    return res


def describe_changes(old, new, today):
    """Список человекочитаемых изменений между отпечатками (прошедшие дни не учитываются)."""
    msgs = []
    for d in sorted(new):
        try:
            dd = date.fromisoformat(d)
        except ValueError:
            continue
        if dd < today:
            continue
        word = "сегодня" if dd == today else ("завтра" if dd == today + timedelta(days=1) else f"{dd:%d.%m}")
        if d not in old:
            msgs.append(f"опубликован график на {word}")
        elif old[d] != new[d]:
            msgs.append(f"изменён график на {word}")
    for d in sorted(old):
        if d not in new and _iso(d) and _iso(d) >= today:
            msgs.append(f"график на {_iso(d):%d.%m} снят с публикации")
    return msgs


def _iso(d):
    try:
        return date.fromisoformat(d)
    except ValueError:
        return None


# ============================================================ загрузка и кеш
def cache_dir():
    return os.path.join(storage.DATA_DIR, "outage-cache")


def _cache_path(region):
    return os.path.join(cache_dir(), storage.safe_name(region) + ".json")


def load_cache(region):
    """(raw, meta) последнего успешно полученного графика или (None, {})."""
    c = storage.read_json(_cache_path(region), None)
    if not isinstance(c, dict) or not isinstance(c.get("data"), dict):
        return None, {}
    return c["data"], {"etag": c.get("etag") or "", "fetched_at": c.get("fetched_at") or 0}


def _save_cache(region, raw, etag, fetched_at):
    os.makedirs(cache_dir(), exist_ok=True)
    storage.write_json(_cache_path(region), {"region": region, "etag": etag, "fetched_at": fetched_at,
                                             "url": RAW_URL.format(region), "data": raw})


def fetch(region, timeout=20, opener=urllib.request.urlopen):
    """Скачивает JSON региона (с проверкой ETag). Возвращает (raw, meta). Кеш обновляется только при успехе."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", region or ""):
        raise ValueError(f"некорректный регион «{region}»")
    cached, meta = load_cache(region)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if cached is not None and meta.get("etag"):
        headers["If-None-Match"] = meta["etag"]
    req = urllib.request.Request(RAW_URL.format(region), headers=headers)
    now = _time.time()
    try:
        with opener(req, timeout=timeout) as r:
            body = r.read()
            etag = r.headers.get("ETag") or ""
    except urllib.error.HTTPError as e:
        if e.code == 304 and cached is not None:
            _save_cache(region, cached, meta.get("etag", ""), now)
            return cached, {"etag": meta.get("etag", ""), "fetched_at": now, "not_modified": True}
        if e.code == 404:
            raise ValueError(f"регион «{region}» не найден в проекте") from None
        raise ValueError(f"сервер ответил {e.code}") from None
    except urllib.error.URLError as e:
        raise ValueError(f"нет связи ({getattr(e, 'reason', e)})") from None
    except (TimeoutError, OSError) as e:
        raise ValueError(f"нет связи ({e})") from None
    try:
        raw = json.loads(body.decode("utf-8-sig"))
        parse(raw)  # проверка структуры до записи в кеш
    except ValueError as e:
        raise ValueError(f"неверные данные: {e}") from None
    _save_cache(region, raw, etag, now)
    return raw, {"etag": etag, "fetched_at": now, "not_modified": False}


_regions_lock = threading.Lock()


def known_regions():
    """Регионы: встроенные + найденные ранее в репозитории (regions.json в кеше)."""
    res = dict(REGIONS)
    extra = storage.read_json(os.path.join(cache_dir(), "regions.json"), {})
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(k, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", k):
                res.setdefault(k, v if isinstance(v, str) and v else k)
    return res


def discover_regions(timeout=10):
    """Список файлов data/*.json в репозитории; новые регионы запоминаются. Ошибки не критичны."""
    req = urllib.request.Request(LIST_URL, headers={"User-Agent": USER_AGENT,
                                                    "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        items = json.loads(r.read().decode("utf-8"))
    found = {}
    for it in items if isinstance(items, list) else []:
        name = it.get("name", "") if isinstance(it, dict) else ""
        if it.get("type") == "file" and name.endswith(".json"):
            rid = name[:-5]
            if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", rid):
                found[rid] = REGIONS.get(rid, rid)
    if found:
        with _regions_lock:
            os.makedirs(cache_dir(), exist_ok=True)
            storage.write_json(os.path.join(cache_dir(), "regions.json"), found)
    return found


def region_name(region, parsed=None):
    if region in REGIONS:
        return REGIONS[region]
    if parsed and parsed.get("region") == region and parsed.get("name"):
        return parsed["name"]
    return known_regions().get(region, region)


def fmt_source_time(parsed):
    """«21.12 16:31» из fact.update (уже время Киева) — для строки состояния."""
    s = (parsed or {}).get("source_update") or ""
    m = re.match(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\s+(\d{1,2}):(\d{2})", s)
    return f"{int(m[1]):02d}.{int(m[2]):02d} {int(m[4]):02d}:{m[5]}" if m else s


def fmt_checked(parsed):
    """lastUpdated (UTC) → «21.12 18:21» по Киеву."""
    s = (parsed or {}).get("checked_at") or ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KYIV).strftime("%d.%m %H:%M")
    except ValueError:
        return ""


def to_manual_dates(parsed, group, include_maybe=False):
    """График группы → {"YYYY-MM-DD": "08:00–12:30"} для ручного редактора (особые даты)."""
    res = {}
    for d in sorted((parsed or {}).get("days", {})):
        slots = parsed["days"][d].get(group)
        if not slots:
            continue
        iv = runs(slots, OFF)
        if include_maybe:
            iv = _merge(iv + runs(slots, MAYBE))
        res[d] = fmt_runs(iv)
    return res
