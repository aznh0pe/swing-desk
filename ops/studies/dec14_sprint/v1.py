import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
def spec(extra=(), rs=0.7, b=0.09, t=2, hold=8, stop=3.0, uni="stock", base=None):
    conds = (base or [f"rs_pct >= {rs}", "close > sma200", "open < low[1]", "close > open", "close > low[1]"]) + [f"(breadth50 - breadth50[5]) >= {b}"] + list(extra)
    return {"id": "R_VX", "label": "x", "family": "x", "about": "x", "source": {"title": "Swing Desk own design", "url": "https://github.com/aznh0pe/swing-desk"}, "universe": uni,
            "conditions": conds, "entry": {"kind": "close"}, "stop": {"atr": stop}, "target": {"atr": t}, "exit": "high7", "max_hold": hold, "valid_days": 1, "market_conditions": ["bull_calm"]}
V = {
 'base rs.7 b.09 t2 h8': spec(),
 'hold 10': spec(hold=10),
 'hold 10, t3': spec(hold=10, t=3),
 'close>close[1]': spec(["close > close[1]"]),
 'close>close[1], hold 10': spec(["close > close[1]"], hold=10),
 'ibs>=0.6': spec(["ibs >= 0.6"]),
 'ibs>=0.6 hold 10': spec(["ibs >= 0.6"], hold=10),
 'above sma50': spec(["close > sma50"]),
 'above sma50, hold 10': spec(["close > sma50"], hold=10),
 'b.11 hold 10': spec(b=0.11, hold=10),
 'b.075 hold 10': spec(b=0.075, hold=10),
 'rs.8 hold 10': spec(rs=0.8, hold=10),
 'rs.6 hold 10': spec(rs=0.6, hold=10),
 'stop 3.5 hold 10': spec(stop=3.5, hold=10),
 'sma50>sma200, hold 10': spec(["sma50 > sma200"], hold=10),
 'all universe rs n/a hold 10': spec(uni="all", hold=10, base=["close > sma200", "open < low[1]", "close > open", "close > low[1]"]),
 'low<low[1] reclaim (no gap) hold 10': spec(hold=10, base=["rs_pct >= 0.7", "close > sma200", "low < low[1]", "close > open", "close > close[1]"]),
}
for k, sp in V.items():
    t = trades(sp); a, b = two(t)
    q = t[~t.has.fillna(False)]; c, d = two(q)
    yr = t[t.filled].assign(y=lambda x: x.signal_date.dt.year).groupby('y').ret.agg(lambda x: (x > 0).mean()); n = t[t.filled].assign(y=lambda x: x.signal_date.dt.year).groupby('y').signal_date.nunique()
    wy = yr[n >= 5].min()
    print(f"{k:36} {fmt(a, b)} | worst yr {wy:.2f} | no-A+ days: tr {c['days']}d w={c['win']:.3f} oos {d['days']}d w={d['win']:.3f} pf={d['pf']:.2f}", flush=True)
