import sys, glob, os; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
tabs = sys.argv[1:]
for name in tabs:
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')
    t = attach(t)
    quiet = t[(t.cond == 'bull_calm') & (~t.has.fillna(False).astype(bool))]
    scan(quiet, f'{name} quiet calm-bull days', top=5, show_lift=4)
    if t.cond.nunique() > 1:
        noa = t[(t.cond != 'bull_calm') & (~t.has.fillna(False).astype(bool))]
        scan(noa, f'{name} other conditions, no A+ that day', top=5, show_lift=4, min_tr_days=80, min_oos_days=30)
    del t
