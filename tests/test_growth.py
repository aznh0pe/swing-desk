"""Dec 3, 2026 (the owner: "keep growing the portfolio ... identify any opportunities and optimizations that haven't
been utilized"): the account is measured as a whole (against the same money in SPY, how much of it is at work, the
A+ setups that filled on paper while a slot stood empty), the tested setups are replayed with the orders the account
really has to place, and what that shows is tracked as work, weak spots and opportunities alike."""
import datetime as dt
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from engine import growth as GR
from engine import weakspots as W

ROOT = pathlib.Path(__file__).resolve().parent.parent
SET = {"max_open_positions": 2, "max_position_pct": 50, "risk_pct": 2, "initial_balance": 10000}


def _close(days, **cols):
    idx = pd.to_datetime(days)
    return pd.DataFrame({k: v for k, v in cols.items()}, index=idx)


DAYS = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
CLOSE = _close(DAYS, SPY=[100, 101, 102, 103, 104, 105], AAA=[50, 50, 55, 60, 60, 60])
LEDGER = [{"id": "initial", "type": "initial", "amount": 10000, "date": "2026-11-02"},
          {"id": "pnl_t1", "type": "pnl", "amount": 1000, "date": "2026-11-06"},
          {"id": "inc_t1", "type": "income", "amount": -300, "date": "2026-11-06"}]
TRADES = [{"id": "t1", "ticker": "AAA", "status": "closed", "entry_date": "2026-11-03", "exit_date": "2026-11-06",
           "entry_price": 50.0, "exit_price": 60.0, "shares": 100, "pnl": 1000}]


def test_the_account_is_measured_against_the_same_money_in_spy():
    doc = GR.account(TRADES, LEDGER, SET, CLOSE, dt.date(2026, 11, 9))
    rows = {r[0]: r for r in doc["days"]}
    assert rows["2026-11-03"][1:5] == [10000.0, 0.0, 5000.0, 1]            # bought at 50, closed at 50: no gain yet
    assert rows["2026-11-05"][1] == 11000.0 and rows["2026-11-05"][3] == 5000.0   # 100 shares up 10 at the close
    assert rows["2026-11-06"][1:5] == [10700.0, -300.0, 0.0, 0]            # sold: +1,000 realised, 300 taken as income
    s = doc["summary"]
    assert s["since"] == "2026-11-02" and s["sessions"] == 6 and s["value"] == 10700.0
    assert s["gain"] == 1000.0                                               # the income taken is the owner's money out, not a loss
    assert s["return"] == pytest.approx(0.10, abs=1e-4)                       # time-weighted: the withdrawal does not count against it
    assert s["spy_return"] == pytest.approx(0.05, abs=1e-4) and s["ahead"] == pytest.approx(0.05, abs=1e-4)
    assert s["spy_value"] == pytest.approx((100 - 300 / 103) * 105, abs=0.01)  # the same money in and out of SPY
    assert s["positions"] == {"max": 2, "avg": 0.6, "lately": 0.5, "today": 0, "free_slot_days_lately": 6, "window": 6}
    assert s["invested"]["avg"] == pytest.approx(np.mean([0.5, 5000 / 10500, 5000 / 11000, 0, 0]), abs=1e-3)
    assert s["return_on_invested"] == pytest.approx(1000 / 3000, abs=1e-3)    # 1,000 earned on 3,000 invested on average
    # Dec 3, 2026 (the owner): the line leads with the portfolio's own result; SPY is one reference sentence at the end
    assert s["line"].startswith("Account: $10,700, +10.0% since ") and "(+$1,000 after money moved in or out)" in s["line"]
    assert "For reference only (it changes nothing): the same money held in SPY since " in s["line"] and "(+5.0%)." in s["line"]
    assert "points ahead" not in s["line"] and "points behind" not in s["line"]
    assert "The money that was invested earned +33.3%" in s["line"]


