import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
import numpy as np, pandas as pd, warnings; warnings.filterwarnings('ignore')
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
SPLIT = pd.Timestamp('2022-01-01')
t = pd.read_pickle('/home/claude/work/sprint/pool.pkl')
t = t[t.filled & t.ret.notna()].reset_index(drop=True)
print(len(t), 'strategies', t.strategy.nunique())
F = ['rsi2','depth_atr','dist200','slope200','atr_pct','rs_pct','ibs','streak','adx14','vol_ratio','dist50','ret5','spy_dist200','spy_ret5','breadth50','vix','vix_ratio',
     'mkt_vix_chg3','mkt_vix_ratio_max5','mkt_spy_ret3','mkt_spy_ret20','mkt_spy_rsi2','mkt_spy_below_20d_high','mkt_breadth50_chg5','mkt_breadth200','mkt_spy_ret1','beta250','dcap250','attn']
F = [f for f in F if f in t.columns]
t['sid'] = t.strategy.astype('category').cat.codes
X = t[F + ['sid']].astype(float).values; y = (t.ret > 0).astype(int).values
tr = (t.signal_date < SPLIT).values
yrs = t.signal_date.dt.year.values
# out-of-fold predictions inside train (folds = blocks of years), so the threshold is chosen without touching 2022-now
oof = np.full(len(t), np.nan)
blocks = [(2008,2010),(2011,2013),(2014,2016),(2017,2019),(2020,2021)]
def model(): return HistGradientBoostingClassifier(max_depth=4, learning_rate=0.05, max_iter=300, min_samples_leaf=400, l2_regularization=1.0, categorical_features=[len(F)], random_state=0)
for a, b in blocks:
    te = tr & (yrs >= a) & (yrs <= b); fit = tr & ~te
    oof[te] = model().fit(X[fit], y[fit]).predict_proba(X[te])[:, 1]
m = model().fit(X[tr], y[tr]); p = m.predict_proba(X)[:, 1]
t['pg'] = np.where(tr, oof, p)
t.to_pickle('/home/claude/work/sprint/pool_gbm.pkl')
def stat(g):
    if not len(g): return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):6d} d={len(d):4d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} avg={g.ret.mean()*100:+.2f} pf={pos/neg if neg>0 else 99:.2f}"
quiet = (t.cond == 'bull_calm') & (~t.has.fillna(False))
from sklearn.metrics import roc_auc_score
print('AUC oof train', round(roc_auc_score(y[tr], oof[tr]), 3), 'oos', round(roc_auc_score(y[~tr], p[~tr]), 3), '| quiet-day oos', round(roc_auc_score(y[~tr & quiet.values], p[~tr & quiet.values]), 3))
for lab, msk in (('ALL signals', np.ones(len(t), bool)), ('QUIET days (calm bull, no A+)', quiet.values)):
    print(lab)
    for thr in (0.70, 0.74, 0.76, 0.78, 0.80, 0.82):
        g = t[msk & (t.pg >= thr)]
        print(f'  pg>={thr:.2f}  train(oof) {stat(g[g.signal_date < SPLIT])} | oos {stat(g[g.signal_date >= SPLIT])}')
# top-k per quiet day
for k in (1, 2, 3):
    g = t[quiet].sort_values('pg', ascending=False).groupby('signal_date').head(k)
    print(f'  quiet top-{k}/day  train(oof) {stat(g[g.signal_date < SPLIT])} | oos {stat(g[g.signal_date >= SPLIT])}')
