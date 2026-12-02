"""Dec 1, 2026 (the owner: "if you don't look at all this information and data, how can you get better?"): the daily
research reads the desk's own results for every strategy and every recent calibration, and every change to the
strategy parameters is logged for good."""
import datetime as dt
import json
import pathlib

from engine import archive as AR
from engine import memory as MEM
from engine import writes as W

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOW = dt.datetime(2026, 12, 8, 15, 20)


def _doc(d, coll, did, version=1, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": version}))


def test_the_track_record_gives_every_strategys_real_results(tmp_path):
    _doc(tmp_path, "learning", "stats", summary={
        "FAIR_VALUE": {"all_n": 30, "all_wins": 29, "recent_n": 12, "recent_wins": 11, "live_n": 4, "live_wins": 4,
                       "all_avg_ret": 0.031, "first_month": "2026-11",
                       "by_condition": {"bear_stress": {"n": 20, "wins": 20, "win_rate": 1.0}, "bull_calm": {"n": 6, "wins": 4, "win_rate": 0.67}}},
        "R_X": {"all_n": 3, "all_wins": 1, "recent_n": 3, "recent_wins": 1, "live_n": 0, "live_wins": 0, "all_avg_ret": -0.01,
                "first_month": "2026-12", "by_condition": {}}})
    lines = MEM.track_record(tmp_path)
    assert lines[0].startswith("FAIR_VALUE: graded 29/30 (97%) since 2026-11, last 3 months 11/12 (92%), your trades 4/4 (100%)")
    assert "best in bear_stress 20/20 (100%), weakest in bull_calm 4/6 (67%)" in lines[0] and lines[1].startswith("R_X: graded 1/3")


def test_every_parameter_save_is_logged_once_and_read_back_by_the_research(tmp_path):
    params = {"updated_at": "2026-12-05T10:40:00-08:00", "changelog_entry": ["Leader 7-Day Pullback target +1 ATR."]}
    doc, ver = MEM.log_update(tmp_path, params, NOW)
    assert doc["id"] == "changes_2026" and ver is None and AR.rows(doc)[0]["lines"] == ["Leader 7-Day Pullback target +1 ATR."]
    _doc(tmp_path, "learning", "changes_2026", 3, **{k: v for k, v in doc.items() if k != "id"})
    assert MEM.log_update(tmp_path, params, NOW) is None                                       # the same save: once
    doc2, ver2 = MEM.log_update(tmp_path, {"updated_at": "2026-12-08T15:16:00-08:00", "changelog_entry": ["RSI(2) offset +0.07 -> +0.05."]}, NOW)
    assert ver2 == 3 and [r["id"] for r in AR.rows(doc2)] == ["2026-12-05T10:40:00-08:00", "2026-12-08T15:16:00-08:00"]
    _doc(tmp_path, "learning", "changes_2026", 4, **{k: v for k, v in doc2.items() if k != "id"})
    assert MEM.calibration_log(tmp_path, NOW) == ["2026-12-08: RSI(2) offset +0.07 -> +0.05.",
                                                   "2026-12-05: Leader 7-Day Pullback target +1 ATR."]
    assert MEM.calibration_log(tmp_path, NOW + dt.timedelta(days=61)) == []                     # the brief: 60 days


def test_the_daily_review_and_the_research_use_them():
    cal = (ROOT / "engine" / "calibrate.py").read_text()
    assert "upd = MEM.log_update(state_dir, state.get(\"params_doc\"), now)" in cal
    res = (ROOT / "engine" / "research.py").read_text()
    assert 'res["track_record"]' in res and 'res["calibration_log"]' in res
