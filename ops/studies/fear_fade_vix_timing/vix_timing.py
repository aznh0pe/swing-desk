"""Fear-Fade VIX timing (Dec 5, 2026). Run: python3 vix_timing.py <data dir with history*.parquet and universe.json>

Both live Fear-Fade strategies need VIX down 15%+ over three days ("(vix / vix[3] - 1) <= -0.15"). The backtest reads
VIX's official close, published 4:15 PM ET, after the 4:00 PM stock close the desk buys at; the live pre-close scans
read VIX at about 3:25 PM ET and the late check at about 3:47 PM ET. There is no intraday VIX history before 2026, so:
  1. readings the scan and the backtest can share: the prior close (vix[1] / vix[4]) and today's open;
  2. a bracket: the condition held at the day's VIX high (so it held at the scan) or at its low (it held at some time);
  3. the live rule itself: VIX at the scan = official close moved by a random last-hour change (log-normal,
     sigma 1.5%, 2.5% or 4%), kept inside the day's high and low, 40 draws each.
Same entry, stop, target and exits as live; 2008-2021 and 2022-now."""
import json, sys
import pathlib
import numpy as np, pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from engine import data as D, indicators as I, strategies as S, rules as R, backtest as B  # noqa: E402

DATA = sys.argv[1] if len(sys.argv) > 1 else "../data"
w = D.load_history(DATA)
ind = I.compute(w, D.load_universe(DATA))
P = S.params_with_defaults(None)
b = S.base_masks(ind, P)
c = ind["close"]
vc = ind["market"]["vix"].reindex(c.index)
vo, vh, vl = (ind[k]["^VIX"].reindex(c.index) for k in ("open", "high", "low"))
base3 = vc.shift(3)
VAR = {"as_tested": lambda d: vc / base3 - 1 <= -d,
       "prior_close": lambda d: vc.shift(1) / vc.shift(4) - 1 <= -d,
       "open": lambda d: vo / base3 - 1 <= -d,
       "held_all_day": lambda d: vh / base3 - 1 <= -d,
       "touched": lambda d: vl / base3 - 1 <= -d}
VAR["late_only"] = lambda d: VAR["as_tested"](d) & ~VAR["held_all_day"](d).fillna(False)
VAR["missed_by_close"] = lambda d: VAR["touched"](d) & ~VAR["as_tested"](d).fillna(False)
COMMON = {"family": "Momentum", "about": "Fear-fade timing check.", "entry": {"kind": "close"}, "stop": {"atr": 3.5},
          "exit": "high7", "max_hold": 8, "valid_days": 1, "regime": []}
LIVE = (("Leader as Fear Fades", {**COMMON, "id": "R_FEAR_FADE_LEADER", "label": "Leader as Fear Fades", "universe": "stock",
         "conditions": ["rs_pct >= 0.8", "close > sma50", "close < rmax(close, 10)", "spy_above200 >= 0.5"]}, 0.15, 2.0, []),
        ("ETF Uptrend as Fear Fades", {**COMMON, "id": "R_FEAR_FADE_ETF", "label": "ETF Uptrend as Fear Fades", "universe": "etf",
         "conditions": ["close > sma50", "close > sma200", "spy_above200 >= 0.5"]}, 0.15, 1.5, ["bull_calm"]))
SPLIT = pd.Timestamp("2022-01-01")


def run(spec, d, t, mc, day):
    sp = {**spec, "target": {"atr": t}, "market_conditions": mc}
    assert not R.validate(sp)
    plan = R.build_plan(sp, ind, P, b, {})
    day = day.fillna(False).values
    plan = {**plan, "mask": plan["mask"] & pd.DataFrame(np.repeat(day[:, None], c.shape[1], axis=1), index=c.index, columns=c.columns)}
    tr = B.simulate(plan, ind, P, include_unfilled=True)
    f = tr[tr["filled"] & tr["ret"].notna()]
    res = {}
    for per, m in (("2008-2021", f["signal_date"] < SPLIT), ("2022-now", f["signal_date"] >= SPLIT)):
        st = B.stats(f[m])
        g = f[m].groupby("signal_date")["ret"].mean()
        res[per] = {**{k: st.get(k) for k in ("trades", "win_rate", "avg_ret", "profit_factor")},
                    "signal_days": int(len(g)), "days_won": round(float((g > 0).mean()), 4) if len(g) else None}
    return res


if __name__ == "__main__":
    # the rules engine's own condition and the manual reading pick the same signals
    name, spec, d, t, mc = LIVE[0]
    m1 = R.build_plan({**spec, "conditions": spec["conditions"] + [f"(vix / vix[3] - 1) <= -{d}"], "target": {"atr": t}}, ind, P, b, {})["mask"]
    m2 = R.build_plan({**spec, "target": {"atr": t}}, ind, P, b, {})["mask"]
    day = VAR["as_tested"](d).fillna(False).values
    m2 = m2 & pd.DataFrame(np.repeat(day[:, None], c.shape[1], axis=1), index=c.index, columns=c.columns)
    assert bool((m1 == m2).all().all())
    out, rng = {}, np.random.default_rng(20261205)
    for name, spec, d, t, mc in LIVE:
        for v in ("as_tested", "prior_close", "open", "held_all_day", "touched", "late_only", "missed_by_close"):
            out[f"{name}|{v}"] = run(spec, d, t, mc, VAR[v](d))
            print(name, v, json.dumps(out[f"{name}|{v}"]), flush=True)
        for sig in (0.015, 0.025, 0.04):
            rows = []
            for _ in range(40):
                scan = np.clip(vc.values * np.exp(sig * rng.standard_normal(len(vc))), vl.values, vh.values)
                rows.append(run(spec, d, t, mc, pd.Series(scan, index=vc.index) / base3 - 1 <= -d))
            res = {per: {"trades": round(float(np.mean([r[per]["trades"] for r in rows]))),
                         "win_rate": round(float(np.mean([r[per]["win_rate"] for r in rows])), 4),
                         "win_rate_p10_p90": [round(float(np.percentile([r[per]["win_rate"] for r in rows], p)), 4) for p in (10, 90)],
                         "profit_factor": round(float(np.mean([r[per]["profit_factor"] for r in rows])), 3)}
                   for per in ("2008-2021", "2022-now")}
            out[f"{name}|live_scan_sigma={sig}"] = res
            print(name, "live scan reading, sigma", sig, json.dumps(res), flush=True)
    json.dump(out, open("results.json", "w"), indent=1)