def test_only_the_newest_sessions_are_worked_out_again_and_the_result_is_the_same(monkeypatch):
    full = GR.account(TRADES, LEDGER, SET, CLOSE, dt.date(2026, 11, 9))
    monkeypatch.setattr(GR, "RECOMPUTE", 2)
    early = GR.account(TRADES[:0] + [dict(TRADES[0], status="open", exit_date=None)], LEDGER[:1], SET, CLOSE.iloc[:4], dt.date(2026, 11, 5))
    assert [r[0] for r in early["days"]] == DAYS[:4]
    later = GR.account(TRADES, LEDGER, SET, CLOSE, dt.date(2026, 11, 9), prev=early)
    assert later["days"] == full["days"] and later["summary"] == full["summary"]
    # a stored document that does not reach back far enough is not trusted: everything is worked out again
    assert GR.account(TRADES, LEDGER, SET, CLOSE, dt.date(2026, 11, 9), prev={"days": early["days"][2:]})["days"] == full["days"]


def test_whole_years_older_than_last_year_are_folded_and_the_return_stays_the_same(monkeypatch):
    days = [d.date().isoformat() for d in pd.bdate_range("2026-12-28", "2029-01-05")]
    rng = np.random.default_rng(3)
    spy = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(days))))
    aaa = 50 * np.exp(np.cumsum(rng.normal(0.0008, 0.02, len(days))))
    close = _close(days, SPY=spy, AAA=aaa)
    led = [{"type": "initial", "amount": 10000, "date": days[0]}, {"type": "deposit", "amount": 2000, "date": "2027-06-01"}]
    tr = [{"id": "t1", "ticker": "AAA", "status": "open", "entry_date": days[1], "entry_price": float(aaa[1]), "shares": 50}]
    monkeypatch.setattr(GR, "RECOMPUTE", 10_000)
    whole = GR._rows(tr, led, SET, close, days, "SPY")
    rows = [[d, float(whole["value"][i]), float(whole["flow"][i]), float(whole["cost"][i]), int(whole["n"][i]), float(whole["spy"][i])]
            for i, d in enumerate(days)]
    want = GR._factors(rows)
    monkeypatch.setattr(GR, "RECOMPUTE", 30)
    doc = None
    for cut in ("2027-03-01", "2028-02-01", "2029-01-05"):                    # three reviews, years apart
        doc = GR.account(tr, led, SET, close, dt.date.fromisoformat(cut), prev=doc)
    assert set(doc["years"]) == {"2026", "2027"} and doc["days"][0][0].startswith("2028")
    assert doc["years"]["2027"]["sessions"] == len([d for d in days if d.startswith("2027")])
    s = doc["summary"]
    assert s["since"] == days[0] and s["sessions"] == len(days)
    assert s["return"] == pytest.approx(want["factor"] - 1, abs=2e-4)
    assert s["spy_return"] == pytest.approx(spy[-1] / spy[0] - 1, abs=2e-4)
    assert s["gain"] == pytest.approx(rows[-1][1] - 12000, abs=0.05)
    assert len(json.dumps(doc)) < 40_000                                      # two years of days at most, for good


def _alert(aid, day, status="new", grade="A+", rank=1, trade_id=None, **kw):
    return {"id": aid, "type": "entry", "valid_for": day, "status": status, "grade": grade, "rank": rank, "trade_id": trade_id,
            "ticker": aid.upper(), "strategy": "S", "pct_of_capital": 10.0, **kw}


def test_setups_that_filled_on_paper_while_a_slot_stood_empty_are_counted_by_why():
    al = [_alert("a", "2026-11-04", "filled", trade_id="t9"),
          _alert("b", "2026-11-04", "new", rank=2),                       # no order, and it filled and won on paper
          _alert("c", "2026-11-04", "new", rank=3),                       # no order, filled on paper: but only one slot was empty
          _alert("d", "2026-11-05", "unfilled", rank=1),                  # ordered, the price never came down
          _alert("e", "2026-11-05", "new", rank=2, grade="A"),            # not A+
          _alert("f", "2026-11-05", "new", rank=3)]                       # no order, would not have filled either
    sh = [{"alert_id": "b", "status": "closed", "fill": 10.0, "exit": 10.5}, {"alert_id": "c", "status": "closed", "fill": 10.0, "exit": 9.0},
          {"alert_id": "d", "status": "unfilled"}, {"alert_id": "e", "status": "closed", "fill": 1.0, "exit": 2.0},
          {"alert_id": "f", "status": "unfilled"}]
    tr = [{"id": "t9", "status": "open", "entry_date": "2026-11-04", "entry_price": 10, "shares": 1, "ticker": "A"}]
    o = GR.left_idle(al, sh, tr, SET, DAYS, since="2026-11-04")
    assert o["window"] == 4 and o["free_slot_days"] == 4 and o["slot_days_free"] == 4      # 2 slots, one held from Nov 4
    assert [x["ticker"] for x in o["left"]] == ["B"] and o["wins"] == 1 and o["avg_ret"] == 0.05
    assert o["account_effect"] == 0.005 and o["orders_never_reached"] == 1 and o["days_nothing_to_place"] == 2
    assert "1 A+ setup(s) with no order would have filled into them: 1 of 1 graded so far won, +5.0% on average" in o["line"]
    assert "1 order(s) were placed and the price never came down to the limit" in o["line"]
    full = GR.left_idle(al, sh, tr, {"max_open_positions": 1}, DAYS, since="2026-11-04")
    assert full["free_slot_days"] == 0 and full["setups_left"] == 0 and full["line"] is None   # one slot, taken from Nov 4: nothing idle


