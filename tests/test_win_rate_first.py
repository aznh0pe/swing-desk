"""Dec 3, 2026 (the owner, 2:45 PM: "the A+ and A top-up swing strategies should optimize in driving high win rates
along with high profits, but the win rate being the higher priority ... make sure all your learnings, documentation,
testing, data, performance results, journal, research, what worked, what didn't work, improvements, and everything
related to the project are properly and permanently stored and making sure nothing is memory/storage capped").

Win rate first: the top-up rule was chosen for the most weekly coverage inside an 8-point win band; now the coverage
is a target, and among the rules that keep it the one that wins most often is chosen. The adoption check no longer
refuses a setup that wins as often for reaching the weekly minimum in fewer weeks while it still keeps the pace. The
order of a day's A+ setups and the price of fewer top-ups are measured on both periods every Saturday.
Permanent: every week's parameters and a digest of every week's backtest report reach the vault, the report whole
once a month; review days are counted into their year; a research result's by-year table is never cut."""
import datetime as dt
import json
import pathlib

import numpy as np
import pandas as pd

from engine import archive as AR
from engine import backup as BK
from engine import calendar as cal
from engine import calibrate as C
from engine import capacity as CP
from engine import docs as DOCS
from engine import growth as GR

ROOT = pathlib.Path(__file__).resolve().parents[1]


# ----------------------------------------------------------------------------- the top-up rule
def _choose(monkeypatch, special, default=(0.60, 0.50)):
    """_choose_topup_rule with every rule's replay replaced: {(floor, win bar): (win rate, weekly coverage)}."""
    def sim(s, sc, pw, floor, tpw, min_week, *a, **k):
        win, cover = special.get((floor, tpw), default)
        n = 100
        return (floor, tpw, win), pd.Series([5.0] * int(round(cover * n)) + [0.0] * (n - int(round(cover * n))))

    def stats(pk):
        return {"trades": 400, "win_rate": pk[2], "avg_ret": 0.008, "profit_factor": 1.5}
    monkeypatch.setattr(C, "simulate_topups", sim)
    monkeypatch.setattr(C, "_trade_stats", stats)
    r = C._choose_topup_rule(pd.DataFrame({"x": [1]}), 50, 0.76, 5)
    return (r[2], r[3], r[0], round(r[1], 2))


def test_among_rules_that_keep_the_week_on_pace_the_one_that_wins_most_often_is_chosen(monkeypatch):
    # until Dec 3 the 69% rule was chosen for its 97% of weeks; both keep the pace, so the 73% rule is the one
    assert _choose(monkeypatch, {(40, 0.5): (0.69, 0.97), (46, 0.62): (0.73, 0.91)}) == (46, 0.62, 0.73, 0.91)
    # half a point is not a difference 500 top-ups can show: a tie goes to the coverage
    assert _choose(monkeypatch, {(40, 0.5): (0.728, 0.97), (46, 0.62): (0.73, 0.91)}) == (40, 0.5, 0.728, 0.97)
    # a rule under the pace never wins on its win rate alone (Nov 14: 76% at 39% of weeks against 69% at 88%)
    assert _choose(monkeypatch, {(40, 0.5): (0.69, 0.88), (46, 0.62): (0.76, 0.39)}) == (40, 0.5, 0.69, 0.88)
    # and one that keeps the pace is taken over one that covers more weeks but wins clearly less
    assert _choose(monkeypatch, {(40, 0.5): (0.70, 0.99), (44, 0.58): (0.74, 0.90), (46, 0.62): (0.76, 0.60)}) == (44, 0.58, 0.74, 0.9)
    assert C.TOPUP_WIN_TIE <= 0.005 and C.TOPUP_COVER_TARGET == 0.90 and C.TOPUP_WIN_FLOOR >= 0.68


def test_the_adoption_check_accepts_fewer_weeks_only_while_the_pace_is_kept():
    live = {"aplus": {"win_rate": 0.78}, "sent": {"win_rate": 0.75}, "sent_late": {"win_rate": 0.75}, "weeks_at_min": 0.97,
            "account": {"cagr": 0.30, "max_dd": -0.08}}
    new = json.loads(json.dumps(live))
    new.update(weeks_at_min=0.91, aplus={"win_rate": 0.80})
    ok, checks = C.adoption_gate(live, new)
    wk = next(c for c in checks if c["key"] == "weeks")
    assert ok and wk["ok"] and "90%" in wk["note"]
    new["weeks_at_min"] = 0.88                                                   # under the pace: refused as before
    ok, checks = C.adoption_gate(live, new)
    assert not ok and not next(c for c in checks if c["key"] == "weeks")["ok"]
    new.update(weeks_at_min=0.91, aplus={"win_rate": 0.77})                      # win rate first: a lower A+ win rate still refuses it
    assert not C.adoption_gate(live, new)[0]


