import sys, json, copy; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, h
P = json.load(open('/tmp/rb3/strategy/params.json'))['data']['params']
for n in ('R_GAPDOWN_RECLAIM', 'R_FEAR_FADE_LEADER'):
    c = P['custom'][n]; sp = copy.deepcopy(c['spec']); sp['params'] = c.get('params') or sp.get('params', {})
    print('\n####', n, '| market_conditions', sp.get('market_conditions'), '| params', sp['params'])
    t = h.trades(sp); h.overview(t, n)
    f = t[t.filled & t.ret.notna()]
    g = f.groupby([f.signal_date.dt.year, 'cond']).ret.agg(['size', lambda x: round(float((x > 0).mean()), 2)]).unstack('cond')
    print(g.tail(8).to_string())