def _sig(day, i, score, filled=True, ret=0.02, p=0.8, hold=3, **kw):
    d = pd.Timestamp(day)
    return {"signal_date": d, "ticker": f"T{i}", "score": score, "p": p, "filled": filled, "ret": ret if filled else np.nan,
            "fill": 100.0, "stop": 90.0, "exit_date": d + pd.Timedelta(days=hold), "strategy": "S",
            "spy_above200": 1.0, "vix_ratio": 0.9, "spy_ret5": 0.01, **kw}


def test_the_replay_places_the_orders_an_account_really_places():
    day = [_sig("2024-03-04", 0, 90, filled=False), _sig("2024-03-04", 1, 80), _sig("2024-03-04", 2, 70), _sig("2024-03-04", 3, 60),
           _sig("2024-03-11", 4, 50)]
    sent = pd.DataFrame(day)
    every = GR.placement_replay(sent, max_open=2, risk_pct=2.0, max_pos_pct=50.0, place_mult=None)
    one = GR.placement_replay(sent, max_open=2, risk_pct=2.0, max_pos_pct=50.0, place_mult=1.0)
    two = GR.placement_replay(sent, max_open=2, risk_pct=2.0, max_pos_pct=50.0, place_mult=2.0)
    assert (every["trades"], every["orders"]) == (3, 5)                      # the weekly simulation: an order on everything
    assert (one["trades"], one["orders"], one["fill_share"]) == (2, 3, round(2 / 3, 4))   # two orders, the best one never fills
    assert (two["trades"], two["orders"], two["fills_past_slots"]) == (3, 5, 1)   # four orders, three fill, two slots: one cancelled
    assert one["slot_left_empty_days"] == 1.0 and one["empty_while_setups_had_no_order"] == 0.5
    cal = pd.Series("bull_calm", index=pd.bdate_range("2024-03-04", "2024-03-11"))
    room = GR.placement_replay(sent, max_open=2, risk_pct=2.0, max_pos_pct=50.0, place_mult=1.0, calendar=cal)
    assert room["by_condition"]["bull_calm"]["days"] == 6 and room["idle_no_setup_days"] == round(4 / 6, 4)
    assert GR.placement_replay(sent.iloc[0:0]) == {"trades": 0}


def _book(more_orders_help: bool):
    rows = []
    for per, start in (("a", "2015-01-05"), ("b", "2024-01-01")):
        for w, d in enumerate(pd.bdate_range(start, periods=260)):
            if w % 5:
                continue
            # one day a week: the best-scored setup never fills, the three behind it do
            rows += [_sig(d, 0, 90, filled=not more_orders_help, ret=0.03), _sig(d, 1, 80, ret=0.03), _sig(d, 2, 70, ret=0.03),
                     _sig(d, 3, 60, ret=0.03)]
    return pd.DataFrame(rows)


