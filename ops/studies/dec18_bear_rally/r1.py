import sys, json, copy; sys.path.insert(0, '/home/claude/work/sprint')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, h
P = json.load(open('/home/claude/work/state1217/strategy/params.json'))['data']['params']
base = copy.deepcopy(P['custom']['R_LEADER_SMA20_RECLAIM_THRUST']['spec']); base.pop('market_conditions', None); base['params'] = {'rs': 0.7, 's': 0.022, 'stop': 3}
S = {}
S['thrust_reclaim'] = base
S['thrust_dip_leader'] = {**copy.deepcopy(base), 'id': 'R_X1', 'label': 'x1', 'conditions': ['rs_pct >= 0.7', 'close > sma200', 'close > sma50', 'close < open', 'rsi2 < 25', '(spy / spy[3] - 1) >= 0.015'], 'exit': 'prev_high', 'max_hold': 7, 'target': {'atr': 2}}
S['breadth_day_leader_green'] = {**copy.deepcopy(base), 'id': 'R_X2', 'label': 'x2', 'conditions': ['rs_pct >= 0.7', 'close > sma200', 'close > open', 'adv >= 0.8', 'close < sma5'], 'exit': 'prev_high', 'max_hold': 7, 'target': {'atr': 2}}
S['breadth_day_any_green_dip'] = {**copy.deepcopy(base), 'id': 'R_X3', 'label': 'x3', 'universe': 'all', 'conditions': ['close > open', 'adv >= 0.75', 'close < sma5', 'rsi2 < 40'], 'exit': 'prev_high', 'max_hold': 7, 'target': {'atr': 2}}
S['spy_thrust_etf_dip'] = {**copy.deepcopy(base), 'id': 'R_X4', 'label': 'x4', 'universe': 'etf', 'conditions': ['(spy / spy[5] - 1) >= 0.02', 'close < sma5', 'rsi2 < 30'], 'exit': 'prev_high', 'max_hold': 7, 'target': {'atr': 2}}
out = {}
for k, sp in S.items():
    try:
        t = h.trades(sp)
    except Exception as e:
        print(k, 'ERR', str(e)[:300]); continue
    if t is None: print(k, 'no trades'); continue
    h.overview(t, k); out[k] = t
pd.to_pickle(out, '/tmp/rally_r1.pkl')
