"""Top-up rule frontier (owner, Dec 3 2:45 PM: win rate first, then profit). Both periods, Nov 14 book.
For every top-up rule the chooser may pick: the top-ups' own record, the weeks at the 5-a-week minimum, and the
whole desk through the account (7 x 14%, 2% risk, one order per free slot)."""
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
cal = GR._calendar(t); EX = sorted((G.get("topup_excluded") or {}).keys())
out = {}
for name, part in parts.items():
    s = C._one_per_ticker(part); ap = s[(s.score >= SC) & (s.p >= PW)]
    cl = cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)]
    rows = []
    for floor in (40, 42, 44, 46, 48):
        for tpw in C._topup_pwins(PW):
            pk, wk = C.simulate_topups(s, SC, PW, floor, tpw, 5, EX)
            st = C._trade_stats(pk)
            if not st["trades"]:
                continue
            sent = pd.concat([ap, pk]); sst = C._trade_stats(sent)
            r = GR.placement_replay(sent, 7, 2.0, 14.0, 1.0, cl)
            rows.append({"floor": floor, "tpw": tpw, "n": st["trades"], "win": st["win_rate"], "avg": st["avg_ret"], "pf": st["profit_factor"],
                         "cover": round(float((wk >= 5).mean()), 3), "sent_win": sst["win_rate"], "sent_avg": sst["avg_ret"],
                         "acct_win": r["win_rate"], "cagr": r["cagr"], "dd": r["max_dd"], "trades": r["trades"]})
    out[name] = rows
    print("\n" + name, "A+ alone:", C._trade_stats(ap))
    r0 = GR.placement_replay(ap, 7, 2.0, 14.0, 1.0, cl); print("   A+ only through the account:", {k: r0[k] for k in ("trades", "win_rate", "cagr", "max_dd")})
    df = pd.DataFrame(rows); print(df.to_string(index=False))
json.dump(out, open("topup_frontier.json", "w"))