def test_the_weekly_check_reads_both_periods_and_flags_only_what_holds_in_both():
    acct = {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0}
    tr = _book(True)
    chk = GR.weekly_check(tr, "2022-01-01", 50, 0.76, acct)
    assert set(chk["periods"]) == {"2008-2021", "2022-now"} and chk["setups"] == "A+ only"
    p = chk["periods"]["2022-now"]
    assert [r["orders_per_free_slot"] for r in p["placement"]] == ["every setup", 1.0, 1.5, 2.0, 3.0]
    assert sorted(g["max_open"] for g in p["settings"] if g["risk_pct"] == 2.0) == [2, 3, 4, 5]
    yours = [g for g in p["settings"] if g["yours"]]
    assert len(yours) == 1 and yours[0]["max_open"] == 2 and yours[0]["cagr"] == GR._row(p["placement"], "orders_per_free_slot", 1.0)["cagr"]
    assert p["room_by_condition"]["bull_calm"]["idle_no_setup_days"] > 0.7      # four days in five have nothing to place
    g = GR.placement_gain(chk)
    assert g and g["orders_per_free_slot"] in (1.5, 2.0, 3.0)                  # one order per slot leaves a slot empty every time
    assert len(chk["reading"]) >= 3 and "2008-2021, " in chk["reading"][0] and "; 2022-now, " in chk["reading"][0]
    assert "of the account invested on average" in chk["reading"][0] and chk["reading"][1].startswith("Orders per free slot")
    assert any(x.startswith("Settings: ") and x.endswith("than yours in both periods.") for x in chk["reading"])
    flags = {f["key"]: f for f in GR.flags(None, None, None, chk)}
    assert flags["orders_per_slot"]["kind"] == "opportunity" and "2008-2021" in flags["orders_per_slot"]["measure"]
    # when the best-scored setups fill, more orders add nothing: no flag
    assert GR.placement_gain(GR.weekly_check(_book(False), "2022-01-01", 50, 0.76, acct)) is None
    # one period alone is never enough
    half = dict(chk, periods={"2022-now": chk["periods"]["2022-now"]})
    assert GR.placement_gain(half) is None and GR.pace_gain(half) is None


def test_a_faster_top_up_pace_is_evidence_only_when_it_holds_in_both_periods():
    def chk(a1, a2, b1, b2, dd2=-0.08, win2=0.75):
        row = lambda n, c, dd=-0.08, w=0.75: {"per_weekday": n, "cagr": c, "max_dd": dd, "win_rate": w}
        return {"periods": {"2008-2021": {"pace": [row(1, a1), row(2, a2)]}, "2022-now": {"pace": [row(1, b1), row(2, b2, dd2, win2)]}}}
    assert GR.pace_gain(chk(0.125, 0.187, 0.366, 0.375, dd2=-0.151)) is None  # Dec 3: flat since 2022, twice the drawdown
    assert GR.pace_gain(chk(0.10, 0.13, 0.30, 0.36))["per_weekday"] == 2
    assert GR.pace_gain(chk(0.10, 0.13, 0.30, 0.36, win2=0.70)) is None        # win rate first: 5 points lower is not a pass
    assert "topup_pace" in {f["key"] for f in GR.flags(None, None, None, chk(0.10, 0.13, 0.30, 0.36))}


def test_what_the_account_shows_is_tracked_as_work_weak_spots_and_opportunities_alike():
    acct = {"sessions": 25, "since": "2026-11-05", "return": 0.012, "spy_return": 0.045, "ahead": -0.033,
            "invested": {"avg": 0.31}, "return_on_invested": 0.06}
    idle = {"graded": 6, "wins": 6, "win_rate": 1.0, "avg_ret": 0.021, "setups_left": 7, "free_slot_days": 8, "window": 10,
            "account_effect": 0.011, "orders_never_reached": 4}
    port = {"beyond_slots": {"n": 40, "win_rate": 0.95, "avg_ret": 0.02}, "within_slots": {"n": 20, "win_rate": 0.85, "avg_ret": 0.02}}
    week = {"worse_than_tested": True, "from": "2026-11-27", "to": "2026-12-03",
            "measure": "1 of 5 closed trades won, where 9 in 10 tested weeks had at least 50% (2022-now, bull_calm)"}
    fl = GR.flags(acct, idle, port, None, None, week)
    # setups beyond the slots winning as often is not a flag by itself: the position count is decided by its written rule;
    # and trailing SPY (here by 3.3 points over 25 sessions) is no longer a weak spot at all (the owner, Dec 3, 2026)
    assert {f["key"]: f["kind"] for f in fl} == {"bad_week": "weak spot", "idle_capital": "opportunity"}
    assert "1 of 5 closed trades won" in fl[0]["measure"] and "6 of 6 won" in fl[1]["measure"]
    assert GR.flags(acct, dict(idle, graded=3), {}, None) == []                          # trailing SPY flags nothing
    assert GR.flags(dict(acct, sessions=10), dict(idle, graded=3), {}, None, None, {"worse_than_tested": False}) == []
    found = W.detect({}, {}, {}, {}, {}, None, today=dt.date(2026, 12, 3), extra={"growth_flags": fl})
    assert [f["key"] for f in found] == ["bad_week", "idle_capital"] and found[1]["kind"] == "opportunity"
    doc, s = W.update(None, found, dt.date(2026, 12, 3))
    assert doc["items"]["idle_capital"]["kind"] == "opportunity" and all(i["needs_study"] for i in s["open"])
    assert "Weak spots the desk is working on: A week worse than 9 in 10 tested weeks in this market" in s["line"]
    assert "Opportunities the desk is working on: A+ setups filled on paper while a slot stood empty (" in s["line"]
    W.act(doc, "idle_capital", "6 of 6 left without an order won; 4 placed orders never reached their limit", "an own design for quiet days was tested today",
          "monitoring", "2026-12-15", dt.datetime(2026, 12, 3, 15, 30))
    assert [i["needs_study"] for i in W.summary(doc, "2026-12-03")["open"] if i["key"] == "idle_capital"] == [False]


