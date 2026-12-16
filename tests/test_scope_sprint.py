"""Dec 15, 2026 scope sprint: new market readings (share of the list at 52-week highs / lows, share up today), the
calendar in the research state scan, and the "redundant" verdict that held back trades the desk never sends."""
import pathlib
import sys

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import research as RS, rules as R  # noqa: E402


def test_an_overlapping_idea_whose_trades_the_model_holds_back_is_a_candidate_not_redundant():
    held = {"aplus": {"share": 0.0, "trades": 0}, "topup_band": {"share": 0.28, "trades": 104, "win_rate": 0.83},
            "below_bars": {"share": 0.72, "trades": 265, "win_rate": 0.857}}
    assert RS.upgrades_held_back_trades(held)
    sent = {"aplus": {"share": 0.60, "trades": 200}, "below_bars": {"share": 0.20, "trades": 70, "win_rate": 0.85}}
    assert not RS.upgrades_held_back_trades(sent)          # the desk already sends most of them: redundant stays
    weak = {"aplus": {"share": 0.0}, "below_bars": {"share": 0.9, "trades": 300, "win_rate": 0.70}}
    assert not RS.upgrades_held_back_trades(weak)          # held back for a reason: they do not win at the A+ bar
    thin = {"aplus": {"share": 0.0}, "below_bars": {"share": 0.9, "trades": 40, "win_rate": 0.90}}
    assert not RS.upgrades_held_back_trades(thin) and not RS.upgrades_held_back_trades({"error": "x"}) and not RS.upgrades_held_back_trades(None)


def test_new_market_readings_are_rule_names_with_a_scale():
    for k in ("nh52", "nl52", "adv"):
        assert k in R.MARKET_NAMES and R.RANGES[k][:2] == (0.0, 1.0)
    spec = {"id": "R_T_SCOPE", "label": "x", "family": "x", "about": "x", "universe": "stock",
            "conditions": ["tdom_rev <= 4", "nh52 <= 0.04", "rmax(adv, 10) >= 0.85", "close > sma200"], "entry": {"kind": "close"},
            "stop": {"atr": 3.0}, "target": {"atr": 2.5}, "exit": "sma5", "max_hold": 7, "valid_days": 1, "market_conditions": ["bull_calm"]}
    assert R.validate(spec) == []
    bad = dict(spec, conditions=["nh52 <= 4"])               # 4 is not on a 0-to-1 scale
    assert any("nh52" in e for e in R.validate(bad))


def test_the_calendar_knows_the_days_left_in_the_month_on_the_newest_session():
    idx = pd.bdate_range("2026-11-02", "2026-12-11")
    idx = idx[[d.strftime("%Y-%m-%d") != "2026-11-26" for d in idx]]      # Thanksgiving
    c = R.cal_frame(idx)
    assert c.loc["2026-11-30", "tdom_rev"] == 0 and c.loc["2026-11-27", "tdom_rev"] == 1
    assert c.loc["2026-12-11", "tdom_rev"] == 13             # Dec 14-31, 2026 has 13 sessions (Christmas is closed)
    assert "tdom_rev" in RS.STATE_MARKET and "nh52" in RS.STATE_MARKET


def test_share_at_highs_and_lows_is_measured_on_the_core_list(tmp_path):
    import subprocess
    from engine import data as D, indicators as I
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_synth.py"), str(tmp_path)], check=True, capture_output=True)
    ind = I.compute(D.load_history(tmp_path), D.load_universe(tmp_path))
    mk, c = ind["market"], ind["close"]
    for k in ("nh52", "nl52", "adv"):
        v = mk[k].dropna()
        assert len(v) > 100 and float(v.min()) >= 0.0 and float(v.max()) <= 1.0, k
    # the newest session, counted by hand on the stocks breadth is measured on
    stocks = [t for t in c.columns if ind["types"].get(t) == "stock"]
    st = c[stocks]
    hi = (st.iloc[-1] >= st.rolling(252, min_periods=120).max().iloc[-1]).sum() / st.iloc[-1].notna().sum()
    up = (st.diff().iloc[-1] > 0).sum() / st.diff().iloc[-1].notna().sum()
    assert abs(float(mk["nh52"].iloc[-1]) - float(hi)) < 0.25 and abs(float(mk["adv"].iloc[-1]) - float(up)) < 0.25
    # and a rule can read them through the evaluator
    ev = R.evaluator(ind)
    assert ev.field("nh52").shape == c.shape and ev.field("tdom_rev").shape == c.shape


def test_the_top_up_guard_compares_like_for_like_when_fewer_top_ups_are_needed():
    """Dec 15, 2026: a candidate whose A+ setups filled calm-bear weeks left fewer top-ups to send; the top-ups that
    were left averaged lower, and the promotion check blocked it although every win rate that counts rose."""
    from engine import calibrate as CB
    d = pd.Timestamp("2024-03-01")
    rows = [("W%02d" % i, d, True, 0.02) for i in range(60)] + [("L%02d" % i, d, True, -0.02) for i in range(40)]
    bt = pd.DataFrame(rows, columns=["ticker", "signal_date", "filled", "ret"])           # old top-ups: 60% won
    st = lambda w, n=100: {"trades": n, "win_rate": w, "avg_ret": 0.01, "profit_factor": 2.0, "days": 40}
    base = {"aplus": st(0.80), "topups": st(0.60), "sent": st(0.70), "sent_late": st(0.70), "weeks_at_min": 0.9,
            "account": {"cagr": 0.30, "max_dd": -0.10}, "by_strategy": {}, "_topups": bt}
    left = bt.iloc[20:].copy()                                                            # 20 winners no longer needed: 40 of 80 won
    new = {"aplus": st(0.82), "topups": st(0.50, 80), "sent": st(0.72), "sent_late": st(0.72), "weeks_at_min": 0.92,
           "account": {"cagr": 0.33, "max_dd": -0.10}, "by_strategy": {"R_X": st(0.85)}, "_topups": left}
    ok, checks = CB.promote_gate(base, new, "R_X")
    tu = next(c for c in checks if c["key"] == "topup_win")
    assert tu["like_for_like"] == 0.5 and tu["same_trades"] == 80 and tu["no_longer_sent_as_top_ups"] == 20 and tu["ok"] and ok
    # a candidate that brings in worse top-ups still fails: 30 new losers beside the same 80
    bad = pd.concat([left, pd.DataFrame([("N%02d" % i, d, True, -0.02) for i in range(30)], columns=bt.columns)])
    ok2, checks2 = CB.promote_gate(base, dict(new, topups=st(40 / 110, 110), _topups=bad), "R_X")
    assert not ok2 and not next(c for c in checks2 if c["key"] == "topup_win")["ok"]
    # and a fall in the A+ or every-setup win rate is never excused
    ok3, _ = CB.promote_gate(base, dict(new, sent=st(0.69)), "R_X")
    assert not ok3
