import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
t = pd.read_pickle('/home/claude/work/sprint/uni_close_high7.pkl'); t = t[t.cond == 'bull_calm']
def show(lab, g):
    a, b = two(g); print(f'{lab:60}', fmt(a, b))
for thr in (0.075, 0.10, 0.125):
    g = t[t.mkt_breadth50_chg5 >= thr]
    show(f'breadth>={thr} all', g)
    show(f'  ETF unlev', g[(g.is_etf > 0.5) & (g.is_lev < 0.5)])
    show(f'  ETF unlev, no A+ day', g[(g.is_etf > 0.5) & (g.is_lev < 0.5) & (~g.has.fillna(False))])
    show(f'  ETF lev', g[(g.is_lev > 0.5)])
    show(f'  ETF unlev above sma50, close<10d high', g[(g.is_etf > 0.5) & (g.is_lev < 0.5) & (g.dist50 > 0) & (g.c_hh20 < 0)])
    show(f'  stock rs>=0.8 above 50d', g[(g.is_etf < 0.5) & (g.rs_pct >= 0.8) & (g.dist50 > 0)])
    show(f'  stock rs>=0.8 above 50d, down day', g[(g.is_etf < 0.5) & (g.rs_pct >= 0.8) & (g.dist50 > 0) & (g.r1 < 0)])
    show(f'  stock rs>=0.8, up day ibs>0.7', g[(g.is_etf < 0.5) & (g.rs_pct >= 0.8) & (g.r1 > 0) & (g.ibs > 0.7)])
    show(f'  any, low<prev low & close>open', g[(g.low_lt > 0.5) & (g.body_atr > 0)])
    show(f'  any, low<prev low & close>open, no A+ day', g[(g.low_lt > 0.5) & (g.body_atr > 0) & (~g.has.fillna(False))])
    show(f'  any, body>0.5atr', g[(g.body_atr > 0.5)])
