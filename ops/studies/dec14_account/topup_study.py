import pandas as pd, numpy as np, sys, json
sys.path.insert(0,'/home/claude/swing-desk')
from engine import calibrate as C, strategies as S, portfolio as PF, bigdoc as BD
from engine.research import graded_bars
STATE='/home/claude/work/state1214'
doc,_=BD.load_params(PF.load_collection(STATE,"strategy")); P=S.params_with_defaults((doc or {}).get("params") or doc)
G=P["grading"]; sc,pw=float(G["aplus_score"]),float(G["aplus_pwin"]); floor,tpw,kind=graded_bars(G)
excl=sorted(set((G.get("topup_excluded") or {}).keys())|set((G.get("topup_excluded_live") or {}).keys()))
print('bars: A+ score',sc,'p',pw,'| top-up floor',floor,'p',tpw,kind,'mode',G.get('topup_mode'),'excluded',excl)
t=pd.read_pickle('replay_t.pkl'); split=pd.Timestamp('2022-01-01')
t['tgt_dist']=t.target/t.limit-1; t['stop_dist']=1-t.stop0/t.limit
def st(g):
    f=g[g.filled&g.ret.notna()]
    if not len(f): return 'n=0'
    w,l=f[f.ret>0].ret,f[f.ret<=0].ret
    return f"n={len(f):4d} win {100*(f.ret>0).mean():5.1f}% avg {100*f.ret.mean():+.2f}% PF {w.sum()/-l.sum():4.2f} avgL {100*l.mean():+.1f}% fill {100*g.filled.mean():3.0f}%"
per={'2008-2021':C._one_per_ticker(t[t.signal_date<split]),'2022-now':C._one_per_ticker(t[t.signal_date>=split])}
keys={'score (live)':[('score',False)],'p':[('p',False),('score',False)],'stock first':[('is_etf',True),('score',False)],'etf first':[('is_etf',False),('score',False)],
      'rs high':[('rs_pct',False)],'rsi2 low':[('rsi2',True)],'atr mid-high':[('atr_pct',False)],'atr low':[('atr_pct',True)],'tgt far':[('tgt_dist',False)],'tgt near':[('tgt_dist',True)],
      'dist200 high':[('dist200',False)],'depth deep':[('depth_atr',False)],'stop near':[('stop_dist',True)],'ret5 low':[('ret5',True)],'vol_ratio high':[('vol_ratio',False)]}
res={}
for k,spec in keys.items():
    line=f"{k:14}"
    for pn,s in per.items():
        cols=['signal_date']+[c for c,_ in spec]; asc=[True]+[a for _,a in spec]
        s2=s.sort_values(cols,ascending=asc,kind='stable')
        pk,wk=C.simulate_topups(s2,sc,pw,floor,tpw,5,excl)
        line+=f" | {pn}: {st(pk)} wk@min {100*(wk>=5).mean():4.1f}%"
    print(line)
print('\nlive top-ups by strategy (2008-2021 | 2022-now):')
pks={pn:C.simulate_topups(s,sc,pw,floor,tpw,5,excl)[0] for pn,s in per.items()}
names=sorted(set(pks['2008-2021'].strategy)|set(pks['2022-now'].strategy))
for n in names: print(f"  {n:34} {st(pks['2008-2021'][pks['2008-2021'].strategy==n])} | {st(pks['2022-now'][pks['2022-now'].strategy==n])}")
print('\nlive top-ups by p bucket:')
for pn,pk in pks.items():
    pk=pk.copy(); pk['pb']=pd.cut(pk.p,[0,0.70,0.72,0.74,0.76,1])
    print(' ',pn,{str(k):st(g) for k,g in pk.groupby('pb',observed=True)})
print('\nlive top-ups by ETF / ATR:')
for pn,pk in pks.items():
    print(' ',pn,'ETF',st(pk[pk.is_etf==1]),'| stock',st(pk[pk.is_etf==0]))
    pk=pk.copy(); pk['ab']=pd.cut(pk.atr_pct,[0,0.02,0.03,0.045,0.07,1])
    for k,g in pk.groupby('ab',observed=True): print('     ATR',k,st(g))
