import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
t = pd.read_pickle('/home/claude/work/sprint/pool.pkl')
print('strategies:', t.strategy.value_counts().head(30).to_dict())
t = attach(t)
for cond in ('bear_calm', 'bull_stress', 'bear_stress'):
    q = t[(t.cond == cond) & (~t.has.fillna(False).astype(bool))]
    scan(q, f'pool {cond}, no A+ that day', top=6, show_lift=8, min_tr_days=60, min_oos_days=25, need=0.76, min_pf=1.3)