# ----------------------------------------------------------------------------- measured every Saturday
def _sig(day, i, score, p, ret, filled=True, hold=3):
    d = pd.Timestamp(day)
    return {"signal_date": d, "ticker": f"T{i}", "score": score, "p": p, "filled": filled, "ret": ret if filled else np.nan,
            "fill": 100.0, "stop": 90.0, "exit_date": d + pd.Timedelta(days=hold), "strategy": "S", "entry_close": False,
            "spy_above200": 1.0, "vix_ratio": 0.9, "spy_ret5": 0.01}


def _book():
    rows = []
    for start in ("2015-01-05", "2024-01-01"):
        for w, d in enumerate(pd.bdate_range(start, periods=200)):
            if w % 10 == 0:     # a crowded A+ day: the best-scored setups lose, the highest win odds win
                rows += [_sig(d, 0, 95, 0.77, -0.03), _sig(d, 1, 90, 0.78, -0.03), _sig(d, 2, 60, 0.86, 0.03), _sig(d, 3, 55, 0.85, 0.03)]
            else:               # a quiet day: one top-up candidate, winning two days in three
                rows.append(_sig(d, 9, 45, 0.66, 0.02 if w % 3 else -0.02))
    return pd.DataFrame(rows)


def test_the_order_and_the_top_ups_are_measured_on_both_periods_every_week():
    tr = _book()
    G = {"aplus_score": 50, "aplus_pwin": 0.76, "topup_ok": True, "topup_floor": 42, "topup_pwin": 0.5}
    acct = {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0}
    ev = C.weekly_evidence(tr, "2022-01-01", G, 5, acct)
    pc = ev["priority_check"]
    assert set(pc["periods"]) == {"2008-2021", "2022-now"} and "updated" in pc and ev["evidence_at"]
    p = pc["periods"]["2022-now"]
    assert [r["order"] for r in p["order"]] == ["score", "win odds", "random"] and p["order"][2]["draws"] == C.PRIORITY_DRAWS
    score, odds = p["order"][0], p["order"][1]
    assert odds["win_rate"] > score["win_rate"] + 0.01 and odds["cagr"] > score["cagr"]     # this book was built that way
    assert pc["verdicts"]["order"]["order"] == "win odds"                        # in both periods, so the verdict says so
    assert any(s.startswith("Win rate first, the order of a day's A+ setups") and "Tell Claude in the Swing Desk chat" in s for s in pc["reading"])
    assert p["topups"]["n"] > 0 and p["aplus"]["win"] == 0.5 and 0.6 < p["topups"]["win"] < 0.7
    assert p["days"]["also_aplus_days"] == 0 and p["days"]["topup_days"] > 100   # top-ups go out on the quiet days
    floors = [r["floor"] for r in p["stricter_topups"]]
    assert floors == [42.0, 65.0, 85.0, None] and p["stricter_topups"][-1]["topups"] == 0
    assert any(s.startswith("Weekly top-ups (2008-2021 / 2022-now): they won") for s in pc["reading"])
    assert len(json.dumps(pc)) < 6_000                                           # strategy/params has room for it
    brief = C.priority_brief(pc)
    assert brief.startswith("Win rate first: the desk's lowest win rate is on quiet days") and "win rate before profit" in brief
    assert C.priority_brief(None) is None and C.priority_brief({"periods": {}}) is None


