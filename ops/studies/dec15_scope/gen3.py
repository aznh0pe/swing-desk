import sys; sys.path.insert(0,'/home/claude/work/sprint')
from h import *
from b2 import mk
MC = ("bear_calm", "bull_stress", "bear_stress")
T = {
 'x_dip20':   ("all",   ["rsi2 < 20"]),
 'x_green':   ("all",   ["close > open", "close < sma5"]),
 'x_gaprec':  ("all",   ["open < low[1]", "close > open", "close > low[1]"]),
 'x_up':      ("all",   ["close > close[1]", "ibs > 0.6", "close > sma20"]),
}
for name, (uni, conds) in T.items():
    for ex, hold in (('sma5', 7), ('prev_high', 7), ('high7', 10)):
        if name in ('x_gaprec', 'x_up') and ex != 'high7': continue
        if name == 'x_dip20' and ex == 'high7': continue
        t = trades(mk("R_TX", uni, conds, {"kind": "close"}, ex, hold, 3.0, 2.0, 1, MC))
        if t is None: print(name, ex, 'none'); continue
        t.to_pickle(f'/home/claude/work/sprint/{name}_{ex}.pkl')
        print(name, ex, len(t), 'fill', round(float(t.filled.mean()), 3)); overview(t, f'{name} {ex}')
