import pandas as pd, numpy as np
h=pd.read_csv('/tmp/trial-probe/h1530.csv.gz'); h['date']=pd.to_datetime(h['date'])
t=pd.read_pickle('replay_t.pkl')
c=t[(t.entry_close==True)&(t.signal_date>=h.date.min())].copy()
m=c.merge(h, left_on=['signal_date','ticker'], right_on=['date','ticker'], how='left')
print('close-entry signals', len(c), 'with a 3:30 bar', int(m.o1530.notna().sum()))
m=m[m.o1530.notna()&m.ret.notna()].copy()
# the hourly bars are not split/dividend adjusted the same way as daily fills: use the bar's own open->close move
m['drift']=m.c1530/m.o1530-1
m['chk']=(m.c1530/m.fill-1).abs()
print('bar close vs daily close: median abs diff %.4f, share within 0.5%%: %.3f'%(m.chk.median(), (m.chk<0.005).mean()))
m['aplus']=(m.score>=50)&(m.p>=0.76)
m['half']=np.where(m.signal_date<'2025-12-15','first year','second year')
def st(g):
    if not len(g): return 'n=0'
    w,l=g[g.ret>0].ret,g[g.ret<=0].ret
    return f"n={len(g):4d} days {g.signal_date.nunique():3d} win {100*(g.ret>0).mean():5.1f}% avg {100*g.ret.mean():+.2f}% PF {(w.sum()/-l.sum() if l.sum()<0 else float('nan')):5.2f} avgL {100*(l.mean() if len(l) else 0):+.1f}%"
for lab,g in (('ALL close-entry signals',m),('A+ only',m[m.aplus])):
    print('\n==',lab, st(g))
    print('   fillable (close <= 3:30 price):', st(g[g.drift<=0]))
    print('   missed   (close >  3:30 price):', st(g[g.drift>0]))
    for hf,x in g.groupby('half'):
        print(f'   {hf}: fillable {st(x[x.drift<=0])} | missed {st(x[x.drift>0])}')
    for n,x in g.groupby('strategy'):
        print(f'   {n:34} fillable {st(x[x.drift<=0])} | missed {st(x[x.drift>0])}')
    print('   by drift bucket:')
    for lo,hi in ((-9,-0.01),(-0.01,-0.005),(-0.005,-0.002),(-0.002,0),(0,0.002),(0.002,0.005),(0.005,0.01),(0.01,9)):
        x=g[(g.drift>lo)&(g.drift<=hi)]; print(f'     ({100*lo:+.1f}%,{100*hi:+.1f}%]: {st(x)}')
    print('   limit at the 3:30 price + X takes:')
    for x in (0,0.001,0.0025,0.005,0.0075,0.01,0.015,9):
        y=g[g.drift<=x]; print(f'     +{100*x:.2f}%: {st(y)} ({100*len(y)/len(g):.0f}% of signals)')
# day-level: is it the same days? within-day comparison
a=m[m.aplus]
dd=a.groupby('signal_date').apply(lambda x: pd.Series({'n':len(x),'fw':(x[x.drift<=0].ret>0).mean() if (x.drift<=0).any() else np.nan,'mw':(x[x.drift>0].ret>0).mean() if (x.drift>0).any() else np.nan,'fa':x[x.drift<=0].ret.mean(),'ma':x[x.drift>0].ret.mean()}))
b=dd.dropna()
print('\nA+ days with both groups:', len(b), '| missed group ahead on win rate on', int((b.mw>b.fw).sum()), 'equal', int((b.mw==b.fw).sum()), '| on avg return on', int((b.ma>b.fa).sum()))
print('day-weighted: fillable win %.1f%% avg %+.2f%% | missed win %.1f%% avg %+.2f%%'%(100*b.fw.mean(),100*b.fa.mean(),100*b.mw.mean(),100*b.ma.mean()))
m.to_pickle('drift2y.pkl')
