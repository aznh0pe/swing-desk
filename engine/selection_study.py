"""The two weak spots the daily review kept flagging, studied on the desk's own live record.

Dec 2, 2026 (the owner: "Why aren't you looking into this now and finding ways to make it better? ... You should be
handling this and optimizing it"). For a week the review printed the same two lines: the first three top picks won
less than the setups ranked below them (65% of 20 against 93-96%), and limit orders filled 58% of the time against
79% in testing. This module answers why, from the records every daily review already exports:

  ranking  - each group (top picks #1-3, next in line, optional A+) overall, per day, and inside the same day, so a
             day mix (crowded washout days that all bounced, quiet days with only one or two picks) is not read as a
             ranking fault; by rank; by strategy; the features that separate winners from losers among A+ setups;
             and how other orders of the same day's A+ setups would have done.
  fills    - every limit order the owner placed: where the session's low went against the limit (traded through,
             touched, never reached, and by how much in ATR), the open against the limit, and what the grader saw;
             plus the fill rate of every A+ limit setup on the same days, placed or not, against the tested rate.

    python3 -m engine.selection_study --state <dir> --data <dir> --out <dir>

It writes <out>/selection_study.json (the report, aggregates and the per-order rows) and prints a summary. The
report holds tickers and dates, so it is saved to the dashboard database (runs/), never to the repository.
"""
from __future__ import annotations

import argparse
import json
import pathlib
from collections import defaultdict

import numpy as np
import pandas as pd

from . import calendar as cal
from . import calibrate as CB
from . import data as D
from . import indicators as I

FEATURE_KEYS = ("dist50", "dist20", "rsi2", "rs_pct", "vix_ratio", "atr_pct", "dollar_vol_ratio", "adx14", "ibs",
                "spy_ret5", "breadth50", "sector_trend", "spy_above_200", "dist200", "ret5", "ret20")


def _f(x):
    try:
        v = float(x)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _rate(rows):
    rs = [r for r in rows if r is not None]
    return {"n": len(rs), "win_rate": round(float(np.mean([r > 0 for r in rs])), 3) if rs else None,
            "avg_ret": round(float(np.mean(rs)), 4) if rs else None}


def _rows(alerts, ind):
    out = []
    for a in alerts:
        if a.get("type") != "entry" or a.get("grade_kind", "aplus") == "watch":
            continue
        s = CB.shadow_outcome(a, ind)
        ret = None
        if s.get("status") == "closed" and s.get("fill"):
            ret = float(s["exit"]) / float(s["fill"]) - 1
        feats = a.get("features") or {}
        out.append({
            "id": a.get("id"), "day": str(a.get("valid_for") or "")[:10], "ticker": a.get("ticker"),
            "strategy": a.get("strategy"), "grade": a.get("grade"), "tier": a.get("tier"),
            "group": CB.pick_group(a), "rank": a.get("rank") if not a.get("also_qualified") else None,
            "score": _f(a.get("score")), "win_pct": _f(a.get("win_pct")), "model_win_pct": _f(a.get("model_win_pct")),
            "sector": a.get("sector"), "condition": a.get("market_condition"),
            "at_close": a.get("entry_kind") == "close" or str(a.get("order", "")).lower().startswith("buy near the close"),
            "entry": _f(a.get("entry")), "status": a.get("status"), "trade_id": a.get("trade_id"),
            "withdrawn": bool(a.get("withdrawn")), "missed": bool(a.get("missed")),
            "shadow": s.get("status"), "fill": _f(s.get("fill")), "ret": ret, "reason": s.get("reason"),
            "feats": {k: _f(v) for k, v in feats.items() if _f(v) is not None},
        })
    return out


