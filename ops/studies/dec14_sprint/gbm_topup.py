import sys; sys.path.insert(0,'/home/claude/swing-desk')
import numpy as np, pandas as pd, warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier
from engine import calibrate as C, strategies as S, portfolio as PF, bigdoc as BD
from engine.research import graded_bars
STATE='/home/claude/work/state1214'
doc,_=BD.load_params(PF.load_collection(STATE,"strategy")); P=S.params_with_defaults((doc or {}).get("params") or doc)
G=P["grading"]; sc,pw=float(G["aplus_score"]),float(G["aplus_pwin"]); floor,tpw,kind=graded_bars(G)
excl=sorted(set((G.get("topup_excluded") or {}).keys())|set((G.get("topup_excluded_live") or {}).keys()))
SPLIT=pd.Timestamp('2022-01-01')
t=pd.read_pickle('/home/claude/work/sprint/pool.pkl').reset_index(drop=True)
F=['rsi2','depth_atr','dist200','slope200','atr_pct','rs_pct','ibs','streak','adx14','vol_ratio','dist50','ret5','spy_dist200','spy_ret5','breadth50','vix','vix_ratio',
   'mkt_vix_chg3','mkt_vix_ratio_max5','mkt_spy_ret3','mkt_spy_ret20','mkt_spy_rsi2','mkt_spy_below_20d_high','mkt_breadth50_chg5','mkt_breadth200','mkt_spy_ret1','beta250','dcap250','attn']
t['sid']=t.strategy.astype('category').cat.codes
X=t[F+['sid']].astype(float).values; ok=(t.filled&t.ret.notna()).values; y=(t.ret>0).fillna(False).astype(int).values
tr=(t.signal_date<SPLIT).values; yrs=t.signal_date.dt.year.values
def model(seed=0): return HistGradientBoostingClassifier(max_depth=4,learning_rate=0.05,max_iter=300,min_samples_leaf=400,l2_regularization=1.0,categorical_features=[len(F)],random_state=seed)
pg=np.full(len(t),np.nan)
for a,b in [(2008,2010),(2011,2013),(2014,2016),(2017,2019),(2020,2021)]:
    te=tr&(yrs>=a)&(yrs<=b); fit=tr&~te&ok
    pg[te]=model().fit(X[fit],y[fit]).predict_proba(X[te])[:,1]
pg[~tr]=model().fit(X[tr&ok],y[tr&ok]).predict_proba(X[~tr])[:,1]
t['pg']=pg; t.to_pickle('/home/claude/work/sprint/pool_gbm_all.pkl')
def st(g):
    f=g[g.filled&g.ret.notna()]
    if not len(f): return 'n=0'
    w,l=f[f.ret>0].ret,f[f.ret<=0].ret
    return f"n={len(f):4d} d={f.signal_date.nunique():3d} win {100*(f.ret>0).mean():5.1f}% avg {100*f.ret.mean():+.2f}% PF {w.sum()/-l.sum():4.2f} fill {100*g.filled.mean():3.0f}%"
per={'2008-2021':C._one_per_ticker(t[t.signal_date<SPLIT]),'2022-now':C._one_per_ticker(t[t.signal_date>=SPLIT])}
print('bars',sc,pw,floor,tpw,excl)
for lab,key,pgfloor in (('live (score order)','score',None),('gbm order','pg',None),('gbm order, pg>=0.70','pg',0.70),('gbm order, pg>=0.74','pg',0.74),('gbm order, pg>=0.76','pg',0.76)):
    line=f"{lab:22}"
    for pn,s in per.items():
        s2=s.sort_values(['signal_date',key],ascending=[True,False],kind='stable')
        if pgfloor is not None:
            ap=(s2.score>=sc)&(s2.p>=pw); s2=s2[ap|(s2.pg>=pgfloor)]
        pk,wk=C.simulate_topups(s2,sc,pw,floor,tpw,5,excl)
        line+=f" | {pn}: {st(pk)} wk@5 {100*(wk>=5).mean():4.1f}%"
    print(line)
# what if the band is opened: any non-A+ signal may top up, ordered and floored by pg alone
for pgfloor in (0.72,0.74,0.76,0.78):
    line=f"open band pg>={pgfloor}"
    for pn,s in per.items():
        s2=s.sort_values(['signal_date','pg'],ascending=[True,False],kind='stable')
        ap=(s2.score>=sc)&(s2.p>=pw); s2=s2[ap|(s2.pg>=pgfloor)]
        pk,wk=C.simulate_topups(s2,sc,pw,0,0,5,excl)
        line+=f" | {pn}: {st(pk)} wk@5 {100*(wk>=5).mean():4.1f}%"
    print(line)
