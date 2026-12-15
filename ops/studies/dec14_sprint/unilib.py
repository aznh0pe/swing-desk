"""Universal base on calm-bull days: every liquid uptrend ticker, every day. Can a boosted model with rich daily
features pick a 78%+ slice on quiet days (no A+ setup) that holds on 2022-now?"""
import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
from b2 import mk, L
import warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier
i = ind(); mkf = i['market']
def frame(n): return i[n].values.astype(float)
close = frame('close')
FE = {}
for n in ['rsi2','rsi3','rsi14','ibs','pctb','streak','atr_pct','dist50','dist200','slope50','slope200','vol_ratio','ret5','ret63','ret126','adx14','rs_pct','sector_up','beta250','dcap250','attn','gap_up','is_etf','is_lev']:
    try: FE[n] = frame(n)
    except Exception as e: print('skip', n)
def sh(a, k):
    o = np.full_like(a, np.nan); o[k:] = a[:-k]; return o
FE['c_hh252'] = close / frame('hh252') - 1; FE['c_hh20'] = close / frame('hh20') - 1; FE['c_ll20'] = close / frame('ll20') - 1
FE['c_sma20'] = close / frame('sma20') - 1; FE['c_sma5'] = close / frame('sma5') - 1; FE['c_sma10'] = close / frame('sma10') - 1
atr = frame('atr10'); FE['range_atr'] = (frame('high') - frame('low')) / atr; FE['body_atr'] = (close - frame('open')) / atr
FE['r1'] = close / sh(close, 1) - 1; FE['r1_atr'] = (close - sh(close, 1)) / atr; FE['r2'] = sh(close, 1) / sh(close, 2) - 1; FE['r3'] = sh(close, 2) / sh(close, 3) - 1
FE['r10'] = close / sh(close, 10) - 1; FE['r20'] = close / sh(close, 20) - 1
FE['low_lt'] = (frame('low') < sh(frame('low'), 1)).astype(float); FE['v5_v20'] = frame('v5') / frame('v20')
MK = {('mkt_' + k): fn(mkf) for k, fn in RS.STATE_MARKET.items()}; MK['mkt_spy_ret1'] = mkf['spy'] / mkf['spy'].shift(1) - 1
MKD = pd.DataFrame(MK)
cal = pd.DataFrame({'dow': i['close'].index.dayofweek}, index=i['close'].index)
per = i['close'].index.to_period('M'); cal['tdom'] = cal.groupby(per).cumcount() + 1; cal['tdom_rev'] = cal.groupby(per).cumcount(ascending=False)
FCOLS = list(FE) + list(MK) + ['dow', 'tdom', 'tdom_rev']
def build(spec, tag):
    plan = R.build_plan(spec, i, P, S.base_masks(i, P), {})
    t = B.simulate(plan, i, P, include_unfilled=True)
    for n, a in FE.items(): t[n] = a[t['t'].values, t['j'].values]
    t = t.join(MKD, on='signal_date').join(cal, on='signal_date').join(DAYS[['cond', 'has']], on='signal_date')
    print(tag, 'signals', len(t), 'fill', round(t.filled.mean(), 3), flush=True)
    return t
def stat(g):
    g = g[g.filled & g.ret.notna()]
    if not len(g): return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):6d} d={len(d):4d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f}"
def study(t, tag):
    ok = (t.filled & t.ret.notna()).values; y = (t.ret > 0).fillna(False).astype(int).values
    X = np.nan_to_num(t[FCOLS].astype(float).values, nan=np.nan, posinf=1e6, neginf=-1e6); tr = (t.signal_date < SPLIT).values; yrs = t.signal_date.dt.year.values
    def model(): return HistGradientBoostingClassifier(max_depth=5, learning_rate=0.06, max_iter=250, min_samples_leaf=800, l2_regularization=1.0, random_state=0)
    pg = np.full(len(t), np.nan)
    for a, b in [(2008,2010),(2011,2013),(2014,2016),(2017,2019),(2020,2021)]:
        te = tr & (yrs >= a) & (yrs <= b); fit = tr & ~te & ok
        pg[te] = model().fit(X[fit], y[fit]).predict_proba(X[te])[:, 1]
    m = model().fit(X[tr & ok], y[tr & ok]); pg[~tr] = m.predict_proba(X[~tr])[:, 1]
    t['pg'] = pg
    quiet = ~t.has.fillna(False)
    print(f'-- {tag}: base quiet  train {stat(t[quiet & tr])} | oos {stat(t[quiet & ~tr])}')
    qs = np.nanquantile(pg[tr & ok], [0.90, 0.95, 0.98, 0.99, 0.995])
    for qq, thr in zip(('top10%', 'top5%', 'top2%', 'top1%', 'top0.5%'), qs):
        g = t[quiet & (t.pg >= thr)]
        print(f'   {qq:7} pg>={thr:.3f} train(oof) {stat(g[g.signal_date < SPLIT])} | oos {stat(g[g.signal_date >= SPLIT])}', flush=True)
    for k in (1, 3):
        g = t[quiet & ok].sort_values('pg', ascending=False).groupby('signal_date').head(k)
        print(f'   top-{k}/day         train(oof) {stat(g[g.signal_date < SPLIT])} | oos {stat(g[g.signal_date >= SPLIT])}')
    try:
        from sklearn.inspection import permutation_importance
        sub = np.flatnonzero(~tr & ok)[::7]
        pi = permutation_importance(m, X[sub], y[sub], n_repeats=2, random_state=0, scoring='roc_auc')
        top = np.argsort(-pi.importances_mean)[:10]
        print('   drivers (oos):', ', '.join(f"{FCOLS[k]} {pi.importances_mean[k]:.4f}" for k in top))
    except Exception as e: print('   pi err', e)
    t.to_pickle(f'/home/claude/work/sprint/uni_{tag}.pkl')
