import sys; sys.path.insert(0,'/home/claude/swing-desk')
import numpy as np, pandas as pd, warnings; warnings.filterwarnings('ignore')
from engine import calibrate as C, strategies as S, portfolio as PF, bigdoc as BD
from engine.research import graded_bars
STATE='/home/claude/work/state1214'
doc,_=BD.load_params(PF.load_collection(STATE,"strategy")); P=S.params_with_defaults((doc or {}).get("params") or doc)
G=P["grading"]; sc,pw=float(G["aplus_score"]),float(G["aplus_pwin"]); floor,tpw,kind=graded_bars(G)
excl=sorted(set((G.get("topup_excluded") or {}).keys())|set((G.get("topup_excluded_live") or {}).keys()))
SPLIT=pd.Timestamp('2022-01-01')
t=pd.read_pickle('/home/claude/work/sprint/pool.pkl')
DAYS=pd.read_pickle('/tmp/days.pkl')
# 1) sessions since the last A+ day
has=DAYS.has.values; since=np.zeros(len(has)); last=-999
for k in range(len(has)):
    since[k]=k-last if last>=0 else 99
    if has[k]: last=k
DAYS['since']=since
t=t.join(DAYS[['since']],on='signal_date')
def st(g):
    f=g[g.filled&g.ret.notna()]
    if not len(f): return 'n=0'
    w,l=f[f.ret>0].ret,f[f.ret<=0].ret
    return f"n={len(f):5d} d={f.signal_date.nunique():4d} win {100*(f.ret>0).mean():5.1f}% avg {100*f.ret.mean():+.2f}% PF {w.sum()/-l.sum():4.2f}"
q=t[(t.cond=='bull_calm')&(~t.has.fillna(False))]
print('quiet-day signals by sessions since the last A+ day')
for lo,hi in ((1,1),(2,2),(3,3),(4,5),(6,10),(11,20),(21,98)):
    g=q[(q.since>=lo)&(q.since<=hi)]
    print(f'  {lo:2d}-{hi:2d}  2008-2021 {st(g[g.signal_date<SPLIT])} | 2022-now {st(g[g.signal_date>=SPLIT])}')
# 2) pacing: how many setups the week must have by the end of each weekday
def topups(s, need_by, min_week=5):
    score,p=s["score"].to_numpy(float),s["p"].to_numpy(float)
    ap=(score>=sc)&(p>=pw)
    days,inv=np.unique(s["signal_date"].to_numpy("datetime64[ns]"),return_inverse=True)
    n_ap=np.bincount(inv,weights=ap.astype(float),minlength=len(days)).astype(int)
    band=~ap&(score>=floor)&(p>=tpw)&~s["strategy"].isin(excl).to_numpy()
    if "entry_close" in s.columns: band&=~s["entry_close"].fillna(False).astype(bool).to_numpy()
    bpos=np.flatnonzero(band); binv=inv[bpos]; o=np.argsort(binv,kind="stable"); bpos,binv=bpos[o],binv[o]
    idx=np.arange(len(days)); starts,ends=np.searchsorted(binv,idx,"left"),np.searchsorted(binv,idx,"right")
    dts=pd.DatetimeIndex(days); wd=dts.weekday.to_numpy(); wks=(dts-pd.to_timedelta(wd,unit="D"))
    picks,weeks,so_far,cur=[],{},0,None
    for i in range(len(days)):
        if wks[i]!=cur: cur,so_far=wks[i],0
        na=int(n_ap[i]); need=max(0,min(min_week,need_by[int(wd[i])])-so_far-na)
        k=min(need,int(ends[i]-starts[i])) if need else 0
        if k: picks.append(bpos[starts[i]:starts[i]+k])
        so_far+=na+k; weeks[wks[i]]=so_far
    pk=s.iloc[np.concatenate(picks)] if picks else s.iloc[0:0]
    return pk,pd.Series(weeks,dtype=float),int(ap.sum())
per={'2008-2021':C._one_per_ticker(t[t.signal_date<SPLIT]),'2022-now':C._one_per_ticker(t[t.signal_date>=SPLIT])}
print('\npacing (setups the week must have by Mon..Fri)')
for lab,nb in (('live 1,2,3,4,5',[1,2,3,4,5]),('0,1,2,3,5',[0,1,2,3,5]),('0,0,1,3,5',[0,0,1,3,5]),('0,0,2,4,5',[0,0,2,4,5]),('0,0,0,2,5',[0,0,0,2,5]),('0,0,0,3,5',[0,0,0,3,5]),('0,0,0,0,5',[0,0,0,0,5])):
    line=f'{lab:16}'
    for pn,s in per.items():
        pk,wk,nap=topups(s,nb)
        ap=s[(s.score>=sc)&(s.p>=pw)]
        allsent=pd.concat([ap,pk]); f=allsent[allsent.filled&allsent.ret.notna()]
        line+=f" | {pn}: top-ups {st(pk)} wk@5 {100*(wk>=5).mean():4.1f}%"
    print(line)