def ranking(rows):
    g = [r for r in rows if r["grade"] == "A+" or r["group"] != "optional"]
    rep = {"groups": {k: _rate([r["ret"] for r in g if r["group"] == k]) for k in ("first", "next", "optional")}}
    days = defaultdict(lambda: defaultdict(list))
    for r in g:
        if r["ret"] is not None:
            days[r["day"]][r["group"]].append(r["ret"])
    per_day = []
    for d in sorted(days):
        row = {"day": d}
        for k in ("first", "next", "optional"):
            rs = days[d].get(k) or []
            row[k] = f"{sum(x > 0 for x in rs)}/{len(rs)}" if rs else ""
        row["n"] = sum(len(v) for v in days[d].values())
        per_day.append(row)
    rep["per_day"] = per_day
    # inside the same day: days with a graded top pick and a graded setup ranked below it
    paired = {"days": 0, "first": [], "below": [], "first_better": 0, "below_better": 0, "level": 0}
    for d, gr in days.items():
        f, b = gr.get("first") or [], (gr.get("next") or []) + (gr.get("optional") or [])
        if not f or not b:
            continue
        paired["days"] += 1
        paired["first"] += f
        paired["below"] += b
        fa, ba = float(np.mean(f)), float(np.mean(b))
        paired["first_better" if fa > ba + 1e-9 else "below_better" if ba > fa + 1e-9 else "level"] += 1
    paired["first"], paired["below"] = _rate(paired["first"]), _rate(paired["below"])
    rep["same_day"] = paired
    # each day counts once (a crowded day of 100 setups is one result, not 100)
    dw = {}
    for k in ("first", "next", "optional"):
        vals = [float(np.mean([x > 0 for x in gr[k]])) for gr in days.values() if gr.get(k)]
        dw[k] = {"days": len(vals), "day_weighted_win": round(float(np.mean(vals)), 3) if vals else None}
    rep["day_weighted"] = dw
    # sparse days (few setups) against crowded days
    for name, test in (("sparse_days_<=8", lambda n: n <= 8), ("crowded_days_>8", lambda n: n > 8)):
        sel = {d for d, gr in days.items() if test(sum(len(v) for v in gr.values()))}
        rep[name] = {k: _rate([x for d in sel for x in (days[d].get(k) or [])]) for k in ("first", "next", "optional")}
        rep[name]["days"] = len(sel)
    by_rank = defaultdict(list)
    for r in g:
        if r["rank"] is not None and r["ret"] is not None:
            by_rank[int(r["rank"])].append(r["ret"])
    rep["by_rank"] = {str(k): _rate(v) for k, v in sorted(by_rank.items())}
    st = defaultdict(lambda: defaultdict(list))
    for r in g:
        if r["ret"] is not None:
            st[r["strategy"]]["first" if r["group"] == "first" else "below"].append(r["ret"])
    rep["by_strategy"] = {k: {"first": _rate(v.get("first", [])), "below": _rate(v.get("below", []))}
                          for k, v in sorted(st.items(), key=lambda kv: -len(kv[1].get("first", [])))}
    cond = defaultdict(lambda: defaultdict(list))
    for r in g:
        if r["ret"] is not None:
            cond[r["condition"] or "?"][r["group"]].append(r["ret"])
    rep["by_condition"] = {c: {k: _rate(v.get(k, [])) for k in ("first", "next", "optional")} for c, v in cond.items()}
    # what separates winners from losers among graded A+ setups (difference in standard deviations)
    ap = [r for r in g if r["ret"] is not None]
    contrasts = {}
    keys = set(k for r in ap for k in r["feats"]) | {"score", "win_pct", "model_win_pct"}
    for k in sorted(keys):
        vals = [((r["feats"].get(k) if k in r["feats"] else r.get(k)), r["ret"] > 0) for r in ap]
        vals = [(v, w) for v, w in vals if v is not None]
        if len(vals) < 20:
            continue
        x = np.array([v for v, _ in vals])
        y = np.array([w for _, w in vals])
        if y.all() or (~y).all() or x.std() == 0:
            continue
        contrasts[k] = {"n": len(vals), "win_mean": round(float(x[y].mean()), 4), "loss_mean": round(float(x[~y].mean()), 4),
                        "sd_gap": round(float((x[y].mean() - x[~y].mean()) / x.std()), 2)}
    rep["win_loss_contrast"] = dict(sorted(contrasts.items(), key=lambda kv: -abs(kv[1]["sd_gap"]))[:20])
    # other orders of the same day's A+ setups: the first three by each key, every day with 4+ graded A+ setups
    alt = {}
    keys2 = ["score", "win_pct", "model_win_pct"] + sorted(k for k in keys if k not in ("score", "win_pct", "model_win_pct"))
    for k in keys2:
        for sign in (1, -1):
            picked = []
            for d, _ in days.items():
                pool = [r for r in ap if r["day"] == d and r["grade"] == "A+"]
                if len(pool) < 4:
                    continue
                def val(r):
                    v = r["feats"].get(k) if k in r["feats"] else r.get(k)
                    return None if v is None else sign * v
                pool = [r for r in pool if val(r) is not None]
                if len(pool) < 4:
                    continue
                picked += [r["ret"] for r in sorted(pool, key=lambda r: -val(r))[:3]]
            if len(picked) >= 15:
                alt[f"{k} {'high' if sign > 0 else 'low'} first"] = _rate(picked)
    base = [r["ret"] for d in days for r in ap if r["day"] == d and r["grade"] == "A+"
            and len([q for q in ap if q["day"] == d and q["grade"] == "A+"]) >= 4]
    rep["same_days_all_aplus"] = _rate(base)
    rep["other_orders_top3"] = dict(sorted(alt.items(), key=lambda kv: -(kv[1]["win_rate"] or 0)))
    return rep