def test_the_top_up_pace_option_leaves_the_live_rule_as_it_was():
    from engine import calibrate as C
    rows = [{"signal_date": pd.Timestamp(d), "ticker": f"T{i}", "score": 45.0 - i, "p": 0.6, "strategy": "S"}
            for d in pd.bdate_range("2024-03-04", "2024-03-08") for i in range(4)]
    s = C._one_per_ticker(pd.DataFrame(rows))
    one, wk1 = C.simulate_topups(s, 50, 0.76, 42, 0.5, 5)
    two, wk2 = C.simulate_topups(s, 50, 0.76, 42, 0.5, 5, per_day=2)
    assert len(one) == 5 and list(wk1) == [5.0] and len(two) == 10 and list(wk2) == [10.0]
    assert set(one["score"]) == {45.0}                                        # the best-scored one of each day, as before


def test_the_weekly_evidence_is_worked_out_for_the_setup_that_stays_live():
    from engine import calibrate as C
    tr = _book(True)
    tr["entry_close"] = False
    G = {"aplus_score": 50, "aplus_pwin": 0.76, "topup_ok": True, "topup_floor": 42, "topup_pwin": 0.5}
    ev = C.weekly_evidence(tr, "2022-01-01", G, 5, {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0})
    assert set(ev) == {"selection_check", "growth_check", "priority_check", "evidence_at"}
    assert ev["growth_check"]["setups"] == "A+ and weekly top-ups" and "updated" in ev["growth_check"]
    assert [r["per_weekday"] for r in ev["growth_check"]["periods"]["2022-now"]["pace"]] == [1, 2, 3]
    assert len(json.dumps(ev["growth_check"])) < 14_000                        # strategy/params has room for it
    off = C.weekly_evidence(tr, "2022-01-01", dict(G, topup_ok=False), 5, {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0})
    assert off["growth_check"]["setups"] == "A+ only (weekly top-ups are off)"
    assert [r["per_weekday"] for r in off["growth_check"]["periods"]["2022-now"]["pace"]] == [1]
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "final_t = ch_t if ok_a else champ_t" in src                        # kept or adopted, never dropped again
    assert 'ev = weekly_evidence(ev_t, split, P["grading"], desk_min, acct)' in src
    assert "error" in C.weekly_evidence(pd.DataFrame({"signal_date": [], "score": [], "p": []}), "2022-01-01", G, 5, None)["growth_check"] \
        or C.weekly_evidence(pd.DataFrame({"signal_date": pd.to_datetime([]), "score": [], "p": []}), "2022-01-01", G, 5, None)["growth_check"]["periods"] == {}


def test_the_daily_review_measures_the_account_and_the_research_step_is_told_where_it_has_room():
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert '"overnight_watch": night, "account": acct_view,' in src and '(("account", acct_doc),) if acct_doc else ()' in src
    assert '"growth_flags": growth_flags' in src
    res = (ROOT / "engine" / "research.py").read_text()
    assert 'res["account_room"]' in res
    brief = GR.room_brief(GR.weekly_check(_book(True), "2022-01-01", 50, 0.76, {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0}),
                          {"line": "Account: +1.0% since Nov 5."})
    assert brief["live"] == "Account: +1.0% since Nov 5." and any("calm bull" in x for x in brief["tested"])
    assert GR.room_brief(None, None)["tested"] == []


