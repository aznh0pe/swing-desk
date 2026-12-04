"""Dec 3, 2026, 7:40 PM (the owner): "it shouldn't be based on how SPY is performing, but how the portfolio is doing
every day and how it's performing each week, month, year and total in aggregate. this monitoring especially for the
daily and weekly view could be helpful early insights because if performance is bad for a whole week with losing
trades, there's clearly something wrong and something needs to be fixed and be optimized ... you shouldn't cap the
number of A+ set ups".

The portfolio's own results by period (performance), the week judged every day against tested weeks in the same
market condition (week_check, week_ranges), a bad week as the weak spot that replaced "the account trails SPY", SPY
as one reference line only, and a guard that nothing the account measures can ever limit A+ setups."""
import datetime as dt
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from engine import calibrate as C
from engine import growth as GR

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _doc():
    # $5,000 on Mon Nov 30; $500 deposited on Thu Dec 3; [date, value, money in/out, invested, positions, SPY]
    rows = [["2026-11-27", 0.0, 0.0, 0.0, 0, 600.0],
            ["2026-11-30", 5000.0, 5000.0, 0.0, 0, 600.0], ["2026-12-01", 5050.0, 0.0, 1000.0, 1, 606.0],
            ["2026-12-02", 5100.0, 0.0, 1000.0, 1, 612.0], ["2026-12-03", 5650.0, 500.0, 1500.0, 2, 606.0],
            ["2026-12-04", 5593.5, 0.0, 1500.0, 2, 600.0], ["2026-12-07", 5650.0, 0.0, 700.0, 1, 610.0]]
    doc = {"id": "account", "since": "2026-11-30", "bench": "SPY", "max_open": 7, "net_flows": 5500.0, "days": rows[1:], "years": {}}
    doc["summary"] = GR.summary(doc)
    return doc


def _t(i, exit_day, entry, exit_, shares=10, parent=None, strategy="Fear-Fade"):
    return {"id": f"t{i}", "parent_id": parent, "status": "closed", "ticker": f"T{i}", "entry_date": "2026-11-30",
            "exit_date": exit_day, "entry_price": entry, "exit_price": exit_, "shares": shares, "strategy_label": strategy}


def test_the_portfolio_is_measured_today_this_week_this_month_and_since_its_start():
    doc = _doc()
    trades = [_t(1, "2026-12-02", 100, 105), _t(2, "2026-12-04", 50, 48, 20),
              _t(3, "2026-12-07", 20, 21, 50, parent="p3"), _t(4, "2026-12-07", 20, 19, 10, parent="p3")]
    perf = GR.performance(doc, trades)
    by = {p["key"]: p for p in perf["periods"]}
    assert perf["asof"] == "2026-12-07" and list(by) == ["day", "week", "month", "year", "total"]
    assert by["day"]["from"] == "2026-12-07" and by["day"]["return"] == pytest.approx(5650 / 5593.5 - 1, abs=1e-5)
    assert by["week"]["from"] == "2026-12-07"                                 # a Monday: this week is today
    # this month: Dec 1-7, the $500 deposit is not profit (time-weighted, and taken out of the dollars)
    assert by["month"]["from"] == "2026-12-01" and by["month"]["pnl"] == pytest.approx(5650 - 5000 - 500, abs=0.01)
    assert by["month"]["return"] == pytest.approx((5050 / 5000) * (5100 / 5050) * (5650 / 5600) * (5593.5 / 5650) * (5650 / 5593.5) - 1, abs=1e-5)
    assert by["total"]["from"] == "2026-11-30" and by["total"]["pnl"] == pytest.approx(150.0, abs=0.01)
    # a position sold in two parts is one trade that won (+$50 - $10), as the dashboard counts it
    assert (by["day"]["closed"], by["day"]["won"]) == (1, 1)
    assert (by["total"]["closed"], by["total"]["won"], by["total"]["win_rate"]) == (3, 2, pytest.approx(0.6667, abs=1e-4))
    line = perf["line"]
    assert line.startswith("Performance (the portfolio's own results, after money moved in or out): today +1.0% (+$56), 1 of 1 closed trade won; ")
    assert "this month" in line and "since Nov 30" in line and "2 of 3 closed trades won (67%)" in line
    assert "this year" not in line                                            # it started before the account: same as the total
    assert "SPY" not in line