def test_the_order_changes_only_when_another_one_wins_more_often_in_both_periods():
    def chk(a, b):
        row = lambda w, g: [{"order": "score", "win_rate": 0.75, "cagr": 0.30}, {"order": "win odds", "win_rate": w, "cagr": g},
                            {"order": "random", "win_rate": 0.74, "cagr": 0.25}]
        return {"periods": {"2008-2021": {"order": row(*a)}, "2022-now": {"order": row(*b)}}}
    assert C.order_verdict(chk((0.77, 0.31), (0.77, 0.30)))["order"] == "win odds"
    assert C.order_verdict(chk((0.77, 0.31), (0.755, 0.33)))["order"] == "score"      # half a point in one period is noise
    assert C.order_verdict(chk((0.77, 0.31), (0.77, 0.28)))["order"] == "score"       # wins more often but grows slower: stays
    assert C.order_verdict(chk((0.77, 0.31), (0.77, 0.30)))["beats_chance_unseen"] is True
    assert C.order_verdict({"periods": {"2022-now": {"order": []}}})["order"] == "score"
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert 'if now_order == "win odds" and was_order != "win odds":' in src       # said once, the week it turns
    assert 'log("win rate first: " + line)' in src
    res = (ROOT / "engine" / "research.py").read_text()
    assert 'res["account_room"]["win_rate_first"] = wf' in res                   # the daily research is aimed at it
    assert '.to_dict("records")[-20:]' not in res                                # a result's by-year table is never cut


