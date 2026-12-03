"""Would a win-odds estimate made only for quiet days (the days top-ups are sent) pick top-ups that win more often?
Train on one period, test on the other, both directions. Nov 14 book, live top-up rule (floor 42, win bar 0.50)."""
import json, warnings, sys
import numpy as np, pandas as pd
warnings.filterwarnings("ignore")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
from engine import growth as GR, calibrate as C, strategies as S
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier

t = pd.read_parquet('../bt_base/trades.parquet'); t["signal_date"] = pd.to_datetime(t["signal_date"])
P = json.load(open('../bt_base/doc_params.json')); P = P.get('params', P); G = P['grading']
t = C.mark_entry(t, P)
split = pd.Timestamp("2022-01-01"); SC, PW = float(G["aplus_score"]), float(G["aplus_pwin"])
FL, TP = float(G["topup_floor"]), float(G["topup_pwin"]); EX = sorted((G.get("topup_excluded") or {}).keys())
cal = GR._calendar(t)
FE = [f for f in S.FEATURES if f in t.columns] + ["p", "e_pct"]
names = sorted(t.strategy.unique())

def frame(d):
    X = d[FE].astype(float).copy()
    for c in FE: X[c] = X[c].fillna(X[c].median())
    for n in names: X["s_" + n] = (d.strategy == n).astype(float).values
    return X

def st(f):
    f = f[f.filled & f.ret.notna()]
    if not len(f): return (0, None, None, None)
    w = f.ret > 0; gl = -f.loc[~w, "ret"].sum()
    return (len(f), round(float(w.mean()), 4), round(float(f.ret.mean()), 5), round(float(f.loc[w, "ret"].sum() / gl), 2) if gl > 0 else None)

sets = {}
for name, part in (("2008-2021", t[t.signal_date < split]), ("2022-now", t[t.signal_date >= split])):
    s = C._one_per_ticker(part); A = (s.score >= SC) & (s.p >= PW)
    apdays = set(s[A].signal_date.unique())
    band = s[~A & (s.score >= FL) & (s.p >= TP) & ~s.strategy.isin(EX) & ~s.entry_close.fillna(False).astype(bool)]
    quiet = band[~band.signal_date.isin(apdays)]
    sets[name] = (s, A, quiet, cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)])
for tr_name, te_name in (("2008-2021", "2022-now"), ("2022-now", "2008-2021")):
    q = sets[tr_name][2]; q = q[q.filled & q.ret.notna()]
    Xtr, ytr = frame(q), (q.ret > 0).astype(int).values
    mu, sd = Xtr.mean(), Xtr.std().replace(0, 1)
    lr = LogisticRegression(C=0.3, max_iter=3000).fit(((Xtr - mu) / sd).values, ytr)
    gb = HistGradientBoostingClassifier(max_depth=3, max_iter=150, learning_rate=0.05, min_samples_leaf=200, l2_regularization=1.0, random_state=7).fit(Xtr.values, ytr)
    s, A, quiet, cl = sets[te_name]; ap = s[A]
    Xs = frame(s)
    s = s.assign(pq_lr=lr.predict_proba(((Xs - mu) / sd).values)[:, 1], pq_gb=gb.predict_proba(Xs.values)[:, 1])
    print("\n== trained on", tr_name, "quiet-day band setups (", len(q), ") -> tested on", te_name)
    qq = s.loc[quiet.index]; qq = qq[qq.filled & qq.ret.notna()]
    for col in ("p", "score", "pq_lr", "pq_gb"):
        d = qq.assign(b=pd.qcut(qq[col], 5, labels=False, duplicates="drop"))
        print("   quiet-day band by", col.ljust(6), "fifths (low to high): win", [round(float((g.ret > 0).mean()), 3) for _, g in d.groupby("b")], "avg", [round(float(g.ret.mean()), 4) for _, g in d.groupby("b")])
    for label, key in (("score (live)", None), ("quiet-day logistic", "pq_lr"), ("quiet-day boosted trees", "pq_gb"),
                       ("half score, half quiet-day logistic rank", "mix")):
        ss = s
        if key == "mix":
            ss = s.assign(_k=s.groupby("signal_date")["score"].rank(pct=True) + s.groupby("signal_date")["pq_lr"].rank(pct=True)).sort_values("_k", ascending=False)
        elif key:
            ss = s.sort_values(key, ascending=False)
        pk, wk = C.simulate_topups(ss, SC, PW, FL, TP, 5, EX)
        sent = pd.concat([ap, pk]); s2 = sent.copy(); AA = (s2.score >= SC) & (s2.p >= PW)
        if key:
            s2["score"] = np.where(AA, 1000 + s2.score, s2["_k"] if key == "mix" else s2[key] * 100)
        r = GR.placement_replay(s2, 7, 2.0, 14.0, 1.0, cl)
        print("   top-ups by", label.ljust(42), st(pk), "| weeks at 5:", round(float((wk >= 5).mean()), 3), "| account:", (r["trades"], r["win_rate"], r["cagr"], r["max_dd"]))
    # a quality bar on the quiet-day estimate: only the top-ups whose estimate clears the bar
    for bar_q in (0.5, 0.7):
        thr = float(np.quantile(s.loc[quiet.index, "pq_lr"], bar_q))
        ss = s[(s.pq_lr >= thr) | A.reindex(s.index).fillna(False)].sort_values("pq_lr", ascending=False)
        ss = pd.concat([s[A], ss[~((ss.score >= SC) & (ss.p >= PW))]])
        pk, wk = C.simulate_topups(ss, SC, PW, FL, TP, 5, EX)
        sent = pd.concat([ap, pk]); r = GR.placement_replay(sent, 7, 2.0, 14.0, 1.0, cl)
        print("   only top-ups in the best", int(100 * (1 - bar_q)), "% by the quiet-day logistic:", st(pk), "| weeks at 5:", round(float((wk >= 5).mean()), 3), "| account:", (r["trades"], r["win_rate"], r["cagr"], r["max_dd"]))
