"""Earnings dates (Nasdaq calendar, 2008-now) joined to the sprint's base trades: do report windows hold an A+ trade
on quiet days (calm bull, no A+ setup, breadth not broadening)?"""
import sys; sys.path.insert(0, __file__.rsplit('/', 2)[0] + '/dec14_sprint')
import h
from h import *
import warnings; warnings.filterwarnings('ignore')
i = ind(); close = i['close']; idx = close.index; cols = close.columns
e = pd.read_csv('/tmp/trial-earn/earncal.csv.gz', parse_dates=['date'])
e = e[e.ticker.isin(cols)]
T, N = len(idx), len(cols)
since = np.full((T, N), 999.0); to = np.full((T, N), 999.0); react = np.full((T, N), np.nan); surp = np.full((T, N), np.nan)
cv = close.values.astype(float)
for tk, g in e.groupby('ticker'):
    j = cols.get_loc(tk)
    pos = np.unique(idx.searchsorted(g.date.values))          # first session on or after the report date
    pos = pos[pos < T]
    sp = dict(zip(idx.searchsorted(g.date.values), pd.to_numeric(g.surprise_pct, errors='coerce').values))
    for a, p in enumerate(pos):
        nxt = pos[a + 1] if a + 1 < len(pos) else T
        k = np.arange(nxt - p); since[p:nxt, j] = k
        if p >= 1 and p + 1 < T:
            r2 = cv[p + 1, j] / cv[p - 1, j] - 1               # two-session reaction: known at the close of D+1
            react[p + 1:nxt, j] = r2
        surp[p:nxt, j] = sp.get(p, np.nan)
        prev = pos[a - 1] if a else 0
        to[prev:p, j] = np.minimum(to[prev:p, j], p - np.arange(prev, p))
    to[pos, j] = 0
print('reports joined:', len(e), 'tickers', e.ticker.nunique(), flush=True)

def attach(t):
    if 't' in t.columns and 'j' in t.columns:
        ti, tj = t['t'].values.astype(int), t['j'].values.astype(int)
    else:
        ti, tj = idx.get_indexer(t['signal_date']), cols.get_indexer(t['ticker'])
    ok = (ti >= 0) & (tj >= 0)
    for nm, arr in (('e_since', since), ('e_to', to), ('e_react', react), ('e_surp', surp)):
        v = np.full(len(t), np.nan); v[ok] = arr[ti[ok], tj[ok]]; t[nm] = v
    t = t[t.e_since.notna() & ((t.e_since < 999) | (t.e_to < 999))]       # tickers with reports only (no ETFs)
    return t

def line(lab, g):
    a, b = two(g); print(f'   {lab:44}', fmt(a, b), flush=True)

for name in ('uni_close_high7', 'uni_close_sma5', 'uni_lim05_sma5', 'g_gapreclaim', 'g_sma20hold', 'pool'):
    t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')
    if 'cond' not in t.columns: continue
    t = attach(t[t.cond == 'bull_calm'].copy())
    q = t[(~t.has.fillna(False)) & ~(t.mkt_breadth50_chg5 >= 0.09)]
    print('==', name, '| quiet days, stocks with report dates'); line('all', q)
    line('report within 1-3 sessions', q[(q.e_to >= 1) & (q.e_to <= 3)])
    line('report within 4-8 sessions', q[(q.e_to >= 4) & (q.e_to <= 8)])
    line('report day or the day after (0-1)', q[q.e_since <= 1])
    line('no report within 8 sessions ahead', q[q.e_to > 8])
    for lo, hi in ((1, 1), (2, 3), (4, 10), (11, 25)):
        p = q[(q.e_since >= lo) & (q.e_since <= hi)]
        line(f'{lo}-{hi} after report, reaction > +5%', p[p.e_react > 0.05])
        line(f'{lo}-{hi} after report, reaction 0..+5%', p[(p.e_react > 0) & (p.e_react <= 0.05)])
        line(f'{lo}-{hi} after report, reaction < -5%', p[p.e_react < -0.05])
    line('1-10 after, surprise > +10%, reaction > +3%', q[(q.e_since >= 1) & (q.e_since <= 10) & (q.e_surp > 10) & (q.e_react > 0.03)])
    if name.startswith('uni_close_high7') or name == 'g_gapreclaim':
        h.STATES = [s for s in h.STATES if s not in ('e_since', 'e_to', 'e_react', 'e_surp')] + ['e_since', 'e_to', 'e_react', 'e_surp']
        print('   pairs with a report state, 78%+:')
        out = [r for r in search(q, min_tr_days=120, min_oos_days=50, need=0.78, top=0, min_pf=1.5, quiet=True) if any(k[0].startswith('e_') for k in r[1])]
        for sc, key, a, b in out[:6]:
            print('     ', ' & '.join(f"{k[0]}[{k[1]},{k[2]}]" for k in key)); print('          ', fmt(a, b))
        print('     found with a report state:', len(out), flush=True)
