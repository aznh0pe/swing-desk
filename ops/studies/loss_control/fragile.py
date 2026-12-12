"""Where the calm-market strategies lose (Dec 12, 2026). Run: python3 fragile.py <data dir> <state dir> <out.json>
Every live trade that lost in the Dec 1-11 stretch was entered in a "calm" market with SPY within about 1% of its
200-day average, days after it had been under it. This buckets each calm-market strategy's tested trades by how far
SPY stood above its 200-day at entry and by how many sessions it had stayed above it, 2008-2021 and 2022-now."""
import json, sys, pathlib
import numpy as np, pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from engine import data as D, indicators as I, strategies as S, backtest as B, portfolio as PF, bigdoc as BD  # noqa: E402

DATA, STATE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
SPLIT = pd.Timestamp("2022-01-01")
ind = I.compute(D.load_history(DATA), D.load_universe(DATA))
doc, _ = BD.load_params(PF.load_collection(STATE, "strategy"))
P = S.params_with_defaults((doc or {}).get("params") or doc)
plans = S.all_plans(ind, P)
mk = ind["market"].reindex(ind["close"].index)
cond = S.condition_series(mk)
above = (mk["spy_above200"] >= 0.5).astype(int)
age_above = above.groupby((above == 0).cumsum()).cumsum()          # sessions SPY has been back above its 200-day
live = [n for n, v in P["strategies"].items() if v.get("enabled") and n in plans]
BK = {"dist": [(-1, 0.0, "under 200d"), (0.0, 0.02, "0-2% above"), (0.02, 0.04, "2-4% above"), (0.04, 0.08, "4-8% above"), (0.08, 9, "8%+ above")],
      "age": [(-1, 0.5, "under"), (0.5, 10.5, "1-10 sessions above"), (10.5, 40.5, "11-40"), (40.5, 1e9, "41+")]}


def cell(g):
    if not len(g):
        return None
    w, l = g[g["ret"] > 0]["ret"], g[g["ret"] <= 0]["ret"]
    days = g.groupby("signal_date")["ret"].mean()
    return {"n": int(len(g)), "win": round(float((g["ret"] > 0).mean()), 4), "avg": round(float(g["ret"].mean()), 5),
            "pf": round(float(w.sum() / -l.sum()), 2) if len(l) and l.sum() < 0 else None,
            "avg_loss": round(float(l.mean()), 4) if len(l) else None, "big": round(float((g["ret"] <= -0.05).mean()), 4),
            "days": int(len(days)), "days_won": round(float((days > 0).mean()), 4)}


out, pool = {}, []
for name in live:
    tr = B.simulate(plans[name], ind, P)
    if not len(tr):
        continue
    f = tr[tr["filled"] & tr["ret"].notna()].copy()
    f["cond"] = cond.reindex(f["signal_date"]).values
    f["sdist"] = mk["spy_dist200"].reindex(f["signal_date"]).values
    f["age"] = age_above.reindex(f["signal_date"]).values
    f["strategy"] = name
    pool.append(f[["signal_date", "ret", "cond", "sdist", "age", "strategy"]])
allf = pd.concat(pool)
groups = {"calm entries, all strategies": allf[allf["cond"].isin(["bull_calm", "bear_calm"])],
          "bull_calm entries, all strategies": allf[allf["cond"] == "bull_calm"],
          "stress entries, all strategies": allf[allf["cond"].isin(["bull_stress", "bear_stress"])]}
for n in ("R_FEAR_FADE_LEADER", "R_FEAR_FADE_ETF", "R_GAPDOWN_RECLAIM", "R_LEADER_SMA20_RECLAIM_THRUST_CALM"):
    groups[n] = allf[allf["strategy"] == n]
for gname, g in groups.items():
    out[gname] = {}
    for per, m in (("2008-2021", g["signal_date"] < SPLIT), ("2022-now", g["signal_date"] >= SPLIT)):
        gg = g[m]
        out[gname][per] = {"all": cell(gg),
                           "dist": {lab: cell(gg[(gg["sdist"] >= lo) & (gg["sdist"] < hi)]) for lo, hi, lab in BK["dist"]},
                           "age": {lab: cell(gg[(gg["age"] >= lo) & (gg["age"] < hi)]) for lo, hi, lab in BK["age"]},
                           "fragile (0-2% above or back above 10 sessions or fewer)": cell(gg[(gg["sdist"] >= 0) & ((gg["sdist"] < 0.02) | (gg["age"] <= 10))]),
                           "settled (2%+ above and 11+ sessions)": cell(gg[(gg["sdist"] >= 0.02) & (gg["age"] > 10)])}
pathlib.Path(OUT).write_text(json.dumps(out, indent=1))
for gname in out:
    print("==", gname)
    for key in ("dist", "age"):
        for lab in [b[2] for b in BK[key]]:
            a, b = out[gname]["2008-2021"][key][lab], out[gname]["2022-now"][key][lab]
            f = lambda c: "      -" if not c else f'{c["n"]:6} {100*c["win"]:5.1f}% {100*c["avg"]:+5.2f}% PF{c["pf"] or 0:5.2f} L{100*(c["avg_loss"] or 0):+5.1f}% big{100*c["big"]:4.1f}% days {c["days"]:4} {100*c["days_won"]:3.0f}%'
            print(f"  {lab:22}", f(a), "|", f(b))
    for lab in ("fragile (0-2% above or back above 10 sessions or fewer)", "settled (2%+ above and 11+ sessions)"):
        a, b = out[gname]["2008-2021"][lab], out[gname]["2022-now"][lab]
        print(f"  {lab[:22]:22}", f(a), "|", f(b))
