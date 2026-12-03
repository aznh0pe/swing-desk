"""Why do the top-ups that are sent win 67-70% when the same win-odds band wins 73-76% over all days?
Both periods, Nov 14 book, live top-up rule (floor 42, win bar 0.50)."""
import json, warnings, sys
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
P = json.load(open('../bt_base/doc_params.json')); P = P.get('params', P); G = P['grading']
t = C.mark_entry(t, P); t = C._with_conditions(t)
print("columns:", list(t.columns))
split = pd.Timestamp("2022-01-01"); SC, PW = float(G["aplus_score"]), float(G["aplus_pwin"])
FL, TP = float(G["topup_floor"]), float(G["topup_pwin"]); EX = sorted((G.get("topup_excluded") or {}).keys())
parts = {"2008-2021": t[t.signal_date < split], "2022-now": t[t.signal_date >= split]}

def st(f):
    f = f[f.filled & f.ret.notna()]
    if not len(f): return (0, None, None)
    return (len(f), round(float((f.ret > 0).mean()), 3), round(float(f.ret.mean()), 4))

for name, part in parts.items():
    s = C._one_per_ticker(part); A = (s.score >= SC) & (s.p >= PW); ap = s[A]
    band = s[~A & (s.score >= FL) & (s.p >= TP) & ~s.strategy.isin(EX) & ~s.entry_close.fillna(False).astype(bool)]
    pk, wk = C.simulate_topups(s, SC, PW, FL, TP, 5, EX)
    need_days = set(pk.signal_date.unique()); ap_days = set(ap.signal_date.unique())
    print("\n==", name, "| top-ups sent:", st(pk), "| days with a top-up:", len(need_days), "| days with A+:", len(ap_days), "| both:", len(need_days & ap_days))
    on, off = band[band.signal_date.isin(need_days)], band[~band.signal_date.isin(need_days)]
    print("   band setups on top-up days:", st(on), "| on the other days:", st(off))
    for lab, d in (("top-up days", on), ("other days", off)):
        d = d.copy(); d["pb"] = pd.cut(d.p, [0, 0.62, 0.68, 0.72, 0.76, 1.0], right=False)
        print("     ", lab, "by win odds:", [(str(k), *st(g)) for k, g in d.groupby("pb") if len(g)])
    # how many candidates were there on a top-up day
    nb = on.groupby("signal_date").size(); pk2 = pk.assign(nband=pk.signal_date.map(nb))
    pk2["nb"] = pd.cut(pk2.nband, [0, 3, 10, 30, 100, 100000], right=False)
    print("   top-ups sent, by number of candidates that day:", [(str(k), *st(g)) for k, g in pk2.groupby("nb") if len(g)])
    na = ap.groupby("signal_date").size(); band2 = band.assign(nap=band.signal_date.map(na).fillna(0))
    band2["nab"] = pd.cut(band2.nap, [-1, 0, 3, 10, 30, 100000])
    print("   band setups by number of A+ setups the same day:", [(str(k), *st(g)) for k, g in band2.groupby("nab") if len(g)])
    print("   top-ups sent, by market condition:", {str(k): st(g) for k, g in pk.groupby("condition")})
    print("   A+ setups, by market condition:   ", {str(k): st(g) for k, g in ap.groupby("condition")})
    print("   band setups, by market condition: ", {str(k): st(g) for k, g in band.groupby("condition")})
    print("   top-ups sent, by weekday:", {int(k): st(g) for k, g in pk.groupby(pk.signal_date.dt.weekday)})
    byS = {k: st(g) for k, g in pk.groupby("strategy")}
    print("   top-ups sent, by strategy:", {k: v for k, v in sorted(byS.items(), key=lambda kv: -kv[1][0])[:25]})
