import pandas as pd, numpy as np, sys
sys.path.insert(0,'/home/claude/swing-desk'); sys.path.insert(0,'/home/claude/work')
from engine import calibrate as C, strategies as S, portfolio as PF, bigdoc as BD, backtest as B
from engine.research import graded_bars
STATE='/home/claude/work/state1214'
doc,_=BD.load_params(PF.load_collection(STATE,"strategy")); P=S.params_with_defaults((doc or {}).get("params") or doc)
G=P["grading"]; sc,pw=float(G["aplus_score"]),float(G["aplus_pwin"]); floor,tpw,kind=graded_bars(G)
excl=sorted(set((G.get("topup_excluded") or {}).keys())|set((G.get("topup_excluded_live") or {}).keys()))
t=pd.read_pickle('replay_t.pkl'); split=pd.Timestamp('2022-01-01')
def pfd(tk):
    pw_,pl=tk[tk.pnl>0].pnl.sum(),-tk[tk.pnl<=0].pnl.sum(); return pw_/pl if pl>0 else np.nan
import json, os
# the account's own settings come from the desk's private state (SD_ACCT), never from this file
ACCT=json.loads(os.environ.get('SD_ACCT','{"max_open": 5, "risk_pct": 1.25, "max_pos_pct": 25.0}'))
def acct(sent):
    tr=sent[sent.filled&sent.ret.notna()].sort_values(['signal_date','score'],ascending=[True,False])
    capital=5000.0; open_pos=[]; taken=[]; curve=[]
    for day,grp in tr.groupby('signal_date',sort=True):
        still=[]
        for ex,pnl in open_pos:
            if ex<=day: capital+=pnl; curve.append(capital)
            else: still.append((ex,pnl))
        open_pos=still; free=ACCT['max_open']-len(open_pos)
        if free<=0: continue
        used=set()
        for r in grp.itertuples():
            if free<=0: break
            if r.ticker in used: continue
            rp=r.fill-r.stop0
            if rp<=0: continue
            dollars=min(capital*ACCT['risk_pct']/100/rp*r.fill, capital*ACCT['max_pos_pct']/100); pnl=dollars*r.ret
            open_pos.append((r.exit_date,pnl)); taken.append((day,r.ret,pnl,r.grade)); used.add(r.ticker); free-=1
    for ex,pnl in sorted(open_pos,key=lambda x:x[0]): capital+=pnl; curve.append(capital)
    tk=pd.DataFrame(taken,columns=['date','ret','pnl','grade']); cv=pd.Series(curve); dd=(cv/cv.cummax()-1).min()
    yrs=max((tk.date.max()-tk.date.min()).days/365.25,0.25)
    l=tk[tk.ret<=0].ret
    return dict(trades=len(tk),per_week=round(len(tk)/(yrs*52),1),win=round(100*(tk.ret>0).mean(),1),pf=round(pfd(tk),2),avgL=round(100*l.mean(),1),cagr=round(100*((capital/5000)**(1/yrs)-1),1),dd=round(100*dd,1),topup_share=round(100*(tk.grade=='topup').mean()))
for pn,m in (('2008-2021',t.signal_date<split),('2022-now',t.signal_date>=split)):
    s=C._one_per_ticker(t[m]); ap=s[(s.score>=sc)&(s.p>=pw)].copy(); ap['grade']='A+'
    print(pn)
    for mw in (0,2,3,4,5):
        if mw==0: pk=s.iloc[0:0].copy(); wk=C.simulate_topups(s,sc,pw,float('inf'),1.0,5)[1]
        else: pk,wk=C.simulate_topups(s,sc,pw,floor,tpw,mw,excl)
        pk=pk.copy(); pk['grade']='topup'
        sent=pd.concat([ap,pk]); f=pk[pk.filled&pk.ret.notna()]
        print(f"  weekly minimum {mw}: weeks with 5+ setups sent {100*(wk>=5).mean():5.1f}% (with {mw}+: {100*(wk>=max(mw,1)).mean():5.1f}%) | top-ups sent {len(pk):4d} won {100*(f.ret>0).mean() if len(f) else float('nan'):5.1f}% | account: {acct(sent)}")
