import sys, copy; sys.path.insert(0, '/home/claude/work/sprint')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, h
def spec(adv, rsi, extra=()):
    return {'id': 'R_X5', 'label': 'x5', 'family': 'Mean reversion', 'about': 'study', 'universe': 'all', 'regime': [],
            'conditions': ['close > open', f'adv >= {adv}', 'close < sma5', f'rsi2 < {rsi}', 'spy < spy_sma200'] + list(extra),
            'entry': {'kind': 'close'}, 'exit': 'prev_high', 'max_hold': 7, 'stop': {'atr': 3}, 'target': {'atr': 2}, 'valid_days': 1, 'params': {}}
res = {}
for adv in (0.7, 0.75, 0.8):
    for rsi in (20, 25, 30):
        t = h.trades(spec(adv, rsi)); q = t[t.cond == 'bear_calm']
        a, b = h.two(q); print(f'adv>={adv} rsi2<{rsi} bear_calm', h.fmt(a, b)); res[(adv, rsi)] = q
pd.to_pickle(res, '/tmp/rally_r3.pkl')
q = res[(0.75, 25)]; f = q[q.filled & q.ret.notna()]
print('\nyear by year (adv>=0.75, rsi2<25):')
g = f.groupby(f.signal_date.dt.year).agg(n=('ret', 'size'), days=('signal_date', 'nunique'), win=('ret', lambda x: round(float((x > 0).mean()), 3)))
print(g.to_string())
