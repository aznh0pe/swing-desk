import sys; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, numpy as np, h
t = pd.read_pickle('/tmp/ffl_trades.pkl'); mk = h.ind()['market']
f = t[t.filled & t.ret.notna()].copy()
for col in ('spy_dist200', 'breadth50', 'breadth200', 'nl52', 'spy_ret5', 'vix'):
    f[col] = mk[col].reindex(f.signal_date).values
split = pd.Timestamp('2022-01-01')
def cell(q):
    a, b = q[q.signal_date < split], q[q.signal_date >= split]
    s = lambda x: f"{len(x):5d} d={x.signal_date.nunique():3d} w={(x.ret>0).mean():.3f} avg={100*x.ret.mean():+.2f}" if len(x) else "    0"
    return f"{s(a)} | {s(b)}"
for col in ('spy_dist200', 'breadth50', 'breadth200', 'nl52', 'spy_ret5'):
    edges = np.unique(np.nanquantile(f[f.signal_date < split][col], [0, .2, .4, .6, .8, 1]))
    print(f'\n{col} (quintile edges set on 2008-2021: {np.round(edges, 3)})')
    for lo, hi in zip(edges[:-1], edges[1:]):
        q = f[(f[col] >= lo) & (f[col] <= hi)]
        print(f'  {lo:8.3f}..{hi:8.3f}  {cell(q)}')
print('\nlive December signals:', f[f.signal_date >= '2026-11-25'].groupby('signal_date').agg(n=('ret','size'), w=('ret', lambda x: round(float((x>0).mean()),2)), d200=('spy_dist200','first'), b50=('breadth50','first')).to_string())
