import sys; sys.path.insert(0, '/home/claude/work/sprint')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, numpy as np, h
t = pd.read_pickle('/tmp/ffl_trades.pkl'); mk = h.ind()['market']
f = t[t.filled & t.ret.notna()].copy(); f['nl52'] = mk['nl52'].reindex(f.signal_date).values
print('nl52 on live days:', mk['nl52'].loc['2026-11-25':'2026-12-11'].round(4).to_dict())
for lab, q in (('nl52 < 0.002', f[f.nl52 < 0.002]), ('nl52 >= 0.002', f[f.nl52 >= 0.002])):
    g = q.groupby(q.signal_date.dt.year).ret.agg(n='size', w=lambda x: round(float((x > 0).mean()), 3), avg=lambda x: round(100 * float(x.mean()), 2))
    print('\n', lab); print(g.T.to_string())
