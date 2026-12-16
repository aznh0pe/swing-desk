import sys; sys.path.insert(0,'/home/claude/work/sprint')
from h import *
from tom3 import sp
BC, BS, BB = ("bear_calm",), ("bear_stress",), ("bear_calm", "bear_stress")
T = lambda d=4: [f"tdom_rev <= {d}"]
V = {
 'G green dip, all, bear both, prev_high':     sp("all", T() + ["close > open", "close < sma5"], ex='prev_high', mc=BB),
 'G1 same, bear_calm only':                    sp("all", T() + ["close > open", "close < sma5"], ex='prev_high', mc=BC),
 'G2 same, bear_stress only':                  sp("all", T() + ["close > open", "close < sma5"], ex='prev_high', mc=BS),
 'G3 green dip sma5 exit, both':               sp("all", T() + ["close > open", "close < sma5"], ex='sma5', mc=BB),
 'G4 green dip, T2, both':                     sp("all", T(2) + ["close > open", "close < sma5"], ex='prev_high', mc=BB),
 'G5 green dip, T6, both':                     sp("all", T(6) + ["close > open", "close < sma5"], ex='prev_high', mc=BB),
 'G6 green dip + rsi2<30, both':               sp("all", T() + ["close > open", "close < sma5", "rsi2 < 30"], ex='prev_high', mc=BB),
 'G7 green dip, above sma200, both':           sp("all", T() + ["close > open", "close < sma5", "close > sma200"], ex='prev_high', mc=BB),
 'G8 green dip, rs>.6, both':                  sp("all", T() + ["close > open", "close < sma5", "rs_pct > 0.6"], ex='prev_high', mc=BB),
 'G9 green dip, etf, both':                    sp("etf", T() + ["close > open", "close < sma5", "is_lev < 0.5"], ex='prev_high', mc=BB),
 'H rsi2<20 dip, sma5, both':                  sp("all", T() + ["rsi2 < 20"], ex='sma5', mc=BB),
 'H1 rsi2<10 dip, sma5, both':                 sp("all", T() + ["rsi2 < 10"], ex='sma5', mc=BB),
 'H2 rsi2<20, bear_stress':                    sp("all", T() + ["rsi2 < 20"], ex='sma5', mc=BS),
 'H3 rsi2<20 rs>.6, both':                     sp("all", T() + ["rsi2 < 20", "rs_pct > 0.6"], ex='sma5', mc=BB),
 'Z green dip NOT month end (tdom_rev>=6), both': sp("all", ["tdom_rev >= 6", "tdom >= 4", "close > open", "close < sma5"], ex='prev_high', mc=BB),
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
    print(f"{k:44} {fmt(a, b)}\n{'':44} no-A+ days: tr d={c['days']} w={c['win']:.3f} pf={c['pf']:.2f} | oos d={d['days']} w={d['win']:.3f} pf={d['pf']:.2f} | worst years {', '.join(f'{y}:{v:.2f}/{n[y]}' for y, v in wy.nsmallest(4).items())} | worst trade {f.ret.min()*100:.0f}%", flush=True)
