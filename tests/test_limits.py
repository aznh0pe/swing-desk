"""Dec 17, 2026: the buy-limit check (engine/limits.py). A limit moves only when the filled trades then win more often
and each signal earns at least as much in both periods, and the desk replay passes the adoption gate, one change at a
time. Made-up strategies and numbers only."""
import copy
import pathlib
import subprocess
import sys

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import calibrate as C, limits as LM, strategies as S  # noqa: E402


def _P():
    return {"strategies": {"R_A": {"entry_kind": "limit_next"}, "R_B": {"entry_kind": "limit_next"}, "R_C": {"entry_kind": "close"},
                           "R_D": {"entry_kind": "limit_next"}, "BUILT": {"k_atr": 0.3}, "BUILT_CLOSE": {"k_atr": 0.0, "entry_kind": "close"}},
            "custom": {"R_A": {"spec": {"entry": {"kind": "limit_next", "price": "close - {k}*atr10"}, "grid": {"k": [0.3, 0.6], "a": [1, 2]},
                                        "params": {"k": 0.3}}, "params": {"k": 0.3, "a": 2}},
                       "R_B": {"spec": {"entry": {"kind": "limit_next", "price": "close - 0.4*atr10"}}},
                       "R_C": {"spec": {"entry": {"kind": "close"}}},
                       "R_D": {"spec": {"entry": {"kind": "limit_next", "price": "low - 0.1*atr10"}}}}}


def test_the_limit_is_read_and_set_where_the_plan_reads_it():
    P = _P()
    assert LM.get_limit(P, "R_A") == 0.3 and LM.get_limit(P, "R_B") == 0.4 and LM.get_limit(P, "BUILT") == 0.3
    assert LM.get_limit(P, "R_C") is None and LM.get_limit(P, "BUILT_CLOSE") is None     # bought at the close: no limit
    assert LM.get_limit(P, "R_D") is None                                                # not a plain offset from the close
    LM.set_limit(P, "R_A", 0.1, "2026-12-17T16:24:00-08:00")
    LM.set_limit(P, "R_B", 0.2)
    LM.set_limit(P, "BUILT", 0.1)
    assert P["custom"]["R_A"]["params"] == {"k": 0.1, "a": 2} and LM.get_limit(P, "R_A") == 0.1
    assert P["custom"]["R_A"]["spec"]["grid"] == {"k": [0.1, 0.3, 0.6], "a": [1, 2]}     # the weekly search can now choose it
    assert P["strategies"]["R_A"]["limit_change"] == {"at": "2026-12-17T16:24:00-08:00", "from": 0.3, "to": 0.1}
    assert P["custom"]["R_B"]["spec"]["entry"]["price"] == "close - 0.2*atr10" and LM.get_limit(P, "R_B") == 0.2
    assert P["strategies"]["BUILT"]["k_atr"] == 0.1 and "limit_change" not in P["strategies"]["BUILT"]
    before = copy.deepcopy(P)
    LM.set_limit(P, "R_D", 0.0)                                                          # a limit the check does not read is left alone
    assert P["custom"]["R_D"] == before["custom"]["R_D"]


def _cell(win, per_signal, trades=500):
    return {"signals": 800, "trades": trades, "fill_rate": 0.6, "win_rate": win, "avg_ret": 0.01, "profit_factor": 2.0, "per_signal": per_signal}


def test_a_new_limit_must_win_more_and_earn_as_much_per_signal_in_both_periods():
    a = {"2008-2021": _cell(0.743, 0.0074), "2022-now": _cell(0.770, 0.0081), "objective": 0.7687}
    up = {"2008-2021": _cell(0.752, 0.0080), "2022-now": _cell(0.776, 0.0090), "objective": 0.7742}
    assert LM.judge(a, up)[0]
    one = {**up, "2022-now": _cell(0.772, 0.0090)}                       # wins more in one period only
    assert not LM.judge(a, one)[0] and "2022-now" in LM.judge(a, one)[1]
    deep = {"2008-2021": _cell(0.760, 0.0068), "2022-now": _cell(0.790, 0.0070), "objective": 0.78}   # better per fill, fewer fills
    assert not LM.judge(a, deep)[0] and "per signal" in LM.judge(a, deep)[1]
    floor = {**up, "objective": 0.45}                                    # under the weekly search's fill or profit floors
    assert not LM.judge(a, floor)[0] and "objective" in LM.judge(a, floor)[1]
    thin = {**up, "2022-now": _cell(0.80, 0.0090, trades=60)}
    assert not LM.judge(a, thin)[0]


