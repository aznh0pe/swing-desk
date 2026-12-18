"""Sharp Correction Panic's limit: 0.3 ATR under the close (live) against 0.2 and 0.1, both periods, then the desk
replay and the adoption gate (the same gate the weekly recalibration and the hold-window check use)."""
import sys, json, copy; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import pandas as pd, numpy as np, warnings
warnings.filterwarnings('ignore')
import h
from engine import strategies as S, backtest as B, calibrate as C
NAME = 'R_BEAR_YOUNG_PANIC'
P = json.load(open('/home/claude/work/state1217/strategy/params.json'))['data']['params']
print('params version', P.get('version'), '| live params', P['custom'][NAME]['params'], '| entry', P['custom'][NAME]['spec'].get('entry'))
ind = h.ind(); split = pd.Timestamp('2022-01-01')
def cell(f):
    if not len(f): return None
    g = f[f.filled & f.ret.notna()]; pos = g.ret[g.ret > 0].sum(); neg = -g.ret[g.ret <= 0].sum()
    return dict(signals=len(f), fill=round(float(f.filled.mean()), 3), trades=len(g), win=round(float((g.ret > 0).mean()), 3), pf=round(float(pos / neg), 2) if neg > 0 else 99, avg=round(float(g.ret.mean()) * 100, 2), per_signal=round(float(g.ret.sum() / len(f)) * 100, 2), worst=round(float(g.ret.min()) * 100, 1))
Ps = {}
for k in (0.3, 0.2, 0.1):
    Pk = copy.deepcopy(P); Pk['custom'][NAME]['params']['k'] = k; Ps[k] = Pk
    plan = S.all_plans(ind, Pk)[NAME]
    t = B.simulate(plan, ind, Pk, include_unfilled=True)
    print(f'k={k}:', cell(t[t.signal_date < split]), '|', cell(t[t.signal_date >= split]))
desk_min = 5
acct = {"max_open": int(P["risk"]["max_open"]), "risk_pct": float(P["risk"]["risk_pct"]), "max_position_pct": float(P["risk"].get("max_position_pct", 25.0))}
print('acct', acct)
live = C.live_replay(ind, Ps[0.3], split, desk_min, acct)
for k in (0.2, 0.1):
    new = C.live_replay(ind, Ps[k], split, desk_min, acct)
    ok, checks = C.adoption_gate(live, new)
    print(f'gate k={k}:', 'PASS' if ok else 'FAIL', [(c['key'], c['live'], c['new'], c['ok']) for c in checks])
    print('   own in replay:', (new.get('by_strategy') or {}).get(NAME), '| live:', (live.get('by_strategy') or {}).get(NAME))