def fills(rows, ind, fill_rates: dict | None = None):
    fill_rates = fill_rates or {}
    L, O, H, C = (ind[k] for k in ("low", "open", "high", "close"))
    ATR = ind["atr10"]
    orders, every = [], []
    for r in rows:
        if r["at_close"] or r["entry"] is None or not r["day"]:
            continue
        tk, day = r["ticker"], pd.Timestamp(r["day"])
        if tk not in L.columns or day not in L.index:
            continue
        lo, op, hi, cl = (float(x.at[day, tk]) for x in (L, O, H, C))
        atr = float(ATR[tk].shift(1).at[day]) if np.isfinite(ATR[tk].shift(1).at[day]) else None
        lim = r["entry"]
        row = {"day": r["day"], "ticker": tk, "strategy": r["strategy"], "group": r["group"], "limit": lim,
               "open": round(op, 4), "low": round(lo, 4), "close": round(cl, 4),
               "low_vs_limit_pct": round(100 * (lo / lim - 1), 3),
               "low_vs_limit_atr": round((lo - lim) / atr, 3) if atr else None,
               "open_vs_limit_pct": round(100 * (op / lim - 1), 3),
               "reach": "through" if lo < lim else ("touch" if abs(lo - lim) <= 0.0005 * lim else "never"),
               "shadow": r["shadow"], "atr": round(atr, 4) if atr else None}
        every.append(row)
        placed = r["status"] in ("placed", "filled", "unfilled") or r["trade_id"]
        if placed:
            o = dict(row)
            o["owner"] = "filled" if (r["status"] == "filled" or r["trade_id"]) else r["status"]
            o["ret_if_filled"] = r["ret"]
            orders.append(o)
    rep = {"placed_limit_orders": len(orders)}
    by = defaultdict(int)
    for o in orders:
        by[f"{o['owner']} / price {o['reach']}"] += 1
    rep["placed_by_outcome"] = dict(by)
    rep["owner_fill_rate"] = round(sum(o["owner"] == "filled" for o in orders) / len(orders), 3) if orders else None
    rep["placed_traded_through_rate"] = round(sum(o["reach"] == "through" for o in orders) / len(orders), 3) if orders else None
    rep["every_aplus_limit_setup_traded_through"] = {
        "n": len(every), "rate": round(sum(e["reach"] == "through" for e in every) / len(every), 3) if every else None}
    grp = defaultdict(list)
    for e in every:
        grp[e["group"]].append(e["reach"] == "through")
    rep["traded_through_by_group"] = {k: {"n": len(v), "rate": round(float(np.mean(v)), 3)} for k, v in grp.items()}
    exp = [fill_rates[o["strategy"]] for o in orders if fill_rates.get(o["strategy"]) is not None]
    rep["tested_fill_rate_same_strategies"] = round(float(np.mean(exp)), 3) if exp else None
    never = [o for o in orders if o["reach"] == "never" and o["low_vs_limit_atr"] is not None]
    rep["never_reached_by_atr"] = sorted(round(o["low_vs_limit_atr"], 2) for o in never)
    rep["orders"] = sorted(orders, key=lambda o: (o["day"], o["ticker"]))
    # limit depth: if every A+ limit setup had been placed a little higher, how many more would have traded through,
    # and how did the extra ones do (graded from the real limit's outcome when it filled, else unknown)
    depth = {}
    for frac in (0.05, 0.1, 0.2, 0.3):
        ok = [e for e in every if e["atr"]]
        hit = sum(e["low"] < e["limit"] + frac * e["atr"] for e in ok)
        depth[f"limit +{frac} ATR"] = round(hit / len(ok), 3) if ok else None
    rep["traded_through_if_limit_higher"] = depth
    return rep