def test_changes_are_gated_one_at_a_time_and_a_passenger_is_not_kept(monkeypatch):
    P = _P()
    P["strategies"] = {k: v for k, v in P["strategies"].items() if k in ("R_A", "R_B")}
    rows = [{"strategy": "R_A", "limit": 0.3, "live": {"2008-2021": _cell(0.74, 0.007), "2022-now": _cell(0.77, 0.008)},
             "tried": [{"limit": 0.1, "2008-2021": _cell(0.75, 0.008), "2022-now": _cell(0.78, 0.009), "ok": True}]},
            {"strategy": "R_B", "limit": 0.4, "live": {"2008-2021": _cell(0.70, 0.003), "2022-now": _cell(0.68, 0.003)},
             "tried": [{"limit": 0.2, "2008-2021": _cell(0.706, 0.003), "2022-now": _cell(0.686, 0.003), "ok": True}]}]
    monkeypatch.setattr(LM, "measure", lambda ind, P_, split, now: {"rows": rows, "proposed": {"R_A": 0.1, "R_B": 0.2}})
    monkeypatch.setattr(S, "meta", lambda n, P_=None: {"label": n})

    def replay(ind, P_, split, min_week, acct, return_trades=False):
        a, b = LM.get_limit(P_, "R_A") == 0.1, LM.get_limit(P_, "R_B") == 0.2
        growth = 0.40 + (0.02 if a else 0.0) - (0.015 if b else 0.0)     # R_B alone costs growth; with R_A the pair still beats live
        return {"aplus": {"win_rate": 0.83 + (0.001 if a else 0), "profit_factor": 2.4}, "sent": {"win_rate": 0.82}, "sent_late": {"win_rate": 0.84},
                "weeks_at_min": 0.97, "account": {"cagr": growth, "max_dd": -0.11}}
    monkeypatch.setattr(C, "live_replay", replay)
    rep = LM.check({}, P, 5, {}, now=pd.Timestamp("2026-12-17 19:30", tz="America/Los_Angeles"), log=lambda *a: None)
    assert rep["adopted"] and rep["limits"] == {"R_A": 0.1}              # together they would pass against live: R_B is not kept
    assert LM.get_limit(P, "R_A") == 0.1 and LM.get_limit(P, "R_B") == 0.4
    steps = rep["gate"]["one_at_a_time"]
    assert [x["strategy"] for x in steps] == ["R_A", "R_B"] and steps[1]["passes"] is False and "growth" in steps[1]["missed"][0]
    assert "R_A 0.3 -> 0.1 ATR under the close" in rep["line"] and "Not moved" in rep["line"] and "R_B" in rep["line"]
    # nothing passes: nothing changes and the line says what each missed
    monkeypatch.setattr(LM, "measure", lambda ind, P_, split, now: {"rows": rows[1:], "proposed": {"R_B": 0.2}})
    P2 = _P()
    P2["strategies"] = {k: v for k, v in P2["strategies"].items() if k in ("R_A", "R_B")}
    rep2 = LM.check({}, P2, 5, {}, log=lambda *a: None)
    assert not rep2["adopted"] and LM.get_limit(P2, "R_B") == 0.4 and "nothing changed" in rep2["line"] and "growth" in rep2["line"]


def test_the_check_runs_on_the_data_set_and_respects_the_cooldown(tmp_path):
    from engine import data as D, indicators as I
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_synth.py"), str(tmp_path)], check=True, capture_output=True)
    ind = I.compute(D.load_history(tmp_path), D.load_universe(tmp_path))
    P = S.params_with_defaults(None)
    spec = {"id": "R_TEST_DIP", "label": "Test dip", "family": "Mean reversion", "about": "made up", "universe": "all", "regime": [],
            "conditions": ["rsi2 < 30"], "entry": {"kind": "limit_next", "price": "close - {k}*atr10"}, "exit": "sma5", "max_hold": 6,
            "stop": {"atr": 3}, "target": {"price": "sma5", "min_atr": 0.3, "cap_atr": 4}, "params": {"k": 0.3}, "grid": {"k": [0.3, 0.6]},
            "valid_days": 1}
    from engine import rules as R
    assert not R.validate(spec)
    P.setdefault("custom", {})["R_TEST_DIP"] = {"spec": spec, "params": {"k": 0.3}, "label": "Test dip"}
    for n in P["strategies"]:
        P["strategies"][n]["enabled"] = False
    P["strategies"]["R_TEST_DIP"] = R.strategy_entry(spec, {"k": 0.3}, True)
    now = pd.Timestamp("2026-12-17 19:30", tz="America/Los_Angeles")
    m = LM.measure(ind, P, now=now)
    row = next(r for r in m["rows"] if r["strategy"] == "R_TEST_DIP")
    assert row["limit"] == 0.3 and [t["limit"] for t in row["tried"]] == [0.1, 0.2, 0.4, 0.5]
    shallow, deep = row["tried"][0], row["tried"][3]
    for per in ("2008-2021", "2022-now"):
        if row["live"][per] and shallow[per] and deep[per]:
            assert shallow[per]["trades"] >= row["live"][per]["trades"] >= deep[per]["trades"]      # a shallower limit fills more orders
            # the same signals either way (a filled trade still open at the end of the data is left out of both counts)
            assert abs(shallow[per]["signals"] - row["live"][per]["signals"]) <= 25
    P["strategies"]["R_TEST_DIP"]["limit_change"] = {"at": "2026-12-10T12:00:00-08:00", "from": 0.5, "to": 0.3}
    m2 = LM.measure(ind, P, now=now)
    row2 = next(r for r in m2["rows"] if r["strategy"] == "R_TEST_DIP")
    assert row2["tried"] == [] and "2026-12-10" in row2["why"] and "R_TEST_DIP" not in m2["proposed"]
