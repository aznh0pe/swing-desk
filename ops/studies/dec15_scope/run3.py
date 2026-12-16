import sys; sys.path.insert(0,'/home/claude/work/sprint')
from scan2 import *
OLD = ['mkt_vix_ratio','mkt_vix_chg3','mkt_spy_ret3','mkt_spy_ret5','mkt_spy_ret20','mkt_spy_rsi2','mkt_spy_ret1','mkt_spy_below_20d_high','mkt_breadth50','mkt_breadth50_chg5','mkt_vix','rsi2','atr_pct','dist50','dist200','rs_pct','ret5','ibs','adx14','vol_ratio','streak','depth_atr','slope200','beta250','dcap250','attn','sector_up','is_etf']
name, conds = sys.argv[1], sys.argv[2].split(',')
need = float(sys.argv[3]) if len(sys.argv) > 3 else 0.78
t = pd.read_pickle(f'/home/claude/work/sprint/{name}.pkl')
t = t[t.cond.isin(conds)]
t = attach(t)
for c in OLD:
    if c in t.columns: t['s_o_' + c] = t[c].astype(float)
for cond in conds:
    q = t[t.cond == cond]
    scan(q, f'{name} {cond} all days', need=need, min_pf=1.5, min_tr_days=100, min_oos_days=50, top=10, show_lift=10)
