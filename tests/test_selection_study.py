"""Dec 2, 2026: the live study of the two weak spots (top picks behind the setups ranked below them; limit orders
filling less than tested) separates a day mix from a ranking fault and a price that never came down from an order
that was not filled."""
import numpy as np
import pandas as pd

from engine import selection_study as SS


def _r(day, group, ret, grade="A+", rank=None, score=80.0, **feats):
    return {"id": f"{day}-{group}-{ret}", "day": day, "ticker": "T", "strategy": "S", "grade": grade, "tier": "core",
            "group": group, "rank": rank, "score": score, "win_pct": 80.0, "model_win_pct": 80.0, "sector": None,
            "condition": "calm", "at_close": False, "entry": 10.0, "status": None, "trade_id": None,
            "withdrawn": False, "missed": False, "shadow": "closed", "fill": 10.0, "ret": ret, "reason": "signal",
            "feats": feats}


def test_a_day_mix_is_not_read_as_a_ranking_fault():
    rows = []
    # one crowded day where everything won, and three quiet days with only top picks, which lost
    rows += [_r("2026-11-20", "first", 0.03, rank=i) for i in (1, 2, 3)]
    rows += [_r("2026-11-20", "next", 0.03, rank=i) for i in (4, 5)]
    rows += [_r("2026-11-20", "optional", 0.02) for _ in range(20)]
    rows += [_r(d, "first", -0.02, rank=1) for d in ("2026-11-25", "2026-11-30", "2026-12-01")]
    rep = SS.ranking(rows)
    assert rep["groups"]["first"]["win_rate"] == 0.5 and rep["groups"]["optional"]["win_rate"] == 1.0
    sd = rep["same_day"]                      # inside the same day the top picks were level with the rest
    assert sd["days"] == 1 and sd["first"]["win_rate"] == 1.0 and sd["below"]["win_rate"] == 1.0
    assert rep["sparse_days_<=8"]["days"] == 3 and rep["crowded_days_>8"]["days"] == 1


def test_fills_tell_a_price_that_never_came_down_from_an_order_not_filled():
    idx = pd.to_datetime(["2026-11-30", "2026-12-01"])
    cols = ["AAA", "BBB", "CCC"]
    low = pd.DataFrame([[9.0, 9.0, 9.0], [9.8, 10.2, 10.0]], index=idx, columns=cols)
    ind = {"low": low, "open": low + 0.5, "high": low + 1.0, "close": low + 0.6,
           "atr10": pd.DataFrame(1.0, index=idx, columns=cols)}
    rows = []
    for tk, status in (("AAA", "filled"), ("BBB", "unfilled"), ("CCC", "placed")):
        r = _r("2026-12-01", "first", None)
        r.update(ticker=tk, status=status, entry=10.0, shadow="unfilled" if tk != "AAA" else "closed")
        rows.append(r)
    rep = SS.fills(rows, ind, {"S": 0.8})
    reach = {o["ticker"]: o["reach"] for o in rep["orders"]}
    assert reach == {"AAA": "through", "BBB": "never", "CCC": "touch"}
    assert rep["owner_fill_rate"] == round(1 / 3, 3) and rep["tested_fill_rate_same_strategies"] == 0.8
    assert rep["never_reached_by_atr"] == [0.2]
    assert rep["traded_through_if_limit_higher"]["limit +0.3 ATR"] == 1.0
    assert np.isclose(rep["traded_through_if_limit_higher"]["limit +0.05 ATR"], 2 / 3, atol=1e-3)


