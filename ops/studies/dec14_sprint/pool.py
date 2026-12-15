import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
t = pd.read_pickle('/home/claude/work/replay_t.pkl')
i = ind(); mk = i['market']
cols = {('mkt_' + k): fn(mk) for k, fn in RS.STATE_MARKET.items()}; cols['mkt_spy_ret1'] = mk['spy'] / mk['spy'].shift(1) - 1
t = t.join(pd.DataFrame(cols), on='signal_date')
for k in RS.STATE_STOCK_EXTRA:
    df = i.get(k); ii, jj = df.index.get_indexer(t['signal_date']), df.columns.get_indexer(t['ticker'])
    ok = (ii >= 0) & (jj >= 0); v = np.full(len(t), np.nan); v[ok] = df.values[ii[ok], jj[ok]]; t[k] = v
t = t.join(DAYS[['cond', 'has']], on='signal_date')
t.to_pickle('/home/claude/work/sprint/pool.pkl')
q = t[(t.cond == 'bull_calm') & (~t.has.fillna(False))]
print('calm no-A+ pool: all strategies', fmt(*two(q)))
g = q[q.filled & q.ret.notna()]
for s, x in g.groupby('strategy'):
    a, b = two(x)
    if a['n'] + b['n'] >= 300: print(f'  {s:36}', fmt(a, b))
print('--- pooled pairs, 77%+'); search(q, min_tr_days=150, min_oos_days=60, need=0.77, top=15)
