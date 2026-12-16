"""New readings (Dec 15 sprint): market internals, cross-asset, calendar and stock-level states the desk has not used.
All are known at the close of the signal day from the desk's own daily bars (no look-ahead: nothing uses t+1)."""
import sys; sys.path.insert(0, '/home/claude/work/sprint')
import numpy as np, pandas as pd, warnings
warnings.filterwarnings('ignore')
from h import ind

def build():
    i = ind()
    C, O, H, Lo, V = (i[k] for k in ('close', 'open', 'high', 'low', 'volume'))
    idx = C.index
    stock = i['is_stock'].values
    Cs = C.where(i['is_stock'])
    r1 = C.pct_change()
    r1s = r1.where(i['is_stock'])
    valid = Cs.notna() & r1s.notna()
    nv = valid.sum(axis=1).replace(0, np.nan)
    M = pd.DataFrame(index=idx)
    # ---- breadth internals
    adv = (r1s > 0).sum(axis=1) / nv
    M['adv'] = adv
    M['adv_ema10'] = adv.ewm(span=10, adjust=False).mean()
    M['adv_sum3'] = adv.rolling(3).mean()
    net = ((r1s > 0).sum(axis=1) - (r1s < 0).sum(axis=1)) / nv
    M['mcclellan'] = net.ewm(span=19, adjust=False).mean() - net.ewm(span=39, adjust=False).mean()
    M['mcc_chg3'] = M['mcclellan'] - M['mcclellan'].shift(3)
    dv = (C * V).where(i['is_stock'])
    M['upvol'] = dv.where(r1s > 0).sum(axis=1) / dv.where(r1s.notna()).sum(axis=1)
    M['upvol_ema5'] = M['upvol'].ewm(span=5, adjust=False).mean()
    d90 = ((adv <= 0.15) | (M['upvol'] <= 0.10)).astype(float)
    u90 = ((adv >= 0.85) | (M['upvol'] >= 0.90)).astype(float)
    M['down90_10'] = d90.rolling(10).sum()
    M['up90_10'] = u90.rolling(10).sum()
    def since(flag, cap=60):
        out = np.full(len(flag), float(cap)); last = None
        for k, f in enumerate(flag.values):
            if f > 0: last = k
            if last is not None: out[k] = min(cap, k - last)
        return pd.Series(out, index=flag.index)
    M['since_down90'] = since(d90)
    M['since_up90'] = since(u90)
    hh252 = Cs.rolling(252, min_periods=120).max(); ll252 = Cs.rolling(252, min_periods=120).min()
    nh = (Cs >= hh252).sum(axis=1) / nv; nl = (Cs <= ll252).sum(axis=1) / nv
    M['nh52'] = nh; M['nl52'] = nl; M['nhnl'] = nh - nl
    M['nhnl_ema10'] = (nh - nl).ewm(span=10, adjust=False).mean()
    M['nl52_max10'] = nl.rolling(10).max()
    ll20 = Cs.rolling(20).min(); hh20 = Cs.rolling(20).max()
    M['nl20'] = (Cs <= ll20).sum(axis=1) / nv
    M['nh20'] = (Cs >= hh20).sum(axis=1) / nv
    M['nl20_max5'] = M['nl20'].rolling(5).max()
    b20 = (Cs > i['sma20'].where(i['is_stock'])).sum(axis=1) / nv
    M['breadth20'] = b20; M['breadth20_chg5'] = b20 - b20.shift(5); M['breadth20_chg3'] = b20 - b20.shift(3)
    b10 = (Cs > i['sma10'].where(i['is_stock'])).sum(axis=1) / nv
    M['breadth10'] = b10; M['breadth10_chg3'] = b10 - b10.shift(3)
    b50 = i['market']['breadth50']
    M['breadth50_chg10'] = b50 - b50.shift(10); M['breadth50_chg20'] = b50 - b50.shift(20)
    M['b50_min20'] = b50.rolling(20).min(); M['b50_off_low20'] = b50 - b50.rolling(20).min()
    rsi2 = i['rsi2'].where(i['is_stock'])
    M['os_share'] = (rsi2 < 10).sum(axis=1) / nv
    M['ob_share'] = (rsi2 > 90).sum(axis=1) / nv
    M['os_share_max5'] = M['os_share'].rolling(5).max()
    # ---- dispersion / one-sidedness
    disp = r1s.std(axis=1)
    M['disp'] = disp; M['disp_rel'] = disp / disp.rolling(60).mean()
    M['disp5_rel'] = disp.rolling(5).mean() / disp.rolling(60).mean()
    M['onesided10'] = (adv - 0.5).abs().rolling(10).mean() * 2
    spy = i['market']['spy']
    sr = spy.pct_change()
    M['corr20'] = r1s.rolling(20).corr(sr).mean(axis=1) if False else np.nan   # heavy; replaced by expl20 below
    mkt_abs = sr.abs().rolling(20).mean()
    M['expl20'] = (r1s.abs().mean(axis=1)).rolling(20).mean() / mkt_abs      # stocks' move per unit of index move (low = macro-driven)
    # ---- SPY structure
    hi252 = spy.rolling(252, min_periods=120).max()
    M['spy_dd252'] = spy / hi252 - 1
    M['spy_since_high'] = since((spy >= hi252).astype(float), cap=250)
    M['spy_ret10'] = spy / spy.shift(10) - 1
    M['spy_ret60'] = spy / spy.shift(60) - 1
    up = (sr > 0).astype(int); st = np.zeros(len(spy)); k = 0
    for n, (a, b) in enumerate(zip(sr.values, up.values)):
        if np.isnan(a): k = 0
        elif b: k = k + 1 if k > 0 else 1
        else: k = k - 1 if k < 0 else -1
        st[n] = k
    M['spy_streak'] = st
    rv10 = sr.rolling(10).std(); rv60 = sr.rolling(60).std()
    M['spy_rv10'] = rv10 * np.sqrt(252); M['spy_rv_ratio'] = rv10 / rv60
    M['spy_dist20'] = spy / spy.rolling(20).mean() - 1
    M['spy_dist50'] = spy / spy.rolling(50).mean() - 1
    M['spy_hi5'] = (spy >= spy.rolling(5).max()).astype(float)
    M['spy_up_days10'] = up.rolling(10).sum()
    M['spy_max_dd20'] = (spy / spy.rolling(20).max() - 1)
    vix = i['market']['vix']
    M['vix_pct252'] = vix.rolling(252, min_periods=120).rank(pct=True)
    M['vix_minus_rv'] = vix - M['spy_rv10'] * 100
    M['vix_chg10'] = vix / vix.shift(10) - 1
    M['vix_off_high20'] = vix / vix.rolling(20).max() - 1
    # ---- cross-asset (ETFs in the desk's own data)
    def rel(a, b, n):
        if a not in C.columns or b not in C.columns: return pd.Series(np.nan, index=idx)
        x = C[a] / C[b]; return x / x.shift(n) - 1
    def ret(a, n):
        if a not in C.columns: return pd.Series(np.nan, index=idx)
        return C[a] / C[a].shift(n) - 1
    for a, b, nm in (('HYG', 'IEF', 'credit'), ('SPHB', 'SPLV', 'hibeta'), ('IWM', 'SPY', 'small'), ('RSP', 'SPY', 'eqw'), ('SMH', 'SPY', 'semis'),
                     ('QQQ', 'SPY', 'tech'), ('KRE', 'SPY', 'banks'), ('EEM', 'SPY', 'em'), ('XLU', 'SPY', 'utils'), ('MTUM', 'SPY', 'mom'),
                     ('LQD', 'IEF', 'ig'), ('IWF', 'IWD', 'growth'), ('XLE', 'SPY', 'energy'), ('ARKK', 'SPY', 'spec')):
        for n in (5, 20):
            M[f'x_{nm}{n}'] = rel(a, b, n)
    for a, nm in (('TLT', 'bond'), ('GLD', 'gold'), ('UUP', 'usd'), ('USO', 'oil'), ('HYG', 'hy'), ('IEF', 'ief')):
        for n in (5, 20):
            M[f'x_{nm}{n}'] = ret(a, n)
    z = lambda s: (s - s.rolling(250, min_periods=120).mean()) / s.rolling(250, min_periods=120).std()
    M['x_risk20'] = pd.concat([z(M['x_credit20']), z(M['x_hibeta20']), z(M['x_small20']), z(M['x_semis20'])], axis=1).mean(axis=1)
    M['x_risk5'] = pd.concat([z(M['x_credit5']), z(M['x_hibeta5']), z(M['x_small5']), z(M['x_semis5'])], axis=1).mean(axis=1)
    M['x_bond_stock20'] = M['x_bond20'] - (spy / spy.shift(20) - 1)
    # ---- calendar
    M['dow'] = idx.dayofweek
    per = idx.to_period('M'); g = pd.Series(1, index=idx).groupby(per)
    M['tdom'] = g.cumcount() + 1; M['tdom_rev'] = g.cumcount(ascending=False)
    gap_next = pd.Series(idx, index=idx).shift(-1) - pd.Series(idx, index=idx)
    M['pre_holiday'] = ((gap_next.dt.days > 1) & (M['dow'] != 4) | (gap_next.dt.days > 3)).astype(float)
    gap_prev = pd.Series(idx, index=idx) - pd.Series(idx, index=idx).shift(1)
    M['post_holiday'] = ((gap_prev.dt.days > 1) & (M['dow'] != 0) | (gap_prev.dt.days > 3)).astype(float)
    third_fri = [(d.day - 1) // 7 == 2 and d.dayofweek == 4 for d in idx]
    wk = idx.to_period('W')
    opex_weeks = set(wk[np.array(third_fri)])
    M['opex_week'] = [float(w in opex_weeks) for w in wk]
    M['month'] = idx.month
    M['qtr_end5'] = ((idx.month % 3 == 0) & (M['tdom_rev'] < 5)).astype(float)
    M = M.drop(columns=['corr20'])
    # ---- stock-level matrices
    F = {}
    c = C.values.astype(float); o = O.values.astype(float); h_ = H.values.astype(float); l_ = Lo.values.astype(float); v = V.values.astype(float)
    atr = i['atr10'].values.astype(float)
    def sh(a, k):
        out = np.full_like(a, np.nan); out[k:] = a[:-k]; return out
    lc = np.log(c)
    on = np.log(o) - sh(lc, 1); idr = lc - np.log(o)
    def rsum(a, n): return pd.DataFrame(a).rolling(n).sum().values
    def rmean(a, n): return pd.DataFrame(a).rolling(n).mean().values
    F['on5'] = rsum(on, 5); F['id5'] = rsum(idr, 5); F['on_minus_id5'] = F['on5'] - F['id5']
    F['on20'] = rsum(on, 20); F['id20'] = rsum(idr, 20)
    F['on_share_dn5'] = np.where((F['on5'] + F['id5']) < 0, F['on5'] / (F['on5'] + F['id5']), np.nan)   # share of a 5-day drop made overnight
    # trend smoothness: R^2 and slope of log close on time, 60 sessions
    n = 60; x = np.arange(n) - (n - 1) / 2; sxx = (x ** 2).sum()
    lcd = pd.DataFrame(lc)
    my = lcd.rolling(n).mean().values
    sxy = np.full_like(lc, np.nan)
    cs = np.nancumsum(np.nan_to_num(lc), axis=0)
    # sum_k x_k * y_{t-n+1+k}: do it with a convolution per column (fast enough: 605 cols)
    ker = x[::-1]
    for j in range(lc.shape[1]):
        col = lc[:, j]
        ok = ~np.isnan(col)
        if ok.sum() < n: continue
        cc = np.where(ok, col, 0.0)
        s = np.convolve(cc, ker, mode='full')[:len(col)]
        bad = pd.Series(~ok).rolling(n).sum().values > 0
        s[bad | (np.arange(len(col)) < n - 1)] = np.nan
        sxy[:, j] = s
    slope = sxy / sxx
    syy = lcd.rolling(n).var(ddof=0).values * n
    r2 = (sxy ** 2) / (sxx * syy)
    F['r2_60'] = r2; F['slope60'] = slope * 252
    F['trend_q60'] = np.where(slope > 0, r2, -r2)
    chg = np.abs(lc - sh(lc, 20)); path = rsum(np.abs(lc - sh(lc, 1)), 20)
    F['er20'] = chg / path
    hh252v = pd.DataFrame(c).rolling(252, min_periods=120).max().values
    F['c_hh252'] = c / hh252v - 1
    ish = (c >= hh252v)
    dsh = np.full_like(c, np.nan)
    for j in range(c.shape[1]):
        last = -1
        col = ish[:, j]
        for t in range(c.shape[0]):
            if col[t]: last = t
            if last >= 0: dsh[t, j] = min(250, t - last)
    F['days_since_high'] = dsh
    a50 = (c > i['sma50'].values).astype(float)
    age = np.zeros_like(c)
    for t in range(1, c.shape[0]):
        age[t] = np.where(a50[t] > 0, age[t - 1] + 1, 0)
    F['age50'] = np.minimum(age, 250)
    F['v5_v20'] = i['v5'].values / i['v20'].values
    upv = np.where(c > sh(c, 1), v, 0.0); dnv = np.where(c < sh(c, 1), v, 0.0)
    F['udv20'] = rsum(upv, 20) / (rsum(dnv, 20) + 1e-9)
    F['udv5'] = rsum(upv, 5) / (rsum(dnv, 5) + 1e-9)
    F['dn_vol_rel'] = np.where(c < sh(c, 1), v / i['v20'].values, np.nan)   # today's volume vs 20d avg on a down day
    rng = (h_ - l_) / atr
    F['range_atr'] = rng
    F['nr5'] = rmean(rng, 5)
    F['atr5_20'] = rmean(h_ - l_, 5) / rmean(h_ - l_, 20)
    F['ibs5'] = rmean((c - l_) / np.maximum(h_ - l_, 1e-9), 5)
    F['inside'] = ((h_ <= sh(h_, 1)) & (l_ >= sh(l_, 1))).astype(float)
    ll20v = pd.DataFrame(l_).rolling(20).min().values
    F['above_ll20_atr'] = (c - ll20v) / atr
    hh20v = pd.DataFrame(h_).rolling(20).max().values
    F['below_hh20_atr'] = (hh20v - c) / atr
    F['gapiness60'] = rmean(np.abs(on), 60) / rmean(np.abs(lc - sh(lc, 1)), 60)
    F['r10'] = c / sh(c, 10) - 1; F['r20'] = c / sh(c, 20) - 1; F['r3'] = c / sh(c, 3) - 1; F['r1'] = c / sh(c, 1) - 1
    F['ret63'] = i['ret63'].values; F['ret126'] = i['ret126'].values
    spy_r = sr.values
    # sector-relative 5-day return (vs the median stock of the same sector) and vs SPY
    sec = i['sectors'].reindex(C.columns).fillna('NA').values
    r5 = c / sh(c, 5) - 1
    rel5 = np.full_like(c, np.nan)
    for s_ in np.unique(sec):
        cols = np.flatnonzero((sec == s_) & stock.any(axis=0))
        if len(cols) < 5: continue
        med = np.nanmedian(r5[:, cols], axis=1)
        rel5[:, cols] = r5[:, cols] - med[:, None]
    F['rel5_sector'] = rel5
    F['rel5_spy'] = r5 - (spy.values / np.r_[[np.nan] * 5, spy.values[:-5]] - 1)[:, None]
    r20 = c / sh(c, 20) - 1
    F['rel20_spy'] = r20 - (spy.values / np.r_[[np.nan] * 20, spy.values[:-20]] - 1)[:, None]
    # correlation with SPY, 60 sessions, and idiosyncratic share
    rs_ = pd.DataFrame(lc - sh(lc, 1), index=idx)
    F['corr60'] = rs_.rolling(60).corr(pd.Series(np.log(spy).diff().values, index=idx)).values
    F['vol20_60'] = rs_.rolling(20).std().values / rs_.rolling(60).std().values
    # how the last 3 sessions closed in their range, body sizes
    F['body_atr'] = (c - o) / atr
    F['lower_wick_atr'] = (np.minimum(c, o) - l_) / atr
    F['upper_wick_atr'] = (h_ - np.maximum(c, o)) / atr
    F['gap_atr'] = (o - sh(c, 1)) / atr
    F['dollar_vol_rank'] = pd.DataFrame(i['dv20'].values).rank(axis=1, pct=True).values
    return M, {k: a.astype('float32') for k, a in F.items()}

if __name__ == '__main__':
    import time; t0 = time.time()
    M, F = build()
    M.to_pickle('/tmp/nf_market.pkl'); np.savez_compressed('/tmp/nf_stock.npz', **F)
    print('market', M.shape, 'stock', len(F), 'secs', round(time.time() - t0))
    print(M.iloc[-300:].describe().T[['mean', 'min', 'max']].round(3).to_string())
