"""Ручная проверка на живых данных outage-data-ua: python tests\\live_outage_check.py"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("RITM_DATA_DIR", tempfile.mkdtemp(prefix="ritm_live_"))
from ritm import outage_ua as u  # noqa: E402


def main():
    print("tz:", type(u.KYIV).__name__, u.KYIV)
    for r in u.REGIONS:
        t = time.time()
        raw, meta = u.fetch(r)
        p = u.parse(raw)
        print(f"{r:12} {time.time() - t:4.1f}s groups={len(p['groups'])} days={sorted(p['days'])} "
              f"src={u.fmt_source_time(p)} checked={u.fmt_checked(p)} 304={meta['not_modified']}")
    raw, meta = u.fetch("kyiv-region")
    print("second fetch 304:", meta["not_modified"])
    p = u.parse(raw)
    now = datetime.now()
    today = u.kyiv_now(now).date()
    print("Kyiv now:", u.kyiv_now(now).strftime("%Y-%m-%d %H:%M %Z"))
    print("today GPV3.1:", u.day_text(p, "GPV3.1", today))
    print("tomorrow GPV3.1:", u.day_text(p, "GPV3.1", today + timedelta(days=1)))
    tl = u.timeline(p, "GPV3.1", now)
    fmt = lambda iv: [(a.strftime("%d %H:%M"), b.strftime("%d %H:%M")) for a, b in iv]  # noqa: E731
    print("off:", fmt(tl["off"]))
    print("unknown:", fmt(tl["unknown"]))
    print("status:", u.status(tl, now))
    try:
        print("discover:", u.discover_regions())
    except Exception as e:
        print("discover failed:", e)
    try:
        u.fetch("nope-region")
    except ValueError as e:
        print("404 ->", e)


if __name__ == "__main__":
    main()
