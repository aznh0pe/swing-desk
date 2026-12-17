"""Calm bear market: a green dip as the volatility of volatility (VVIX) falls. Dose, neighbors, overlap with month-end."""
import sys; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore')
SPLIT = pd.Timestamp('2022-01-01')
DAYS = pd.read_pickle('/tmp/days.pkl'); E = pd.read_pickle('/tmp/nf_macro.pkl'); M = pd.read_pickle('/tmp/nf_market.pkl')
def st(g):
    if len(g) == 0: return 'n=0'
    d = g.groupby('signal_date').ret.apply(lambda x: (x > 0).mean()); pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return f"n={len(g):5d} d={len(d):3d} w={(g.ret>0).mean():.3f} dw={d.mean():.3f} pf={pos/neg if neg>0 else 99:.2f}"
def both(g): return st(g[g.signal_date < SPLIT]) + ' | ' + st(g[g.signal_date >= SPLIT])
def yrs(g): return ' '.join(f"{y%100:02d}:{(x.ret>0).mean():.2f}/{x.signal_date.nunique()}" for y, x in g.groupby(g.signal_date.dt.year) if len(x) >= 20)
t = pd.read_pickle('/home/claude/work/sprint/x_green_prev_high.pkl')
t = t.join(DAYS[['cond', 'has']], on='signal_date', rsuffix='_d')
t = t[(t.cond == 'bear_calm') & t.filled & t.ret.notna()].join(E[['vvix_chg5', 'vvix', 'ts_chg5']], on='signal_date').join(M[['tdom_rev']], on='signal_date')
print('columns with atr/rs:', [c for c in t.columns if c in ('atr_pct', 'rs_pct', 'rsi2', 'dist200')])
print('base', both(t))
print('-- dose: VVIX 5-session change')
for x in (0.0, -0.03, -0.06, -0.09, -0.12, -0.15):
    print(f'   <= {x:+.2f}:', both(t[t.vvix_chg5 <= x]))
print('   >= +0.05 (rising):', both(t[t.vvix_chg5 >= 0.05]))
g = t[t.vvix_chg5 <= -0.06]
print('-- with VVIX down 6%+: variants')
for nm, m in (('ATR < 4%', g.atr_pct < 0.04), ('ATR < 3%', g.atr_pct < 0.03), ('ATR < 4% & rs > .5', (g.atr_pct < 0.04) & (g.rs_pct > 0.5)), ('not month-end (more than 7 sessions left)', g.tdom_rev > 6), ('month-end (last 7)', g.tdom_rev <= 6),
              ('ATR < 4%, not month-end', (g.atr_pct < 0.04) & (g.tdom_rev > 6)), ('days with no A+ (old book)', ~g.has.fillna(False).astype(bool))):
    x = g[m]; print(f'   {nm:42}', both(x)); 
x = g[(g.atr_pct < 0.04)]; print('   ATR<4% by year:', yrs(x))
x = g[(g.atr_pct < 0.04) & (g.tdom_rev > 6)]; print('   ATR<4% not month-end by year:', yrs(x))
u = t[(t.atr_pct < 0.04) & ((t.vvix_chg5 <= -0.06) | (t.tdom_rev <= 6))]
print('-- union with the month-end state (ATR<4%):', both(u)); print('   by year:', yrs(u))
cal = DAYS[DAYS.cond == 'bear_calm'].join(E[['vvix_chg5']]).join(M[['tdom_rev']])
tr = cal.index < SPLIT
for nm, m in (('month-end', cal.tdom_rev <= 6), ('VVIX down 6%+', cal.vvix_chg5 <= -0.06), ('either', (cal.tdom_rev <= 6) | (cal.vvix_chg5 <= -0.06))):
    print(f'   calm-bear sessions in state {nm}: {int((m & tr).sum())} of {int(tr.sum())} | {int((m & ~tr).sum())} of {int((~tr).sum())}')
