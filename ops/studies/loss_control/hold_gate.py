"""The promotion check for longer holds (Dec 12, 2026). Run: python3 hold_gate.py <data dir> <state dir> <out.json>
Replays the whole desk on 2022-now signals (live model, grades, account settings) with the live hold limits and
with longer ones, and runs the weekly recalibration's own adoption gate on each (calibrate.adoption_gate)."""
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
SETS = {"A: +2 on the five calm-market strategies": {"R_FEAR_FADE_LEADER": 10, "R_FEAR_FADE_ETF": 10, "R_GAPDOWN_RECLAIM": 7,
                                                      "R_LEADER_SMA20_RECLAIM_THRUST": 10, "R_LEADER_SMA20_RECLAIM_THRUST_CALM": 10},
        "B: +4 on the same": {"R_FEAR_FADE_LEADER": 12, "R_FEAR_FADE_ETF": 12, "R_GAPDOWN_RECLAIM": 9,
                              "R_LEADER_SMA20_RECLAIM_THRUST": 12, "R_LEADER_SMA20_RECLAIM_THRUST_CALM": 12},
        "C: A plus every strategy that gained in both periods": {"R_FEAR_FADE_LEADER": 10, "R_FEAR_FADE_ETF": 10, "R_GAPDOWN_RECLAIM": 7,
                              "R_LEADER_SMA20_RECLAIM_THRUST": 10, "R_LEADER_SMA20_RECLAIM_THRUST_CALM": 10, "R_CUM_RSI2": 9,
                              "R_STOCK_IBS": 7, "R_LOWVOL_PULLBACK_LEADER": 8, "ETF_IBS": 9, "R_STRONG_SECTOR_EMA20_DIP": 10}}
keys = ("aplus", "topups", "sent", "sent_late", "weeks_at_min", "setups_per_week", "account")
live = C.live_replay(ind, P, split, desk_min, acct)
out = {"acct": acct, "live": {k: live.get(k) for k in keys}}
print("live", json.dumps(out["live"], default=str)[:900], flush=True)
for label, holds in SETS.items():
    Pn = copy.deepcopy(P)
    for n, h in holds.items():
        if n in Pn["strategies"]:
            Pn["strategies"][n]["max_hold"] = h
        if n in (Pn.get("custom") or {}):       # a research strategy's plan is built from its spec
            Pn["custom"][n]["spec"]["max_hold"] = h
    new = C.live_replay(ind, Pn, split, desk_min, acct)
    ok, checks = C.adoption_gate(live, new)
    out[label] = {"holds": holds, "passes": ok, "checks": checks, "new": {k: new.get(k) for k in keys}}
    print(label, "PASSES" if ok else "FAILS", flush=True)
    for c in checks:
        print("   ", c["label"], c["live"], "->", c["new"], "ok" if c["ok"] else "MISSED", flush=True)
    pathlib.Path(OUT).write_text(json.dumps(out, indent=1, default=str))
