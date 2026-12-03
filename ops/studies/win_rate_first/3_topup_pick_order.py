"""Which top-up is taken first when the week is behind its pace? Live: the best-scored (score = 55% expected-return
rank + 45% win odds). Win rate first would take the highest win odds first. Both periods, Nov 14 book."""
import json, warnings, sys
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
P = json.load(open('../bt_base/doc_params.json')); P = P.get('params', P); G = P['grading']
t = C.mark_entry(t, P)
split = pd.Timestamp("2022-01-01"); SC, PW = float(G["aplus_score"]), float(G["aplus_pwin"])
FL, TP = float(G["topup_floor"]), float(G["topup_pwin"])
parts = {"2008-2021": t[t.signal_date < split], "2022-now": t[t.signal_date >= split]}
cal = GR._calendar(t); EX = sorted((G.get("topup_excluded") or {}).keys())

def st(f):
    f = f[f.filled & f.ret.notna()]
    if not len(f): return {"n": 0}
    w = f.ret > 0; gl = -f.loc[~w, "ret"].sum()
    return {"n": len(f), "win": round(float(w.mean()), 4), "avg": round(float(f.ret.mean()), 5), "pf": round(float(f.loc[w, "ret"].sum() / gl), 2) if gl > 0 else None}

for name, part in parts.items():
    s = C._one_per_ticker(part); ap = s[(s.score >= SC) & (s.p >= PW)]
    cl = cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)]
    band = s[~((s.score >= SC) & (s.p >= PW)) & (s.score >= FL) & (s.p >= TP) & ~s.strategy.isin(EX)]
    print("\n" + name, "| every setup in the top-up band (floor", FL, "win bar", TP, "):", st(band))
    # the band by win-odds slice and by which bar it missed
    b = band[band.filled & band.ret.notna()].copy()
    b["pb"] = pd.cut(b.p, [0, 0.62, 0.68, 0.72, 0.76, 1.0], right=False)
    print("   by model win odds:", [(str(k), len(g), round(float((g.ret > 0).mean()), 3), round(float(g.ret.mean()), 4)) for k, g in b.groupby("pb") if len(g)])
    hi = b[b.p >= PW]; lo = b[b.p < PW]
    print("   missed A+ on the score only (win odds at the A+ bar):", st(hi), "| missed on win odds:", st(lo))
    b["sb"] = pd.cut(b.score, [0, 50, 60, 70, 80, 90, 101], right=False)
    print("   by score:", [(str(k), len(g), round(float((g.ret > 0).mean()), 3), round(float(g.ret.mean()), 4)) for k, g in b.groupby("sb") if len(g)])
    orders = {"score (live)": s,
              "win odds": s.sort_values(["p", "score"], ascending=False),
              "win odds (2-pt steps) then score": s.assign(_pb=(s.p * 50).round() / 50).sort_values(["_pb", "score"], ascending=False),
              "expected return": s.sort_values(["e_pct", "p"], ascending=False) if "e_pct" in s else s}
    for label, ss in orders.items():
        pk, wk = C.simulate_topups(ss, SC, PW, FL, TP, 5, EX)
        sent = pd.concat([ap, pk.drop(columns=[c for c in ("_pb",) if c in pk])])
        sent2 = sent.copy(); A = (sent2.score >= SC) & (sent2.p >= PW)
        if label != "score (live)":   # placement inside the account in the same order: A+ first, then the top-up order under test
            key = {"win odds": sent2.p * 100, "win odds (2-pt steps) then score": (sent2.p * 50).round() * 2 + sent2.score / 1000, "expected return": sent2.get("e_pct", sent2.score) * 100}[label]
            sent2["score"] = np.where(A, 1000 + sent2.score, key)
        r = GR.placement_replay(sent2, 7, 2.0, 14.0, 1.0, cl)
        print("   top-ups by", label.ljust(34), "top-ups:", st(pk), "| weeks at 5:", round(float((wk >= 5).mean()), 3), "| sent win", st(sent)["win"],
              "| account:", {k: r[k] for k in ("trades", "win_rate", "cagr", "max_dd")})
