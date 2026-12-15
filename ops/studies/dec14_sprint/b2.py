import sys; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
def mk(id_, uni, conds, entry, exit_='sma5', hold=7, stop=3.0, target=1.5, valid=1, mc=("bull_calm",)):
    return {"id": id_, "label": id_, "family": "x", "about": "x", "universe": uni, "conditions": conds, "entry": entry,
            "stop": {"atr": stop}, "target": target if isinstance(target, dict) else {"atr": target}, "exit": exit_, "max_hold": hold, "valid_days": valid,
            "market_conditions": list(mc)}
L = lambda k: {"kind": "limit_next", "price": f"close - {k}*atr10"}
bases = [
 mk("R_E1", "etf", ["close > sma200", "is_lev < 0.5"], L(0.5), 'prev_high'),
 mk("R_E2", "etf", ["close > sma200", "is_lev < 0.5"], L(1.0), 'prev_high'),
 mk("R_E3", "etf", ["close > sma200", "is_lev < 0.5"], L(1.0), 'sma5'),
 mk("R_E4", "etf", ["close > sma200", "is_lev < 0.5", "ret5 < -0.02"], L(0.5), 'sma5'),
 mk("R_E5", "etf", ["close > sma200", "is_lev < 0.5", "ibs < 0.25"], {"kind": "close"}, 'prev_high'),
 mk("R_S1", "stock", ["close > sma200", "close > sma50", "rs_pct > 0.7"], L(1.0), 'prev_high'),
 mk("R_S2", "stock", ["close > sma200", "close > sma50", "rs_pct > 0.7"], L(1.5), 'sma5'),
 mk("R_S3", "stock", ["close > sma200", "atr_pct < 0.018", "rsi2 < 15"], {"kind": "close"}, 'sma5'),
 mk("R_S4", "stock", ["close > sma200", "low <= sma50*1.005", "close > sma50", "ibs > 0.6", "slope50 > 0"], {"kind": "close"}, 'high7', 8),
 mk("R_S5", "stock", ["close > sma200", "open < low[1]", "close > open", "close > low[1]", "rs_pct > 0.6"], {"kind": "close"}, 'high7', 7),
 mk("R_S6", "stock", ["close > sma200", "rs_pct > 0.8", "streak <= -3", "close > sma20"], {"kind": "close"}, 'sma5', 7),
 mk("R_S7", "stock", ["close > sma200", "rs_pct > 0.8", "close < sma5", "close > sma20", "low > low[1]", "close > open"], {"kind": "close"}, 'prev_high', 6),
]
only = sys.argv[1:] if __name__ == "__main__" else ["-"]
for sp in bases:
    if only and sp['id'] not in only: continue
    t = trades(sp)
    if t is None: print(sp['id'], 'no trades'); continue
    q = t[(~t.has.fillna(False))]
    a, b = two(t); c, d = two(q)
    print(f"== {sp['id']} {sp['universe']} {sp['conditions'][2:] or ''} {sp['entry'].get('price','close')} exit {sp['exit']} fill {t.filled.mean():.2f}")
    print('   all calm ', fmt(a, b)); print('   no-A+ day', fmt(c, d), flush=True)
    search(q, need=0.77, top=4)