def test_the_account_line_leads_with_the_portfolio_and_keeps_spy_as_one_reference_sentence():
    s = _doc()["summary"]
    assert s["line"].startswith("Account: $5,650, ") and "(+$150 after money moved in or out)" in s["line"]
    assert s["line"].endswith(f"For reference only (it changes nothing): the same money held in SPY since Nov 30 would be "
                              f"${s['spy_value']:,.0f} ({GR._pp(s['spy_return'])}).")


RANGES = {"periods": {"2022-now": {
    "bull_calm": {"windows": 700, "ret": {"p05": -0.012, "p10": -0.005, "p25": 0.001, "p50": 0.009}, "neg_share": 0.18,
                  "judged": 400, "win": {"p05": 0.4, "p10": 0.5, "p25": 0.66, "p50": 0.83}},
    "bear_stress": {"windows": 12, "ret": {"p10": -0.05}, "judged": 3, "win": None},
    "all": {"windows": 1200, "ret": {"p05": -0.02, "p10": -0.012, "p25": 0.0, "p50": 0.006}, "neg_share": 0.25,
            "judged": 650, "win": {"p05": 0.33, "p10": 0.43, "p25": 0.6, "p50": 0.8}}}}}


def test_a_week_worse_than_9_in_10_tested_weeks_in_the_same_market_is_called_out_by_strategy():
    doc = _doc()                                  # the last five sessions: Dec 1 to Dec 7, the account at $5,000 before them
    bad = [_t(1, "2026-12-02", 100, 92, 10, strategy="Deep Dip"), _t(2, "2026-12-03", 50, 47, 20, strategy="Deep Dip"),
           _t(3, "2026-12-04", 20, 19, 50, strategy="Fear-Fade"), _t(4, "2026-12-07", 40, 41, 10, strategy="Fear-Fade")]
    w = GR.week_check(doc, bad, "bull_calm", RANGES)
    assert (w["from"], w["to"], w["closed"], w["won"]) == ("2026-12-01", "2026-12-07", 4, 1)
    assert w["realized"] == pytest.approx(-80 - 60 - 50 + 10) and w["return"] == pytest.approx(-180 / 5000, abs=1e-5)
    assert w["worse_than_tested"] and w["tested"]["from"] == "2022-now, bull_calm"
    assert w["by_strategy"][0] == {"strategy": "Deep Dip", "closed": 2, "won": 0, "pnl": -140.0}
    assert "WORSE than 9 in 10 tested weeks in this market: 1 of 4 closed trades won, where 9 in 10 tested weeks had at least 50%" in w["line"]
    assert "the closed trades came to -3.6% of the account" in w["line"] and "(losses: Deep Dip 0 of 2 (-$140)" in w["line"]
    assert w["line"].startswith("Week check (the last 5 sessions, Dec 1 to Dec 7, calm bull market): ")
    fl = GR.flags(None, None, None, None, None, w)
    assert fl == [{"key": "bad_week", "kind": "weak spot", "title": "A week worse than 9 in 10 tested weeks in this market",
                   "measure": "2026-12-01 to 2026-12-07: " + w["measure"]}]
    # the same week in a market where testing had no range of its own is judged against every condition since 2022
    assert GR.week_check(doc, bad, "bear_stress", RANGES)["tested"]["from"] == "2022-now, every market condition"


def test_an_ordinary_week_is_inside_the_range_and_too_few_trades_are_not_judged_on_win_rate():
    doc = _doc()
    good = [_t(1, "2026-12-02", 100, 104), _t(2, "2026-12-03", 50, 51, 20), _t(3, "2026-12-04", 20, 19.9, 50),
            _t(4, "2026-12-07", 40, 41)]
    w = GR.week_check(doc, good, "bull_calm", RANGES)
    assert not w["worse_than_tested"] and "Inside the tested range: 9 in 10 tested weeks in this market won at least 50%" in w["line"]
    assert GR.flags(None, None, None, None, None, w) == []
    # two closed trades that both lost a little: the win rate is not judged under four, the result is (-0.24% > -0.5%)
    few = [_t(1, "2026-12-02", 100, 99.4), _t(2, "2026-12-04", 50, 49.7, 20)]
    w2 = GR.week_check(doc, few, "bull_calm", RANGES)
    assert w2["closed"] == 2 and w2["won"] == 0 and not w2["worse_than_tested"]
    assert GR.week_check(doc, [], "bull_calm", RANGES)["line"].endswith("no trades closed. Inside the tested range: 9 in 10 "
                                                                          "tested weeks in this market won at least 50% of their trades and did better than -0.50%.")
    assert GR.week_check({"days": doc["days"][:4]}, good, "bull_calm", RANGES) == {}      # under a week of history