# ----------------------------------------------------------------------------- permanent, nothing capped
def _doc(d, coll, did, version=1, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": version}))


def _report():
    strat = {f"S{i}": {"enabled": True, "path": "pooled", "status_reason": "live " * 100, "yearly": [{"year": y, "win": 0.7} for y in range(2008, 2027)],
                       "model_validation": {"auc": 0.6}, "train": {"trades": 500, "win_rate": 0.72, "avg_ret": 0.008, "profit_factor": 1.5, "days": 300},
                       "test_oos": {"trades": 200, "win_rate": 0.74, "avg_ret": 0.01, "profit_factor": 1.7, "days": 120},
                       "all": {"trades": 700, "win_rate": 0.73, "avg_ret": 0.009, "profit_factor": 1.6}} for i in range(60)}
    return {"generated": "2026-12-05T19:20:00+00:00", "strategies": strat, "equity_curve": [[i, 1.0 + i / 1000] for i in range(900)],
            "adoption": {"adopted": False, "checks": [{"key": "aplus_win", "live": 0.79, "new": 0.78, "ok": False}]},
            "changes": ["kept the live setup"], "grading": {"aplus_score": 50, "aplus_pwin": 0.76, "growth_check": {"big": "x" * 9000}},
            "conditions": {"gates": {}, "table": {"big": "y" * 9000}}}


def test_every_weeks_report_digest_and_once_a_month_the_whole_report_go_to_the_vault(tmp_path):
    st, hk = tmp_path / "st", tmp_path / "hk"
    _doc(st, "learning", "lessons", items=[])
    _doc(st, "strategy", "params", params={"grading": {"evidence_at": "2026-12-05T19:30:00+00:00"}})
    _doc(st, "strategy", "backtest", **_report())
    _doc(hk / "vault", "meta", "vault", 3, name="Swing Desk Vault 1")
    docs, rep = BK.make(hk, st, dt.datetime(2026, 12, 14, 15, 30, tzinfo=cal.PT), set())
    rows = {r["id"]: r for d in docs for r in AR.rows(d)}
    assert rep["due"] and "strategy/backtest" not in rows and "strategy/params" in rows
    dg = rows["history/backtest-2026-12-05"]["doc"]
    assert dg["adoption"]["adopted"] is False and dg["changes"] == ["kept the live setup"] and dg["report_day"] == "2026-12-05"
    assert dg["strategies"]["S7"]["test_oos"] == {"trades": 200, "win_rate": 0.74, "avg_ret": 0.01, "profit_factor": 1.7}
    assert "yearly" not in dg["strategies"]["S7"] and len(dg["strategies"]["S7"]["status_reason"]) <= 200
    assert dg["left_out"] == ["conditions.table", "equity_curve", "grading.growth_check"] and dg["grading"]["aplus_pwin"] == 0.76
    assert len(json.dumps(dg)) < 60_000 <= CP.BACKUP_WEEKLY - 500_000            # what the capacity model set aside for it
    month, _ = BK.make(hk, st, dt.datetime(2027, 1, 4, 15, 30, tzinfo=cal.PT), set())
    whole = {r["id"]: r for d in month for r in AR.rows(d)}["strategy/backtest"]["doc"]
    assert len(whole["equity_curve"]) == 900 and len(whole["strategies"]["S7"]["yearly"]) == 19
    assert CP.years_per_vault() >= 1.0
    # restore: the digests come back as files to read, never as documents written into the dashboard
    src = tmp_path / "export"
    for d in docs:
        _doc(src / "archive", d["id"], 1, **{k: v for k, v in d.items() if k != "id"})
    rep = BK.restore(src, tmp_path / "out")
    writes = [w for chunk in json.loads((tmp_path / "out" / "writes.json").read_text()) for w in chunk]
    assert (tmp_path / "out" / "docs" / "history" / "backtest-2026-12-05.json").exists()
    assert all(w["collection"] != "history" for w in writes) and any(w["doc_id"] == "params" for w in writes)


def test_a_backup_is_due_as_soon_as_a_weekly_recalibration_has_run_since_the_last_one(tmp_path):
    st, hk = tmp_path / "st", tmp_path / "hk"
    _doc(st, "learning", "lessons", items=[])
    _doc(st, "strategy", "params", params={"grading": {"evidence_at": "2026-12-19T19:30:00+00:00"}})
    _doc(hk / "vault", "meta", "vault", 3, name="Swing Desk Vault 1")
    _doc(hk / "vault", "archive", "backup-2026-12-18-01", 1, kind="backup", written="2026-12-18", rows=[])
    mon = dt.date(2026, 12, 21)
    assert not BK.due(hk, mon)                                                   # by the calendar alone: three days ago, not due
    assert BK.due(hk, mon, st)                                                   # Saturday's recalibration is not in the vault yet
    assert BK.evidence_day(st) == "2026-12-19"
    _doc(hk / "vault", "archive", "backup-2026-12-21-01", 1, kind="backup", written="2026-12-21", rows=[])
    assert not BK.due(hk, dt.date(2026, 12, 22), st)                             # kept: no second copy of the same week
    assert BK.due(hk, dt.date(2026, 12, 28), st)                                 # and the calendar rule still holds without a new one
    _doc(st, "strategy", "params", params={"grading": {"growth_check": {"updated": "2026-12-26T19:30:00+00:00"}}})
    assert BK.evidence_day(st) == "2026-12-26" and BK.evidence_day(None) is None
    _doc(st, "strategy", "params", params={"grading": {}})
    assert BK.evidence_day(st) is None and not BK.due(hk, dt.date(2026, 12, 22), st)


def test_review_days_that_leave_the_window_are_counted_into_their_year(tmp_path):
    st = tmp_path / "st"
    days = {(dt.date(2026, 12, 3) + dt.timedelta(days=i)).isoformat(): {"finished_at": "x", "research": True, "research_tests": 3,
            "weak_spots": True, "lessons": i != 1, "promotion": True} for i in range(DOCS.REVIEW_LOG_DAYS + 1)}
    _doc(st, "learning", "review_log", 4, since="2026-12-03", days=days)
    entry = ["## 2027-01-19 daily learning review\nResearch (4 tests). Weak spots: none. Lessons: 1. Promotion check: none."]
    doc, ver, exists = DOCS.review_mark(st, entry, dt.date(2027, 1, 19))
    assert ver == 4 and exists and len(doc["days"]) == DOCS.REVIEW_LOG_DAYS and "2027-01-19" in doc["days"]
    assert "2026-12-03" not in doc["days"] and "2026-12-04" not in doc["days"]
    y = doc["years"]["2026"]
    assert y["finished"] == 2 and y["research_tests"] == 6 and y["first"] == "2026-12-03" and y["incomplete"] == ["2026-12-04"]
    _doc(st, "learning", "review_log", 5, **{k: v for k, v in doc.items() if k != "id"})
    again, _, _ = DOCS.review_mark(st, [entry[0].replace("2027-01-19", "2027-01-20")], dt.date(2027, 1, 20))
    assert again["years"]["2026"]["finished"] == 3 and again["since"] == "2026-12-03"      # a day is counted once, when it leaves


def test_what_the_learning_documents_trim_is_kept_whole_in_the_vault():
    assert "learning" in BK.WEEKLY and "config" in BK.WEEKLY                     # the tracker, the account, the review log: every week, whole
    assert "every week's copy of each, whole, is in the vault" in CP.RULES["learning"]
    assert "digest of each week's" in CP.RULES["strategy"]
    rb = (ROOT / "engine" / "runbook.py").read_text()
    assert "Win rate first (the owner, Dec 3, 2026, 2:45 PM" in rb and "grading.priority_check" in rb
    assert "Nothing the desk learns is capped (the owner, Dec 3, 2026, 2:45 PM" in rb
    page = (ROOT / "dashboard" / "index.html").read_text()
    assert "G.priority_check?.reading" in page and "Win rate first, tested on both periods every Saturday." in page
    assert (ROOT / "ops" / "studies" / "win_rate_first" / "README.md").exists() and (ROOT / "ops" / "studies" / "risk_settings" / "README.md").exists()


def test_the_account_line_says_when_more_was_open_than_the_settings_allow():
    # the first live reading, Dec 3, 2026: 13 positions and 143% invested on Nov 20, 10 and 107% on Dec 1, limit 7
    rows = [["2026-11-19", 5005.94, 0, 3089.22, 5, 715.87], ["2026-11-20", 4818.53, 0, 6914.08, 13, 689.81],
            ["2026-11-23", 5047.62, 0, 3387.6, 6, 722.29], ["2026-12-01", 5143.72, 0, 5511.29, 10, 739.05],
            ["2026-12-02", 5214.93, 0, 4065.37, 8, 738.86], ["2026-12-03", 5205.62, 0, 3545.86, 7, 739.27]]
    doc = {"id": "account", "since": "2026-11-19", "bench": "SPY", "max_open": 7, "net_flows": 5000.0, "days": rows, "years": {}}
    s = GR.summary(doc)
    assert s["over_limit"] == {"days_lately": 3, "window": 6, "day": "2026-11-20", "positions": 13, "invested": 1.4349}
    assert ("On 3 of them more was open than the settings allow: the most was 13 positions and 143% of the account on "
            f"{GR._day_label('2026-11-20')} (the limit is 7 positions, and above 100% the account is borrowing).") in s["line"]
    calm = GR.summary({**doc, "days": [r for r in rows if r[4] <= 7]})
    assert "over_limit" not in calm and "more was open than the settings allow" not in calm["line"]


# ----------------------------------------------------------------------------- Dec 3, 2026: the state scan's crash
def test_a_reading_compared_with_a_number_outside_its_range_is_refused_before_anything_runs():
    from engine import rules as R
    spec = {"id": "R_TEST_SCALE", "label": "t", "family": "Mean reversion", "about": "t", "universe": "all",
            "conditions": ["close > sma200", "rs_pct >= 90", "rsi2 < 10"], "entry": {"kind": "limit_next", "price": "close"},
            "stop": {"atr": 2}, "target": {"atr": 1}, "exit": "sma5", "max_hold": 5}
    errs = R.validate(spec)
    assert any("rs_pct" in e and "never true" in e and "write 0.9" in e for e in errs)
    assert R.validate({**spec, "conditions": ["close > sma200", "rs_pct >= 0.9", "rsi2 < 10"]}) == []
    # a placeholder's grid value is checked too, and "always true" is a scale mistake as well
    grid = {**spec, "conditions": ["ibs < {b}"], "params": {"b": 0.2}, "grid": {"b": [0.2, 20]}}
    assert any("ibs" in e and "always true" in e for e in R.validate(grid))
    assert R.range_problems("0.1 < rs_pct < 0.9") == [] and R.range_problems("90 <= rs_pct")
    assert R.range_problems("rsi2 > 150") and R.range_problems("breadth50 >= 0.4 and rsi2 < 5") == []
    for f in sorted((ROOT / "engine").glob("research_*.json")):      # no idea on file trips it
        for sp in json.loads(f.read_text()):
            assert not [e for e in R.validate(sp) if "so comparing it with" in e], sp.get("id")


def test_a_state_scan_whose_base_has_no_trades_says_so_instead_of_crashing(monkeypatch):
    from engine import backtest as B
    from engine import research as RS
    from engine import rules as R
    monkeypatch.setattr(R, "build_plan", lambda *a, **k: {})
    monkeypatch.setattr(RS.S, "base_masks", lambda *a, **k: {})
    spec = {"id": "R_EMPTY_BASE"}
    monkeypatch.setattr(B, "simulate", lambda *a, **k: pd.DataFrame())           # what simulate returns on no signals
    res = RS.state_scan(spec, {"market": pd.DataFrame()}, {}, "2022-01-01")
    assert res["empty"] and res["base"] == {"train": {"n": 0}, "oos": {"n": 0}} and res["standouts"] == []
    assert res["note"].startswith("No signals: the base trade of R_EMPTY_BASE has no filled trades") and "0 to 1" in res["note"]
    unfilled = pd.DataFrame({"signal_date": pd.to_datetime(["2015-01-05"]), "ticker": ["A"], "filled": [False], "ret": [np.nan]})
    monkeypatch.setattr(B, "simulate", lambda *a, **k: unfilled)
    assert "never filled" in RS.state_scan(spec, {"market": pd.DataFrame()}, {}, "2022-01-01")["note"]
