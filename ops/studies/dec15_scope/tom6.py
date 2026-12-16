import sys; sys.path.insert(0,'/home/claude/work/sprint')
from h import *
def sp(uni, conds, ex='prev_high', hold=7, stop=3.0, target=2.0, mc=("bear_calm",)):
    return {"id": "R_TX", "label": "x", "family": "x", "about": "x", "universe": uni, "conditions": conds, "entry": {"kind": "close"},
            "stop": {"atr": stop}, "target": {"atr": target}, "exit": ex, "max_hold": hold, "valid_days": 1, "market_conditions": list(mc)}
g = ["tdom_rev <= 6", "close > open", "close < sma5"]
V = {
 'v1 atr<4%':                 sp("all", g + ["atr_pct < 0.04"]),
 'v2 atr<4% rs>.5':           sp("all", g + ["atr_pct < 0.04", "rs_pct > 0.5"]),
 'v3 atr<4% dv20>100M':       sp("all", g + ["atr_pct < 0.04", "dv20 > 100000000"]),
 'v4 atr<3%':                 sp("all", g + ["atr_pct < 0.03"]),
 'v5 atr<4% above sma50':     sp("all", g + ["atr_pct < 0.04", "close > sma50"]),
 'v6 atr<4% rs>.6 dv>50M':    sp("all", g + ["atr_pct < 0.04", "rs_pct > 0.6", "dv20 > 50000000"]),
 'v7 atr<3% rs>.5':           sp("all", g + ["atr_pct < 0.03", "rs_pct > 0.5"]),
}
for k, s in V.items():
    t = trades(s); a, b = two(t); f = t[t.filled & t.ret.notna()]
    yr = f.assign(y=f.signal_date.dt.year).groupby('y').ret.agg(lambda x: (x > 0).mean()); n = f.assign(y=f.signal_date.dt.year).groupby('y').size()
    wy = yr[n >= 15]
    print(f"{k:24} {fmt(a, b)} | per day {a['n']/max(1,a['days']):.0f}/{b['n']/max(1,b['days']):.0f} | worst yrs {', '.join(f'{y}:{v:.2f}/{n[y]}' for y, v in wy.nsmallest(2).items())} | worst {f.ret.min()*100:.0f}%", flush=True)
