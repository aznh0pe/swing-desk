import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
ST = pd.read_pickle('/tmp/states1.pkl')
tabs = sys.argv[1:]
for name in tabs:
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date','filled','ret']]
    t = t.join(ST, on='signal_date', rsuffix='_s')
    t = t[(t.cond == 'bull_calm') & t.filled & t.ret.notna()].reset_index(drop=True)
    ret = t.ret.values.astype(float); w = (ret > 0).astype(float); dcode, _ = pd.factorize(t.signal_date); nd = dcode.max() + 1; istr = (t.signal_date < SPLIT).values
    quiet = (~t.has.fillna(False).astype(bool)).values & ~(t.b50c5 >= 0.09).values
    print('==', name, '(all calm-bull days | quiet, not broadening)')
    W, N, T = t.W.values.astype(bool), t.N.values.astype(bool), t['T'].values.astype(bool)
    for nm, m in (('W&T', W & T), ('N&T', N & T), ('(W|N)&T', (W | N) & T), ('W&N', W & N), ('W&~T', W & ~T), ('N&~T', N & ~T)):
        a, b = stats(ret, w, dcode, nd, m & istr), stats(ret, w, dcode, nd, m & ~istr)
        c, d = stats(ret, w, dcode, nd, m & istr & quiet), stats(ret, w, dcode, nd, m & ~istr & quiet)
        if a and b and c and d:
            f = lambda x: f"n={x['n']:5d} d={x['days']:3d} w={x['win']:.3f} pf={x['pf']:.2f}"
            print(f"   {nm:8} {f(a)} | {f(b)}   || quiet {f(c)} | {f(d)}")
