"""Volatility term structure leads read year by year (prior-day Cboe values). Dec 16 sprint."""
import sys; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore')
SPLIT = pd.Timestamp('2022-01-01')
DAYS = pd.read_pickle('/tmp/days.pkl'); E = pd.read_pickle('/tmp/nf_macro.pkl')
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):5d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} pf={pos/neg if neg>0 else 99:.2f}"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
def yrs(g): return ' '.join(f"{y%100:02d}:{(x.ret>0).mean():.2f}/{x.signal_date.nunique()}" for y, x in g.groupby(g.signal_date.dt.year) if len(x) >= 20)
def load(name, cond):
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date', 'filled', 'ret']].join(DAYS[['cond', 'has']], on='signal_date', rsuffix='_d')
    t = t[(t.cond == cond) & t.filled & t.ret.notna()].join(E, on='signal_date')
    return t
def edges(cond, f, q):
    dv = E.loc[(DAYS.cond.reindex(E.index) == cond) & (E.index < SPLIT), f].dropna()
    return dv.quantile(q)
for name in ('x_dip20_sma5', 'x_green_prev_high'):
    t = load(name, 'bear_calm'); print('==', name, 'calm bear | base', both(t)); print('     base by year', yrs(t))
    for f, q, side in (('v9d_vix', .2, 'low'), ('vvix', .2, 'low'), ('vvix_chg5', .2, 'low'), ('ts_chg5', .2, 'low'), ('ts', .2, 'low')):
        e = edges('bear_calm', f, q); g = t[t[f] <= e]
        print(f'   {f} <= {e:.3f}: {both(g)}'); print('     ', yrs(g))
    g = t[(t.vvix <= edges('bear_calm', 'vvix', .4)) & (t.ts_chg5 <= edges('bear_calm', 'ts_chg5', .5))]
    print(f'   vvix low 40% & term structure easing: {both(g)}'); print('     ', yrs(g))
for name in ('x_dip20_sma5', 'pool'):
    t = load(name, 'bear_stress'); print('==', name, 'bear selloff | base', both(t)); print('     base by year', yrs(t))
    for f, q, side in (('ts_min20', .8, 'high'), ('skew', .1, 'low'), ('ts', .8, 'high'), ('vvix', .9, 'high')):
        e = edges('bear_stress', f, q); g = t[t[f] >= e] if side == 'high' else t[t[f] <= e]
        print(f"   {f} {'>=' if side == 'high' else '<='} {e:.3f}: {both(g)}"); print('     ', yrs(g))
