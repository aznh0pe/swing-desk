"""Dec 3, 2026: the two decisions the owner handed over (whole-share rounding; risk per trade), on both periods."""
import json, math, warnings
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
import sys; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
G = json.load(open('../bt_base/doc_params.json')); G = (G.get('params', G))['grading']
split = pd.Timestamp("2022-01-01")
parts = {"2008-2021": t[t.signal_date < split], "2022-now": t[t.signal_date >= split]}
sent = {k: C._sent(v, G, 5)[0] for k, v in parts.items()}

def shares_for(x, per, price, risk_usd, cap_usd, mode, tol):
    """x: shares the settings ask for. mode floor | cap (round up when the risk stays within tol x the setting and the cost within the cap)."""
    if mode == "exact":
        return x
    sh = math.floor(x)
    if mode == "cap" and (sh + 1) * per <= tol * risk_usd + 1e-9 and (sh + 1) * price <= cap_usd + 1e-9:
        sh += 1
    if sh < 1:   # the engine's existing rule for less than one share
        alloc = min(risk_usd / per * price, cap_usd)
        sh = 1 if (alloc >= price * 0.9 or (per <= 1.6 * risk_usd and price <= cap_usd)) else 0
    return sh

def fixed(sent, capital0, mode, tol=1.15, max_open=7, risk=2.0, cap=14.0):
    tr = GR._one_per_day(sent)
    risk_usd, cap_usd = capital0 * risk / 100, capital0 * cap / 100
    open_pos, pnl, ratios, rk = [], [], [], []
    for day, g in tr.groupby("signal_date", sort=True):
        open_pos = [x for x in open_pos if x > day]
        free = max_open - len(open_pos)
        if free <= 0:
            continue
        for r in [r for r in list(g.itertuples(index=False))[:free] if bool(r.filled) and r.ret == r.ret and r.fill - r.stop > 0]:
            per = r.fill - r.stop
            x = min(risk_usd / per, cap_usd / r.fill)
            sh = shares_for(x, per, r.fill, risk_usd, cap_usd, mode, tol)
            if sh <= 0:
                ratios.append(0.0); continue
            pnl.append((r.exit_date, sh * r.fill * r.ret)); open_pos.append(r.exit_date)
            ratios.append(sh / x); rk.append(sh * per / risk_usd)
    cv = pd.DataFrame(pnl, columns=["d", "p"]).sort_values("d")
    eq = capital0 + cv["p"].cumsum()
    dd = float((eq / eq.cummax() - 1).min())
    yrs = (tr.signal_date.max() - tr.signal_date.min()).days / 365.25
    rk = np.array(rk)
    return {"pts_per_year": round(100 * cv["p"].sum() / capital0 / yrs, 1), "worst_dd": round(100 * dd, 1),
            "avg_size_vs_settings": round(float(np.mean(ratios)), 3), "avg_risk_pct": round(float(rk.mean() * risk), 2),
            "max_risk_pct": round(float(rk.max() * risk), 2), "over_setting_share": round(float((rk > 1.0001).mean()), 3),
            "per_dd": round((100 * cv["p"].sum() / capital0 / yrs) / abs(100 * dd), 2)}

print("=== WHOLE-SHARE ROUNDING, account $5,000 fixed size, 7 positions, 14% cap, 2% risk ===")
for name, s in sent.items():
    print(name)
    for mode, tol in (("exact", 0), ("floor", 0), ("cap", 1.10), ("cap", 1.15), ("cap", 1.20), ("cap", 1.25), ("cap", 1.34), ("cap", 1.50)):
        print("  ", mode, tol, fixed(s, 5000, mode, tol))
print("=== at $10,000 and $25,000 (cap 1.15 vs floor) ===")
for cap0 in (10000, 25000):
    for name, s in sent.items():
        print(cap0, name, "floor", fixed(s, cap0, "floor"), "| cap1.15", fixed(s, cap0, "cap", 1.15))

