"""Dec 3, 2026 (owner, 2:45 PM): A+ and A top-ups: high win rate along with high profit, WIN RATE FIRST.
Does the order of the picks, and the choice of the top-up rule, put win rate first? Both periods, Nov 14 book."""
import json, warnings, sys
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
G = json.load(open('../bt_base/doc_params.json')); G = (G.get('params', G))['grading']
split = pd.Timestamp("2022-01-01"); SC, PW = float(G["aplus_score"]), float(G["aplus_pwin"])
parts = {"2008-2021": t[t.signal_date < split], "2022-now": t[t.signal_date >= split]}
cal = GR._calendar(t)
print("A+ bar", SC, PW, "| p range inside A+:", t[(t.score >= SC) & (t.p >= PW)].p.describe()[["min", "25%", "50%", "75%", "max"]].round(3).to_dict())

def st(f):
    f = f[f.filled & f.ret.notna()]
    return {"n": len(f), "win": round(float((f.ret > 0).mean()), 3), "avg": round(float(f.ret.mean()), 4)} if len(f) else {"n": 0}

print("\n=== 1. INSIDE A DAY: the first three A+ setups by each order (days with 4+ A+ setups) ===")
for name, part in parts.items():
    s = C._one_per_ticker(part); ap = s[(s.score >= SC) & (s.p >= PW)].copy()
    n = ap.groupby("signal_date")["ticker"].transform("size"); crowded = ap[n >= 4]
    print(name, "days", crowded.signal_date.nunique(), "A+ setups", len(crowded), "all:", st(crowded))
    for key, label in (("score", "by score (live)"), ("p", "by win odds"), ("e_pct", "by expected return")):
        top = crowded.sort_values(["signal_date", key], ascending=[True, False]).groupby("signal_date").head(3)
        rest = crowded.drop(top.index)
        print("   ", label, "first three:", st(top), "| the rest:", st(rest), "| fill", round(float(top.filled.mean()), 3))
    # win odds deciles inside the A+ set: does the model's win estimate still sort winners above the gate?
    f = ap[ap.filled & ap.ret.notna()].copy(); f["pb"] = pd.qcut(f.p, 5, duplicates="drop")
    print("    A+ by win-odds fifth:", [(str(k), int(len(g)), round(float((g.ret > 0).mean()), 3), round(float(g.ret.mean()), 4)) for k, g in f.groupby("pb")])
    f["sb"] = pd.qcut(f.score, 5, duplicates="drop")
    print("    A+ by score fifth:   ", [(str(k), int(len(g)), round(float((g.ret > 0).mean()), 3), round(float(g.ret.mean()), 4)) for k, g in f.groupby("sb")])

print("\n=== 2. THROUGH THE ACCOUNT (7 x 14%, 2% risk, one order per free slot): order of the day's setups ===")
def replay(sent, key):
    s = sent.copy()
    ap = (s.score >= SC) & (s.p >= PW)
    if key == "score":
        rk = s["score"]
    elif key == "p":
        rk = s["p"] * 100
    elif key == "p_then_score":
        rk = (s["p"].round(2) * 1000) + s["score"] / 100
    elif key == "blend":
        rk = 0.5 * s["score"] + 0.5 * 100 * np.clip((s["p"] - 0.62) / (0.95 - 0.62), 0, 1)
    s["score"] = np.where(ap, 1000 + rk, rk)     # A+ before top-ups, then the order under test
    return s
for name, part in parts.items():
    sent = C._sent(part, G, 5)[0]
    cl = cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)]
    print(name)
    for key in ("score", "p", "p_then_score", "blend"):
        r = GR.placement_replay(replay(sent, key), 7, 2.0, 14.0, 1.0, cl)
        print("   order", key.ljust(13), {k: r[k] for k in ("trades", "win_rate", "avg_ret", "cagr", "max_dd", "fill_share")})
