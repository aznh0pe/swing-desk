"""Sprint harness: base trades -> where do they win on ordinary calm-bull days (no A+ setup that day)?"""
import sys, json, itertools, time
import numpy as np, pandas as pd
sys.path.insert(0, '/home/claude/swing-desk')
from engine import data as D, indicators as I, strategies as S, backtest as B, rules as R, research as RS
DATA = '/tmp/data1214'
SPLIT = pd.Timestamp('2022-01-01')
_ind = None
def ind():
    global _ind
    if _ind is None:
        _ind = I.compute(D.load_history(DATA), D.load_universe(DATA))
    return _ind
P = S.params_with_defaults(None)
DAYS = pd.read_pickle('/tmp/days.pkl')   # cond, aplus_n, has per session

def trades(spec):
    i = ind()
    errs = R.validate(spec)
    if errs:
        raise ValueError(errs)
    plan = R.build_plan(spec, i, P, S.base_masks(i, P), spec.get('params') or {})
    t = B.simulate(plan, i, P, include_unfilled=True)
    if t is None or t.empty:
        return None
    mk = i['market']
    cols = {('mkt_' + k): fn(mk) for k, fn in RS.STATE_MARKET.items()}
    cols['mkt_spy_ret1'] = mk['spy'] / mk['spy'].shift(1) - 1
    t = t.join(pd.DataFrame(cols), on='signal_date')
    for k in RS.STATE_STOCK_EXTRA + ('sector_up',):
        df = i.get(k) if hasattr(i, 'get') else None
        if df is None: continue
        ii, jj = df.index.get_indexer(t['signal_date']), df.columns.get_indexer(t['ticker'])
        ok = (ii >= 0) & (jj >= 0); v = np.full(len(t), np.nan); v[ok] = df.values[ii[ok], jj[ok]]; t[k] = v
    t = t.join(DAYS[['cond', 'has']], on='signal_date')
    return t

def cell(g):
    g = g[g['filled'] & g['ret'].notna()]
    if not len(g): return dict(n=0, days=0, win=np.nan, dwin=np.nan, avg=np.nan, pf=np.nan)
    d = g.groupby('signal_date')['ret'].apply(lambda x: float((x > 0).mean()))
    pos, neg = g.ret[g.ret > 0].sum(), -g.ret[g.ret <= 0].sum()
    return dict(n=len(g), days=len(d), win=round(float((g.ret > 0).mean()), 3), dwin=round(float(d.mean()), 3),
                avg=round(float(g.ret.mean()) * 100, 2), pf=round(float(pos / neg), 2) if neg > 0 else np.inf)

def two(g):
    a, b = cell(g[g.signal_date < SPLIT]), cell(g[g.signal_date >= SPLIT])
    return a, b

def fmt(a, b):
    return f"tr n={a['n']:5d} d={a['days']:4d} w={a['win']:.3f} dw={a['dwin']:.3f} avg={a['avg']:+.2f} pf={a['pf']:.2f} | oos n={b['n']:5d} d={b['days']:4d} w={b['win']:.3f} dw={b['dwin']:.3f} avg={b['avg']:+.2f} pf={b['pf']:.2f}"

def overview(t, label=''):
    print('==', label, 'signals', len(t), 'fill rate', round(float(t.filled.mean()), 3))
    print('  all            ', fmt(*two(t)))
    for c in ('bull_calm', 'bull_stress', 'bear_calm', 'bear_stress'):
        print(f'  {c:14}', fmt(*two(t[t.cond == c])))
    q = t[(t.cond == 'bull_calm') & (~t.has.fillna(False))]
    print('  calm, no A+ day', fmt(*two(q)))
    return q

STATES = ['mkt_vix_ratio', 'mkt_vix_chg3', 'mkt_spy_ret3', 'mkt_spy_ret5', 'mkt_spy_ret20', 'mkt_spy_rsi2', 'mkt_spy_ret1', 'mkt_spy_below_20d_high',
          'mkt_breadth50', 'mkt_breadth50_chg5', 'mkt_vix', 'rsi2', 'atr_pct', 'dist50', 'dist200', 'rs_pct', 'ret5', 'ibs', 'adx14', 'vol_ratio',
          'streak', 'depth_atr', 'slope200', 'beta250', 'dcap250', 'attn']

def search(q, min_tr_days=120, min_oos_days=45, need=0.78, top=12, pairs=True, qs=(0, .2, .4, .6, .8, 1.0), min_pf=1.3, quiet=False):
    """Single and pair buckets (edges set on train) at need+ win and day-win in BOTH periods. numpy-fast."""
    q = q[q.filled & q.ret.notna()].reset_index(drop=True)
    ret = q.ret.values.astype(float); w = (ret > 0).astype(float)
    dcode, _ = pd.factorize(q.signal_date); nd = dcode.max() + 1
    istr = (q.signal_date < SPLIT).values
    dtr = np.zeros(nd, bool); dtr[dcode[istr]] = True
    cells = {}
    for s in STATES:
        if s not in q.columns: continue
        x = q[s].values.astype(float); v = x[istr & ~np.isnan(x)]
        if len(v) < 300: continue
        e = np.unique(np.quantile(v, qs))
        rng = list(zip(e[:-1], e[1:]))
        if len(e) >= 4: rng += [(e[0], e[2]), (e[-3], e[-1])]
        for lo, hi in rng:
            cells[(s, round(float(lo), 4), round(float(hi), 4))] = (x >= lo) & (x <= hi)
    def stats(m):
        res = []
        for per in (istr, ~istr):
            mm = m & per; n = int(mm.sum())
            if n == 0: res.append(None); continue
            cnt = np.bincount(dcode[mm], minlength=nd); ws = np.bincount(dcode[mm], weights=w[mm], minlength=nd)
            dd = cnt > 0; r = ret[mm]; pos = r[r > 0].sum(); neg = -r[r <= 0].sum()
            res.append(dict(n=n, days=int(dd.sum()), win=round(float(w[mm].mean()), 3), dwin=round(float((ws[dd] / cnt[dd]).mean()), 3),
                            avg=round(float(r.mean()) * 100, 2), pf=round(float(pos / neg), 2) if neg > 0 else np.inf))
        return res
    out = []
    def consider(key, m):
        a, b = stats(m)
        if a and b and a['days'] >= min_tr_days and b['days'] >= min_oos_days and min(a['win'], b['win'], a['dwin'], b['dwin']) >= need \
                and min(a['pf'], b['pf']) >= min_pf:
            out.append((min(a['dwin'], b['dwin'], a['win'], b['win']), key, a, b))
    for k, m in cells.items():
        consider((k,), m)
    if pairs:
        ks = list(cells)
        for k1, k2 in itertools.combinations(ks, 2):
            if k1[0] == k2[0]: continue
            m = cells[k1] & cells[k2]
            if m.sum() < 300: continue
            consider((k1, k2), m)
    out.sort(key=lambda r: -r[0])
    if not quiet:
        for sc, key, a, b in out[:top]:
            print('   ', ' & '.join(f"{k[0]}[{k[1]},{k[2]}]" for k in key)); print('        ', fmt(a, b), flush=True)
        print('   found', len(out), flush=True)
    return out
