import pandas as pd, numpy as np, sys
sys.path.insert(0,'/home/claude/swing-desk')
from engine import data as D, indicators as I, strategies as S
t=pd.read_pickle('replay_t.pkl')
ind=I.compute(D.load_history('/tmp/data1214'), D.load_universe('/tmp/data1214'))
C_=ind['close'].to_numpy()
t=t[t.filled&t.ret.notna()].reset_index(drop=True)
t['cond']=S.condition_series(t).to_numpy()
# rows of (label, strategy, sessions since the fill, return at that close); the desk's own positions are passed in
# from a private file and never written here
import json
POS=[tuple(r) for r in json.load(open(sys.argv[1]))] if len(sys.argv)>1 else [('example','ETF_IBS',2,-0.015)]
for tk,strat,n,now in POS:
    g=t[t.strategy==strat].copy()
    idx=(g.fill_i+n).to_numpy(); ok=(g.exit_i.to_numpy()>idx)&(idx<C_.shape[0])
    g=g[ok]; r=C_[idx[ok], g.j.to_numpy()]/g.fill.to_numpy()-1; g['rn']=r
    lo,hi=min(now*1.8,now-0.01),max(now*0.4,now+0.007)
    band=g[(g.rn>=lo)&(g.rn<=hi)]
    def st(x):
        if not len(x): return 'n=0'
        return f"n={len(x):4d} ended as wins {100*(x.ret>0).mean():4.1f}% avg final {100*x.ret.mean():+.2f}% (vs {100*x.rn.mean():+.2f}% then) median days left {int((x.exit_i-x.fill_i-n).median())}"
    print(f"{tk} {strat} day {n}, now {100*now:+.1f}% | same strategy, still open and {100*lo:+.1f}%..{100*hi:+.1f}% at that close:")
    for per,m in (('2008-2021',band.signal_date<'2022-01-01'),('2022-now',band.signal_date>='2022-01-01')):
        print('    ',per,st(band[m]),'| in selloffs only:',st(band[m&(band.cond=='bear_stress')]))
