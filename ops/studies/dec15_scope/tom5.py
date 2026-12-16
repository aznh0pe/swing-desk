import sys; sys.path.insert(0,'/home/claude/work/sprint')
from h import *
def sp(uni, conds, ex='sma5', hold=7, stop=3.0, target=1.5, mc=("bull_calm",)):
    return {"id": "R_TX", "label": "x", "family": "x", "about": "x", "universe": uni, "conditions": conds, "entry": {"kind": "close"},
            "stop": {"atr": stop}, "target": {"atr": target}, "exit": ex, "max_hold": hold, "valid_days": 1, "market_conditions": list(mc)}
BC = ("bear_calm",)
T = lambda d=4: [f"tdom_rev <= {d}"]
g = ["close > open", "close < sma5"]
V = {
 'G1 base (all, T4, prev_high)':   sp("all", T() + g, ex='prev_high', mc=BC),
 'T2':                             sp("all", T(2) + g, ex='prev_high', mc=BC),
 'T3':                             sp("all", T(3) + g, ex='prev_high', mc=BC),
 'T6':                             sp("all", T(6) + g, ex='prev_high', mc=BC),
 'etf only':                       sp("etf", T() + g + ["is_lev < 0.5"], ex='prev_high', mc=BC),
 'stock rs>.7':                    sp("stock", T() + g + ["rs_pct > 0.7"], ex='prev_high', mc=BC),
 'stock rs>.7 above sma50':        sp("stock", T() + g + ["rs_pct > 0.7", "close > sma50"], ex='prev_high', mc=BC),
 'rsi2<40':                        sp("all", T() + g + ["rsi2 < 40"], ex='prev_high', mc=BC),
 'liquid big (dv20 top)':          sp("all", T() + g + ["dv20 > 150000000"], ex='prev_high', mc=BC),
 'low vol names atr<2.5%':         sp("all", T() + g + ["atr_pct < 0.025"], ex='prev_high', mc=BC),
 'hold 9':                         sp("all", T() + g, ex='prev_high', hold=9, mc=BC),
 'sma5 exit':                      sp("all", T() + g, ex='sma5', mc=BC),
 'target 2.5':                     sp("all", T() + g, ex='prev_high', target=2.5, mc=BC),
 'stop 2.5':                       sp("all", T() + g, ex='prev_high', stop=2.5, mc=BC),
 'no green (close<sma5 only)':     sp("all", T() + ["close < sma5"], ex='prev_high', mc=BC),
 'control mid-month':              sp("all", ["tdom_rev >= 6", "tdom >= 4"] + g, ex='prev_high', mc=BC),
}
for k, s in V.items():
    t = trades(s)
    if t is None: print(k, 'none'); continue
    a, b = two(t); f = t[t.filled & t.ret.notna()]
    yr = f.assign(y=f.signal_date.dt.year).groupby('y').ret.agg(lambda x: (x > 0).mean()); n = f.assign(y=f.signal_date.dt.year).groupby('y').size()
    wy = yr[n >= 15]
    print(f"{k:28} {fmt(a, b)} | worst yrs {', '.join(f'{y}:{v:.2f}/{n[y]}' for y, v in wy.nsmallest(3).items())} | worst {f.ret.min()*100:.0f}%", flush=True)