def test_whole_share_rounding_is_measured_against_what_the_settings_ask_for():
    # a $5,000 account, 2% risk ($100), 14% cap ($700). ILMN on Nov 10: $214.03, stop $163.40: 1.97 shares wanted, 1 sent
    def al(i, entry, stop, shares, **kw):
        return {"id": f"a{i}", "type": "entry", "valid_for": "2026-11-05", "entry": entry, "stop": stop, "shares": shares,
                "total_cost": round(shares * entry, 2), "pct_of_capital": round(100 * shares * entry / 5000, 1), **kw}
    alerts = [al(i, 214.03, 163.40, 1) for i in range(10)] + [al(i + 10, 50.0, 45.0, 14) for i in range(10)] \
        + [al(99, 500.0, 480.0, 1, size_note="No free cash at the moment: size shown assumes a slot frees up.")]
    z = GR.sizing_gap(alerts, SET | {"max_position_pct": 14}, DAYS)
    assert z["n"] == 20 and z["avg_size_vs_settings"] == pytest.approx((1 / 1.975 + 1.0) / 2, abs=0.005)   # the capped $50 stock is exact
    assert z["quarter_smaller_or_more"] == 0.5 and "25% smaller on average" in z["line"] and "2% risk and 14% cap" in z["line"]
    # measured and said, never flagged: rounding up was tested on both periods on Dec 3, 2026 and left alone
    assert "That is by design: rounding up was tested on both periods on Dec 3, 2026 and left alone" in z["line"]
    assert GR.flags(None, None, None, None, z) == [] and GR.sizing_gap([], SET, DAYS) == {"n": 0}
    # alerts sized before the settings last changed are left out; an alert that carries its own "shares_wanted" is exact
    assert GR.sizing_gap([dict(a, created_at="2026-11-04T14:00:00-08:00") for a in alerts], SET | {"updated_at": "2026-11-04T05:00:00Z"}, DAYS) == {"n": 0}
    own = GR.sizing_gap([dict(a, created_at="2026-11-04T14:00:00-08:00", shares_wanted=2.0) for a in alerts[:10]], SET | {"updated_at": "2026-11-04"}, DAYS)
    assert own["n"] == 10 and own["avg_size_vs_settings"] == 0.5
    from engine.portfolio import size_position
    sz = size_position(214.03, 163.40, 5000.0, 5000.0, {"risk": {"risk_pct": 2.0, "max_position_pct": 14.0}}, 80.0, {"risk_pct": 2, "max_position_pct": 14})
    assert sz["shares"] == 1 and sz["shares_wanted"] == 1.975                 # ILMN, Nov 10: half the size the settings ask for
    exact = GR.sizing_gap([al(i, 50.0, 45.0, 14) for i in range(20)], SET | {"max_position_pct": 14}, DAYS)
    assert exact["avg_size_vs_settings"] == pytest.approx(1.0, abs=0.005) and "line" not in exact


def _grid(y, up, more=None):
    rows = [{"max_open": 7, "max_position_pct": 14.0, "risk_pct": 2.0, "yours": True, "cagr": y[0], "max_dd": y[1]},
            {"max_open": 7, "max_position_pct": 14.0, "risk_pct": 1.0, "yours": False, "cagr": y[0] / 2, "max_dd": y[1] / 2},
            {"max_open": 7, "max_position_pct": 14.0, "risk_pct": 3.0, "yours": False, "cagr": up[0], "max_dd": up[1]}]
    if more:
        rows.append({"max_open": 10, "max_position_pct": 9.8, "risk_pct": 2.0, "yours": False, "cagr": more[0], "max_dd": more[1]})
    return rows


def _sd(off, either, both):
    return [{"mode": m, "cagr": v[0], "max_dd": v[1], "stepped_down_days": 0.1} for m, v in (("off", off), ("either", either), ("both", both))]


