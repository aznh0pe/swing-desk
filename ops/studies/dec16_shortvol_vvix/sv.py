"""FINRA daily short-sale volume as stock readings (Dec 16 sprint). The file for a day is published that evening, so
every reading here is shifted one session: only what was known before the signal day's close is used."""
import sys, glob; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore')
from h import ind
i = ind(); C = i['close']; idx, cols = C.index, C.columns
df = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob('/home/claude/work/shortvol/*.parquet'))])
df = df[df.ticker.isin(set(cols))]
S = df.pivot_table(index='date', columns='ticker', values='short', aggfunc='sum').reindex(index=idx, columns=cols)
T = df.pivot_table(index='date', columns='ticker', values='total', aggfunc='sum').reindex(index=idx, columns=cols)
print('days with data', int(S.notna().any(axis=1).sum()), 'first', S.dropna(how='all').index.min().date(), 'tickers', int(S.notna().any().sum()))
sr = (S / T).where(T > 0)
sr1 = sr.shift(1)                                  # yesterday's short share of off-exchange volume
F = {}
F['sr'] = sr1
F['sr3'] = sr.rolling(3, min_periods=2).mean().shift(1)
m60 = sr.rolling(60, min_periods=30).mean().shift(1); s60 = sr.rolling(60, min_periods=30).std().shift(1)
F['sr_z'] = (sr1 - m60) / s60                      # against the stock's own 60 sessions
F['sr3_z'] = (F['sr3'] - m60) / s60
F['sr_rank'] = sr1.rank(axis=1, pct=True)          # against every other stock that day
F['sr_z_rank'] = F['sr_z'].rank(axis=1, pct=True)
F['sr_chg5'] = sr.rolling(5, min_periods=3).mean().shift(1) - sr.rolling(20, min_periods=10).mean().shift(1)
sv = (S / i['v20']).where(i['v20'] > 0)            # short shares against the stock's usual volume
F['sv_rel'] = (sv / sv.rolling(60, min_periods=30).mean()).shift(1)
tv = (T / i['v20']).where(i['v20'] > 0)
F['offex_rel'] = (tv / tv.rolling(60, min_periods=30).mean()).shift(1)
np.savez_compressed('/tmp/nf_short.npz', **{k: v.values.astype('float32') for k, v in F.items()})
print({k: round(float(np.nanmedian(v.values[-500:])), 3) for k, v in F.items()})
