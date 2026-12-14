"""The adoption gate for the time-stop grace (Dec 14, 2026). Run: python3 gate.py <data dir> <state dir> <out.json>
Replays the whole desk on 2022-now signals (live model, grades, account settings) with and without the grace."""
import copy, json, sys, pathlib
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from engine import data as D, indicators as I, strategies as S, calibrate as C, portfolio as PF, bigdoc as BD  # noqa: E402

DATA, STATE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
ind = I.compute(D.load_history(DATA), D.load_universe(DATA))
doc, _ = BD.load_params(PF.load_collection(STATE, "strategy"))
P = S.params_with_defaults((doc or {}).get("params") or doc)
st = PF.load_state(STATE)
sett = st.get("settings") or {}
acct = {"max_open": int(sett.get("max_open_positions") or P["risk"]["max_open"]), "risk_pct": float(sett.get("risk_pct") or P["risk"]["risk_pct"]),
        "max_position_pct": float(sett.get("max_position_pct") or P["risk"].get("max_position_pct", 14))}
desk_min = int(sett.get("min_setups_week", 5))
split = pd.Timestamp("2022-01-01")
livenames = [n for n, v in P["strategies"].items() if v.get("enabled")]
S1 = {"ETF_IBS": 5, "R_STOCK_IBS": 5, "R_GAPDOWN_RECLAIM": 2, "R_FEAR_FADE_LEADER": 5}
SETS = {"S1: win rate and profit factor up in both periods": S1,
        "S2: S1 plus win rate up and nothing lower": {**S1, "R_CUM_RSI2": 5, "R_LOWVOL_PULLBACK_LEADER": 2},
        "S3: 3 sessions for every live strategy": {n: 3 for n in livenames},
        "S4: 5 sessions for every live strategy": {n: 5 for n in livenames}}
keys = ("aplus", "topups", "sent", "sent_late", "weeks_at_min", "setups_per_week", "account")
live = C.live_replay(ind, P, split, desk_min, acct)
out = {"acct": acct, "live": {k: live.get(k) for k in keys}}
print("live", json.dumps(out["live"], default=str)[:1200], flush=True)
for label, gr in SETS.items():
    Pn = copy.deepcopy(P)
    for n, g in gr.items():
        if n in Pn["strategies"]:
            Pn["strategies"][n]["grace"] = g
    new = C.live_replay(ind, Pn, split, desk_min, acct)
    ok, checks = C.adoption_gate(live, new)
    out[label] = {"grace": gr, "passes": ok, "checks": checks, "new": {k: new.get(k) for k in keys}}
    print(label, "PASSES" if ok else "FAILS", flush=True)
    for c in checks:
        print("   ", c["label"], c["live"], "->", c["new"], "ok" if c["ok"] else "MISSED", flush=True)
    print("    new", json.dumps(out[label]["new"], default=str)[:900], flush=True)
    pathlib.Path(OUT).write_text(json.dumps(out, indent=1, default=str))
