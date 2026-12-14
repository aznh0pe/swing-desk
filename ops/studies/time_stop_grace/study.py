"""Time-stop grace (Dec 14, 2026). Run: python3 study.py <data dir> <state dir> <out.json>
The owner, Dec 14: the win rate and the profit factor dropped on the recent trades; fix it. All five losers were
sold under water on the last day of their hold. Dec 12's study found selling earlier worse and two more sessions
for every trade better for five strategies. This asks the narrower question: give ONLY a trade that is under water
on its last day G more sessions, and sell it at the first close at or above its entry (or by its plan)."""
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
live = [n for n, v in P["strategies"].items() if v.get("enabled") and n in plans]
GRACES = (0, 2, 3, 5)


def cell(g):
    if not len(g):
        return None
    w, l = g[g["ret"] > 0]["ret"], g[g["ret"] <= 0]["ret"]
    return {"n": int(len(g)), "win": round(float((g["ret"] > 0).mean()), 4), "avg": round(float(g["ret"].mean()), 5),
            "pf": round(float(w.sum() / -l.sum()), 3) if len(l) and l.sum() < 0 else None,
            "avg_loss": round(float(l.mean()), 4) if len(l) else None, "big": round(float((g["ret"] <= -0.05).mean()), 4),
            "worst": round(float(g["ret"].min()), 4), "hold": round(float(g["held"].mean()), 2),
            "time_share": round(float((g["reason"] == "time").mean()), 4),
            "grace_share": round(float((g["reason"] == "grace").mean()), 4),
            "per_day": round(float(g["ret"].sum() / max(1, g["held"].sum())), 6)}


def both(f):
    return {per: cell(f[m]) for per, m in (("2008-2021", f["signal_date"] < SPLIT), ("2022-now", f["signal_date"] >= SPLIT))}


out, pooled = {}, {g: [] for g in GRACES}
for name in live:
    plan = plans[name]
    out[name] = {"hold": int(plan["max_hold"])}
    for g in GRACES:
        tr = B.simulate(plan, ind, P, manage={"grace": g} if g else None)
        f = tr[tr["filled"] & tr["ret"].notna()] if len(tr) else tr
        out[name][f"g{g}"] = both(f)
        if len(f):
            pooled[g].append(f[["signal_date", "ret", "held", "reason"]])
out["_pooled"] = {f"g{g}": both(pd.concat(v)) for g, v in pooled.items() if v}
pathlib.Path(OUT).write_text(json.dumps(out, indent=1))
print("strategy hold | time-stop share | per grace: win pts, PF, avg %, avg loss pts, worst (2008-2021 / 2022-now)")
for name, r in out.items():
    a = r["g0"]
    if not (a["2008-2021"] and a["2022-now"]):
        continue
    s = f'{name:44} {r.get("hold", ""):>2} | {100*a["2008-2021"]["time_share"]:4.1f}/{100*a["2022-now"]["time_share"]:4.1f}%'
    for g in GRACES[1:]:
        b = r[f"g{g}"]
        d = lambda key, p: (b[p][key] or 0) - (a[p][key] or 0)
        s += (f' | g{g} win {100*d("win","2008-2021"):+4.1f}/{100*d("win","2022-now"):+4.1f} PF {d("pf","2008-2021"):+.2f}/{d("pf","2022-now"):+.2f}'
              f' avg {100*d("avg","2008-2021"):+.2f}/{100*d("avg","2022-now"):+.2f} L {100*d("avg_loss","2008-2021"):+.1f}/{100*d("avg_loss","2022-now"):+.1f}')
    print(s)
