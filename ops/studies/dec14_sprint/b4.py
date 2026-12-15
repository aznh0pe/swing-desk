import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
from b2 import mk, L
C = {"kind": "close"}
B = {
 'gapreclaim': mk("R_GA", "stock", ["close > sma200", "open < low[1]", "close > open", "close > low[1]", "rs_pct > 0.6"], C, 'high7', 7),
 'gapreclaim_all': mk("R_GB", "all", ["close > sma200", "open < low[1]", "close > open", "close > low[1]"], C, 'high7', 7),
 'sma50hold': mk("R_GC", "stock", ["close > sma200", "low <= sma50*1.005", "close > sma50", "ibs > 0.6", "slope50 > 0"], C, 'high7', 8),
 'sma20hold': mk("R_GD", "stock", ["close > sma200", "close > sma50", "low <= sma20", "close > sma20", "ibs > 0.6", "rs_pct > 0.7"], C, 'high7', 8),
 'upondown': mk("R_GE", "stock", ["close > sma200", "close > close[1]", "ibs > 0.7", "rs_pct > 0.8", "spy < spy[1]"], C, 'high7', 8),
 'lowreclaim': mk("R_GF", "stock", ["close > sma200", "low < low[1]", "close > high[1]", "rs_pct > 0.6"], C, 'high7', 7),
 'outsideup': mk("R_GG", "all", ["close > sma200", "low < low[1]", "close > close[1]", "ibs > 0.75"], C, 'high7', 7),
}
for name, sp in B.items():
    t = trades(sp); t.to_pickle(f'/home/claude/work/sprint/g_{name}.pkl')
    print(f"== {name} {sp['conditions'][1:]}")
    overview(t)
    q = t[~t.has.fillna(False)]
    search(q, min_tr_days=200, min_oos_days=80, need=0.78, top=8, min_pf=1.35)
