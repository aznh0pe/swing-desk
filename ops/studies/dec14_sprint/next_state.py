import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
import h
from h import *
MKT = [s for s in h.STATES if s.startswith('mkt_')]
for name in ('gapreclaim', 'sma20hold', 'upondown', 'lowreclaim', 'sma50hold'):
    t = pd.read_pickle(f'/home/claude/work/sprint/g_{name}.pkl')
    q = t[(~t.has.fillna(False)) & ~(t.mkt_breadth50_chg5 >= 0.09)]
    a, b = two(q); print(f'== {name}: remaining quiet days (no A+, breadth not broadening)', fmt(a, b))
    h.STATES = MKT
    print('  market states only:'); search(q, min_tr_days=120, min_oos_days=50, need=0.77, top=6, min_pf=1.4)
