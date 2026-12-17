"""Do the short-selling readings lift or sink trades in BOTH periods (2011-2021 | 2022-now)? Median over tables."""
import sys; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore')
SPLIT = pd.Timestamp('2022-01-01'); START = pd.Timestamp('2011-06-01')
DAYS = pd.read_pickle('/tmp/days.pkl'); SV = dict(np.load('/tmp/nf_short.npz'))
QS = (0, .1, .2, .4, .6, .8, .9, 1.0)
def run(tabs, sel, label, show=6):
    acc = {}; bases = []
    for name in tabs:
        t = pd.read_pickle(name if name.startswith('/') else f'/home/claude/work/sprint/{name}.pkl')
        t = t[['t', 'j', 'signal_date', 'filled', 'ret']].join(DAYS[['cond', 'has']], on='signal_date', rsuffix='_d')
        t = t[sel(t) & t.filled & t.ret.notna() & (t.signal_date >= START)]
        if len(t) < 600: continue
        ti, tj = t.t.values.astype(int), t.j.values.astype(int)
        istr = (t.signal_date < SPLIT).values; w = (t.ret.values > 0).astype(float); r = t.ret.values
        bases.append((w[istr].mean(), w[~istr].mean(), int(istr.sum()), int((~istr).sum())))
        for f, mat in SV.items():
            x = mat[ti, tj].astype(float); v = x[istr & ~np.isnan(x)]
            if len(v) < 300: continue
            e = np.unique(np.quantile(v, QS))
            if len(e) < 6: continue
            for nm, lo, hi in (('low10', e[0], e[1]), ('low20', e[0], e[2]), ('high20', e[-3], e[-1]), ('high10', e[-2], e[-1])):
                m = (x >= lo) & (x <= hi); a, b = m & istr, m & ~istr
                if a.sum() < 120 or b.sum() < 60: continue
                pf = lambda z: z[z > 0].sum() / max(1e-9, -z[z <= 0].sum())
                acc.setdefault((f, nm), []).append((w[a].mean() - bases[-1][0], w[b].mean() - bases[-1][1], pf(r[a]), pf(r[b]), w[a].mean(), w[b].mean()))
    if not bases: print('==', label, 'no table'); return
    rows = [(min(np.median([x[0] for x in v]), np.median([x[1] for x in v])), max(np.median([x[0] for x in v]), np.median([x[1] for x in v])), k, v) for k, v in acc.items() if len(v) >= max(1, len(bases) // 2)]
    print(f"== {label}: {len(bases)} tables, base win {np.median([b[0] for b in bases]):.3f} / {np.median([b[1] for b in bases]):.3f}")
    f = lambda k, v: f"   {k[0]:10} {k[1]:6} lift {np.median([x[0] for x in v]):+.3f} / {np.median([x[1] for x in v]):+.3f}  win {np.median([x[4] for x in v]):.3f} / {np.median([x[5] for x in v]):.3f}  PF {np.median([x[2] for x in v]):.2f} / {np.median([x[3] for x in v]):.2f}  tables {len(v)}"
    print('  best in both:'); [print(f(k, v)) for _, _, k, v in sorted(rows, key=lambda r: -r[0])[:show]]
    print('  worst in both:'); [print(f(k, v)) for _, _, k, v in sorted(rows, key=lambda r: r[1])[:3]]
quiet = lambda t: (t.cond == 'bull_calm') & (~t.has.fillna(False).astype(bool))
G = ['g_gapreclaim', 'g_lowreclaim', 'g_outsideup', 'g_sma20hold', 'g_sma50hold', 'g_upondown', 't_3down50_high7', 't_accum_high7', 't_3down50_sma5', 't_3down50_prev_high', 'uni_close_high7', 'uni_lim10_sma5', 'uni_rsi30_lim075_prevhigh_v2']
run(G, quiet, 'quiet calm-bull days')
run(['t_3down50_sma5', 't_3down50_prev_high', 'uni_lim10_sma5', 'uni_rsi30_lim075_prevhigh_v2'], quiet, 'quiet calm-bull days, dips only', show=4)
for c in ('bull_stress', 'bear_calm', 'bear_stress'):
    run(['x_dip20_sma5', 'x_green_prev_high', 'x_gaprec_high7', 'pool'], (lambda c_: (lambda t: t.cond == c_))(c), c, show=4)
for c in ('bull_calm', 'bull_stress', 'bear_stress'):
    run(['/home/claude/work/aplus.pkl'], (lambda c_: (lambda t: t.cond == c_))(c), f'A+ setups, {c}', show=3)
run(['pool'], lambda t: (t.cond == 'bull_calm'), 'live signals (all grades), calm bull', show=4)
