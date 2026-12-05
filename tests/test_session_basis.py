"""23/5 timing study: prices outside regular hours are put on the daily bars' dividend and split basis first.

Dec 5, 2026, the launch check of the 60-day backfill: the session bars are the prices that traded, the daily bars are
adjusted for the dividends and splits paid since. The median ticker's regular-session close is 0.05% from the daily
close (the 4 PM auction against the last half-hour), but 114 tickers sit more than 1% apart for weeks (shipping
companies and mortgage REITs 3-7% before their dividends, EMBJ 4x before its reverse split). Compared as they are, a
pre-market price on one basis against a limit, target or stop on the other would invent fills and exits that never
happened, so the study scales the sessions outside regular hours by the ratio of the two closes (a centered 5-day
median per ticker, 1 within 0.2%).
"""
import numpy as np
import pandas as pd

from engine import sessions as SS
from tests.test_timing_study import _one_setup


def _sessions(idx, ticker, reg_close, pre_low):
    rows = []
    for i, d in enumerate(idx):
        c = reg_close(i)
        rows.append({"date": d, "ticker": ticker, "session": "regular", "open": c, "high": c, "low": c, "close": c,
                     "volume": 1000, "bars": 13})
        lo = pre_low(i)
        rows.append({"date": d, "ticker": ticker, "session": "pre", "open": lo, "high": lo, "low": lo, "close": lo,
                     "volume": 0, "bars": 4})
    return pd.DataFrame(rows)


def test_a_dividend_step_is_kept_and_the_closing_auction_is_not_a_basis():
    ind, idx, _ = _one_setup()                                    # daily closes 100 every day
    ex = 10                                                       # a 4% dividend went ex on idx[10]: before it the
    df = _sessions(idx, "AAA", lambda i: 100 / 0.96 if i < ex else 100.0, lambda i: 99.0)   # traded prices were higher
    noise = np.random.default_rng(1).normal(0, 0.0008, len(idx))
    df = pd.concat([df, _sessions(idx, "BBB", lambda i: 100 * (1 + noise[i]), lambda i: 99.0)], ignore_index=True)
    ind["close"]["BBB"] = 100.0
    f = SS.basis(df, ind)
    aaa = f.xs("AAA")
    assert np.allclose(aaa.iloc[:ex], 0.96) and np.allclose(aaa.iloc[ex:], 1.0)   # the step lands on the ex-date
    assert (f.xs("BBB") == 1.0).all()                                             # auction noise: same basis
    out, n = SS.align(df, ind)
    pre = out[(out["ticker"] == "AAA") & (out["session"] == "pre")]["low"].to_numpy()
    assert np.allclose(pre[:ex], 99.0 * 0.96) and np.allclose(pre[ex:], 99.0) and n == ex
    assert out[out["session"] == "regular"]["close"].equals(df[df["session"] == "regular"]["close"])


def test_a_reverse_split_does_not_invent_a_pre_market_fill():
    ind, idx, a = _one_setup()                                    # limit 98 against daily lows of 99: unfilled
    # before a 1-for-4 reverse split the stock traded near 25; the daily bars show it near 100
    df = _sessions(idx, "AAA", lambda i: 25.0, lambda i: 24.9)    # 24.9 is 99.6 on the daily basis
    for col in ("open", "high", "low", "close"):                  # stored as float32, like the feed's files
        df[col] = df[col].astype("float32")
    assert SS.timed(a, ind, SS.index(df, {"AAA"}), "extended", "regular")["status"] == "closed"   # the false fill
    out, n = SS.align(df, ind)
    assert n == len(idx)
    assert SS.timed(a, ind, SS.index(out, {"AAA"}), "extended", "regular")["status"] == "unfilled"
    # a real pre-market dip under the limit still fills, at the limit on the daily basis
    df2 = _sessions(idx, "AAA", lambda i: 25.0, lambda i: 24.25 if i == 5 else 24.9)   # 97.0 on the daily basis
    r = SS.timed(a, ind, SS.index(SS.align(df2, ind)[0], {"AAA"}), "extended", "regular")
    assert (r["status"], r["fill_seg"], r["fill"]) == ("closed", "pre", 97.0)
