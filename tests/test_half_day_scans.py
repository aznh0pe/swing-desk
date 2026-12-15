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


def test_a_half_day_needs_both_dated_runs_and_the_late_check_names_the_920_scan(tmp_path):
    """Dec 14, 2026 (owner): a half day gets its late check too (9:47 AM PT), scheduled in advance and tracked like the
    early scan; the post-close scan warns 45 days ahead when either is missing."""
    import json
    assert cal.HALF_DAY_LATE_CHECKS == cal.HALF_DAY_SCANS
    sched = json.loads((ROOT / "ops" / "schedule.json").read_text())["tasks"]
    for d in sorted(cal.HALF_DAY_LATE_CHECKS):
        assert sched[f"halfday_{d}"]["id"].startswith("trig_") and sched[f"late_halfday_{d}"]["id"].startswith("trig_"), d
    keep = set(cal.HALF_DAY_LATE_CHECKS)
    try:
        cal.HALF_DAY_LATE_CHECKS.discard("2026-12-24")
        assert cal.next_unscheduled_half_day(dt.date(2026, 11, 30)) == dt.date(2026, 12, 24)
    finally:
        cal.HALF_DAY_LATE_CHECKS.update(keep)
    assert cal.first_scan_label("2026-12-24") == "9:20 AM" and cal.first_scan_label("2026-12-15") == "12:25 PM"
    from engine import scan as S
    assert S.headline({"late_check": True, "session_day": "2026-12-24", "counts": {}}) == "Late check: nothing new since the 9:20 AM scan"
    assert S.headline({"late_check": True, "session_day": "2026-12-15", "counts": {}}) == "Late check: nothing new since the 12:25 PM scan"
    gen = (ROOT / "ops" / "generated" / "preclose_late_halfday.md").read_text()
    assert "--late" in gen and "9:40 AM" in gen and "at 9:53 AM PT stop checking" in gen and "12:" not in gen and "1:00 PM" not in gen
    task = (ROOT / "ops" / "halfday_late_task.md").read_text()
    assert "/tmp/sd-prompt/ops/generated/preclose_late_halfday.md" in task and "emailed to me" in task
