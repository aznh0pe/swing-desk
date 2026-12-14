import pandas as pd, numpy as np
t=pd.read_pickle('replay_t.pkl')
SPLIT=pd.Timestamp('2022-01-01')
a=t[(t.score>=50)&(t.p>=0.76)].sort_values(['signal_date','ticker','score','p'],ascending=[True,True,False,False]).drop_duplicates(['signal_date','ticker']).copy()
a['tgt_dist']=a['target']/a['limit']-1
a['stop_dist']=1-a['stop0']/a['limit']
a['rr']=a['tgt_dist']/a['stop_dist']
a['n_day']=a.groupby('signal_date')['ticker'].transform('size')
a['period']=np.where(a.signal_date<SPLIT,'2008-2021','2022-now')
rng=np.random.default_rng(7); a['rand']=rng.random(len(a))
def st(g):
    f=g[g.filled&g.ret.notna()]
    if not len(f): return None
    w,l=f[f.ret>0].ret,f[f.ret<=0].ret
    return dict(n=len(f),fill=round(g.filled.mean(),3),win=round((f.ret>0).mean(),4),avg=round(f.ret.mean(),4),pf=round(w.sum()/-l.sum(),2) if l.sum()<0 else None,avgL=round(l.mean(),4) if len(l) else None)
print('A+ signals',len(a), a.groupby('period').size().to_dict())
print('by n_day bucket:')
for per,g in a.groupby('period'):
    for lab,m in (('1-2',g.n_day<=2),('3-8',(g.n_day>=3)&(g.n_day<=8)),('9-30',(g.n_day>=9)&(g.n_day<=30)),('31+',g.n_day>30)):
        print('  ',per,lab,'days',g[m].signal_date.nunique(),st(g[m]))
keys={'score':('score',False),'p':('p',False),'rand':('rand',False),'rsi2_low':('rsi2',True),'atr_low':('atr_pct',True),'atr_high':('atr_pct',False),
      'tgt_near':('tgt_dist',True),'tgt_far':('tgt_dist',False),'rr_high':('rr',False),'rr_low':('rr',True),'depth_deep':('depth_atr',False),'rs_high':('rs_pct',False),'rs_low':('rs_pct',True),
      'ibs_low':('ibs',True),'etf_first':('is_etf',False),'stock_first':('is_etf',True),'dist200_high':('dist200',False),'dist200_low':('dist200',True),'volratio_high':('vol_ratio',False),'ret5_low':('ret5',True),'ret5_high':('ret5',False),'adx_low':('adx14',True),'adx_high':('adx14',False),'stop_near':('stop_dist',True)}
c=a[a.n_day>=4]
print('\ncrowded days (4+ A+): top-3 by key, win / avg / PF  [2008-2021 | 2022-now]; day-weighted win in ()')
rows=[]
for k,(col,asc) in keys.items():
    out=[]
    for per,g in c.groupby('period'):
        g=g.sort_values(['signal_date',col,'score'],ascending=[True,asc,False])
        top=g.groupby('signal_date').head(3)
        s=st(top); f=top[top.filled&top.ret.notna()]
        dw=f.groupby('signal_date').ret.apply(lambda x:(x>0).mean()).mean()
        out.append((s['win'],s['avg'],s['pf'],round(dw,4),s['fill'],s['avgL']))
    rows.append((k,out))
for k,out in sorted(rows,key=lambda r:-(r[1][0][0]+r[1][1][0])):
    print(f"  {k:14} win {100*out[0][0]:5.1f} avg {100*out[0][1]:+.2f} PF {out[0][2]} dw {100*out[0][3]:5.1f} fill {out[0][4]} L {100*out[0][5]:+.1f} | win {100*out[1][0]:5.1f} avg {100*out[1][1]:+.2f} PF {out[1][2]} dw {100*out[1][3]:5.1f} fill {out[1][4]} L {100*out[1][5]:+.1f}")
a.to_pickle('aplus.pkl')
