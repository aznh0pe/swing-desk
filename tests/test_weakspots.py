"""Dec 2, 2026 (the owner: "if I didn't tell you to update the weak spot that you called out, would you have done it?
... never let it happen again"): a weakness a review finds is tracked until it is studied and acted on, and one left
alone becomes a run problem."""
import datetime as dt
import json
import pathlib

import pytest

from engine import weakspots as W

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = dt.date


def _port(fill=0.58, exp=0.79, placed=24, through=0):
    return {"orders": {"limit_orders": {"placed": placed, "filled": int(placed * fill), "fill_rate": fill,
                                        "missed_price_never_down": placed - int(placed * fill) - through,
                                        "missed_traded_through": through},
                       "expected_fill_rate": exp, "not_seen_in_time": []}}


def test_the_dec_2_weaknesses_are_detected_from_the_reviews_own_numbers():
    picks = {"same_day": {"days": 6, "first_ahead_days": 5, "first": {"n": 12, "wins": 10, "win_rate": 0.833, "avg_ret": 0.026},
                          "below": {"n": 94, "wins": 92, "win_rate": 0.979, "avg_ret": 0.021}},
             "quiet_days": {"n": 9, "wins": 4, "win_rate": 0.444, "avg_ret": 0.008}}
    found = {f["key"]: f for f in W.detect(picks, _port(), {}, {}, {"tested_aplus": 0.78}, "bull_calm", today=D(2026, 12, 2))}
    assert set(found) == {"quiet_day_picks", "limit_fills"}        # ahead on 5 of 6 days: the ranking itself is not one
    assert "4 of 9" in found["quiet_day_picks"]["measure"] and "58% of 24 vs 79% tested" in found["limit_fills"]["measure"]
    worse = dict(picks, same_day={"days": 6, "first_ahead_days": 1, "first": {"n": 12, "wins": 7, "win_rate": 0.58, "avg_ret": 0.001},
                                  "below": {"n": 94, "wins": 80, "win_rate": 0.85, "avg_ret": 0.02}})
    assert "ranking_same_day" in {f["key"] for f in W.detect(worse, _port(0.8), {}, {}, {}, None, today=D(2026, 12, 2))}
    by = {"S1": {"record_n": 12, "record_wins": 6, "expected_win": 0.76}, "S2": {"record_n": 12, "record_wins": 9, "expected_win": 0.76}}
    grades = {"topup": {"n": 9, "wins": 4, "win_rate": 0.444}, "aplus": {"by_condition": {"bull_calm": {"n": 6, "wins": 3, "win_rate": 0.5}}}}
    keys = {f["key"] for f in W.detect({}, _port(0.8, through=1), by, grades, {"tested_topup": 0.7}, "bull_calm", {"S1": "Strategy One"},
                                       D(2026, 12, 2))}
    assert keys == {"execution_misses", "strategy:S1", "topups", "aplus_condition:bull_calm"}


def test_a_weak_spot_left_alone_for_three_reviews_becomes_a_run_problem():
    f = [{"key": "limit_fills", "title": "Limit orders fill less often than tested", "measure": "58% of 24 vs 79% tested"}]
    doc, s = W.update(None, f, D(2026, 12, 3))
    assert s["open"][0]["needs_study"] and s["open"][0]["days_open"] == 1 and not s["escalations"]
    assert "to study today" in s["line"]
    doc, s = W.update(doc, f, D(2026, 12, 3))                      # the backup run on the same day counts once
    assert s["open"][0]["days_open"] == 1
    doc, s = W.update(doc, f, D(2026, 12, 4))
    assert not s["escalations"]
    doc, s = W.update(doc, f, D(2026, 12, 7))
    assert s["open"][0]["days_open"] == 3 and len(s["escalations"]) == 1
    assert "left 3 review days with nothing found or done" in s["escalations"][0]