def test_the_risk_settings_are_decided_by_written_rules_on_both_periods():
    """The owner, Dec 3, 2026, 12:55 PM: "you're the professional here. use data ... to factor the best decision"."""
    # Dec 3 on the Nov 14 book: 3% grew faster in both periods, but growth per point of drawdown fell in both: it stays
    dec3 = {"periods": {"2008-2021": {"settings": _grid((0.125, -0.194), (0.132, -0.252), (0.105, -0.230)),
                                      "step_down": _sd((0.125, -0.194), (0.099, -0.187), (0.119, -0.187))},
                        "2022-now": {"settings": _grid((0.366, -0.073), (0.479, -0.110), (0.378, -0.107)),
                                     "step_down": _sd((0.366, -0.073), (0.349, -0.070), (0.366, -0.073))}}}
    rv = GR.risk_verdict(dec3)
    assert (rv["step_up_passes_the_test"], rv["faster_in_both"], rv["growth_per_drawdown_kept_in_both"]) == (False, True, False)
    assert rv["sentence"].startswith("Risk per trade stays at 2%: at 3% the tested account grew 13.2% / 47.9% a year")
    assert "0.52 / 4.35 against 0.64 / 5.01" in rv["sentence"] and rv["live_trades_needed"] == 100
    assert GR.more_positions(dec3) is None                                    # 10 positions: slower before 2022
    sv = GR.step_down_verdict(dec3)
    assert sv["mode"] == "both" and "Both alarms it is" in sv["sentence"] and "9.9% / 34.9%" in sv["sentence"]
    port = {"realized": {"n": 26, "win_rate": 0.88, "expected_win_rate": 0.78}, "beyond_slots": {"n": 40, "win_rate": 0.95, "avg_ret": 0.02},
            "within_slots": {"n": 20, "win_rate": 0.85, "avg_ret": 0.02}}
    assert GR.flags(None, None, port, {**dec3, "verdicts": {"risk": rv}}) == []   # nothing to decide: every rule says stay
    # a book where more risk also keeps its growth per point of drawdown: the tested half passes, the live half needs 100 trades
    ok = {"periods": {"2008-2021": {"settings": _grid((0.10, -0.20), (0.16, -0.30), (0.12, -0.21)), "step_down": _sd((0.10, -0.20), (0.09, -0.17), (0.095, -0.20))},
                      "2022-now": {"settings": _grid((0.30, -0.10), (0.46, -0.15), (0.33, -0.11)), "step_down": _sd((0.30, -0.10), (0.29, -0.09), (0.30, -0.10))}}}
    rv2 = GR.risk_verdict(ok)
    assert rv2["step_up_passes_the_test"] and "decided from the Swing Desk chat" in rv2["sentence"]
    chk = {**ok, "verdicts": {"risk": {k: v for k, v in rv2.items() if k not in ("rows", "sentence")}}}
    assert [f["key"] for f in GR.flags(None, None, port, chk)] == ["capacity"]   # 26 live trades: the risk rule is not met yet
    fl = GR.flags(None, None, dict(port, realized={"n": 120, "win_rate": 0.80, "expected_win_rate": 0.78}), chk)
    assert [(f["key"], f.get("chat")) for f in fl] == [("capacity", True), ("risk_per_trade", True)]
    assert "10 positions at 9.8%: 12.0% / 33.0% a year (2008-2021 / 2022-now) vs 10.0% / 30.0%" in fl[0]["measure"]
    # live trades winning well under their test never open it
    assert [f["key"] for f in GR.flags(None, None, dict(port, realized={"n": 120, "win_rate": 0.70, "expected_win_rate": 0.78}), chk)] == ["capacity"]
    # the step-down: "both" three points deeper in one period is not a pass
    assert GR.step_down_verdict(ok)["mode"] == "either" and "Either alarm stays" in GR.step_down_verdict(ok)["sentence"]
    assert GR.risk_verdict({"periods": {"2022-now": dec3["periods"]["2022-now"]}}) is None and GR.step_down_verdict({}) is None
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert 'P.setdefault("risk", {})["step_down_mode"] = mode' in src                # the weekly run writes its choice
    assert 'f"Settings check: {met}. Tell Claude in the Swing Desk chat."' in src        # a met rule reaches the chat, never changes a setting
    assert 'if f_.get("chat") and day in (it_.get("first_seen"), it_.get("reopened")):' in src   # once, when it opens or reopens
    rb = (ROOT / "engine" / "runbook.py").read_text()
    assert "The risk settings are decided by written rules on both periods" in rb and "A scheduled run never changes the owner's settings" in rb


