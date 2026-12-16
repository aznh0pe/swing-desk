import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
t = pd.read_pickle('/home/claude/work/sprint/x_dip20_sma5.pkl')
t = t[t.filled & t.ret.notna() & (t.cond == 'bear_calm')].copy()
ti, tj = t['t'].values.astype(int), t['j'].values.astype(int)
for k in ('dn_vol_rel', 'trend_q60', 'nr5', 'atr5_20', 'r20', 'body_atr', 'rel5_spy', 'c_hh252', 'range_atr'):
    t[k] = F[k][ti, tj]
for k in ('up90_10', 'since_down90', 'x_gold20', 'x_bond5', 'breadth20_chg3', 'nh52', 'tdom_rev'):
    t[k] = M[k].reindex(t.signal_date).values
t['yr'] = t.signal_date.dt.year
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):5d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f}"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
def yrs(g): return ' '.join(f"{y}:{(x.ret>0).mean():.2f}/{len(x)}/{x.signal_date.nunique()}d" for y, x in g.groupby('yr'))
C = {
 'low-vol down day (vol<=.73 of 20d avg)': t.dn_vol_rel <= 0.729,
 'low-vol down day <=.85': t.dn_vol_rel <= 0.85,
 'low-vol down day <=1.0': t.dn_vol_rel <= 1.0,
 'down day, any vol': t.dn_vol_rel.notna(),
 'not down day': t.dn_vol_rel.isna(),
 'nr5<=.79 & since_down90>=3': (t.nr5 <= 0.789) & (t.since_down90 >= 3),
 'nr5<=.79': t.nr5 <= 0.789,
 'body>=0.067 (green)': t.body_atr >= 0.067,
 'body>=-0.38 & rel5_spy<=-3%': (t.body_atr >= -0.38) & (t.rel5_spy <= -0.03),
 'gold20>=2.8%': t.x_gold20 >= 0.0278,
 'bond5>=0.8%': t.x_bond5 >= 0.008,
 'r20>=5.5% (stock up over 20d)': t.r20 >= 0.0547,
}
for k, m in C.items():
    g = t[m]; print(f'{k:40}', both(g)); print('      ', yrs(g)[:330])
