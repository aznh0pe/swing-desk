import sys, json, copy; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import pandas as pd, warnings
warnings.filterwarnings('ignore')
import h
from engine import strategies as S, backtest as B, calibrate as C, rules as R
NAME = 'R_BEAR_YOUNG_PANIC'
P = json.load(open('/home/claude/work/state1217/strategy/params.json'))['data']['params']
ind = h.ind(); split = pd.Timestamp('2022-01-01'); b = S.base_masks(ind, P)
spec = copy.deepcopy(P['custom'][NAME]['spec'])
rows = []
for a in (15, 25, 40):
    for k in (0.0, 0.05, 0.1, 0.2, 0.3, 0.6):
        tr = B.simulate(R.build_plan(spec, ind, P, b, {'a': a, 'k': k}), ind, P, include_unfilled=True)
        st, so = B.stats(tr[tr.signal_date < split]), B.stats(tr[tr.signal_date >= split])
        rows.append((a, k, round(C.objective(st), 4), st.get('trades'), st.get('win_rate'), st.get('profit_factor'), st.get('fill_rate'), so.get('trades'), so.get('win_rate'), so.get('profit_factor')))
        print(rows[-1])
print('best by objective:', max(rows, key=lambda r: r[2]))
