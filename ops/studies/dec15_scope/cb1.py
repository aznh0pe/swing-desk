import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
import h
i = h.ind()
exit_ = sys.argv[1] if len(sys.argv) > 1 else 'sma5'
t = pd.read_pickle(f'/home/claude/work/sprint/x_dip20_{exit_}.pkl')
t = t[t.filled & t.ret.notna()].copy()
adv = M['adv']; upv = M['upvol']
for n in (5, 10, 15):
    t[f'advmax{n}'] = adv.rolling(n).max().reindex(t.signal_date).values
    t[f'upvmax{n}'] = upv.rolling(n).max().reindex(t.signal_date).values
ti, tj = t['t'].values.astype(int), t['j'].values.astype(int)
t['vr'] = i['vol_ratio'].values[ti, tj]; t['rsi2v'] = i['rsi2'].values[ti, tj]
t['yr'] = t.signal_date.dt.year
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):5d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f} worst={g.ret.min()*100:+.0f}%"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
bc = t[t.cond == 'bear_calm']
print('exit', exit_, 'bear_calm base:', both(bc))
print('-- thrust definitions (rsi2<20, any volume)')
for nm, m in (('adv>=.85 in 10', bc.advmax10 >= .85), ('adv>=.80 in 10', bc.advmax10 >= .80), ('adv>=.90 in 10', bc.advmax10 >= .90), ('adv>=.85 in 5', bc.advmax5 >= .85), ('adv>=.85 in 15', bc.advmax15 >= .85),
              ('upvol>=.90 in 10', bc.upvmax10 >= .90), ('adv>=.85|upvol>=.9 in 10', (bc.advmax10 >= .85) | (bc.upvmax10 >= .90)), ('NO thrust in 10', ~((bc.advmax10 >= .85) | (bc.upvmax10 >= .90)))):
    print(f'   {nm:26}', both(bc[m]))
th = bc[(bc.advmax10 >= .85)]
print('-- with thrust adv>=.85 in 10: volume and depth')
for vr in (0.6, 0.73, 0.85, 1.0, 9):
    for r in (10, 20):
        g = th[(th.vr <= vr) & (th.rsi2v < r)]
        print(f'   vol_ratio<={vr:<4} rsi2<{r:<2}', both(g))
g = th[(th.vr <= 0.85)]
print('-- chosen-ish (thrust, vol_ratio<=0.85) by block')
for a, b in ((2008, 2011), (2012, 2016), (2017, 2021), (2022, 2023), (2024, 2026)):
    print(f'   {a}-{b}', st(g[(g.yr >= a) & (g.yr <= b)]))
print('   by year win/n:', ' '.join(f"{y}:{(x.ret>0).mean():.2f}/{len(x)}" for y, x in g.groupby('yr')))
print('-- no-A+ days only:', both(g[~g.has.fillna(False).astype(bool)]))
print('-- same rule in other conditions:')
for c in ('bull_stress', 'bear_stress'):
    o = t[(t.cond == c) & (t.advmax10 >= .85) & (t.vr <= 0.85)]
    print(f'   {c:12}', both(o))
