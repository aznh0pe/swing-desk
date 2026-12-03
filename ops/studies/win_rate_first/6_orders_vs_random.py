"""On a crowded day the account can take a few of many A+ setups. Does the order the desk uses (the score) beat
other orders, and a random one, on win rate first? Both periods, Nov 14 book, through the account."""
import json, warnings, sys
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
P = json.load(open('../bt_base/doc_params.json')); P = P.get('params', P); G = P['grading']
t = C.mark_entry(t, P)
split = pd.Timestamp("2022-01-01"); SC, PW = float(G["aplus_score"]), float(G["aplus_pwin"])
parts = {"2008-2021": t[t.signal_date < split], "2022-now": t[t.signal_date >= split]}
cal = GR._calendar(t)
# each strategy's A+ record on 2008-2021 only (known before 2022): used as an order on both periods
tr = C._one_per_ticker(parts["2008-2021"]); tr = tr[(tr.score >= SC) & (tr.p >= PW) & tr.filled & tr.ret.notna()]
swin = tr.groupby("strategy").apply(lambda g: (float((g.ret > 0).sum()) + 0.77 * 50) / (len(g) + 50))
print("strategy A+ win rates 2008-2021 (shrunk):", swin.round(3).sort_values(ascending=False).to_dict())

def st(f):
    f = f[f.filled & f.ret.notna()]
    return (len(f), round(float((f.ret > 0).mean()), 3), round(float(f.ret.mean()), 4)) if len(f) else (0, None, None)

for name, part in parts.items():
    s = C._one_per_ticker(part); ap = s[(s.score >= SC) & (s.p >= PW)].copy()
    sent = C._sent(part, G, 5)[0].copy(); A = (sent.score >= SC) & (sent.p >= PW)
    cl = cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)]
    n = ap.groupby("signal_date")["ticker"].transform("size"); crowded = ap[n >= 8]
    print("\n==", name, "| days with 8+ A+ setups:", crowded.signal_date.nunique(), "| all A+ on them:", st(crowded))
    keys = {"score (live)": lambda d: d.score,
            "win odds": lambda d: d.p,
            "ETFs first, then score": lambda d: d.is_etf.astype(float) * 1000 + d.score,
            "calmest first (low ATR%)": lambda d: -d.atr_pct,
            "most volatile first": lambda d: d.atr_pct,
            "strategy's 2008-2021 A+ record, then score": lambda d: d.strategy.map(swin).fillna(0.77) * 1000 + d.score / 100,
            "deepest dip first (depth in ATRs)": lambda d: d.depth_atr,
            "strongest stock first (relative strength)": lambda d: d.rs_pct,
            "lowest RSI(2) first": lambda d: -d.rsi2}
    for label, fn in keys.items():
        c2 = crowded.assign(_k=fn(crowded)); top = c2.sort_values(["signal_date", "_k"], ascending=[True, False]).groupby("signal_date").head(3)
        s2 = sent.copy(); s2["score"] = np.where(A, 1e6 + fn(sent), sent.score)
        r = GR.placement_replay(s2, 7, 2.0, 14.0, 1.0, cl)
        a2 = ap.copy(); a2["score"] = fn(ap); ra = GR.placement_replay(a2, 7, 2.0, 14.0, 1.0, cl)
        print("  ", label.ljust(44), "first 3:", st(top), "| desk in the account:", (r["trades"], r["win_rate"], r["cagr"], r["max_dd"]),
              "| A+ only:", (ra["trades"], ra["win_rate"], ra["cagr"], ra["max_dd"]))
    rs = []
    for seed in range(8):
        rng = np.random.default_rng(seed); k = pd.Series(rng.random(len(sent)), index=sent.index)
        s2 = sent.copy(); s2["score"] = np.where(A, 1e6 + k, sent.score); r = GR.placement_replay(s2, 7, 2.0, 14.0, 1.0, cl)
        ka = pd.Series(rng.random(len(ap)), index=ap.index); a2 = ap.copy(); a2["score"] = ka; ra = GR.placement_replay(a2, 7, 2.0, 14.0, 1.0, cl)
        rs.append((r["win_rate"], r["cagr"], r["max_dd"], ra["win_rate"], ra["cagr"], ra["max_dd"]))
    rs = np.array(rs)
    print("   random order, 8 draws: desk win %.3f (%.3f-%.3f) growth %.3f (%.3f-%.3f) dd %.3f | A+ only win %.3f (%.3f-%.3f) growth %.3f (%.3f-%.3f) dd %.3f" % (
        rs[:, 0].mean(), rs[:, 0].min(), rs[:, 0].max(), rs[:, 1].mean(), rs[:, 1].min(), rs[:, 1].max(), rs[:, 2].mean(),
        rs[:, 3].mean(), rs[:, 3].min(), rs[:, 3].max(), rs[:, 4].mean(), rs[:, 4].min(), rs[:, 4].max(), rs[:, 5].mean()))