print()
print("=== RISK PER TRADE, compounding, one order per free slot, 7 positions, 14% cap ===")
def comp(sent, risk, max_open=7, cap=14.0, governor=None, start=5000.0):
    tr = GR._one_per_day(sent)
    capital, peak, open_pos, curve, n_gov = start, start, [], [], 0
    rets = []
    for day, g in tr.groupby("signal_date", sort=True):
        still = []
        for ex, pnl in open_pos:
            if ex <= day:
                capital += pnl; peak = max(peak, capital); curve.append((ex, capital))
            else:
                still.append((ex, pnl))
        open_pos = still
        free = max_open - len(open_pos)
        if free <= 0:
            continue
        rp = risk
        if governor and peak > 0 and (peak - capital) / peak >= governor["dd"]:
            rp = min(risk, governor["floor"]); n_gov += 1
        for r in [r for r in list(g.itertuples(index=False))[:free] if bool(r.filled) and r.ret == r.ret and r.fill - r.stop > 0]:
            dollars = min(capital * rp / 100 / (r.fill - r.stop) * r.fill, capital * cap / 100)
            open_pos.append((r.exit_date, dollars * r.ret)); rets.append(r.ret)
    for ex, pnl in sorted(open_pos):
        capital += pnl; curve.append((ex, capital))
    cv = pd.DataFrame(curve, columns=["d", "e"]).sort_values("d")
    dd = float((cv["e"] / cv["e"].cummax() - 1).min())
    yrs = (tr.signal_date.max() - tr.signal_date.min()).days / 365.25
    cagr = (capital / start) ** (1 / yrs) - 1
    ye = cv.groupby(cv["d"].dt.year)["e"].last()
    yr = (ye / ye.shift(1).fillna(start) - 1)
    # longest stretch below a previous high, in months
    under = (cv["e"] < cv["e"].cummax()); t_under, cur, last = 0, None, None
    for d, u in zip(cv["d"], under):
        if u and cur is None: cur = d
        if not u and cur is not None: t_under = max(t_under, (d - cur).days); cur = None
    if cur is not None: t_under = max(t_under, (cv["d"].iloc[-1] - cur).days)
    return {"growth": round(100 * cagr, 1), "worst_dd": round(100 * dd, 1), "per_dd": round(cagr / abs(dd), 2), "worst_year": round(100 * float(yr.min()), 1),
            "losing_years": int((yr < 0).sum()), "years": int(len(yr)), "months_under_water": round(t_under / 30.4, 1), "governor_days": n_gov, "yr": yr}

res = {}
for name, s in sent.items():
    print(name)
    for rk in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
        r = comp(s, rk); res[(name, rk)] = r
        print("   risk", rk, {k: v for k, v in r.items() if k != "yr"})
    g = comp(s, 3.0, governor={"dd": 0.08, "floor": 1.25})
    print("   risk 3.0 with the desk's drawdown step-down (8% -> 1.25%)", {k: v for k, v in g.items() if k != "yr"})
    g2 = comp(s, 2.0, governor={"dd": 0.08, "floor": 1.25})
    print("   risk 2.0 with the step-down", {k: v for k, v in g2.items() if k != "yr"})
    a, b = res[(name, 2.0)]["yr"], res[(name, 3.0)]["yr"]
    d = (b - a)
    print("   3% vs 2% by year: better in", int((d > 0).sum()), "of", len(d), "| in the years 2% lost money:", [(int(y), round(100 * a[y], 1), round(100 * b[y], 1)) for y in a.index if a[y] < 0])
    print("   marginal: 1->2 growth +%.1f for dd %.1f | 2->3 growth +%.1f for dd %.1f" % (res[(name, 2.0)]["growth"] - res[(name, 1.0)]["growth"], res[(name, 2.0)]["worst_dd"] - res[(name, 1.0)]["worst_dd"], res[(name, 3.0)]["growth"] - res[(name, 2.0)]["growth"], res[(name, 3.0)]["worst_dd"] - res[(name, 2.0)]["worst_dd"]))

