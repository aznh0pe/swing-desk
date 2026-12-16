import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
D = DAYS.join(M[MF])
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):6d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f}"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
for name in ('x_dip20_sma5', 'x_green_prev_high', 'pool'):
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date','filled','ret']]
    t = t[t.filled & t.ret.notna()].join(D[['cond','has','nh52','tdom_rev','tdom']], on='signal_date')
    print('==', name)
    for c in ('bull_calm', 'bull_stress', 'bear_calm', 'bear_stress'):
        q = t[t.cond == c]
        if len(q) < 500: continue
        print(f'  {c:11} last5 :', both(q[q.tdom_rev <= 4])); print(f'  {c:11} mid   :', both(q[(q.tdom >= 6) & (q.tdom_rev >= 6)])); print(f'  {c:11} first3:', both(q[q.tdom <= 3]))
