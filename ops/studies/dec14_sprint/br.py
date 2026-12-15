import sys, glob, os; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
D2 = DAYS.join(pd.DataFrame({'bc5': ind()['market']['breadth50'] - ind()['market']['breadth50'].shift(5)}))
calm = D2[D2.cond == 'bull_calm']
for thr in (0.05, 0.075, 0.09, 0.12):
    for lab, m in (('2008-2021', calm[calm.index < SPLIT]), ('2022-now', calm[calm.index >= SPLIT])):
        s = m[m.bc5 >= thr]
        print(f'breadth +{thr:.3f}/5d {lab}: {len(s)} calm days ({len(s)/len(m):.1%}), of which no A+ that day: {int((~s.has).sum())}')
print()
files = sorted(glob.glob('/home/claude/work/sprint/g_*.pkl') + glob.glob('/home/claude/work/sprint/t_*.pkl') + glob.glob('/home/claude/work/sprint/uni_*.pkl'))
for f in files:
    t = pd.read_pickle(f)
    if 'mkt_breadth50_chg5' not in t.columns: continue
    t = t[t.cond == 'bull_calm']
    line = f'{os.path.basename(f)[:-4]:28}'
    for thr in (0.075, 0.10):
        g = t[t.mkt_breadth50_chg5 >= thr]; a, b = two(g)
        line += f" | >={thr}: tr {a['n']:6d}/{a['days']:3d}d w={a['win']:.3f} pf={a['pf']:.2f} avg={a['avg']:+.2f} oos {b['n']:6d}/{b['days']:3d}d w={b['win']:.3f} pf={b['pf']:.2f} avg={b['avg']:+.2f}"
    print(line)