print()
print("=== THE RISK STEP-DOWN (2% -> 1.25% while 8%+ below the peak, back under 4%; or last 20 trades won under 60%, back at 65%) ===")
def comp_gov(sent, mode, risk=2.0, floor=1.25, dd_down=0.08, dd_up=0.04, win_down=0.60, win_up=0.65, window=20, max_open=7, cap=14.0, start=5000.0):
    """mode: off | dd | win | either (as live) | both"""
    tr = GR._one_per_day(sent)
    capital, peak, open_pos, curve, closed, down, days_down, n_days = start, start, [], [], [], False, 0, 0
    for day, g in tr.groupby("signal_date", sort=True):
        still = []
        for ex, pnl, ret in sorted(open_pos, key=lambda x: x[0]):
            if ex <= day:
                capital += pnl; peak = max(peak, capital); curve.append((ex, capital)); closed.append(ret > 0)
            else:
                still.append((ex, pnl, ret))
        open_pos = still
        dd = (peak - capital) / peak if peak > 0 else 0.0
        wr = (sum(closed[-window:]) / window) if len(closed) >= window else None
        dd_bad = dd >= dd_down or (down and dd > dd_up)
        wr_bad = wr is not None and (wr < win_down or (down and wr < win_up))
        down = {"off": False, "dd": dd_bad, "win": wr_bad, "either": dd_bad or wr_bad, "both": dd_bad and wr_bad}[mode]
        n_days += 1; days_down += int(down)
        free = max_open - len(open_pos)
        if free <= 0:
            continue
        rp = min(risk, floor) if down else risk
        for r in [r for r in list(g.itertuples(index=False))[:free] if bool(r.filled) and r.ret == r.ret and r.fill - r.stop > 0]:
            dollars = min(capital * rp / 100 / (r.fill - r.stop) * r.fill, capital * cap / 100)
            open_pos.append((r.exit_date, dollars * r.ret, r.ret))
    for ex, pnl, ret in sorted(open_pos, key=lambda x: x[0]):
        capital += pnl; curve.append((ex, capital))
    cv = pd.DataFrame(curve, columns=["d", "e"]).sort_values("d")
    dd = float((cv["e"] / cv["e"].cummax() - 1).min())
    yrs = (tr.signal_date.max() - tr.signal_date.min()).days / 365.25
    cagr = (capital / start) ** (1 / yrs) - 1
    ye = cv.groupby(cv["d"].dt.year)["e"].last(); yr = (ye / ye.shift(1).fillna(start) - 1)
    return {"growth": round(100 * cagr, 1), "worst_dd": round(100 * dd, 1), "per_dd": round(cagr / abs(dd), 2), "worst_year": round(100 * float(yr.min()), 1),
            "share_of_days_stepped_down": round(days_down / n_days, 3)}
for name, s in sent.items():
    print(name)
    for mode in ("off", "dd", "win", "either", "both"):
        print("   ", mode, comp_gov(s, mode))
    print("    either, at 12% below the peak (back under 6%)", comp_gov(s, "either", dd_down=0.12, dd_up=0.06))

print()
print("=== ROBUSTNESS: 'either' (live) vs 'both', over thresholds and windows ===")
rows = []
for dd_down in (0.06, 0.08, 0.10):
    for win_down in (0.55, 0.60, 0.65):
        for window in (15, 20, 30):
            rec = {"dd": dd_down, "win": win_down, "window": window}
            for name, s in sent.items():
                for mode in ("either", "both"):
                    r = comp_gov(s, mode, dd_down=dd_down, dd_up=dd_down / 2, win_down=win_down, win_up=win_down + 0.05, window=window)
                    rec[(name, mode)] = (r["growth"], r["worst_dd"])
            rows.append(rec)
better_g = {n: 0 for n in sent}; not_worse_dd = {n: 0 for n in sent}
for rec in rows:
    for n in sent:
        e, b = rec[(n, "either")], rec[(n, "both")]
        better_g[n] += int(b[0] >= e[0]); not_worse_dd[n] += int(b[1] >= e[1] - 1.0)
print("settings tried:", len(rows))
print("'both' grew at least as fast as 'either':", better_g, "| worst drawdown within 1 point:", not_worse_dd)
for n in sent:
    ge = np.mean([rec[(n, "either")][0] for rec in rows]); gb = np.mean([rec[(n, "both")][0] for rec in rows])
    de = np.mean([rec[(n, "either")][1] for rec in rows]); db = np.mean([rec[(n, "both")][1] for rec in rows])
    wd = min(rec[(n, "both")][1] - rec[(n, "either")][1] for rec in rows)
    print(n, "avg growth either %.1f both %.1f | avg worst dd either %.1f both %.1f | largest dd difference %.1f" % (ge, gb, de, db, wd))
print("off:", {n: comp_gov(s, "off") for n, s in sent.items()})
# a failure test: what if the edge disappears? every return shifted down so the average trade is zero, then negative
print("=== IF THE EDGE FAILED (every trade's return lowered so the average is -0.5%): off vs either vs both ===")
for name, s in sent.items():
    f = s[s.filled & s.ret.notna()]
    shift = float(f.ret.mean()) + 0.005
    s2 = s.copy(); s2["ret"] = s2["ret"] - shift
    print(name, {m: {k: comp_gov(s2, m)[k] for k in ("growth", "worst_dd", "share_of_days_stepped_down")} for m in ("off", "either", "both")})
