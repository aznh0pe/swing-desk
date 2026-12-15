import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
from b2 import mk, L
T = {
 'etf_wk4':  ("etf",   ["close > sma200", "ret5 < -0.04"]),
 'etf_wk3u': ("etf",   ["close > sma200", "ret5 < -0.03", "is_lev < 0.5"]),
 'ldr_wk6':  ("stock", ["close > sma200", "rs_pct > 0.7", "ret5 < -0.06"]),
 'ldr_wk8':  ("stock", ["close > sma200", "rs_pct > 0.7", "ret5 < -0.08"]),
 '3down50':  ("stock", ["close > sma200", "close > sma50", "close < close[1]", "close[1] < close[2]", "close[2] < close[3]", "rs_pct > 0.7"]),
 'rsi2_5':   ("all",   ["close > sma200", "rsi2 < 5", "rs_pct > 0.6"]),
 '10dhigh':  ("stock", ["close > sma200", "close >= hh10", "rs_pct > 0.85", "ibs > 0.7"]),
 'ema20':    ("stock", ["close > sma200", "adx14 > 25", "low <= ema20", "close > ema20", "close > open", "rs_pct > 0.7"]),
 'accum':    ("stock", ["close > sma200", "close/close[1] > 1.04", "vol_ratio > 1.8", "ibs > 0.7"]),
 'tsoup':    ("stock", ["close > sma200", "low < ll20[1]", "close > ll20[1]", "rs_pct > 0.5"]),
 'insdown':  ("stock", ["close > sma200", "high < high[1]", "low > low[1]", "close[1] < close[2]", "rs_pct > 0.7", "rsi2 < 40"]),
 'etf_ibs_wk': ("etf", ["close > sma200", "ibs < 0.2", "ret5 < -0.02"]),
}
rows = []
for name, (uni, conds) in T.items():
    for ex, hold in (('sma5', 7), ('high7', 8), ('prev_high', 7)):
        try:
            t = trades(mk("R_TX", uni, conds, {"kind": "close"}, ex, hold))
        except Exception as e:
            print(name, 'ERR', str(e)[:200]); break
        if t is None: print(name, 'none'); break
        t.to_pickle(f'/home/claude/work/sprint/t_{name}_{ex}.pkl')
        q = t[~t.has.fillna(False)]
        a, b = two(q)
        print(f"{name:11} {ex:9}", fmt(a, b), flush=True)
