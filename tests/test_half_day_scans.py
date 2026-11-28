"""Half days: the early pre-close scan is a one-off scheduled task per half day, so a half day can be forgotten.

Nov 28, 2026: only Dec 24, 2026 was scheduled; the next one (Nov 26, 2027) had nothing, and nothing would have said
so. Now the calendar lists the half days that are scheduled, the list is tied to ops/schedule.json, and the
post-close scan says 45 days ahead when a half day has no early scan.
"""
import datetime as dt
import json
import pathlib

from engine import calendar as cal

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_every_listed_half_day_is_a_real_half_day_with_a_scheduled_task():
    tasks = json.loads((ROOT / "ops" / "schedule.json").read_text())["tasks"]
    for d in cal.HALF_DAY_SCANS:
        assert d in cal.EARLY_CLOSES, d
        t = tasks.get(f"halfday_{d}")
        assert t and t["id"].startswith("trig_") and "9:20 AM" in t["when"], d
    listed = {k.split("_", 1)[1] for k in tasks if k.startswith("halfday_")}
    assert listed == set(cal.HALF_DAY_SCANS)          # a spent task is taken off both lists


def test_the_next_two_half_days_in_the_calendar_are_scheduled_as_of_the_last_update():
    upcoming = sorted(d for d in cal.EARLY_CLOSES if d >= "2026-11-28")[:2]
    assert upcoming == ["2026-12-24", "2027-11-26"] and set(upcoming) <= cal.HALF_DAY_SCANS


def test_a_missing_half_day_is_named_45_days_ahead_and_not_before():
    assert cal.next_unscheduled_half_day(dt.date(2026, 11, 30)) is None           # Dec 24 is scheduled
    assert cal.next_unscheduled_half_day(dt.date(2027, 11, 1)) is None            # Nov 26, 2027 is scheduled
    assert cal.next_unscheduled_half_day(dt.date(2028, 5, 1)) is None             # Jul 3, 2028 is more than 45 days off
    assert cal.next_unscheduled_half_day(dt.date(2028, 5, 19)) == dt.date(2028, 7, 3)
    assert cal.next_unscheduled_half_day(dt.date(2028, 7, 3)) == dt.date(2028, 7, 3)
    assert cal.next_unscheduled_half_day(dt.date(2028, 7, 4)) is None             # the day has passed


def test_the_post_close_scan_says_it_once_a_day():
    src = (ROOT / "engine" / "scan.py").read_text()
    i = src.index("hd = cal.next_unscheduled_half_day(now.date())")
    assert 'if mode == "postclose":' in src[i - 160:i]
    assert "Tell Claude in the Swing Desk chat so it gets scheduled." in src[i:i + 500]