def test_tested_weeks_are_measured_per_market_condition_from_the_account_replay():
    rows = []
    days = pd.bdate_range("2024-01-01", periods=160)
    for i, d in enumerate(days[:-6]):
        rows.append({"signal_date": d, "ticker": f"T{i % 9}", "score": 80.0, "p": 0.8, "filled": True, "fill": 100.0,
                     "stop": 95.0, "ret": (0.03 if i % 5 else -0.05), "exit_date": days[i + 3]})
    sent = pd.DataFrame(rows)
    cal = pd.Series(["bull_calm" if i < 100 else "bull_stress" for i in range(len(days))], index=days)
    closes = []
    r = GR.placement_replay(sent, 3, 2.0, 30.0, 1.0, cal, closes=closes)
    assert len(closes) == r["trades"] and all(len(c) == 3 for c in closes)
    wr = GR.week_ranges({"2022-now": sent}, {"max_open": 3, "risk_pct": 2.0, "max_position_pct": 30.0}, cal, "2022-01-01")
    per = wr["periods"]["2022-now"]
    assert set(per) == {"bull_calm", "bull_stress", "all"} and per["all"]["windows"] == len(days) - GR.WEEK_SESSIONS + 1
    assert set(per["bull_calm"]["ret"]) == {"p05", "p10", "p25", "p50"} and per["bull_calm"]["ret"]["p10"] <= per["bull_calm"]["ret"]["p50"]
    assert 0 < per["all"]["neg_share"] < 1 and per["all"]["flag_share"] is not None
    assert len(json.dumps(wr)) < 4_000


def test_the_starting_ranges_fire_about_one_tested_week_in_nine_and_the_weekly_run_refreshes_them():
    d = GR.DEFAULT_WEEK_RANGES
    assert set(d["periods"]) == {"2008-2021", "2022-now"} and "Nov 14, 2026" in d["source"]
    for per in d["periods"].values():
        for cond, r in per.items():
            assert r["windows"] >= 100 and 0.08 <= r["flag_share"] <= 0.16, (cond, r["flag_share"])
    assert d["periods"]["2022-now"]["bull_calm"]["ret"]["p10"] == pytest.approx(-0.0046)
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert 'out["growth_check"]["week_ranges"] = GR.week_ranges(' in src            # every Saturday, on the live book
    assert "week = GR.week_check(acct_doc, trades, cond_today," in src and "sizing, week)" in src


def test_the_spy_comparison_triggers_nothing_and_nothing_the_account_measures_limits_a_plus_setups():
    g = (ROOT / "engine" / "growth.py").read_text()
    assert "behind_market" not in g.split("def flags(")[1]
    behind = {"sessions": 60, "since": "2026-11-05", "return": 0.01, "spy_return": 0.09, "ahead": -0.08, "invested": {"avg": 0.3}}
    assert GR.flags(behind, None, None, None) == []                              # 8 points behind SPY: no weak spot
    # the scans never read the account's measures: every A+ setup is its own alert, whatever the account did
    for f in ("scan.py", "portfolio.py", "postprocess.py"):
        s = (ROOT / "engine" / f).read_text()
        assert "from . import growth" not in s and "learning/account" not in s and "week_check" not in s, f
    scan = (ROOT / "engine" / "scan.py").read_text()
    assert "Every A+ setup is still written as its own alert" in scan and "OPTIONAL REMAINING A+ SETUPS" in scan
    rb = (ROOT / "engine" / "runbook.py").read_text()
    assert "The portfolio is judged on its own results (the owner, Dec 3, 2026, 7:40 PM" in rb
    assert "Nothing the account measures ever limits A+ setups" in rb


def test_the_review_prompt_and_the_dashboard_show_the_portfolios_own_results():
    pr = (ROOT / "ops" / "learning_prompt.md").read_text()
    assert "against SPY" not in pr and "behind_market" not in pr
    assert '"Performance:", "Week check:", "Account:" and "Free slots:" lines' in pr
    assert "a bad_week is something wrong, my standing order of Dec 3, 2026" in pr and "every A+ setup is always sent" in pr
    page = (ROOT / "dashboard" / "index.html").read_text()
    assert '[["day", "Today"], ["week", "Week"], ["month", "Month"], ["qtd", "QTD"], ["ytd", "YTD"], ["all", "Historical"]]' in page
    assert "function periodResults()" in page and "S.learning?.account?.summary" in page and "w.worse_than_tested" in page
