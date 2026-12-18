import sys, json, copy, time; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk')
import pandas as pd, warnings
warnings.filterwarnings('ignore')
import h
from engine import strategies as S, limits as LM, calibrate as C
state = C.load_state('/home/claude/work/state1217'); st_h = state.get('settings') or {}
P = S.params_with_defaults(copy.deepcopy((state.get('params_doc') or {}).get('params')))
acct = {"max_open": int(st_h.get("max_open_positions") or P["risk"]["max_open"]), "risk_pct": float(st_h.get("risk_pct") or P["risk"]["risk_pct"]),
        "max_position_pct": float(st_h.get("max_position_pct") or P["risk"]["max_position_pct"])}
N='R_BEAR_YOUNG_PANIC'; P['custom'][N]['params']['k']=0.3; P['strategies'][N].pop('limit_change',None)   # this morning's rule
ind = h.ind()
rep = LM.check(ind, P, int(st_h.get("min_setups_week", 5)), acct, log=lambda *a: None)
print(rep['line']); print('proposed', rep['proposed'], 'adopted', rep['limits'])
g = rep.get('gate') or {}
for c in g.get('checks') or []: print('  ', c['label'], c['live'], '->', c['new'], 'ok' if c['ok'] else 'MISS', c.get('note',''))
print('one at a time', g.get('one_at_a_time'))
json.dump(rep, open('/home/claude/work/limit1217/limits_report_morning_rule.json','w'), default=str)
