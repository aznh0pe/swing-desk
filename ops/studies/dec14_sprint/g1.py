import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
def table(q, col, qs=(0,.2,.4,.6,.8,1.0)):
    f = q[q.filled & q.ret.notna()]; tr = f[f.signal_date < SPLIT]
    e = np.unique(np.quantile(tr[col].dropna(), qs))
    print(f'  by {col}')
    for lo, hi in zip(e[:-1], e[1:]):
        a, b = two(f[(f[col] >= lo) & (f[col] <= hi)])
        print(f'    [{lo:8.3f},{hi:8.3f}] tr n={a["n"]:5d} d={a["days"]:4d} w={a["win"]:.3f} pf={a["pf"]:.2f} avg={a["avg"]:+.2f} | oos n={b["n"]:5d} d={b["days"]:4d} w={b["win"]:.3f} pf={b["pf"]:.2f} avg={b["avg"]:+.2f}')
for name in sys.argv[1:]:
    t = pd.read_pickle(f'/home/claude/work/sprint/g_{name}.pkl')
    print('==', name, 'ALL calm days'); 
    for c in ('mkt_vix_ratio', 'rsi2', 'ibs', 'mkt_vix', 'mkt_breadth50_chg5', 'rs_pct', 'mkt_spy_rsi2', 'ret5', 'depth_atr', 'dist200'):
        table(t, c)
