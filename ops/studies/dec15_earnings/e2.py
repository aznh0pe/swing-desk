import sys; sys.path.insert(0, __file__.rsplit('/', 2)[0] + '/dec14_sprint')
exec(open('/home/claude/work/sprint/e1.py').read().split("def line(lab, g):")[0])
def st(g):
    f = g[g.filled & g.ret.notna()]
    if not len(f): return 'n=0'
    w, l = f[f.ret > 0].ret, f[f.ret <= 0].ret
    return f"n={len(f):5d} d={f.signal_date.nunique():4d} win {100*(f.ret>0).mean():5.1f}% avg {100*f.ret.mean():+.2f}% PF {w.sum()/-l.sum() if len(l) else 99:4.2f}"
ap = attach(pd.read_pickle('/home/claude/work/aplus.pkl').copy())
print('A+ setups of stocks with report dates (every market condition)')
for lab, m in (('all', ap.e_since >= 0), ('report day or the day after', ap.e_since <= 1), ('2-3 sessions after a report', (ap.e_since >= 2) & (ap.e_since <= 3)),
               ('report due in 1-3 sessions', (ap.e_to >= 1) & (ap.e_to <= 3)), ('report due in 4-8 sessions', (ap.e_to >= 4) & (ap.e_to <= 8)),
               ('none of these', (ap.e_since > 3) & (ap.e_to > 8))):
    g = ap[m]
    print(f'  {lab:30} 2008-2021 {st(g[g.signal_date < SPLIT])} | 2022-now {st(g[g.signal_date >= SPLIT])}')
