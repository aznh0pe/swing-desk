import sys; sys.path.insert(0,'/home/claude/work/sprint')
from h import *
def sp(uni, conds, ex='sma5', hold=7, stop=3.0, target=1.5, mc=("bull_calm",)):
    return {"id": "R_TX", "label": "x", "family": "x", "about": "x", "universe": uni, "conditions": conds, "entry": {"kind": "close"},
            "stop": {"atr": stop}, "target": {"atr": target}, "exit": ex, "max_hold": hold, "valid_days": 1, "market_conditions": list(mc)}
N = lambda n=0.04, d=4: [f"tdom_rev <= {d}", f"nh52 <= {n}"]
three = ["close > sma200", "close > sma50", "rs_pct > 0.7", "close < close[1]", "close[1] < close[2]", "close[2] < close[3]"]
V = {
 'A 3down leader, N.04 T4, sma5':        sp("stock", N() + three),
 'A2 same, N.028':                        sp("stock", N(0.028) + three),
 'A3 same, T3':                           sp("stock", N(0.04, 3) + three),
 'A4 same, target 2.5':                   sp("stock", N() + three, target=2.5),
 'A5 same, prev_high exit':               sp("stock", N() + three, ex='prev_high'),
 'A6 same, hold 9':                       sp("stock", N() + three, hold=9),
 'A7 same, rs>.5':                        sp("stock", N() + ["close > sma200", "close > sma50", "rs_pct > 0.5", "close < close[1]", "close[1] < close[2]", "close[2] < close[3]"]),
 'A8 2 down closes':                      sp("stock", N() + ["close > sma200", "close > sma50", "rs_pct > 0.7", "close < close[1]", "close[1] < close[2]"]),
 'B weak close leader (Nov design)+N':    sp("stock", N() + ["rs_pct >= 0.8", "close > sma50", "close < close[1]", "rsi2 < 20"], hold=6),
 'C uptrend rsi2<15':                     sp("stock", N() + ["close > sma200", "rsi2 < 15"]),
 'C2 uptrend rsi2<15 above sma50':        sp("stock", N() + ["close > sma200", "close > sma50", "rsi2 < 15"]),
 'D etf dip':                             sp("etf",   N() + ["close > sma200", "close < sma5", "rsi2 < 30", "is_lev < 0.5"]),
 'E any below sma5 above sma50, rs>.7':   sp("stock", N() + ["close > sma200", "close > sma50", "rs_pct > 0.7", "close < sma5"]),
}
only = sys.argv[1:]
for k, s in V.items():
    if only and not any(k.startswith(o) for o in only): continue
    t = trades(s)
    if t is None: print(k, 'none'); continue
    a, b = two(t); q = t[~t.has.fillna(False).astype(bool)]; c, d = two(q)
    f = t[t.filled & t.ret.notna()]
    yr = f.assign(y=f.signal_date.dt.year).groupby('y').ret.agg(lambda x: (x > 0).mean()); n = f.assign(y=f.signal_date.dt.year).groupby('y').size()
    wy = yr[n >= 15]
    print(f"{k:38} {fmt(a, b)}\n{'':38} no-A+ days: tr d={c['days']} w={c['win']:.3f} pf={c['pf']:.2f} | oos d={d['days']} w={d['win']:.3f} pf={d['pf']:.2f} | worst years {', '.join(f'{y}:{v:.2f}' for y, v in wy.nsmallest(3).items())} | worst trade {f.ret.min()*100:.0f}%", flush=True)