def test_the_step_down_is_replayed_the_way_the_scans_apply_it():
    from engine.portfolio import GOVERNOR
    days = pd.bdate_range("2024-01-02", periods=60)
    # 30 losing days in a row (each -5% on a stop 10% away), then winners
    sent = pd.DataFrame([_sig(d, 0, 80, ret=-0.05 if i < 30 else 0.03, hold=1) for i, d in enumerate(days)])
    kw = dict(max_open=2, risk_pct=2.0, max_pos_pct=50.0, place_mult=1.0)
    off = GR.placement_replay(sent, **kw)
    either = GR.placement_replay(sent, step_down={**GOVERNOR, "mode": "either"}, **kw)
    both = GR.placement_replay(sent, step_down={**GOVERNOR, "mode": "both"}, **kw)
    assert off["stepped_down_days"] is None and off["trades"] == either["trades"] == both["trades"] == 60
    # 20 closed losers trip the win-rate alarm first; the drawdown alarm follows at 8% below the peak
    assert either["stepped_down_days"] > both["stepped_down_days"] > 0
    assert either["max_dd"] > both["max_dd"] > off["max_dd"]                    # the earlier the cut, the shallower this fall
    # the weekly check carries the three forms and both verdicts (a book with losing stretches in both periods)
    mixed = pd.DataFrame([_sig(d, 0, 80, ret=-0.05 if i % 20 < 6 else 0.03, hold=1)
                          for start in ("2015-01-05", "2024-01-02") for i, d in enumerate(pd.bdate_range(start, periods=120))])
    chk = GR.weekly_check(mixed, "2022-01-01", 50, 0.76, {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0})
    p = chk["periods"]["2022-now"]
    assert [r["mode"] for r in p["step_down"]] == ["off", "either", "both"]
    assert chk["verdicts"]["step_down"]["mode"] in ("either", "both") and set(chk["verdicts"]["risk"]) == {
        "step_up_passes_the_test", "faster_in_both", "growth_per_drawdown_kept_in_both", "live_trades_needed"}
    assert chk["reading"][-1].startswith("Risk step-down (2008-2021 / 2022-now)") and chk["reading"][-2].startswith("Risk per trade")
    # a book that never loses has no drawdown to judge by: no risk verdict, and nothing breaks
    calm = GR.weekly_check(_book(True), "2022-01-01", 50, 0.76, {"max_open": 2, "risk_pct": 2.0, "max_position_pct": 50.0})
    assert "risk" not in calm["verdicts"] and calm["verdicts"]["step_down"]["mode"] == "both"


def test_the_scans_step_down_follows_the_mode_the_weekly_test_chose():
    from engine.portfolio import risk_governor, step_down_mode
    led = {"i": {"doc": {"type": "initial", "amount": 5000, "date": "2026-11-05"}},
           "l": {"doc": {"type": "pnl", "amount": -450, "date": "2026-12-01"}}}
    losing = {f"t{i}": {"doc": {"status": "closed", "entry_price": 100, "exit_price": 101 if i < 11 else 99, "exit_date": f"2026-12-{i + 1:02d}"}}
              for i in range(20)}
    st = {"settings": {"risk_pct": 2.0}, "trades": {}, "ledger": led, "learning": {}}
    assert step_down_mode(st, st["settings"]) == "either" and risk_governor(st, 4550, st["settings"])["risk_pct"] == 1.25
    both = dict(st, params_doc={"params": {"risk": {"step_down_mode": "both"}}})
    g = risk_governor(both, 4550, both["settings"])                            # 9% below the peak, no losing streak: full size
    assert g["risk_pct"] == 2.0 and not g["stepped_down"] and g["mode"] == "both"
    assert "one alarm is on, drawdown 9.0% from the account's peak: the step-down needs both" in g["reason"]
    g = risk_governor(dict(both, trades=losing), 4550, both["settings"])       # both alarms: stepped down
    assert g["risk_pct"] == 1.25 and g["stepped_down"] and "drawdown 9.0%" in g["reason"] and "won 55%" in g["reason"]
    assert "once the drawdown is under 4% or the last 20 trades win 65%+" in g["reason"]
    # the owner's own setting overrides the weekly choice
    mine = dict(both, settings={"risk_pct": 2.0, "governor": {"mode": "either"}})
    assert risk_governor(mine, 4550, mine["settings"])["risk_pct"] == 1.25
    page = (ROOT / "dashboard" / "index.html").read_text()
    assert '${stepDownBoth() ? "and" : "or"} the last 20 trades won under 60%' in page and "${esc(riskRuleNote())}" in page
    assert 'const stepDownBoth = () => deskParams()?.risk?.step_down_mode === "both";' in page
