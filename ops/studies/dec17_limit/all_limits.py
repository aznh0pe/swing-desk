import sys, json, copy, time; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import pandas as pd, warnings, pickle
warnings.filterwarnings('ignore')
import h
from engine import strategies as S, limits as LM
P = S.params_with_defaults(json.load(open('/home/claude/work/state1217/strategy/params.json'))['data']['params'])
N='R_BEAR_YOUNG_PANIC'; P['custom'][N]['params']['k']=0.3; P['strategies'][N].pop('limit_change',None)   # as it was this morning
ind = h.ind(); t=time.time()
m = LM.measure(ind, P)
print('measure seconds', round(time.time()-t), '| strategies checked', len(m['rows']), '| proposed', m['proposed'])
def s(c): return f"{c['fill_rate']*100:.0f}% fill {c['trades']} tr {c['win_rate']*100:.1f}% pf {c['profit_factor']} ps {c['per_signal']*100:.2f}" if c and c.get('trades') else str(c)
for r in m['rows']:
    print(f"\n{r['strategy']} k={r['limit']} obj {r['live']['objective']} | {s(r['live']['2008-2021'])} | {s(r['live']['2022-now'])} -> {r.get('to')} {r['why']}")
    for x in r['tried']: print(f"   k={x['limit']} obj {x['objective']} | {s(x['2008-2021'])} | {s(x['2022-now'])} | {'OK' if x['ok'] else x['why']}")
pickle.dump(m, open('/tmp/lim3_measure.pkl','wb'))
