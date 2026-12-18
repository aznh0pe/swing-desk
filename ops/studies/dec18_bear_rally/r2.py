import sys; sys.path.insert(0, '/home/claude/work/sprint')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, h
out = pd.read_pickle('/tmp/rally_r1.pkl')
for k in ('breadth_day_leader_green', 'breadth_day_any_green_dip', 'thrust_reclaim'):
    q = out[k]; q = q[q.cond == 'bear_calm']
    print('\n####', k, 'bear_calm', len(q))
    h.search(q, min_tr_days=40, min_oos_days=25, need=0.80, top=8, pairs=True)