def test_a_finding_and_an_action_settle_it_until_the_recheck_date_then_it_reopens_if_still_there():
    f = [{"key": "limit_fills", "title": "Limit orders fill less often than tested", "measure": "58% of 24"}]
    doc, _ = W.update(None, f, D(2026, 12, 3))
    with pytest.raises(SystemExit):
        W.act(doc, "limit_fills", "all misses were prices that never came down", "", "monitoring", None, dt.datetime(2026, 12, 3, 15, 30))
    doc = W.act(doc, "limit_fills", "all 10 misses were prices that never came down", "no limit moved; shallower limits queued for research",
                "monitoring", "2027-03-01", dt.datetime(2026, 12, 3, 15, 30))
    it = doc["items"]["limit_fills"]
    assert it["status"] == "monitoring" and it["recheck"] == "2026-12-17"          # never further than 14 days away
    for day in (D(2026, 12, 4), D(2026, 12, 7), D(2026, 12, 8), D(2026, 12, 9)):
        doc, s = W.update(doc, f, day)
        assert not s["escalations"] and not s["open"][0]["needs_study"]              # worked on: quiet until the re-check
    doc, s = W.update(doc, f, D(2026, 12, 17))
    assert doc["items"]["limit_fills"]["status"] == "open" and s["open"][0]["needs_study"]   # still there: look again
    doc = W.act(doc, "limit_fills", "second look", "still nothing to change", "studying", None, dt.datetime(2026, 12, 17, 15, 30))
    doc, s = W.update(doc, f, D(2026, 12, 17))
    assert not s["open"][0]["needs_study"]
    doc, s = W.update(doc, f, D(2026, 12, 18))                     # "studying" is worked on every review day
    assert s["open"][0]["needs_study"]


def test_a_weak_spot_that_clears_three_reviews_in_a_row_is_closed_and_kept():
    f = [{"key": "topups", "title": "Weekly top-ups below their tested win rate", "measure": "4 of 9"}]
    doc, _ = W.update(None, f, D(2026, 12, 3))
    for i, day in enumerate((D(2026, 12, 4), D(2026, 12, 7), D(2026, 12, 8))):
        doc, s = W.update(doc, [], day)
        assert not s["open"]
    assert "topups" not in doc["items"] and doc["closed"][-1]["key"] == "topups" and doc["closed"][-1]["closed"] == "2026-12-08"
    doc, s = W.update(doc, f, D(2026, 12, 9))                      # it comes back: a new weak spot, studied again
    assert s["open"][0]["days_open"] == 1 and s["open"][0]["needs_study"]


def test_the_daily_review_tracks_writes_and_escalates_them_and_the_research_sees_them(tmp_path):
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "found = WSP.detect(picks, port, by, journal_grades, grade_rules, cond_today," in src
    assert 'journal["weak_spot_escalations"] = ws_sum["escalations"]' in src and '(("weakspots", ws_doc),) if ws_doc else ()' in src
    assert 'res["weak_spots"]' in (ROOT / "engine" / "research.py").read_text()
    doc, _ = W.update(None, [{"key": "limit_fills", "title": "t", "measure": "m"}], dt.date.today())
    p = tmp_path / "weakspots.json"
    p.write_text(json.dumps(doc))
    W.main(["act", "--doc", str(p), "--key", "limit_fills", "--finding", "f", "--action", "a", "--status", "monitoring",
            "--out", str(tmp_path / "ws")])
    w = json.loads((tmp_path / "ws" / "writes.json").read_text())[0][0]
    assert w["collection"] == "learning" and w["doc_id"] == "weakspots" and str(w["if_version"]).startswith("VERSION_OF_learning/weakspots")
    assert json.loads(p.read_text())["items"]["limit_fills"]["status"] == "monitoring"     # the next act builds on it


def test_every_line_a_review_used_to_print_and_leave_is_tracked():
    extra = {"overnight_flags": ["opening gaps are larger (0.30 to 0.45)"], "all_weather_lag": [("S1", "Strategy One", ["calm bull markets"])],
             "feature_gaps": ["sector trend up: median 0.00 for winners vs 1.00 for losers"], "last_promotion": "2026-11-18", "close_through": 1}
    keys = {f["key"]: f for f in W.detect({}, {}, {}, {}, {}, None, today=D(2026, 12, 2), extra=extra)}
    assert set(keys) == {"overnight_shift", "all_weather_lag:S1", "winners_vs_losers", "close_orders_unfilled", "research_pipeline"}
    assert "last promotion 2026-11-18, 14 days ago" in keys["research_pipeline"]["measure"]
    assert not W.detect({}, {}, {}, {}, {}, None, today=D(2026, 11, 25), extra={"last_promotion": "2026-11-18"})