def test_the_daily_selection_check_judges_the_ranking_inside_the_same_day():
    """Dec 2, 2026: top picks 65% of 20 against optional A+ 96% of 158 read as a ranking fault, but optional setups
    exist only on crowded days that all bounced; on the days with both, the top picks earned more."""
    from engine import calibrate as C
    alerts, shadow = [], []
    def add(i, day, rank, r):
        alerts.append({"id": i, "valid_for": day, "rank": rank, "also_qualified": rank is None})
        shadow.append({"alert_id": i, "status": "closed", "fill": 100.0, "exit": 100.0 * (1 + r)})
    for d in range(12):                                    # crowded days: everything bounces, top picks a bit more
        day = f"2026-11-{10 + d:02d}"
        add(f"f{d}", day, 1, 0.03)
        for k in range(10):
            add(f"o{d}-{k}", day, None, 0.02)
    for d in range(10):                                    # quiet days: a lone top pick, often a loss
        add(f"q{d}", f"2026-10-{10 + d:02d}", 1, 0.02 if d < 4 else -0.02)
    sc = C.pick_scorecard(alerts, shadow)
    assert sc["first"]["n"] == 22 and sc["first"]["win_rate"] < sc["optional"]["win_rate"] - 0.25   # the mixed view
    assert sc["same_day"] == {"days": 12, "first_ahead_days": 12, "first": {"n": 12, "wins": 12, "win_rate": 1.0, "avg_ret": 0.03},
                              "below": {"n": 120, "wins": 120, "win_rate": 1.0, "avg_ret": 0.02}}
    assert sc["quiet_days"]["n"] == 10 and sc["quiet_days"]["wins"] == 4
    line = C.pick_scorecard_line(sc)
    assert "ahead on 12 of 12 days" in line and "quiet days with only top picks they won 4 of 10" in line
    assert "up for review" not in line                    # not a ranking fault


def test_the_fill_line_tells_a_market_that_never_came_down_from_an_execution_miss():
    from engine import learnlog as LL, strategies as S
    P = S.params_with_defaults(None)
    lim = [{"type": "entry", "id": f"L{i}", "ticker": f"T{i}", "valid_for": f"2026-11-{20 + i % 3}", "entry": 10.0,
            "strategy": "MR_STRETCH", "status": "filled" if i < 6 else "unfilled", "order": "Buy LIMIT $10.00, day order"}
           for i in range(12)]
    shadow = [{"alert_id": a["id"], "status": "closed" if a["status"] == "filled" else "unfilled", "fill": 10.0, "exit": 10.3}
              for a in lim]
    doc = LL.portfolio_stats(lim, shadow, [], [], "2026-12-02", P, {"MR_STRETCH": 0.8})
    msg = next(x for x in doc["lessons"] if x.startswith("Your limit orders filled"))
    assert "nothing to change on your side" in msg and "go in before the open" not in msg and "6 of 6" in msg
    shadow[-1]["status"] = "closed"                        # this one traded through and still did not fill
    doc = LL.portfolio_stats(lim, shadow, [], [], "2026-12-02", P, {"MR_STRETCH": 0.8})
    msg = next(x for x in doc["lessons"] if x.startswith("Your limit orders filled"))
    assert "1 traded through it and still did not fill" in msg and "nothing to change" not in msg


def test_the_daily_review_keeps_the_study_in_its_journal():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "engine" / "calibrate.py").read_text()
    assert '"by_pick": picks, "selection_study": sel_study,' in src
    assert "measurement only: a failure never costs a review" in src


def test_the_weekly_recalibration_keeps_the_both_period_evidence():
    rows = []
    for d, per in (("2015-03-02", 1), ("2015-03-03", 1), ("2024-03-04", 2), ("2024-03-05", 2)):
        for i in range(6):
            rows.append({"signal_date": pd.Timestamp(d), "ticker": f"T{i}", "score": 90 - i, "p": 0.8, "filled": i != 5,
                         "ret": 0.03 if i < 3 else -0.01, "vix_ratio": 1.2, "spy_ret5": -0.04})
    rep = SS.backtest_check(pd.DataFrame(rows), "2022-01-01", 50, 0.76)
    for per in ("2008-2021", "2022-now"):
        assert rep[per]["top3"] == {"signals": 6, "days": 2, "fill": 1.0, "win": 1.0, "avg": 0.03}
        assert rep[per]["rest"]["win"] == 0.0 and rep[per]["rest"]["fill"] == round(4 / 6, 3)
        assert rep[per]["fear_spike_selloff"]["signals"] == 12
    assert "error" in SS.backtest_check(pd.DataFrame({"score": [1]}), "2022-01-01", 50, 0.76)
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "engine" / "calibrate.py").read_text()
    assert 'out["selection_check"] = SSY.backtest_check(all_tr, split, sc, pw)' in src
