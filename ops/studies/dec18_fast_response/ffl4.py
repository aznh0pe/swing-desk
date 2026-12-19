import sys, json; sys.path.insert(0, '/home/claude/work/sprint'); sys.path.insert(0, '/home/claude/swing-desk'); sys.path.insert(0, '/home/claude/work')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, numpy as np, h, rd
from engine import calibrate as C
d = rd.load('/tmp/claude-tool-results/27326dc2-3d21-5979-a351-62ef97e78efb/mcp-claude-artifacts-blob-1797649936346-6ooj90-739e6497.txt')
d = d if isinstance(d, list) else list(d.values()); al = [x.get('data', x) for x in d]
ind = h.ind(); t = pd.read_pickle('/tmp/ffl_trades.pkl')
rows = []
for a in al:
    so = C.shadow_outcome(a, ind)
    if so.get('status') != 'closed': rows.append((a['signal_date'], a['ticker'], a.get('grade'), so.get('status'))); continue
    r = so['exit'] / so['fill'] - 1
    bt = t[(t.ticker == a['ticker']) & (t.signal_date == pd.Timestamp(a['signal_date']))]
    b = bt.iloc[0] if len(bt) else None
    rows.append((a['signal_date'], a['ticker'], a.get('grade'), 'closed', round(r, 4), so['reason'], so['held'], round(so['fill'], 2), a.get('entry'), a.get('stop'), a.get('target'), a.get('dyn_exit'), a.get('hold_max_days'),
                 None if b is None else (round(float(b.ret), 4) if pd.notna(b.ret) else None), None if b is None else b.reason, None if b is None else round(float(b.fill), 2), None if b is None else round(float(b.stop), 2), None if b is None else round(float(b.target), 2)))
df = pd.DataFrame(rows)
pd.set_option('display.width', 250)
print(df.to_string(index=False, header=False))
c = df[df[3] == 'closed']; print('\nlive-graded closed', len(c), 'won', int((c[4] > 0).sum()), '| backtest same rows won', int((c[13].fillna(-1) > 0).sum()), 'of', int(c[13].notna().sum()))
