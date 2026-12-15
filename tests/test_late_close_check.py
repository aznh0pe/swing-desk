"""The late pre-close check (12:47 PM PT), added Dec 4, 2026.

On Thu Dec 3 the 12:25 PM pre-close scan sent no buy-near-the-close setups, and 25 A+ setups qualified only on the
closing bar (the post-close scan's close_drift: late_aplus 25, sent 0), so none reached the owner in time. A second
check 20 minutes later sends only what is new since the 12:25 PM scan: setups an earlier run today did not send and
position alerts with no alert today, in an email that says so; its news check reads only the new setups, against
the clock; the evening summary counts it as its own run from Mon Dec 7.
"""
import datetime as dt
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import attention as A  # noqa: E402
from engine import calendar as cal  # noqa: E402
from engine import scan as S  # noqa: E402


def _entry(tk, sent_earlier=False, rank=None):
    e = {"id": f"e_2026-12-07_{tk}_R_FEAR_FADE_LEADER", "type": "entry", "status": "new", "ticker": tk, "score": 80.0,
         "grade": "A+", "sector_key": tk, "rank": rank, "news_check": "pending", "valid_for": "2026-12-07", "entry": 100.0,
         "stop": 90.0, "target": 104.0, "shares": 1, "total_cost": 100.0, "risk_usd": 10.0, "entry_kind": "close",
         "strategy_label": "Leader as Fear Fades", "win_pct": 78.1, "hold_max_days": 8, "also_qualified": True}
    if sent_earlier:
        e["sent_earlier"] = True
    return e


def _scan(**kw):
    return {"id": "20261207-1248-preclose", "mode": "preclose", "late_check": True, "late_new_signals": [], "week_min": 5,
            "market": {"label": "Bull", "spy": 700.0, "spy_vs_200d_pct": 1.0, "spy_5d_pct": 2.0, "breadth_above_50d_pct": 60,
                       "vix": 18.4},
            "funds": {"capital": 5000.0, "cash": 1000.0, "open_count": 7, "max_open": 7, "open_cost": 4000.0},
            "data": {"status": "ok", "notes": []}, "counts": {"aplus": 0, "topups": 0, "open_positions": 7},
            "news_names": {}, "session_day": "2026-12-07", **kw}


P = {"risk": {"max_open": 7}, "grading": {}, "strategies": {}}
NOW = dt.datetime(2026, 12, 7, 12, 48, tzinfo=cal.PT)


def test_the_headline_says_only_what_is_new_since_the_1225_scan():
    assert S.headline(_scan()) == "Late check: nothing new since the 12:25 PM scan"
    sc = _scan(counts={"aplus": 3, "topups": 0}, late_new_signals=["SONY:STOP_HIT"])
    assert S.headline(sc) == "Late check: 3 new A+ setups to buy near the close, 1 new position alert"
    assert S.email_headline(_scan()).endswith("· market Bull")


def test_the_news_check_reads_only_the_new_setups():
    sc = _scan(positions=[{"ticker": "GPN", "trade_id": "t1"}], premarket_checks=[{"ticker": "XLE", "placed": True}])
    entries = [_entry("OLD", sent_earlier=True), _entry("NEW1"), _entry("NEW2")]
    plan = S.news_plan(sc, entries)
    assert [i["ticker"] for i in plan["items"]] == ["NEW1", "NEW2"] and plan.get("late_check")
    assert all("new since the 12:25 PM scan" in i["why"] for i in plan["items"])
    # the 12:25 PM scan itself still reads the positions first
    full = S.news_plan({**sc, "late_check": False}, entries)
    assert full["items"][0]["ticker"] == "GPN"


def test_the_email_holds_only_the_new_setups_and_says_the_earlier_ones_stand():
    entries = [_entry("OLD", sent_earlier=True), _entry("NEW1")]
    text = S.make_digest(_scan(counts={"aplus": 1, "topups": 0}), entries, [], [], [], 30, P, NOW, 0)
    assert text.startswith("SWING DESK | LATE PRE-CLOSE CHECK |")
    assert S.LATE_NOTE in text and "=== NEW SINCE THE 12:25 PM SCAN: SETUPS FOR" in text
    assert "NEW1" in text and "OLD:" not in text and "- OLD " not in text
    assert "1 setup from the 12:25 PM email still qualifies: place it as that email says." in text
    # a position whose exit was already alerted at 12:25 is not repeated; a new one is
    pos = [{"ticker": "SONY", "trade_id": "t9", "asof": "2026-12-07", "last": 26.3, "unrealized": -40.0, "unrealized_pct": -5.7,
            "days_held": 5, "max_hold": 5, "cost": 699.25, "size_pct": 13.3, "entry": 27.97, "stop": 26.2, "target": 28.59,
            "signals": [{"code": "TIME_STOP", "action": "SELL AT CLOSE", "urgency": "today", "text": "Time stop.", "level": "alert"}]}]
    quiet = S.make_digest(_scan(), [], pos, [], [], 30, P, NOW, 0)
    assert "Nothing new since the 12:25 PM pre-close scan" in quiet and "SONY" not in quiet
    loud = S.make_digest(_scan(late_new_signals=["SONY:TIME_STOP"]), [], pos, [], [], 30, P, NOW, 0)
    assert "SONY: SELL AT CLOSE" in loud and "Nothing new since" not in loud


def test_the_summary_counts_the_late_check_as_its_own_run_from_monday():
    mon_eve = dt.datetime(2026, 12, 7, 18, 13, tzinfo=cal.PT)
    scans = [{"mode": "preclose", "started_at": "2026-12-07T12:26:00-08:00", "status": "ok"}]
    r = {x["key"]: x for x in A.run_states(scans, [], mon_eve.date(), mon_eve)}
    assert r["preclose"]["state"] == "ok" and r["preclose_late"]["state"] == "missed"
    assert r["preclose_late"]["text"] == "it did not run"
    scans.append({"mode": "preclose", "late_check": True, "started_at": "2026-12-07T12:48:00-08:00", "status": "ok"})
    r = {x["key"]: x for x in A.run_states(scans, [], mon_eve.date(), mon_eve)}
    assert r["preclose_late"]["state"] == "ok" and r["preclose"]["text"] == "ran 12:26 PM"
    # a late check alone does not pass for the 12:25 PM scan: it covers it (Dec 14, 2026: it sends everything no
    # earlier run sent today, so the scan's backup check was removed), which is neither "ran" nor a missed run
    r = {x["key"]: x for x in A.run_states(scans[1:], [], mon_eve.date(), mon_eve)}
    assert r["preclose"]["state"] == "covered" and r["preclose"]["text"] == "did not run; the late check at 12:48 PM sent its alerts"
    # before Mon Dec 7 it is not expected
    fri = dt.datetime(2026, 12, 4, 18, 13, tzinfo=cal.PT)
    assert "preclose_late" not in {x["key"] for x in A.run_states([], [], fri.date(), fri)}


def test_on_a_half_day_the_late_check_has_nothing_to_do(tmp_path):
    half = next(d for d in sorted(cal.EARLY_CLOSES) if d >= "2026-12-01")
    d = dt.date.fromisoformat(half)
    res = S.run("preclose", str(tmp_path / "nodata"), None, str(tmp_path / "out"), now=dt.datetime(d.year, d.month, d.day, 12, 48, tzinfo=cal.PT),
                late=True)
    assert res["status"] == "closed" and res["writes"] == 1 and "already closed at 10:00 AM PT" in res["headline"]
    assert (tmp_path / "out" / "headline.txt").read_text().startswith("Late check: the market already closed")
