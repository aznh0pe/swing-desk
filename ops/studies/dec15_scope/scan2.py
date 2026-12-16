"""Scan every base-trade table against the new readings (nf.py): single cells, then pairs among the best cells.
Edges are fifths set on 2008-2021; a cell counts only if it clears the bar in BOTH periods."""
import sys; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, itertools, warnings
warnings.filterwarnings('ignore')
SPLIT = pd.Timestamp('2022-01-01')
M = pd.read_pickle('/tmp/nf_market.pkl')
F = dict(np.load('/tmp/nf_stock.npz'))
DAYS = pd.read_pickle('/tmp/days.pkl')
MF = [c for c in M.columns if M[c].notna().sum() > 3000]
SF = list(F)
EXTRA = {}          # more market series (macro probe), added by callers: name -> Series

def attach(t):
    t = t.copy()
    for c in ('cond', 'has'):
        if c in t.columns: t = t.drop(columns=c)
    t = t.join(DAYS[['cond', 'has']], on='signal_date')
    mm = M[MF].astype('float32').add_prefix('m_')
    t = t.join(mm, on='signal_date')
    for k, s in EXTRA.items():
        t['e_' + k] = s.reindex(t['signal_date']).values
    ti, tj = t['t'].values.astype(int), t['j'].values.astype(int)
    for k in SF:
        t['s_' + k] = F[k][ti, tj]
    return t

def stats(ret, w, dcode, nd, m):
    n = int(m.sum())
    if n == 0: return None
    cnt = np.bincount(dcode[m], minlength=nd); ws = np.bincount(dcode[m], weights=w[m], minlength=nd)
    dd = cnt > 0; r = ret[m]; pos = r[r > 0].sum(); neg = -r[r <= 0].sum()
    return dict(n=n, days=int(dd.sum()), win=float(w[m].mean()), dwin=float((ws[dd] / cnt[dd]).mean()), avg=float(r.mean()) * 100,
                pf=float(pos / neg) if neg > 0 else 99.0)

def fmt(a, b):
    f = lambda x: f"n={x['n']:6d} d={x['days']:4d} w={x['win']:.3f} dw={x['dwin']:.3f} avg={x['avg']:+.2f} pf={x['pf']:.2f}"
    return f(a) + ' | ' + f(b)

def scan(q, label, need=0.78, min_pf=1.3, min_tr_days=120, min_oos_days=45, feats=None, pairs=True, top=8, qs=(0, .2, .4, .6, .8, 1.0), kpair=70, show_lift=6):
    q = q[q.filled & q.ret.notna()].reset_index(drop=True)
    if len(q) < 500:
        print('==', label, 'too few', len(q)); return []
    ret = q.ret.values.astype(float); w = (ret > 0).astype(float)
    dcode, _ = pd.factorize(q.signal_date); nd = dcode.max() + 1
    istr = (q.signal_date < SPLIT).values
    base = (stats(ret, w, dcode, nd, istr), stats(ret, w, dcode, nd, ~istr))
    if base[0] is None or base[1] is None:
        print('==', label, 'one period empty'); return []
    print(f'== {label}: base {fmt(*base)}', flush=True)
    feats = feats or [c for c in q.columns if c[:2] in ('m_', 's_', 'e_')]
    cells = {}
    for s in feats:
        x = q[s].values.astype(float); v = x[istr & ~np.isnan(x)]
        if len(v) < 300: continue
        e = np.unique(np.quantile(v, qs))
        if len(e) < 3:
            for val in np.unique(v)[:6]:
                cells[(s, float(val), float(val))] = (x == val)
            continue
        rng = list(zip(e[:-1], e[1:]))
        if len(e) >= 4: rng += [(e[0], e[2]), (e[-3], e[-1])]
        e2 = np.unique(np.quantile(v, (0, .1, .9, 1.0)))
        if len(e2) == 4: rng += [(e2[0], e2[1]), (e2[2], e2[3])]
        for lo, hi in rng:
            cells[(s, round(float(lo), 5), round(float(hi), 5))] = (x >= lo) & (x <= hi)
    res = []
    for k, m in cells.items():
        a, b = stats(ret, w, dcode, nd, m & istr), stats(ret, w, dcode, nd, m & ~istr)
        if a and b and a['days'] >= min_tr_days and b['days'] >= min_oos_days:
            res.append((min(a['win'], b['win'], a['dwin'], b['dwin']), min(a['pf'], b['pf']), k, a, b))
    res.sort(key=lambda r: -r[0])
    out = [(sc, (k,), a, b) for sc, pf, k, a, b in res if sc >= need and pf >= min_pf]
    print(f'   singles tested {len(res)}; passing {len(out)}; best lifts:')
    for sc, pf, k, a, b in res[:show_lift]:
        print(f'     {k[0]}[{k[1]},{k[2]}]  {fmt(a, b)}')
    if pairs:
        ks = [r[2] for r in res[:kpair]]
        # also the cells with the best profit factor, so a pair can add win rate to a paying cell
        ks += [r[2] for r in sorted(res, key=lambda r: -r[1])[:25] if r[2] not in ks]
        pres = []
        for k1, k2 in itertools.combinations(ks, 2):
            if k1[0] == k2[0]: continue
            m = cells[k1] & cells[k2]
            if m.sum() < 250: continue
            a, b = stats(ret, w, dcode, nd, m & istr), stats(ret, w, dcode, nd, m & ~istr)
            if a and b and a['days'] >= min_tr_days and b['days'] >= min_oos_days:
                sc = min(a['win'], b['win'], a['dwin'], b['dwin'])
                if sc >= need and min(a['pf'], b['pf']) >= min_pf:
                    pres.append((sc, (k1, k2), a, b))
        pres.sort(key=lambda r: -(r[2]['days'] + 3 * r[3]['days']))
        print(f'   pairs passing {len(pres)} (most signal days first):')
        for sc, key, a, b in pres[:top]:
            print('     ' + ' & '.join(f"{k[0]}[{k[1]},{k[2]}]" for k in key)); print('         ' + fmt(a, b))
        out += pres
    return out
