import pandas as pd, numpy as np, sys, re
src=open('minweek.py').read().split("for pn,m in")[0]
exec(src)
SETS={'live':[], 'E1 +CUM_RSI2,TURTLE':['R_CUM_RSI2','R_TURTLE_SOUP_LEADER_V2'], 'E2 E1+MR_STRETCH':['R_CUM_RSI2','R_TURTLE_SOUP_LEADER_V2','MR_STRETCH'],
      'E3 E2+ETF_WEEK_DROP':['R_CUM_RSI2','R_TURTLE_SOUP_LEADER_V2','MR_STRETCH','R_ETF_WEEK_DROP'], 'E4 +ETF_WEEK_DROP only':['R_ETF_WEEK_DROP']}
for pn,m in (('2008-2021',t.signal_date<split),('2022-now',t.signal_date>=split)):
    s=C._one_per_ticker(t[m]); ap=s[(s.score>=sc)&(s.p>=pw)].copy(); ap['grade']='A+'
    print(pn)
    for lab,add in SETS.items():
        pk,wk=C.simulate_topups(s,sc,pw,floor,tpw,5,sorted(set(excl)|set(add))); pk=pk.copy(); pk['grade']='topup'
        f=pk[pk.filled&pk.ret.notna()]; w,l=f[f.ret>0].ret,f[f.ret<=0].ret
        print(f"  {lab:24} weeks at min {100*(wk>=5).mean():5.1f}% | top-ups n={len(f):4d} win {100*(f.ret>0).mean():5.1f}% PF {w.sum()/-l.sum():.2f} avgL {100*l.mean():+.1f}% | account {acct(pd.concat([ap,pk]))}")
