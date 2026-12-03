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
