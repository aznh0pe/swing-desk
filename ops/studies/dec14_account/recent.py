import copy, json, sys, pathlib
import numpy as np, pandas as pd
sys.path.insert(0, '/home/claude/swing-desk')
from engine import data as D, indicators as I, strategies as S, calibrate as C, portfolio as PF, bigdoc as BD, backtest as B
from engine.research import graded_bars
DATA, STATE = sys.argv[1], sys.argv[2]
ind = I.compute(D.load_history(DATA), D.load_universe(DATA))
doc, _ = BD.load_params(PF.load_collection(STATE, "strategy"))
P = S.params_with_defaults((doc or {}).get("params") or doc)
st = PF.load_state(STATE); sett = st.get("settings") or {}
acct = {"max_open": int(sett.get("max_open_positions") or P["risk"]["max_open"]), "risk_pct": float(sett.get("risk_pct") or P["risk"]["risk_pct"]),
        "max_position_pct": float(sett.get("max_position_pct") or P["risk"].get("max_position_pct", 14))}
desk_min = int(sett.get("min_setups_week", 5)); split = pd.Timestamp("2022-01-01")
rep, t = C.live_replay(ind, P, split, desk_min, acct, return_trades=True)
t.to_pickle('/home/claude/work/replay_t.pkl')
G = P["grading"]; post = t[t["signal_date"] >= split]
s = C._one_per_ticker(post)
sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
ap = s[(s["score"] >= sc) & (s["p"] >= pw)].copy(); ap["grade"] = "A+"
floor, tpw, kind = graded_bars(G)
excl = set((G.get("topup_excluded") or {}).keys()) | set((G.get("topup_excluded_live") or {}).keys())
pk, wk = C.simulate_topups(s, sc, pw, floor, tpw, desk_min, sorted(excl)); pk = pk.copy(); pk["grade"] = "topup"
sent = pd.concat([ap, pk])
sent = sent.reset_index(drop=True)
sent["cond"] = S.condition_series(sent).to_numpy()
sent.to_pickle('/home/claude/work/replay_sent.pkl')
f = sent[sent["filled"] & sent["ret"].notna()]
def stt(g):
    if not len(g): return "n=0"
    w, l = g[g.ret > 0].ret, g[g.ret <= 0].ret
    return f"n={len(g):4d} win {100*(g.ret>0).mean():5.1f}% avg {100*g.ret.mean():+.2f}% PF {(w.sum()/-l.sum() if l.sum()<0 else float('nan')):.2f} avgL {100*(l.mean() if len(l) else 0):+.1f}% time-stop {100*(g.reason=='time').mean():4.1f}%"
print("ALL sent 2022-now:", stt(f))
for lab, a, b in (("Nov 5 - Dec 14 2026 (live period)", "2026-11-05", "2026-12-31"), ("Nov 5-30", "2026-11-05", "2026-11-30"), ("Dec 1-14", "2026-12-01", "2026-12-31"), ("Oct 2026", "2026-10-01", "2026-10-31")):
    g = f[(f.signal_date >= a) & (f.signal_date <= b)]
    print(lab, "|", stt(g))
    for gr, gg in g.groupby("grade"): print("    ", gr, stt(gg))
g = f[f.signal_date >= "2026-11-25"]
print("--- since Nov 25 by strategy")
for n, gg in sorted(g.groupby("strategy"), key=lambda x: -len(x[1])): print(f"   {n:40}", stt(gg))
print("--- since Nov 25 by condition at signal")
for n, gg in g.groupby("cond"): print(f"   {n:14}", stt(gg))
print("--- since Nov 25 by signal date")
for n, gg in g.groupby("signal_date"): print(f"   {str(n)[:10]} {gg.cond.iloc[0]:12}", stt(gg), "|", ",".join(sorted(set(gg.strategy)))[:90])
print("--- open (unfinished) sent setups since Nov 25:", int((sent[(sent.signal_date>='2026-11-25') & sent.filled & sent.ret.isna()]).shape[0]))
pf = B.portfolio(sent, 5000, int(acct["max_open"]), float(acct["risk_pct"]), float(acct["max_position_pct"]))
cur = pf.get("curve")
print({k: pf.get(k) for k in ("cagr", "max_dd", "win_rate", "trades", "final")}, type(cur))
if cur is not None:
    c = pd.Series(cur) if not isinstance(cur, (pd.Series, pd.DataFrame)) else cur
    if isinstance(c, pd.DataFrame): print(c.tail(3)); c = c.iloc[:, -1]
    dd = c / c.cummax() - 1
    print("max dd at", dd.idxmin(), round(dd.min(), 4), "peak before", c[:dd.idxmin()].idxmax(), "| last", c.index[-1], round(dd.iloc[-1], 4))
    print("worst 5 drawdown troughs by year:", dd.groupby(pd.to_datetime(c.index).year).min().round(3).to_dict())
