"""Dec 18, 2026 (owner): the Strategy lab shows how many strategies are live for A+ setups and for top-ups, how many
ideas are being tested, near passing or rejected, the same for the last 7 days, and A+ coverage by market condition.
Made-up strategies, ideas and numbers only."""
import datetime as dt
import json
import pathlib
import sys

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from engine import coverage as CV  # noqa: E402


def _rows(spec):
    out = []
    for strat, cond, n, wins in spec:
        for k in range(n):
            out.append({"ticker": f"T{len(out)}", "signal_date": pd.Timestamp("2023-01-02") + pd.Timedelta(days=len(out) // 3),
                        "filled": True, "ret": 0.01 if k < wins else -0.02, "strategy": strat, "condition": cond})
    return pd.DataFrame(out, columns=["ticker", "signal_date", "filled", "ret", "strategy", "condition"])


def _P():
    return {"strategies": {"R_A": {"enabled": True}, "R_B": {"enabled": True}, "R_C": {"enabled": True}, "R_OFF": {"enabled": False},
                           "R_PAUSED": {"enabled": True, "paused": {"at": "2026-12-16T15:00:00-08:00"}}},
            "custom": {}, "conditions": {"gates": {"R_B": {"bear_calm": "lost there"}}},
            "grading": {"topup_excluded": {"R_C": "weak"}}}


def test_who_sends_what_and_where(monkeypatch):
    from engine import strategies as S
    monkeypatch.setattr(S, "meta", lambda n, P=None: {"label": n.lower()})
    ap = _rows([("R_A", "bull_calm", 30, 25), ("R_A", "bear_calm", 6, 5), ("R_B", "bear_calm", 12, 10), ("R_C", "bear_stress", 4, 3)])
    tu = _rows([("R_B", "bull_calm", 15, 11), ("R_C", "bull_calm", 20, 14)])
    cov = CV.summarize(ap, tu, _P(), {"bull_calm": 700, "bull_stress": 200, "bear_calm": 150, "bear_stress": 130},
                       pd.Timestamp("2026-12-18 15:20", tz="America/Los_Angeles"))
    assert cov["active"] == 3                                      # off and paused strategies are not live
    assert cov["sends_aplus"] == 2 and cov["sends_topups"] == 1     # R_C's top-ups are excluded; it sent 4 A+ (< 10)
    assert cov["aplus_and_topups"] == 1 and cov["neither"] == 1
    a = cov["by_strategy"]["R_A"]
    assert a["aplus"] == 36 and a["aplus_win"] == round(30 / 36, 4) and a["aplus_by_condition"] == {"bull_calm": 30, "bear_calm": 6}
    bc = cov["by_condition"]
    assert bc["bull_calm"]["aplus_strategies"] == 1
    assert bc["bear_calm"]["strategies"] == ["R_A"]                 # R_B has 12 A+ there but is paused in quiet bears
    assert bc["bear_stress"]["aplus_strategies"] == 0               # 4 A+ setups are under the 5 needed
    assert bc["bull_calm"]["share_of_sessions"] == round(700 / 1180, 3)
    assert bc["bull_calm"]["sessions_with_aplus"] == ap[ap.condition == "bull_calm"].signal_date.nunique()
    cov = CV.with_history(cov, {"history": [{"date": "2026-12-17", "active": 2}, {"date": "2026-12-18", "active": 9}]}, "2026-12-18")
    assert [h["date"] for h in cov["history"]] == ["2026-12-17", "2026-12-18"] and cov["history"][-1]["active"] == 3
    json.dumps(cov)                                                 # saved as JSON


pw = pytest.importorskip("playwright.sync_api")


def test_the_strategy_lab_shows_the_counts_now_and_for_the_last_7_days():
    from test_dashboard_runs import MOCK, fixture
    fx = fixture()
    now = "2026-12-18T13:30:00-08:00"
    cov = {"at": "2026-12-18T15:20:00-08:00", "active": 3, "sends_aplus": 2, "sends_topups": 2, "aplus_and_topups": 1, "neither": 0,
           "rule": "made-up rule",
           "by_strategy": {"R_A": {"label": "Alpha dip", "aplus": 40, "aplus_win": 0.85, "topups": 0, "topup_win": None, "aplus_by_condition": {"bull_calm": 40}},
                           "R_B": {"label": "Beta gap", "aplus": 12, "aplus_win": 0.8, "topups": 30, "topup_win": 0.7, "aplus_by_condition": {"bear_stress": 12}}},
           "by_condition": {"bull_calm": {"sessions": 700, "share_of_sessions": 0.6, "aplus_strategies": 5, "strategies": [], "sessions_with_aplus": 500, "share_with_aplus": 0.714, "aplus_setups": 900, "aplus_win": 0.84},
                            "bull_stress": {"sessions": 200, "share_of_sessions": 0.17, "aplus_strategies": 4, "strategies": [], "sessions_with_aplus": 90, "share_with_aplus": 0.45, "aplus_setups": 300, "aplus_win": 0.86},
                            "bear_calm": {"sessions": 150, "share_of_sessions": 0.12, "aplus_strategies": 1, "strategies": ["R_C"], "sessions_with_aplus": 20, "share_with_aplus": 0.133, "aplus_setups": 200, "aplus_win": 0.85},
                            "bear_stress": {"sessions": 130, "share_of_sessions": 0.11, "aplus_strategies": 6, "strategies": [], "sessions_with_aplus": 100, "share_with_aplus": 0.77, "aplus_setups": 400, "aplus_win": 0.8}}}
    fx["strategy/params"] = {"params": {"grading": {"aplus_score": 50, "aplus_pwin": 0.76}, "coverage": cov,
                                        "custom": {"R_C": {"label": "Gamma month-end"}},
                                        "strategies": {"R_A": {"enabled": True}, "R_B": {"enabled": True},
                                                       "R_C": {"enabled": True, "promoted": {"at": "2026-12-16T15:24:00-08:00"}},
                                                       "R_D": {"enabled": True, "paused": {"at": "2026-12-17T15:00:00-08:00"}},
                                                       "R_OLD": {"enabled": True, "promoted": {"at": "2026-11-20T15:00:00-08:00"}}}}}
    fx["research"] = [{"id": "R_C", "label": "Gamma month-end", "created_at": "2026-12-15T22:00:00-08:00"},
                      {"id": "R_N1", "label": "Near one", "created_at": "2026-12-16T22:00:00-08:00"},
                      {"id": "R_N2", "label": "Watch one", "created_at": "2026-12-01T22:00:00-08:00"},
                      {"id": "R_X1", "label": "Rejected now", "created_at": "2026-12-17T22:00:00-08:00"},
                      {"id": "R_X2", "label": "Rejected long ago", "created_at": "2026-11-01T22:00:00-08:00"},
                      {"id": "R_Q", "label": "Queued", "created_at": "2026-12-18T09:00:00-08:00"}]
    fx["research_results"] = [{"id": "x1", "idea_id": "R_C", "verdict": "candidate", "tested_at": "2026-12-16T15:10:00-08:00", "summary": "s"},
                              {"id": "x2", "idea_id": "R_N1", "verdict": "candidate", "tested_at": "2026-12-17T15:10:00-08:00", "summary": "s"},
                              {"id": "x3", "idea_id": "R_N2", "verdict": "watch", "tested_at": "2026-12-02T15:10:00-08:00", "summary": "s"},
                              {"id": "x4", "idea_id": "R_X1", "verdict": "rejected", "tested_at": "2026-12-18T09:10:00-08:00", "summary": "s"},
                              {"id": "x5", "idea_id": "R_X2", "verdict": "redundant", "tested_at": "2026-11-02T15:10:00-08:00", "summary": "s"}]
    fx["scans"][0]["market"] = {"condition": "bear_calm"}
    html = "<!doctype html><html><head><meta charset='utf-8'></head><body>" + (ROOT / "dashboard" / "index.html").read_text()
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"chromium unavailable: {e}")
        page = b.new_context(viewport={"width": 1180, "height": 900}, timezone_id="America/Los_Angeles").new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.add_init_script(f"window.__DATA = {json.dumps(fx)};" + MOCK)
        page.clock.set_fixed_time(dt.datetime.fromisoformat(now))
        page.route("http://dash.test/", lambda r: r.fulfill(status=200, content_type="text/html", body=html))
        page.goto("http://dash.test/")
        page.wait_for_timeout(700)
        page.click("#tab-lab")
        page.wait_for_timeout(300)
        txt = page.evaluate("() => document.querySelector('#coverage').innerText")
        b.close()
    assert not errs, errs
    flat = " ".join(txt.split()).lower()   # the numbers' labels are upper-cased by the page's style
    assert "active strategies 4 trading live = the next boxes added up" in flat                        # R_D is paused
    assert "a+ only 1" in flat and "a+ and top-ups 1" in flat and "top-ups only 1" in flat and "not counted yet 1 promoted after the last replay" in flat
    assert "being tested 1" in flat and "near passing 2 1 candidate, 1 on watch" in flat
    assert "rejected 2 1 of them repeat a live strategy" in flat
    assert "became active 1 4 active 7 days ago → 4 now" in flat              # +1 promoted, -1 paused
    assert "switched off 1" in flat and "new ideas 4" in flat and "ideas tested 3 1 now live" in flat
    assert "gamma month-end" in flat and "became active:" in flat
    assert "quiet bear market · today" in flat and "thin a+ coverage: quiet bear market (1 strategy: gamma month-end)" in flat
