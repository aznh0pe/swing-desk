"""Second round (Dec 12, 2026). Run: python3 bear_exit.py <data dir> <state dir> <out.json>
  bear_exit        sell at the close of the first day SPY closes under its 200-day, for trades entered above it
  bear_losing      the same, only while the position is under water
  stop x0.7 / x0.5 the live stop distance cut to 70% / 50%
  no leverage      the strategy without leveraged ETFs
Same entries, targets and exits as live otherwise."""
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
bear_day = (mk["spy_above200"] < 0.5).values
live = [n for n, v in P["strategies"].items() if v.get("enabled") and n in plans]
lev = ind["is_lev"] if "is_lev" in ind else None


def cell(g):
    if not len(g):
        return None
    w, l = g[g["ret"] > 0]["ret"], g[g["ret"] <= 0]["ret"]
    return {"n": int(len(g)), "win": round(float((g["ret"] > 0).mean()), 4), "avg": round(float(g["ret"].mean()), 5),
            "pf": round(float(w.sum() / -l.sum()), 2) if len(l) and l.sum() < 0 else None,
            "avg_loss": round(float(l.mean()), 4) if len(l) else None, "big": round(float((g["ret"] <= -0.05).mean()), 4),
            "worst": round(float(g["ret"].min()), 4)}


def both(f):
    return {per: cell(f[m]) for per, m in (("2008-2021", f["signal_date"] < SPLIT), ("2022-now", f["signal_date"] >= SPLIT))}


def run(plan, manage=None):
    tr = B.simulate(plan, ind, P, manage=manage or {})
    f = tr[tr["filled"] & tr["ret"].notna()].copy() if len(tr) else tr
    if len(f):
        f["bull_entry"] = (mk["spy_above200"].reindex(f["signal_date"]).values >= 0.5)
    return f


out, pool = {}, {}
for name in live:
    plan = plans[name]
    vs = {"live": run(plan), "bear_exit": run(plan, {"stress_exit": bear_day}),
          "bear_losing": run(plan, {"stress_exit": bear_day, "stress_exit_losing": True})}
    if plan["stop"].get("kind") != "level" and "mult" in plan["stop"]:
        for k in (0.7, 0.5):
            vs[f"stop x{k}"] = run({**plan, "stop": {**plan["stop"], "mult": plan["stop"]["mult"] * k}})
    if lev is not None and name == "R_FEAR_FADE_ETF":
        vs["no leverage"] = run({**plan, "mask": plan["mask"] & ~(lev.reindex_like(plan["mask"]).fillna(0) > 0.5)})
        vs["leveraged only"] = run({**plan, "mask": plan["mask"] & (lev.reindex_like(plan["mask"]).fillna(0) > 0.5)})
    out[name] = {v: both(f[f["bull_entry"]]) if v.startswith("bear") or v == "live" else both(f) for v, f in vs.items() if len(f)}
    out[name]["live (all entries)"] = both(vs["live"])
    for v in ("live", "bear_exit", "bear_losing", "stop x0.7", "stop x0.5"):
        if v in vs and len(vs[v]):
            pool.setdefault(v, []).append(vs[v])
out["_pooled"] = {v: both(pd.concat(p)) for v, p in pool.items()}
out["_pooled bull entries"] = {v: both(pd.concat(p)[lambda x: x["bull_entry"]]) for v, p in pool.items()}
pathlib.Path(OUT).write_text(json.dumps(out, indent=1))
fmt = lambda c: "      -" if not c else f'{c["n"]:6} {100*c["win"]:5.1f}% {100*c["avg"]:+5.2f}% PF{c["pf"] or 0:5.2f} L{100*(c["avg_loss"] or 0):+5.1f}% big{100*c["big"]:4.1f}% worst{100*c["worst"]:+6.1f}%'
for name in ["_pooled", "_pooled bull entries", "R_FEAR_FADE_LEADER", "R_FEAR_FADE_ETF", "R_LEADER_SMA20_RECLAIM_THRUST_CALM", "R_GAPDOWN_RECLAIM"]:
    print("==", name)
    for v, r in out[name].items():
        print(f"  {v:18}", fmt(r["2008-2021"]), "|", fmt(r["2022-now"]))
print("stop x0.7 win / PF change by strategy:")
for name in live:
    a, b = out[name].get("live (all entries)"), out[name].get("stop x0.7")
    if a and b and a["2008-2021"] and b["2008-2021"] and a["2022-now"] and b["2022-now"]:
        print(f'  {name:36} win {100*(b["2008-2021"]["win"]-a["2008-2021"]["win"]):+5.1f}/{100*(b["2022-now"]["win"]-a["2022-now"]["win"]):+5.1f}  PF {(b["2008-2021"]["pf"] or 0)-(a["2008-2021"]["pf"] or 0):+.2f}/{(b["2022-now"]["pf"] or 0)-(a["2022-now"]["pf"] or 0):+.2f}  avg {100*(b["2008-2021"]["avg"]-a["2008-2021"]["avg"]):+.2f}/{100*(b["2022-now"]["avg"]-a["2022-now"]["avg"]):+.2f}')
