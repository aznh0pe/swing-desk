"""Which new market readings lift EVERY trigger on quiet calm-bull days? (robust states, not one lucky cell)"""
import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
tabs = ['g_gapreclaim','g_lowreclaim','g_outsideup','g_sma20hold','g_sma50hold','g_upondown','t_3down50_high7','t_accum_high7','t_3down50_sma5','t_3down50_prev_high','uni_close_high7','uni_close_sma5','uni_rsi30_lim075_prevhigh_v2','uni_lim10_sma5']
mfe = ['m_' + c for c in MF]
qs = (0, .1, .2, .4, .6, .8, .9, 1.0)
tr_days = M.index[M.index < SPLIT]
acc = {}
for name in tabs:
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')
    t = t[['t','j','signal_date','filled','ret']].copy()
    t = t.join(DAYS[['cond','has']], on='signal_date')
    t = t[(t.cond == 'bull_calm') & (~t.has.fillna(False).astype(bool)) & t.filled & t.ret.notna()]
    t = t.join(M[MF].astype('float32').add_prefix('m_'), on='signal_date')
    istr = (t.signal_date < SPLIT).values; w = (t.ret.values > 0).astype(float); r = t.ret.values
    bw = (w[istr].mean(), w[~istr].mean())
    for f in mfe:
        x = t[f].values.astype(float)
        dv = M.loc[(DAYS.cond.reindex(M.index) == 'bull_calm') & (M.index < SPLIT), f[2:]].dropna().values   # edges on calm-bull train days
        e = np.unique(np.quantile(dv, qs))
        cells = [(e[0], e[1]), (e[0], e[2]), (e[-3], e[-1]), (e[-2], e[-1])] if len(e) >= 6 else []
        for lo, hi in cells:
            m = (x >= lo) & (x <= hi)
            a, b = m & istr, m & ~istr
            if a.sum() < 150 or b.sum() < 80: continue
            pa = r[a]; pb = r[b]
            pfa = pa[pa>0].sum() / max(1e-9, -pa[pa<=0].sum()); pfb = pb[pb>0].sum() / max(1e-9, -pb[pb<=0].sum())
            acc.setdefault((f, round(float(lo),4), round(float(hi),4)), []).append((name, w[a].mean() - bw[0], w[b].mean() - bw[1], w[a].mean(), w[b].mean(), pfa, pfb, int(a.sum()), int(b.sum())))
    print(name, len(t), 'base', round(bw[0],3), round(bw[1],3), flush=True)
rows = []
for k, v in acc.items():
    if len(v) < 8: continue
    la = np.array([x[1] for x in v]); lb = np.array([x[2] for x in v])
    rows.append((min(np.median(la), np.median(lb)), k, np.median(la), np.median(lb), (la > 0.02).mean(), (lb > 0.02).mean(), np.median([x[5] for x in v]), np.median([x[6] for x in v]), len(v)))
rows.sort(key=lambda r: -r[0])
print('state | median lift train / unseen | share of triggers lifted 2+ pts train / unseen | median PF train / unseen | triggers')
for sc, k, a, b, sa, sb, pa, pb, n in rows[:40]:
    print(f"{k[0]}[{k[1]},{k[2]}]  {a:+.3f} / {b:+.3f} | {sa:.2f} / {sb:.2f} | {pa:.2f} / {pb:.2f} | {n}")
import pickle; pickle.dump(acc, open('/tmp/lift_acc.pkl','wb'))
