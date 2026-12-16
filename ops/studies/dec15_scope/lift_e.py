"""Volatility term structure (Cboe) and Fed days as market states: robust lift across trigger tables."""
import sys, json; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
mc = pd.read_csv('/tmp/macro/macro.csv.gz', parse_dates=['date'])
P = mc.pivot_table(index='date', columns='series', values='value', aggfunc='last')
idx = M.index
g = lambda k: P[k].reindex(idx).ffill().shift(1)       # Cboe closes come after the stock close: use the prior day's
E = pd.DataFrame(index=idx)
E['ts'] = g('cboe_vix') / g('cboe_vix3m'); E['ts_chg5'] = E.ts - E.ts.shift(5); E['ts_max5'] = E.ts.rolling(5).max(); E['ts_min20'] = E.ts.rolling(20).min()
E['vvix'] = g('cboe_vvix'); E['vvix_vix'] = g('cboe_vvix') / g('cboe_vix'); E['vvix_chg5'] = E.vvix / E.vvix.shift(5) - 1
E['skew'] = g('cboe_skew'); E['skew_rank'] = E['skew'].rolling(252, min_periods=120).rank(pct=True)
E['v9d_vix'] = g('cboe_vix9d') / g('cboe_vix')
E['v6m_3m'] = g('cboe_vix6m') / g('cboe_vix3m') if 'cboe_vix6m' in P else np.nan
fomc = pd.DatetimeIndex(json.load(open('/tmp/macro/fomc.json')))
pos = np.searchsorted(fomc.values, idx.values)
nxt = np.array([(fomc[p] - d).days if p < len(fomc) else 99 for p, d in zip(pos, idx)], float)
prv = np.array([(d - fomc[p - 1]).days if p > 0 else 99 for p, d in zip(pos, idx)], float)
E['to_fomc'] = np.minimum(nxt, 30); E['since_fomc'] = np.minimum(prv, 30)
E.to_pickle('/tmp/nf_macro.pkl')
feats = [c for c in E.columns if E[c].notna().sum() > 2500]
def run(tabs, sel, label, qs=(0, .1, .2, .4, .6, .8, .9, 1.0)):
    acc = {}
    for name in tabs:
        t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')[['signal_date','filled','ret']]
        t = t.join(DAYS[['cond','has']], on='signal_date', rsuffix='_d')
        t = t[sel(t) & t.filled & t.ret.notna()].join(E[feats], on='signal_date')
        if len(t) < 800: continue
        istr = (t.signal_date < SPLIT).values; w = (t.ret.values > 0).astype(float); r = t.ret.values
        bw = (w[istr].mean(), w[~istr].mean())
        for f in feats:
            x = t[f].values.astype(float); v = x[istr & ~np.isnan(x)]
            if len(v) < 300: continue
            e = np.unique(np.quantile(v, qs))
            if len(e) < 6: continue
            for lo, hi in ((e[0], e[1]), (e[0], e[2]), (e[-3], e[-1]), (e[-2], e[-1])):
                m = (x >= lo) & (x <= hi); a, b = m & istr, m & ~istr
                if a.sum() < 150 or b.sum() < 80: continue
                pf = lambda z: z[z > 0].sum() / max(1e-9, -z[z <= 0].sum())
                acc.setdefault((f, 'low' if lo == e[0] else 'high', round(float(lo), 3), round(float(hi), 3) if False else ('10%' if (lo, hi) in ((e[0], e[1]), (e[-2], e[-1])) else '20%')), []).append((w[a].mean() - bw[0], w[b].mean() - bw[1], pf(r[a]), pf(r[b])))
    rows = [(min(np.median([x[0] for x in v]), np.median([x[1] for x in v])), k, np.median([x[0] for x in v]), np.median([x[1] for x in v]), np.median([x[2] for x in v]), np.median([x[3] for x in v]), len(v)) for k, v in acc.items() if len(v) >= max(2, len(tabs) // 2)]
    rows.sort(key=lambda r: -r[0])
    print('==', label)
    for sc, k, a, b, pa, pb, n in rows[:8]:
        print(f"   {k[0]:10} {k[1]:4} {k[3]:3}  lift {a:+.3f} / {b:+.3f}  PF {pa:.2f} / {pb:.2f}  tables {n}")
quiet = lambda t: (t.cond == 'bull_calm') & (~t.has.fillna(False).astype(bool))
G = ['g_gapreclaim','g_lowreclaim','g_outsideup','g_sma20hold','g_sma50hold','g_upondown','t_3down50_high7','t_accum_high7','t_3down50_sma5','t_3down50_prev_high','uni_close_high7','uni_lim10_sma5']
run(G, quiet, 'quiet calm-bull days, 12 trigger tables')
for c in ('bull_stress', 'bear_calm', 'bear_stress'):
    run(['x_dip20_sma5', 'x_green_prev_high', 'x_gaprec_high7', 'pool'], (lambda c_: (lambda t: t.cond == c_))(c), f'{c}, 4 tables')
