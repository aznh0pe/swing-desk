"""Loss control (Dec 12, 2026). Run: python3 study.py <data dir> <state dir> <out.json>

The owner, Dec 12: the last five closed trades all lost and all the same way. Each was held to the end of its
hold window under water (time stops), entered in a calm market that turned into a selloff. The stops (6 to 16%
away) were never reached. This measures, per live strategy and pooled, 2008-2021 and 2022-now, what an earlier exit would do:
  stress_exit      sell at the close of the first day the market is in a stress condition, for trades entered calm
  stress_losing    the same, only while the position is under water
  bail3/4/5        sell at the close of day 3/4/5 of the hold (or later) while under water
  bail3_half       the same from day 3 when half an ATR or more under water
  hold5            a 5-session hold limit where the live one is longer
Same entries, stops, targets and exits as live otherwise."""
import json, sys, pathlib, time
import numpy as np, pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from engine import data as D, indicators as I, strategies as S, backtest as B, portfolio as PF, bigdoc as BD  # noqa: E402

DATA, STATE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
ONLY = sys.argv[4].split(",") if len(sys.argv) > 4 else None
SPLIT = pd.Timestamp("2022-01-01")
t0 = time.time()
ind = I.compute(D.load_history(DATA), D.load_universe(DATA))
doc, _ = BD.load_params(PF.load_collection(STATE, "strategy"))
P = S.params_with_defaults((doc or {}).get("params") or doc)
plans = S.all_plans(ind, P)
live = [n for n, v in P["strategies"].items() if v.get("enabled") and n in plans and (not ONLY or n in ONLY)]
cond = S.condition_series(ind["market"]).reindex(ind["close"].index)
stress_day = cond.isin(["bull_stress", "bear_stress"]).values
print("loaded", round(time.time() - t0), "s;", len(live), "live strategies", flush=True)

VARIANTS = {"live": {}, "stress_exit": {"stress_exit": stress_day}, "stress_losing": {"stress_exit": stress_day, "stress_exit_losing": True},
            "bail3": {"bail_day": 3}, "bail4": {"bail_day": 4}, "bail5": {"bail_day": 5}, "bail3_half": {"bail_day": 3, "bail_atr": 0.5},
            "hold5": "hold5"}


def summarize(f):
    res = {}
    for per, m in (("2008-2021", f["signal_date"] < SPLIT), ("2022-now", f["signal_date"] >= SPLIT)):
        st = B.stats(f[m])
        g = f[m]
        res[per] = {k: st.get(k) for k in ("trades", "win_rate", "avg_ret", "profit_factor", "avg_win", "avg_loss", "worst_loss", "avg_hold")}
        if len(g):
            res[per]["loss_5pct_share"] = round(float((g["ret"] <= -0.05).mean()), 4)
            res[per]["exit_mix"] = {k: [round(float(v), 3), round(float(g[g["reason"] == k]["ret"].mean()), 4)]
                                    for k, v in g["reason"].value_counts(normalize=True).items()}
    return res


out, pooled = {}, {v: [] for v in VARIANTS}
for name in live:
    plan = plans[name]
    out[name] = {}
    for v, mg in VARIANTS.items():
        pl, m = plan, mg
        if mg == "hold5":
            if int(plan["max_hold"]) <= 5:
                m = {}
            pl, m = {**plan, "max_hold": min(5, int(plan["max_hold"]))}, {}
        tr = B.simulate(pl, ind, P, manage=m)
        if not len(tr):
            continue
        f = tr[tr["filled"] & tr["ret"].notna()].copy()
        if v in ("stress_exit", "stress_losing"):   # only trades entered in a calm market are managed by it
            base = out[name].get("_calm_entries")
        f["cond"] = cond.reindex(f["signal_date"]).values
        out[name][v] = summarize(f)
        out[name][v + "|calm_entries"] = summarize(f[f["cond"].isin(["bull_calm", "bear_calm"])])
        pooled[v].append(f[["signal_date", "ret", "reason", "held", "filled", "r_mult", "cond"]])
        print(name, v, json.dumps({k: [out[name][v][k].get("trades"), out[name][v][k].get("win_rate"), out[name][v][k].get("avg_ret"),
                                       out[name][v][k].get("profit_factor"), out[name][v][k].get("avg_loss")] for k in out[name][v]}), flush=True)
    pathlib.Path(OUT).write_text(json.dumps(out, indent=1, default=str))
out["_pooled"] = {}
for v, parts in pooled.items():
    if parts:
        f = pd.concat(parts)
        out["_pooled"][v] = summarize(f)
        out["_pooled"][v + "|calm_entries"] = summarize(f[f["cond"].isin(["bull_calm", "bear_calm"])])
pathlib.Path(OUT).write_text(json.dumps(out, indent=1, default=str))
print("done", round(time.time() - t0), "s", flush=True)