def backtest_check(all_tr: pd.DataFrame, split, score: float, pwin: float) -> dict:
    """The same two questions on the backtest, 2008-2021 and 2022-now apart, refreshed by every weekly recalibration
    (Dec 2, 2026: it was worked out by hand that evening). Among each day's A+ signals (one per ticker, best score):
    the first three by score against the rest, quiet days (one or two A+ signals) against the others, and how often
    limits fill, overall and on fear-spike selloff days. A live weak spot is acted on only when this agrees in both
    periods."""
    need = {"signal_date", "ticker", "score", "p", "filled", "ret"}
    if not need <= set(all_tr.columns):
        return {"error": f"missing columns: {sorted(need - set(all_tr.columns))}"}
    a = all_tr[(all_tr["score"] >= score) & (all_tr["p"] >= pwin)].copy()
    a = a.sort_values(["signal_date", "ticker", "score", "p"], ascending=[True, True, False, False]).drop_duplicates(["signal_date", "ticker"])
    a = a.sort_values(["signal_date", "score", "p"], ascending=[True, False, False])
    a["rank"] = a.groupby("signal_date").cumcount() + 1
    a["n_day"] = a.groupby("signal_date")["ticker"].transform("size")
    split = pd.Timestamp(split)

    def st(g):
        f = g[g["filled"] & g["ret"].notna()]
        return {"signals": int(len(g)), "days": int(g["signal_date"].nunique()),
                "fill": round(float(g["filled"].mean()), 3) if len(g) else None,
                "win": round(float((f["ret"] > 0).mean()), 3) if len(f) else None,
                "avg": round(float(f["ret"].mean()), 4) if len(f) else None}
    out = {"aplus_score": score, "aplus_pwin": pwin}
    for name, g in (("2008-2021", a[a["signal_date"] < split]), ("2022-now", a[a["signal_date"] >= split])):
        r = {"top3": st(g[g["rank"] <= 3]), "rest": st(g[g["rank"] > 3]),
             "quiet_days": st(g[g["n_day"] <= 2]), "other_days": st(g[g["n_day"] > 2])}
        c = g[g["n_day"] >= 9]
        r["crowded_top3"], r["crowded_rest"] = st(c[c["rank"] <= 3]), st(c[c["rank"] > 3])
        if {"vix_ratio", "spy_ret5"} <= set(g.columns):
            fs = g[(g["vix_ratio"] >= 1.15) & (g["spy_ret5"] <= -0.03)]
            r["fear_spike_selloff"] = st(fs)
        out[name] = r
    return out


def run(state_dir, data_dir, now=None) -> dict:
    now = now or cal.now_pt()
    state = CB.load_state(state_dir)
    w = D.load_daily(data_dir)
    w, _ = D.drop_unfinished_bars(w, cal.last_completed_session(now))
    ind = I.compute({k: v.iloc[-400:] for k, v in w.items()}, D.load_universe(data_dir))
    alerts = [v["doc"] for v in state["alerts"].values()]
    rows = _rows(alerts, ind)
    from .scan import load_params
    P = load_params(state, None)
    fr = {}
    bt = (state.get("strategy") or {}).get("backtest", {}).get("doc") or {}
    for name, rep in ((bt.get("strategies") or {}).items()):
        v = ((rep or {}).get("test_oos") or {}).get("fill_rate")
        v = v if v is not None else ((rep or {}).get("all") or {}).get("fill_rate")
        if v is not None:
            fr[name] = float(v)
    return {"at": now.isoformat(timespec="seconds"), "setups": len(rows),
            "graded": sum(r["ret"] is not None for r in rows),
            "ranking": ranking(rows), "fills": fills(rows, ind, fr),
            "params_version": (state.get("strategy") or {}).get("params", {}).get("version"),
            "feature_keys_seen": sorted(set(k for r in rows for k in r["feats"]))[:60]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rep = run(a.state, a.data)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "selection_study.json").write_text(json.dumps(rep, default=str))
    r, f = rep["ranking"], rep["fills"]
    print(json.dumps({"setups": rep["setups"], "graded": rep["graded"], "groups": r["groups"], "same_day": r["same_day"],
                      "day_weighted": r["day_weighted"], "sparse": r["sparse_days_<=8"], "crowded": r["crowded_days_>8"],
                      "fills": {k: v for k, v in f.items() if k != "orders"}}, default=str, indent=1))


if __name__ == "__main__":
    main()
