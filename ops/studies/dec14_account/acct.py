import pandas as pd, numpy as np, sys
sys.path.insert(0,'/home/claude/swing-desk')
from engine import strategies as S
sent=pd.read_pickle('replay_sent.pkl')
import json, os
# the account's own settings come from the desk's private state (SD_ACCT), never from this file
ACCT=json.loads(os.environ.get('SD_ACCT','{"max_open": 5, "risk_pct": 1.25, "max_pos_pct": 25.0}'))
def take(tr, max_open=ACCT['max_open'], risk_pct=ACCT['risk_pct'], max_pos_pct=ACCT['max_pos_pct'], cap0=5000.0):
    tr=tr[tr.filled&tr.ret.notna()].sort_values(['signal_date','score'],ascending=[True,False])
    capital=cap0; open_pos=[]; taken=[]; curve=[]
    for day,grp in tr.groupby('signal_date',sort=True):
        still=[]
        for ex,pnl in open_pos:
            if ex<=day: capital+=pnl; curve.append((ex,capital))
            else: still.append((ex,pnl))
        open_pos=still; free=max_open-len(open_pos)
        if free<=0: continue
        used=set()
        for r in grp.itertuples():
            if free<=0: break
            if r.ticker in used: continue
            rp=r.fill-r.stop0
            if rp<=0: continue
            dollars=min(capital*risk_pct/100/rp*r.fill, capital*max_pos_pct/100)
            pnl=dollars*r.ret; open_pos.append((r.exit_date,pnl))
            d=r._asdict(); d.update(pnl=pnl,dollars=dollars,cap=capital); taken.append(d); used.add(r.ticker); free-=1
    for ex,pnl in sorted(open_pos,key=lambda x:x[0]): capital+=pnl; curve.append((ex,capital))
    tk=pd.DataFrame(taken); cv=pd.DataFrame(curve,columns=['date','equity']).sort_values('date')
    return tk,cv,capital
sent['n_day_aplus']=sent[sent.grade=='A+'].groupby('signal_date').ticker.transform('size')
sent['n_day']=sent.groupby('signal_date').ticker.transform('size')
tk,cv,cap=take(sent)
tk.to_pickle('acct_taken.pkl')
def st(g):
    if not len(g): return 'n=0'
    w,l=g[g.ret>0].ret,g[g.ret<=0].ret
    pw,pl=g[g.pnl>0].pnl.sum(),-g[g.pnl<=0].pnl.sum()
    return f"n={len(g):4d} win {100*(g.ret>0).mean():5.1f}% avg {100*g.ret.mean():+.2f}% PF($) {pw/pl if pl>0 else float('nan'):5.2f} avgL {100*(l.mean() if len(l) else 0):+.1f}% worst {100*g.ret.min():+.1f}% net ${g.pnl.sum():,.0f}"
print('ACCOUNT (tested 2022-now, the account settings):', st(tk), '| final', round(cap))
dd=cv.equity/cv.equity.cummax()-1
i=dd.idxmin(); print('max drawdown', round(dd.min(),4), 'trough', cv.date[i], 'peak', cv.date[cv.equity[:i+1].idxmax()], '| last equity vs peak', round(dd.iloc[-1],4))
print('by grade:'); [print('   ',k,st(g)) for k,g in tk.groupby('grade')]
print('by A+ signals that day:')
for lab,m in (('top-up days (no A+)',tk.grade!='A+'),('A+ on a 1-2 day',(tk.grade=='A+')&(tk.n_day_aplus<=2)),('A+ on a 3-8 day',(tk.grade=='A+')&(tk.n_day_aplus>=3)&(tk.n_day_aplus<=8)),('A+ on a 9+ day',(tk.grade=='A+')&(tk.n_day_aplus>=9))):
    print('   ',lab,st(tk[m]))
print('by condition:'); [print('   ',k,st(g)) for k,g in tk.groupby('cond')]
print('by year:'); [print('   ',k,st(g)) for k,g in tk.groupby(tk.signal_date.dt.year)]
print('by strategy:'); [print(f'    {k:36}',st(g)) for k,g in sorted(tk.groupby('strategy'),key=lambda x:-len(x[1]))]
print('by exit reason:'); [print('   ',k,st(g)) for k,g in tk.groupby('reason')]
print('by ETF:'); [print('   ',k,st(g)) for k,g in tk.groupby('is_etf')]
tk['atrb']=pd.cut(tk.atr_pct,[0,0.02,0.03,0.045,0.07,1]); print('by ATR%:'); [print('   ',k,st(g)) for k,g in tk.groupby('atrb',observed=True)]
tk['stopd']=1-tk.stop0/tk.fill; tk['sb']=pd.cut(tk.stopd,[0,0.05,0.08,0.12,0.2,1]); print('by stop distance:'); [print('   ',k,st(g)) for k,g in tk.groupby('sb',observed=True)]
# streaks and rolling windows
w=(tk.sort_values(['signal_date']).ret>0).to_numpy()
runs=[];c=0
for x in w:
    if not x: c+=1
    else:
        if c: runs.append(c)
        c=0
if c: runs.append(c)
runs=np.array(runs); print('losing streaks: 3+:',int((runs>=3).sum()),'4+:',int((runs>=4).sum()),'5+:',int((runs>=5).sum()),'longest',runs.max(),'| trades',len(w))
r35=pd.Series(w).rolling(35).mean().dropna(); print('rolling 35-trade win rate: min %.1f%% 5th pct %.1f%% median %.1f%% | share of windows at or below 77.1%%: %.1f%%'%(100*r35.min(),100*r35.quantile(.05),100*r35.median(),100*(r35<=0.7715).mean()))
pn=tk.sort_values('signal_date').pnl.to_numpy(); 
def pf(x): return x[x>0].sum()/-x[x<=0].sum() if (x<=0).any() and x[x<=0].sum()<0 else np.nan
r=pd.Series([pf(pn[i-35:i]) for i in range(35,len(pn)+1)]); print('rolling 35-trade profit factor: 5th pct %.2f median %.2f | share at or below 1.91: %.1f%%'%(r.quantile(.05),r.median(),100*(r<=1.91).mean()))
