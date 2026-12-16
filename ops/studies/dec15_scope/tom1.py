import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
import h
mk = h.ind()['market']
D = DAYS.join(M[MF]).join(mk[['breadth50']])
D['b50c5'] = D.breadth50 - D.breadth50.shift(5)
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):5d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f}"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
for name in sys.argv[1:]:
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date','filled','ret']]
    t = t[t.filled & t.ret.notna()].join(D[['cond','has','nh52','b50_min20','tdom_rev','tdom','b50c5','spy_dd252','spy_since_high','nl52_max10','nhnl']], on='signal_date')
    t = t[t.cond == 'bull_calm']; t['yr'] = t.signal_date.dt.year
    print('==', name, 'calm bull, all days:', both(t))
    print(' -- T window (with N<=.028 | W<=.32)')
    S = (t.nh52 <= 0.0277) | (t.b50_min20 <= 0.3227)
    for k in (1, 2, 3, 4, 5, 6, 8):
        print(f'    tdom_rev<={k}:', both(t[S & (t.tdom_rev <= k)]))
    print('    tdom<=3 (first days):', both(t[S & (t.tdom <= 3)]))
    print('    mid-month (tdom 6-14):', both(t[S & (t.tdom >= 6) & (t.tdom <= 14)]))
    T = t.tdom_rev <= 4
    print(' -- N threshold (with T, N only)')
    for x in (0.015, 0.02, 0.028, 0.04, 0.06, 0.08):
        print(f'    nh52<={x}:', both(t[T & (t.nh52 <= x)]))
    print(' -- W threshold (with T, W only)')
    for x in (0.24, 0.28, 0.32, 0.36, 0.40, 0.45):
        print(f'    b50_min20<={x}:', both(t[T & (t.b50_min20 <= x)]))
    print(' -- other "not extended" proxies with T')
    for nm, m in (('spy_dd252<=-3%', t.spy_dd252 <= -0.03), ('spy_dd252<=-2%', t.spy_dd252 <= -0.02), ('spy_since_high>=10', t.spy_since_high >= 10), ('spy_since_high>=20', t.spy_since_high >= 20), ('nhnl<=.02', t.nhnl <= 0.02), ('T only', t.tdom_rev >= 0)):
        print(f'    {nm}:', both(t[T & m]))
    g = t[T & S]
    print(' -- (N|W)&T by year win/n/days:', ' '.join(f"{y}:{(x.ret>0).mean():.2f}/{len(x)}/{x.signal_date.nunique()}" for y, x in g.groupby('yr')))
    print('    no-A+ non-broadening days:', both(g[(~g.has.fillna(False).astype(bool)) & ~(g.b50c5 >= 0.09)]))
