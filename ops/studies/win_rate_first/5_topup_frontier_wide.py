"""Top-up frontier with the score floor ABOVE the A+ score bar (the chooser only looks at floors 40-48 today,
because its grid ends at the A+ score bar, 50). Both periods, Nov 14 book."""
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
res = {}
for name, part in parts.items():
    s = C._one_per_ticker(part); ap = s[(s.score >= SC) & (s.p >= PW)]
    cl = cal[(cal.index < split) if name == "2008-2021" else (cal.index >= split)]
    rows = []
    for floor in (42, 50, 55, 60, 65, 70, 75, 80, 85):
        for tpw in (0.50, 0.64, 0.66, 0.68, 0.70):
            pk, wk = C.simulate_topups(s, SC, PW, floor, tpw, 5, EX)
            st = C._trade_stats(pk)
            if not st["trades"]:
                continue
            sent = pd.concat([ap, pk]); sst = C._trade_stats(sent)
            r = GR.placement_replay(sent, 7, 2.0, 14.0, 1.0, cl)
            rows.append({"floor": floor, "tpw": tpw, "n": st["trades"], "win": st["win_rate"], "avg": st["avg_ret"], "pf": st["profit_factor"],
                         "cover": round(float((wk >= 5).mean()), 3), "wk_avg": round(float(wk.mean()), 2), "sent_win": sst["win_rate"],
                         "acct_win": r["win_rate"], "cagr": r["cagr"], "dd": r["max_dd"], "trades": r["trades"]})
    res[name] = rows
    print("\n" + name); print(pd.DataFrame(rows).to_string(index=False))
json.dump(res, open("topup_frontier_wide.json", "w"))
