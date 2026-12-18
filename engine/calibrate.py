"""Backtest grid search + daily learning loop.

    python -m engine.calibrate backtest --data <dir with history.parquet> --out <dir>
    python -m engine.calibrate learn    --data <data-dir> --state <state-dir> --out <dir>

`backtest` picks, per strategy, the variant with the highest in-sample win rate that still
clears profit-factor / expectancy floors, reports out-of-sample results honestly, fits the
win-probability model, calibrates the A+ cut-offs and writes params.json.

`learn` grades every past alert against what the market actually did (shadow results, so
the system learns even from setups you skipped), folds in your real fills, nudges each
strategy's win-probability toward its live record, flags drift, and writes a journal entry.
"""
from __future__ import annotations

import argparse
import copy
import gc
import datetime as dt
import json
import math
import pathlib
import time

import numpy as np
import pandas as pd

from . import backtest as B
from . import calendar as cal
from . import data as D
from . import indicators as I
from . import model as M
from . import rules as R
from . import strategies as S
from .portfolio import load_collection, load_state


def _save_params_doc(out, doc: dict, state_dir=None) -> str:
    """Write doc_params.json for a writer that saves only the main document (the promotion check, the tier check, the
    weekly recalibration, the top-up refit): the whole document while it fits, else a main document against the saved
    detail documents (bigdoc.params_to_save). Dec 6, 2026: a document that fits neither way is a run problem, never a
    refused or partial save. Returns "whole" or "head"."""
    from . import bigdoc as BD
    head, docs = BD.saved_params(load_collection(state_dir, "strategy")) if state_dir else (None, {})
    to_save, how = BD.params_to_save(doc, head, docs)
    if to_save is None:
        raise RuntimeError(how)
    (pathlib.Path(out) / "doc_params.json").write_text(json.dumps(to_save, default=str))
    return how

GRIDS = {
    "MR_STRETCH": {
        "entry": [{"rsi2_max": r, "k_atr": k} for r in (5, 10) for k in (0.0, 0.3, 0.6, 0.9)],
        "exit": [{"target": t, "stop_atr": s, "max_hold": h}
                 for t in ({"kind": "mean4", "min_atr": 0.3}, {"kind": "atr", "mult": 0.75},
                           {"kind": "atr", "mult": 1.25})
                 for s in (2.5, 3.5) for h in (5, 8)],
    },
    "LEADER_PULLBACK": {
        "entry": [{"rsi2_max": r, "k_atr": k, "rs_min": q} for r in (10, 20) for k in (0.0, 0.4, 0.8)
                  for q in (0.7, 0.85)],
        "exit": [{"target": t, "stop_atr": s, "max_hold": h}
                 for t in ({"kind": "max7c", "min_atr": 0.3}, {"kind": "atr", "mult": 1.0})
                 for s in (2.5, 3.5) for h in (6, 10)],
    },
    "ETF_IBS": {
        "entry": [{"ibs_max": i, "k_atr": k, "entry_kind": ek, "rsi2_max": 35}
                  for i in (0.1, 0.2) for ek, k in (("close", 0.0), ("limit_next", 0.0),
                                                    ("limit_next", 0.3), ("limit_next", 0.6))],
        "exit": [{"target": t, "stop_atr": s, "max_hold": h}
                 for t in ({"kind": "high_t", "min_atr": 0.25}, {"kind": "atr", "mult": 0.75})
                 for s in (2.0, 3.0) for h in (4, 7)],
    },
    "TREND_PULLBACK": {
        "entry": [{"k_atr": k, "rs_min": q} for k in (0.0, 0.3, 0.6) for q in (0.7, 0.85)],
        "exit": [{"target": t, "stop_atr": s, "max_hold": h}
                 for t in ({"kind": "hh20", "min_atr": 0.75}, {"kind": "atr", "mult": 1.0})
                 for s in (2.0, 3.0) for h in (7, 12)],
    },
    "BREAKOUT_RETEST": {
        "entry": [{"base_max": b, "vol_mult": v, "valid_days": d} for b in (0.10, 0.15)
                  for v in (1.5, 2.0) for d in (1, 3)],
        "exit": [{"target": {"kind": "atr", "mult": m}, "stop_atr": s, "max_hold": h}
                 for m in (1.0, 2.0) for s in (1.5, 2.5) for h in (7, 12)],
    },
    "GAP_HOLD": {
        "entry": [{"gap_min": g, "vol_mult": v, "rsi2_max": r, "k_atr": k} for g in (0.03, 0.05)
                  for v in (2.0, 3.0) for r in (20, 35) for k in (0.0, 0.4)],
        "exit": [{"target": {"kind": "atr", "mult": m}, "max_hold": h} for m in (1.0, 1.5, 2.5)
                 for h in (6, 10)],
    },
    "FAIR_VALUE": {
        "entry": [{"z": z, "k_atr": k, "rsi2_max": r} for z in (1.5, 2.0, 2.5) for k in (0.0, 0.4)
                  for r in (15, 30)],
        "exit": [{"target": t, "stop_atr": s, "max_hold": h}
                 for t in ({"kind": "vwap20", "min_atr": 0.3}, {"kind": "mean4", "min_atr": 0.3})
                 for s in (2.5, 3.5) for h in (5, 8)],
    },
}

FLOORS = {"min_trades": 120, "min_pf": 1.35, "min_avg": 0.0035, "min_fill": 0.45}


def objective(s: dict) -> float:
    """Grid-search objective on 2008-2021 trades: win rate first, expectancy second, with floors.
    A limit that sits so deep that most orders never fill looks great per filled trade but produces
    few setups and misses the bounces that start without a dip, so fill rate has a floor too."""
    if not s or s.get("trades", 0) < FLOORS["min_trades"]:
        return -1.0
    pf = s.get("profit_factor") or 0
    pen = 0.0
    fr = s.get("fill_rate")
    if fr is not None and fr < FLOORS["min_fill"]:
        pen += 0.25 + (FLOORS["min_fill"] - fr)
    if pf < FLOORS["min_pf"]:
        pen += 0.25 + (FLOORS["min_pf"] - pf)
    if s["avg_ret"] < FLOORS["min_avg"]:
        pen += 0.25 + 20 * (FLOORS["min_avg"] - s["avg_ret"])
    return s["win_rate"] + 2.0 * s["avg_ret"] - pen


def _variant(P, name, v):
    P2 = copy.deepcopy(P)
    P2["strategies"][name].update(copy.deepcopy(v))
    return P2


def search_strategy(name, ind, P, split, log):
    g = GRIDS[name]
    best_entry, best_obj, tried = None, -9, []
    base_exit = {}
    for ev in g["entry"]:
        P2 = _variant(P, name, ev)
        plan = S.build(name, ind, P2)
        tr = B.simulate(plan, ind, P2, include_unfilled=True)
        if tr.empty:
            continue
        st = B.stats(tr[tr["signal_date"] < split])
        o = objective(st)
        tried.append({"variant": ev, "train": st, "obj": round(o, 4)})
        if o > best_obj:
            best_obj, best_entry = o, ev
    if best_entry is None:
        return None
    best_v, best_obj2, best_tr = dict(best_entry), -9, None
    for xv in g["exit"]:
        v = {**best_entry, **xv}
        P2 = _variant(P, name, v)
        plan = S.build(name, ind, P2)
        tr = B.simulate(plan, ind, P2, include_unfilled=True)
        if tr.empty:
            continue
        st = B.stats(tr[tr["signal_date"] < split])
        o = objective(st)
        tried.append({"variant": v, "train": st, "obj": round(o, 4)})
        if o > best_obj2:
            best_obj2, best_v, best_tr = o, v, tr
    # stage 3: market-regime gate
    for reg in ("spy200", "spy200_breadth", "vixcalm"):
        v = {**best_v, "regime": reg}
        P2 = _variant(P, name, v)
        plan = S.build(name, ind, P2)
        tr = B.simulate(plan, ind, P2, include_unfilled=True)
        if tr.empty:
            continue
        st = B.stats(tr[tr["signal_date"] < split])
        o = objective(st)
        tried.append({"variant": v, "train": st, "obj": round(o, 4)})
        if o > best_obj2 + 0.005:  # gate must earn its keep
            best_obj2, best_v, best_tr = o, v, tr
    log(f"  {name}: best train objective {best_obj2:.3f} with {best_v}")
    return {"variant": best_v, "trades": best_tr, "objective": best_obj2, "tried": tried}


def _isotonic(rows: list[dict]) -> list[dict]:
    """Pool adjacent bands until the win rate never falls as the score rises."""
    blocks = [{"lo": r["lo"], "hi": r["hi"], "w": r["win"] * r["n"], "a": r["avg"] * r["n"], "n": r["n"], "rows": [r]} for r in rows]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i]["w"] / blocks[i]["n"] > blocks[i + 1]["w"] / blocks[i + 1]["n"]:
            a, b = blocks[i], blocks.pop(i + 1)
            a.update(hi=b["hi"], w=a["w"] + b["w"], a=a["a"] + b["a"], n=a["n"] + b["n"], rows=a["rows"] + b["rows"])
            i = max(0, i - 1)
        else:
            i += 1
    out = []
    for bl in blocks:
        for r in bl["rows"]:
            out.append({**r, "win": round(bl["w"] / bl["n"], 4), "avg": round(bl["a"] / bl["n"], 5), "n_band": bl["n"]})
    return out


CAL_END = "2024-01-01"  # the post-split window is reported in two halves (2022-23 and 2024-now) so regime shifts show


def _aplus_window(tr_all: pd.DataFrame, sc: int, pw: float, min_week: int) -> dict:
    """A+ results inside one window of signals: filled-trade win rate, average trade, setups per week."""
    if tr_all.empty:
        return {"trades": 0}
    filled = tr_all[tr_all["ret"].notna() & tr_all["filled"]]
    sel = filled[(filled["score"] >= sc) & (filled["p"] >= pw)]
    s_all = tr_all[(tr_all["score"] >= sc) & (tr_all["p"] >= pw)].drop_duplicates(["signal_date", "ticker"])
    weeks_idx = pd.date_range(tr_all["signal_date"].min(), tr_all["signal_date"].max(), freq="W")
    weeks = max(1.0, len(weeks_idx))
    wk = s_all.groupby(pd.Grouper(key="signal_date", freq="W")).size().reindex(weeks_idx, fill_value=0)
    return {"trades": int(len(sel)), "win_rate": round(float((sel["ret"] > 0).mean()), 4) if len(sel) else None,
            "avg_ret": round(float(sel["ret"].mean()), 5) if len(sel) else None,
            "signals_per_week": round(float(len(s_all) / weeks), 1),
            "weeks_with_min_setups": round(float((wk >= min_week).mean()), 3),
            "window": [str(tr_all["signal_date"].min().date()), str(tr_all["signal_date"].max().date())]}


def _select_cutoffs(sig: pd.DataFrame, min_week: int, prefer_win: bool = False, return_near: bool = False):
    """The (score, win-odds) bar with the highest filled-trade win rate whose average trade is at least
    +0.6% and that still produces enough setups a week across the universe; None if nothing clears it.
    With return_near, returns (pick, near-best bars) so the growth check can choose among them."""
    t = sig[sig["ret"].notna() & sig["filled"]]
    if t.empty:
        return None
    weeks_idx = pd.date_range(sig["signal_date"].min(), sig["signal_date"].max(), freq="W")
    weeks = max(1.0, len(weeks_idx))
    cands = []
    for sc in range(40, 94, 2):
        for pw in (0.62, 0.64, 0.66, 0.68, 0.70, 0.72, 0.74, 0.76):
            sel = t[(t["score"] >= sc) & (t["p"] >= pw)]
            if len(sel) < 150:
                continue
            avg = sel["ret"].mean()
            s_all = sig[(sig["score"] >= sc) & (sig["p"] >= pw)].drop_duplicates(["signal_date", "ticker"])
            per_week = len(s_all) / weeks
            if avg < 0.006 or per_week < min_week * 1.6:
                continue
            wr = (sel["ret"] > 0).mean()
            wk = s_all.groupby(pd.Grouper(key="signal_date", freq="W")).size().reindex(weeks_idx, fill_value=0)
            cands.append((float(wr), float(avg), sc, pw, per_week, len(sel), float((wk >= min_week).mean())))
    if not cands:
        return (None, []) if return_near else None
    top_wr = max(c[0] for c in cands)
    top_avg = max(c[1] for c in cands if c[0] >= top_wr - 0.012)
    # adjacent score bands are statistically indistinguishable, so among cut-offs within 1.2 points
    # of the best win rate (and 85% of its average trade) take the one that covers the most weeks
    near = [c for c in cands if c[0] >= top_wr - 0.012 and c[1] >= 0.85 * top_avg] or cands
    if prefer_win:  # A+ is on watch (its live record trails the test): take the strictest of the near-best bars
        pick = max(near, key=lambda c: (c[0], c[2], c[3]))
    else:
        pick = max(near, key=lambda c: (c[6], c[0]))
    return (pick, near) if return_near else pick


def _bar_rows(post: pd.DataFrame, cands: list, topup_min_week: int, r: dict) -> list:
    """One row per A+ bar: the whole desk replayed with it (every A+ setup plus that bar's own weekly top-ups)."""
    s = _one_per_ticker(post)
    table = []
    for c in cands:
        sc, pw = c[2], c[3]
        tu = calibrate_topups(post, sc, pw, topup_min_week, None)
        ap = s[(s["score"] >= sc) & (s["p"] >= pw)]
        if tu.get("topup_ok"):
            pk, wk = simulate_topups(s, sc, pw, float(tu["topup_floor"]), float(tu["topup_pwin"]), topup_min_week,
                                     list((tu.get("topup_excluded") or {}).keys()))
        else:   # no top-up rule cleared its floors: the weekly count is the A+ setups alone
            pk, wk = simulate_topups(s, sc, pw, float("inf"), 1.0, topup_min_week)
        sent = pd.concat([ap, pk])
        pf = B.portfolio(sent, 5000, int(r["max_open"]), float(r["risk_pct"]), float(r["max_position_pct"]))
        pf.pop("curve", None)
        st_ = _trade_stats(sent)
        table.append({"aplus_score": sc, "aplus_pwin": pw, "aplus_win": round(c[0], 4), "aplus_trades": int(c[5]),
                      "topup_rule": f"{tu.get('topup_floor')}/{tu.get('topup_pwin')}" if tu.get("topup_ok") else "off",
                      "topup_win": tu.get("oos_topup_win_rate"),
                      "weeks_at_min": tu.get("oos_weeks_at_min") if tu.get("topup_ok") else (round(float((wk >= topup_min_week).mean()), 3) if len(wk) else 0.0),
                      "sent_win": st_.get("win_rate"), "sent_trades": st_.get("trades"),
                      "account_cagr": pf.get("cagr"), "account_max_dd": pf.get("max_dd"), "account_win": pf.get("win_rate"),
                      "account_trades": pf.get("trades"), "_c": c})
    return table


# Nov 14, 2026, tested and NOT shipped: choosing the A+ bar on the whole desk (weekly coverage first, then win rate,
# then growth, over the whole win-rate/volume frontier). With the live model it picked a wider bar (A+ 77.0% of 5,633
# against 78.1% of 2,495) and the recalibrated desk lost the live-versus-recalibrated check on A+ win rate, the
# 2024-now win rate and drawdown. The rule below, which produced the live setup, stays. Its known limit: it anchors
# on the single highest A+ win rate, so a model that ranked setups much better would push it to the fewest setups
# allowed; the live-versus-recalibrated check catches that (weekly coverage), and every bar replayed is logged.
GROWTH_MAX_CANDS = 8      # near-best A+ bars tried in the account simulation
GROWTH_DD_SLACK = 0.02    # a bar may not deepen the simulated worst drawdown by more than 2 points


def _growth_pick(post: pd.DataFrame, near: list, base, topup_min_week: int, risk: dict | None):
    """Among the near-best A+ bars (all within 1.2 points of the best A+ win rate), the one that grows a
    simulated $5,000 account most once each bar's own weekly top-ups are added: the desk's real sizing (risk
    per trade, open-position limit, position cap) on exactly the setups it would have sent on 2022-now
    signals. Win rate stays first (only near-best bars compete); growth decides among them, and a bar may
    not deepen the worst drawdown by more than 2 points. Returns (pick, table) or (None, table)."""
    need = {"fill", "stop", "exit_date", "ticker", "strategy"}
    if not need <= set(post.columns) or not near:
        return None, []
    r = {"max_open": 5, "risk_pct": 2.0, "max_position_pct": 25.0, **(risk or {})}
    uniq = {}
    for c in sorted(near, key=lambda c: (-c[6], c[2], c[3])):  # same A+ set = same bar; keep the widest-covering
        uniq.setdefault((c[5], round(c[0], 4)), c)
    cands = sorted(uniq.values(), key=lambda c: (c[2], c[3]))
    if len(cands) > GROWTH_MAX_CANDS:
        step = (len(cands) - 1) / (GROWTH_MAX_CANDS - 1)
        cands = [cands[round(i * step)] for i in range(GROWTH_MAX_CANDS)]
    if base is not None and base not in cands:
        cands.append(base)
    table = _bar_rows(post, cands, topup_min_week, r)
    ok = [x for x in table if x["account_cagr"] is not None]
    if not ok:
        return None, []
    base_dd = next((x["account_max_dd"] for x in ok if x["_c"] == base), None)
    allowed = [x for x in ok if base_dd is None or (x["account_max_dd"] or 0) >= base_dd - GROWTH_DD_SLACK] or ok
    best = max(allowed, key=lambda x: (x["account_cagr"], x["aplus_win"]))
    return best["_c"], [{k: v for k, v in x.items() if k != "_c"} | {"chosen": x is best} for x in table]


# ----------------------------------------------------------------------------- weekly top-ups
TOPUP_MIN_TRADES = 150   # filled top-ups 2022-now before a top-up rule can be chosen
TOPUP_MIN_TRADES_FEW = 60   # ...or this many when the A+ setups alone already fill most weeks (see calibrate_topups)
TOPUP_FEW_COVER = 0.60      # "most weeks": the A+ setups alone reach the weekly minimum in this share of weeks
RESEARCH_GATE = {"win_slack": 0.005, "avg_slack": 0.0005, "per_week": 0.8, "win_gain_fewer": 0.02,
                 # win rate comes first: a slightly smaller average trade is accepted when the win rate rises and the
                 # A+ set as a whole earns more on unseen data (more winning setups), never below the A+ floor
                 "win_gain": 0.005, "avg_keep": 0.85, "avg_floor": 0.006, "profit_gain": 1.10}


def _desk_row(G: dict | None):
    """The desk replay of the chosen A+ bar (see _bar_rows), or None when the bar was not chosen in the account replay."""
    row = next((x for x in ((G or {}).get("aplus_bar_growth") or []) if x.get("chosen")), None)
    return row if row and row.get("sent_win") is not None and row.get("account_cagr") is not None else None


def research_gate_ok(G, G0, rules=None):
    """Do the research strategies make the A+ set better on unseen data? G = graded with them, G0 = without.
    Win rate must hold and the weekly count must not thin out; the average trade must hold too, unless the win
    rate rises by half a point or more, the average keeps 85% of its size (and the +0.6% A+ floor) and the set's
    total return (trades x average) rises by 10% or more."""
    r = rules or RESEARCH_GATE
    f = lambda d, k: float((d or {}).get(k) or 0)
    # Nov 14, 2026: when both sides carry the desk replay of their chosen bar (see _bar_rows), compare the desks, the
    # way the final live-versus-recalibrated check does. The two A+ bars are chosen separately and can sit far apart,
    # so counting setups or total return of the A+ sets alone compares different things: that day a set winning
    # 85.5% (+3.41% a trade) was dropped against one winning 73.7% (+1.21%) for sending fewer setups.
    d1, d0 = _desk_row(G), _desk_row(G0)
    if d1 and d0:
        # win rates and the weekly minimum only. Growth and drawdown are judged once, against the live desk, in the
        # final check: a desk that barely trades has a shallow drawdown, and holding the fuller desk to it threw out a
        # set that reached the weekly minimum in 94% of weeks against 28% (drawdown -14.4% against -10.5%).
        return bool(d1["aplus_win"] >= d0["aplus_win"] - r["win_slack"] and d1["sent_win"] >= d0["sent_win"] - r["win_slack"]
                    and (d1["weeks_at_min"] or 0) >= (d0["weeks_at_min"] or 0) - ADOPT["slack_weeks"])
    w1, w0 = f(G, "oos_aplus_win_rate"), f(G0, "oos_aplus_win_rate")
    a1, a0 = f(G, "oos_aplus_avg_ret"), f(G0, "oos_aplus_avg_ret")
    n1, n0 = f(G, "oos_aplus_trades"), f(G0, "oos_aplus_trades")
    if w1 < w0 - r["win_slack"]:
        return False
    # fewer A+ setups a week is not a veto by itself: a set that wins clearly more often (2+ points) and earns at
    # least as much in total stays in, and the weekly minimum is then judged where it belongs, on the whole desk
    # (Nov 14, 2026: a set at 85.5% and +3.41% a trade was thrown out against 73.7% and +1.21% for being smaller)
    if f(G, "oos_aplus_signals_per_week") < r["per_week"] * f(G0, "oos_aplus_signals_per_week") \
            and not (w1 >= w0 + r.get("win_gain_fewer", 0.02) and n1 * a1 >= n0 * a0):
        return False
    if a1 >= a0 - r["avg_slack"]:
        return True
    return bool(w1 >= w0 + r["win_gain"] and a1 >= r["avg_keep"] * a0 and a1 >= r["avg_floor"]
                and n1 * a1 >= r["profit_gain"] * n0 * a0)


TOPUP_WIN_FLOOR = 0.68   # a top-up rule must have won at least this often on 2022-now data...
TOPUP_WIN_BAND = 0.08    # ...and within this of the best rule's win rate, to be chosen for its weekly coverage
TOPUP_WIN_TIE = 0.005    # among rules that keep the week on pace, win rates this close are a tie (see _choose_topup_rule)
TOPUP_MIN_AVG = 0.004    # their average trade must clear +0.4%
TOPUP_MIN_PF = 1.25      # and their profit factor 1.25
# Nov 14, 2026: a model that ranks setups better moves the best of them up into A+, and what is left for top-ups
# earns less (profit factor 1.2 at the same 69% wins). The 1.25 floor then switched top-ups off, the week was on
# pace 53% of the time instead of 95%, and a desk that won more often on everything it sent was thrown out. The
# strict floors still come first; only when no strict rule keeps 90% of weeks on pace may a rule pass the softer
# floors below, and the top-ups must still win 68%+ and make money. The whole desk is then judged in the replay.
TOPUP_COVER_TARGET = 0.90
TOPUP_SOFT_AVG = 0.003
TOPUP_SOFT_PF = 1.10
TOPUP_STRAT_MIN = 30     # top-ups of one strategy before its own result counts
TOPUP_STRAT_PRIOR = 20


def _one_per_ticker(sig: pd.DataFrame) -> pd.DataFrame:
    """One setup per ticker and day, the best-scored, as the scanner sends them."""
    return sig.sort_values(["score", "p"], ascending=False).drop_duplicates(["signal_date", "ticker"])


def simulate_topups(s: pd.DataFrame, sc: float, pw: float, floor: float, tpw: float, min_week: int,
                    excluded=(), per_day: int = 1) -> tuple[pd.DataFrame, pd.Series]:
    """Replays the scanner's weekly top-up rule day by day. Every A+ setup counts first; when the week is
    behind its pace (one more setup each weekday, up to min_week), the best-scored setups below the A+ bar
    with score >= floor and model win >= tpw are added (strategies in `excluded` never top up).
    s: one row per signal day and ticker (see _one_per_ticker). Returns (top-ups sent, setups per week).
    Works on row positions (Nov 14, 2026): the pandas version took 0.7 s a call and the bar choice calls it
    hundreds of times; this one gives the same picks in the same order.
    per_day: the pace, setups a weekday (the live rule is 1; the weekly growth check replays 2 and 3 as evidence)."""
    if not len(s):
        return s.iloc[0:0], pd.Series(dtype=float)
    score, p = s["score"].to_numpy(dtype=float), s["p"].to_numpy(dtype=float)
    ap = (score >= sc) & (p >= pw)
    days, inv = np.unique(s["signal_date"].to_numpy(dtype="datetime64[ns]"), return_inverse=True)
    n_ap = np.bincount(inv, weights=ap.astype(float), minlength=len(days)).astype(int)
    band = ~ap & (score >= floor) & (p >= tpw)
    if len(excluded):
        band &= ~s["strategy"].isin(list(excluded)).to_numpy()
    if "entry_close" in s.columns:  # buy-at-the-close setups come from the pre-close scan, which never tops up
        band &= ~s["entry_close"].fillna(False).astype(bool).to_numpy()
    bpos = np.flatnonzero(band)
    binv = inv[bpos]
    order = np.argsort(binv, kind="stable")          # by day, keeping the best-scored-first order of s inside a day
    bpos, binv = bpos[order], binv[order]
    idx = np.arange(len(days))
    starts, ends = np.searchsorted(binv, idx, "left"), np.searchsorted(binv, idx, "right")
    dts = pd.DatetimeIndex(days)
    wd = dts.weekday.to_numpy()
    wks = (dts - pd.to_timedelta(wd, unit="D"))
    picks, weeks, so_far, cur = [], {}, 0, None
    for i in range(len(days)):
        wk = wks[i]
        if wk != cur:
            cur, so_far = wk, 0
        na = int(n_ap[i])
        need = max(0, min(min_week, int(wd[i]) + 1) * int(per_day) - so_far - na)
        k = min(need, int(ends[i] - starts[i])) if need else 0
        if k:
            picks.append(bpos[starts[i]:starts[i] + k])
        so_far += na + k
        weeks[wk] = so_far
    pk = s.iloc[np.concatenate(picks)] if picks else s.iloc[0:0]
    return pk, pd.Series(weeks, dtype=float)


def mark_entry(t: pd.DataFrame, P: dict) -> pd.DataFrame:
    """Flags setups bought at the close (sent by the pre-close scan, so never a weekly top-up)."""
    if t.empty or "strategy" not in t:
        return t
    close = {n for n, sp in (P.get("strategies") or {}).items() if (sp or {}).get("entry_kind") == "close"}
    return t.assign(entry_close=t["strategy"].isin(close).values)


def _trade_stats(df: pd.DataFrame) -> dict:
    f = df[df["filled"] & df["ret"].notna()]
    if not len(f):
        return {"trades": 0, "win_rate": None, "avg_ret": None, "profit_factor": None}
    w = f["ret"] > 0
    gl = -f.loc[~w, "ret"].sum()
    return {"trades": int(len(f)), "win_rate": round(float(w.mean()), 4), "avg_ret": round(float(f["ret"].mean()), 5),
            "profit_factor": round(float(f.loc[w, "ret"].sum() / gl), 2) if gl > 0 else None,
            "days": int(f["signal_date"].nunique()) if "signal_date" in f.columns else None}


def _topup_pwins(pw: float) -> list:
    """Model-win bars a top-up rule may use. Nov 14, 2026: the grid used to hang off the A+ bar (A+ win bar
    minus 0 to 8 points), so a recalibration that chose a high A+ win bar (72%) could only look at top-ups with
    a 64%+ model win, found almost none, switched top-ups off and lost the adoption check on weekly coverage
    two Saturdays running. The top-up bar is its own decision: an absolute grid from 50% up, never above the
    A+ bar."""
    grid = {0.50, 0.54, 0.58, 0.62} | {round(max(0.5, pw - d), 2) for d in (0.08, 0.04, 0.0)}   # few enough to stay fast
    return sorted(x for x in grid if x <= round(pw, 2) + 1e-9)


def _choose_topup_rule(s: pd.DataFrame, sc: float, pw: float, min_week: int, min_trades: int | None = None):
    """The top-up bar, among rules whose replayed top-ups clear the trade-count, average-trade and profit-factor
    floors, win at least TOPUP_WIN_FLOOR and stay within TOPUP_WIN_BAND of the best rule's win rate: win rate first.
    Of the rules that keep TOPUP_COVER_TARGET of weeks at the minimum, the one that wins most often (ties within
    TOPUP_WIN_TIE go to the coverage, then the average trade); when none keeps the pace, the one that keeps the
    most weeks. When no strict rule keeps the pace, rules that clear the softer floors (see TOPUP_SOFT_PF) compete
    too. None if no rule clears either set of floors.
    Returns (win rate, weekly coverage, floor, win bar, stats, top-ups, weeks, soft)."""
    min_trades = TOPUP_MIN_TRADES if min_trades is None else min_trades     # read when called (tests can set it)
    rules = []
    for floor in range(max(40, int(sc) - 30), int(sc), 2):
        for tpw in _topup_pwins(pw):
            pk, wk = simulate_topups(s, sc, pw, floor, tpw, min_week)
            st = _trade_stats(pk)
            if st["trades"] < min_trades:
                continue
            rules.append((st["win_rate"], float((wk >= min_week).mean()) if len(wk) else 0.0, floor, tpw, st, pk, wk))
    if not rules:
        return None

    def pick(avg_floor, pf_floor):
        cands = [c for c in rules if c[4]["avg_ret"] >= avg_floor and (c[4]["profit_factor"] or 0) >= pf_floor]
        if not cands:
            return None
        # Top-ups exist to keep the week on pace, and the pace picks the best-scored setup first, so a lower floor only
        # adds setups in weeks the higher floor leaves short. Nov 14, 2026: choosing the highest win rate (within 1.5
        # points) picked a 76%-win rule that reached five setups in 39% of weeks over a 69%-win rule that reached 88%,
        # and the recalibrated setup lost the live-versus-recalibrated check on coverage alone while beating the live
        # one on win rates, growth and drawdown. Now: the rule that keeps the most weeks at the minimum among rules that
        # win at least TOPUP_WIN_FLOOR and stay within TOPUP_WIN_BAND of the best; the higher win rate breaks ties.
        top = max(c[0] for c in cands)
        near = [c for c in cands if c[0] >= max(TOPUP_WIN_FLOOR, top - TOPUP_WIN_BAND)] or [c for c in cands if c[0] >= top - 0.015]
        # Dec 3, 2026 (the owner: "the A+ and A top-up swing strategies should optimize in driving high win rates along
        # with high profits, but the win rate being the higher priority"): the coverage is a target, not the goal. Once a
        # rule keeps TOPUP_COVER_TARGET of weeks at the minimum, more coverage is not worth a lower win rate: among the
        # rules that keep the pace, the one that wins most often is chosen, and only win rates within TOPUP_WIN_TIE of
        # it (about 500 top-ups cannot tell half a point apart) are settled by the coverage, then the average trade.
        # Until that day a rule winning 8 points less could be chosen for one more point of coverage. When no rule
        # keeps the pace, the Nov 14 rule above still decides. On the Nov 14 book both rules choose the same top-ups:
        # no rule there wins more often in both periods (ops/studies/win_rate_first).
        paced = [c for c in near if c[1] >= TOPUP_COVER_TARGET]
        if paced:
            best = max(c[0] for c in paced)
            return max((c for c in paced if c[0] >= best - TOPUP_WIN_TIE), key=lambda c: (round(c[1], 2), c[4]["avg_ret"], c[0]))
        return max(near, key=lambda c: (round(c[1], 2), c[0]))

    strict = pick(TOPUP_MIN_AVG, TOPUP_MIN_PF)
    if strict is not None and strict[1] >= TOPUP_COVER_TARGET:
        return (*strict, False)
    soft = pick(TOPUP_SOFT_AVG, TOPUP_SOFT_PF)
    if soft is not None and soft[0] >= TOPUP_WIN_FLOOR and (strict is None or soft[1] >= strict[1] + 0.05):
        return (*soft, True)
    return (*strict, False) if strict is not None else None


def _topup_exclusions(pk: pd.DataFrame, wr: float) -> dict:
    out = {}
    for name, g in pk.groupby("strategy"):
        st = _trade_stats(g)
        n = st["trades"]
        if n < TOPUP_STRAT_MIN:
            continue
        shr = (st["win_rate"] * n + wr * TOPUP_STRAT_PRIOR) / (n + TOPUP_STRAT_PRIOR)
        if shr < wr - 0.04 or (st["profit_factor"] or 0) < 1.0:
            out[name] = (f"its top-ups won {100 * st['win_rate']:.0f}% of {n} on 2022-now data (profit factor "
                         f"{st['profit_factor']}) vs {100 * wr:.0f}% for all top-ups; it can still send A+ setups")
    return out


def calibrate_topups(post: pd.DataFrame, sc: float, pw: float, min_week: int = 5, cal_end=CAL_END) -> dict:
    """The weekly top-ups, tested and tuned on their own: replays the exact weekly rule on 2022-now signals,
    picks the top-up bar, drops strategies whose own top-ups trail, and reports the result by year, by
    strategy and on the two halves of the window (bar chosen on the first half, measured on the second)."""
    if post.empty:
        return {"topup_ok": False, "topup_min_week": min_week, "topup_note": "No signals to test top-ups on."}
    s = _one_per_ticker(post if "strategy" in post else post.assign(strategy="?"))
    best = _choose_topup_rule(s, sc, pw, min_week)
    _, wk_ap = simulate_topups(s, sc, pw, 999, 9.0, min_week)
    ap_cover = round(float((wk_ap >= min_week).mean()), 3) if len(wk_ap) else None
    few = False
    if best is None and ap_cover is not None and ap_cover >= TOPUP_FEW_COVER:
        # Dec 5, 2026: with the research strategies the refit's A+ setups alone reached the weekly minimum in 69.5% of
        # weeks, so no rule sent the 150 top-ups the floor asks for and top-ups went off; the research gate then
        # weighed that desk (A+ setups only) against one with top-ups, and dropped all 24 research strategies although
        # they lifted the A+ win rate 1.5 points and the average trade by half. A rule that is seldom needed is judged
        # on 60 top-ups (the floor of a half-window choice); its win, average-trade and profit-factor floors stay.
        best = _choose_topup_rule(s, sc, pw, min_week, min_trades=TOPUP_MIN_TRADES_FEW)
        few = best is not None
    if best is None:
        return {"topup_ok": False, "topup_min_week": min_week, "oos_weeks_at_min_aplus_only": ap_cover,
                "topup_floor": int(sc) - 8, "topup_pwin": round(pw - 0.03, 2), "topup_excluded": {},
                "topup_note": (f"No top-up rule cleared the floors on 2022-now data (at least {TOPUP_MIN_TRADES} trades, "
                               f"average above +{100 * TOPUP_MIN_AVG:.1f}%, profit factor {TOPUP_MIN_PF}), so top-ups are off "
                               "until a recalibration finds one.")}
    wr, cover, floor, tpw, st, pk, wk, soft = best
    # strategies whose own top-ups trail send none; removing one changes the picks, so check again (3 rounds at most)
    excl, cover0 = {}, cover
    for _ in range(3):
        more = {n: why for n, why in _topup_exclusions(pk, st["win_rate"]).items() if n not in excl}
        if not more:
            break
        trial = {**excl, **more}
        pk2, wk2 = simulate_topups(s, sc, pw, floor, tpw, min_week, excluded=list(trial))
        st2 = _trade_stats(pk2)
        c2 = float((wk2 >= min_week).mean()) if len(wk2) else 0.0
        # win rate comes first: a strategy whose top-ups lose money (profit factor under 1) goes even if a few
        # weeks then fall short of the pace; a merely trailing one goes only while the weekly coverage holds
        losing = all((_trade_stats(pk[pk["strategy"] == n]).get("profit_factor") or 0) < 1.0 for n in more)
        if st2["trades"] < (TOPUP_MIN_TRADES_FEW if few else TOPUP_MIN_TRADES) or st2["win_rate"] < st["win_rate"] \
                or (c2 < cover0 - 0.05 and not losing):
            break
        excl, pk, wk, st, cover = trial, pk2, wk2, st2, c2
    weeks = max(1, len(wk))
    by_year = [{"year": int(y), **_trade_stats(g)} for y, g in pk.groupby(pk["signal_date"].dt.year)]
    by_strategy = {n: _trade_stats(g) for n, g in pk.groupby("strategy")}
    out = {"topup_ok": True, "topup_floor": int(floor), "topup_pwin": float(tpw), "topup_excluded": excl,
           "topup_min_week": min_week, "oos_topup_win_rate": st["win_rate"], "oos_topup_avg_ret": st["avg_ret"],
           "oos_topup_pf": st["profit_factor"], "oos_topup_trades": st["trades"],
           "oos_topup_sent_per_week": round(len(pk) / weeks, 2), "oos_weeks_at_min": round(cover, 3),
           "oos_weeks_at_min_aplus_only": ap_cover, "topup_by_year": by_year, "topup_by_strategy": by_strategy,
           "topup_floors": ("soft" if soft else "strict") + ("+few" if few else ""),
           "topup_note": ((f"No top-up rule that clears the usual floors (profit factor {TOPUP_MIN_PF}) keeps "
                           f"{100 * TOPUP_COVER_TARGET:.0f}% of weeks on pace, so this rule passed the softer floors: its top-ups "
                           f"won {100 * st['win_rate']:.1f}% with a profit factor of {st['profit_factor']}.") if soft else "")
                          + ((" " if soft else "") + f"The A+ setups alone reach the weekly minimum in {100 * ap_cover:.0f}% of "
                             f"weeks, so top-ups are seldom needed: this rule was judged on {st['trades']} of them (at least "
                             f"{TOPUP_MIN_TRADES_FEW} instead of {TOPUP_MIN_TRADES})." if few else "")}
    if cal_end is not None:
        ce = pd.Timestamp(cal_end)
        se, sl = s[s["signal_date"] < ce], s[s["signal_date"] >= ce]
        if len(se) and len(sl):
            ts = {"chosen_rule_early": _trade_stats(simulate_topups(se, sc, pw, floor, tpw, min_week, list(excl))[0]),
                  "chosen_rule_late": _trade_stats(simulate_topups(sl, sc, pw, floor, tpw, min_week, list(excl))[0]),
                  "window_early": [str(se["signal_date"].min().date()), str((ce - pd.Timedelta(days=1)).date())],
                  "window_late": [str(ce.date()), str(sl["signal_date"].max().date())]}
            eb = _choose_topup_rule(se, sc, pw, min_week, min_trades=60)
            if eb is not None:
                ts["early_selection"] = {"topup_floor": int(eb[2]), "topup_pwin": float(eb[3]), **eb[4]}
                ts["early_rule_on_late"] = _trade_stats(simulate_topups(sl, sc, pw, eb[2], eb[3], min_week)[0])
            out["topup_time_split"] = ts
    return out


# ----------------------------------------------------------------------------- market conditions
COND_GATE_TRAIN_N = 100     # trades in 2008-2021 before a strategy's result in one condition can propose a pause
COND_GATE_WIN, COND_GATE_PF = 0.62, 1.10


# ----------------------------------------------------------------------------- win rate first, re-tested weekly
PRIORITY_DRAWS = 4            # random orders of each day's A+ setups replayed through the account
PRIORITY_ORDER_GAIN = 0.01    # another order must win this much more often through the account, in both periods
PRIORITY_FLOORS = (65.0, 85.0)   # stricter top-up score floors replayed, to price a higher account win rate


def priority_check(parts: dict, sc: float, pw: float, G: dict, min_week: int, acct: dict | None, calendar: pd.Series,
                   split, on: bool = True, excl=()) -> dict:
    """Win rate first, measured on both periods by every weekly recalibration (the owner, Dec 3, 2026: "the A+ and A
    top-up swing strategies should optimize in driving high win rates along with high profits, but the win rate
    being the higher priority"). That day the questions below were answered by hand on the Nov 14 book
    (ops/studies/win_rate_first: no order and no top-up rule won more often in both periods), and the answers can
    change with every recalibration, so the weekly run asks them again:
      order   - does the order the account takes a day's A+ setups in (the score) win more often than taking the
                highest win odds first, and than chance?
      top-ups - how often the weekly top-ups win against the A+ setups, the kind of day they are sent on, and what
                a stricter top-up floor would buy in account win rate and cost in growth and weekly pace.
    parts: {"2008-2021": frame, "2022-now": frame}, one row per signal day and ticker. Measurement and a verdict:
    the top-up rule is chosen by _choose_topup_rule; the scanner's order changes only in the engine."""
    from . import growth as GR
    acct = {"max_open": 5, "risk_pct": 1.25, "max_position_pct": 25.0, **{k: v for k, v in (acct or {}).items() if v is not None}}
    split = pd.Timestamp(split)
    floor, tpw = float(G.get("topup_floor") or 0), float(G.get("topup_pwin") or 0)
    on = bool(on and G.get("topup_floor") is not None)
    excl = sorted(excl or ())
    keep = ("trades", "win_rate", "cagr", "max_dd")
    out = {"bar": {"score": float(sc), "pwin": float(pw)}, "topup_rule": {"floor": floor, "pwin": tpw} if on else None,
           "about": ("Win rate first, both periods. \"order\": every setup the desk sends replayed through the account "
                     "with each day's A+ setups taken in the desk's order (the score), highest win odds first, and at "
                     "random. \"topups\": the weekly top-ups against the A+ setups, the days they are sent on, and the "
                     "account with a stricter top-up floor or none. In 2008-2021 the win model was fitted on the same "
                     "trades, so compare rows inside a period."),
           "periods": {}}

    def st(f):
        x = _trade_stats(f)
        return {"n": x["trades"], "win": x["win_rate"], "avg": x["avg_ret"], "pf": x["profit_factor"]}
    for name, s in parts.items():
        if s is None or s.empty:
            continue
        cl = calendar[calendar.index < split] if name == "2008-2021" else calendar[calendar.index >= split]
        kw = dict(max_open=int(acct["max_open"]), risk_pct=float(acct["risk_pct"]), max_pos_pct=float(acct["max_position_pct"]),
                  place_mult=1.0, calendar=cl)
        is_ap = (s["score"] >= sc) & (s["p"] >= pw)
        ap = s[is_ap]

        def desk(fl):
            if not on or fl is None:
                return ap, s.iloc[0:0], simulate_topups(s, sc, pw, float("inf"), 1.0, min_week)[1]
            pk_, wk_ = simulate_topups(s, sc, pw, fl, tpw, min_week, excl)
            return pd.concat([ap, pk_]), pk_, wk_

        def run(frame, key=None):
            f = frame
            if key is not None:   # the A+ setups in another order; top-ups keep theirs, after the A+ setups
                a = (f["score"] >= sc) & (f["p"] >= pw)
                f = f.assign(score=np.where(a, 1000.0 + np.asarray(key(f), dtype=float), f["score"]))
            r = GR.placement_replay(f, **kw)
            return {k: r.get(k) for k in keep}
        sent, pk, wk = desk(floor)
        if sent.empty:
            continue
        cover = lambda w: round(float((w >= min_week).mean()), 3) if len(w) else 0.0
        base = run(sent)
        draws = [run(sent, lambda f, i=i: np.random.default_rng(1000 + i).random(len(f))) for i in range(PRIORITY_DRAWS)]
        rnd = {k: round(float(np.mean([d[k] for d in draws if d.get(k) is not None] or [np.nan])), 4) for k in keep[1:]}
        order = [{"order": "score", **base}, {"order": "win odds", **run(sent, lambda f: 100.0 * f["p"])},
                 {"order": "random", "draws": PRIORITY_DRAWS, **rnd}]
        rows = [{"floor": floor if on else None, "topups": int(len(pk)), "topup_win": st(pk)["win"], "weeks_at_min": cover(wk), **base}]
        for fl in [f for f in PRIORITY_FLOORS if on and f > floor] + ([None] if on else []):
            s2, p2, w2 = desk(fl)
            rows.append({"floor": fl, "topups": int(len(p2)), "topup_win": st(p2)["win"], "weeks_at_min": cover(w2), **run(s2)})
        tdays, adays = set(pk["signal_date"].unique()), set(ap["signal_date"].unique())
        band = s[~is_ap & (s["score"] >= floor) & (s["p"] >= tpw) & ~s["strategy"].isin(excl)] if on else s.iloc[0:0]
        if "entry_close" in band.columns:
            band = band[~band["entry_close"].fillna(False).astype(bool)]
        out["periods"][name] = {
            "aplus": st(ap), "topups": {**st(pk), "weeks_at_min": cover(wk)}, "order": order, "stricter_topups": rows,
            "days": {"topup_days": len(tdays), "also_aplus_days": len(tdays & adays),
                     "candidates_on_topup_days": st(band[band["signal_date"].isin(tdays)]),
                     "candidates_on_other_days": st(band[~band["signal_date"].isin(tdays)])}}
    out["verdicts"] = {"order": order_verdict(out)}
    out["reading"] = priority_reading(out)
    return out


def _two(chk: dict, fn, pct=True):
    """'a / b' for the two periods."""
    vals = [fn((chk.get("periods") or {}).get(n) or {}) for n in ("2008-2021", "2022-now")]
    if any(v is None for v in vals):
        return None
    return " / ".join(f"{100 * v:.1f}%" if pct else f"{v:,}" for v in vals)


def order_verdict(chk: dict) -> dict:
    """ "win odds" only when taking the highest win odds first won PRIORITY_ORDER_GAIN more often through the account
    in both periods and grew it at least as fast in both; else the desk's order ("score") stays. Also whether the
    desk's order beat a random one on the unseen period."""
    per = chk.get("periods") or {}
    row = lambda n, o: next((r for r in (per.get(n) or {}).get("order") or [] if r.get("order") == o), {})
    names = [n for n in ("2008-2021", "2022-now") if per.get(n)]
    better = bool(len(names) == 2 and all(
        (row(n, "win odds").get("win_rate") or 0) >= (row(n, "score").get("win_rate") or 1) + PRIORITY_ORDER_GAIN
        and (row(n, "win odds").get("cagr") or -1) >= (row(n, "score").get("cagr") or 0) for n in names))
    a, r = row("2022-now", "score"), row("2022-now", "random")
    chance = None if not a or not r or r.get("win_rate") is None else bool(
        (a.get("win_rate") or 0) >= r["win_rate"] and (a.get("cagr") or 0) >= (r.get("cagr") or 0))
    return {"order": "win odds" if better else "score", "beats_chance_unseen": chance}


def priority_reading(chk: dict) -> list:
    """The check in plain sentences (the daily review and the dashboard read these)."""
    per, out = chk.get("periods") or {}, []
    if not all(per.get(n) for n in ("2008-2021", "2022-now")):
        return out
    o = lambda name, k: (lambda p: next((r.get(k) for r in p.get("order") or [] if r.get("order") == name), None))
    v = (chk.get("verdicts") or {}).get("order") or order_verdict(chk)
    if _two(chk, o("score", "win_rate")):
        tail = ("Taking the highest win odds first won a point or more more often in both periods and grew the account at "
                "least as fast: the order has to change in the engine. Tell Claude in the Swing Desk chat."
                if v.get("order") == "win odds" else "No other order wins more often in both periods, so the order stays.")
        out.append(f"Win rate first, the order of a day's A+ setups (2008-2021 / 2022-now): the desk's order won "
                   f"{_two(chk, o('score', 'win_rate'))} of the account's trades and grew it {_two(chk, o('score', 'cagr'))} a year; "
                   f"the highest win odds first {_two(chk, o('win odds', 'win_rate'))} and {_two(chk, o('win odds', 'cagr'))}; a random "
                   f"order {_two(chk, o('random', 'win_rate'))} and {_two(chk, o('random', 'cagr'))}. {tail}")
    tw = _two(chk, lambda p: (p.get("topups") or {}).get("win"))
    if tw:
        s = (f"Weekly top-ups (2008-2021 / 2022-now): they won {tw} against {_two(chk, lambda p: (p.get('aplus') or {}).get('win'))} "
             f"for A+ setups, and are sent on quiet days: {_two(chk, lambda p: (p.get('days') or {}).get('also_aplus_days'), False)} of their "
             f"{_two(chk, lambda p: (p.get('days') or {}).get('topup_days'), False)} days also had an A+ setup, and every candidate on "
             f"those days won {_two(chk, lambda p: ((p.get('days') or {}).get('candidates_on_topup_days') or {}).get('win'))}.")
        last = lambda k: (lambda p: next((r.get(k) for r in reversed(p.get("stricter_topups") or []) if r.get("floor") is not None), None))
        first = lambda k: (lambda p: ((p.get("stricter_topups") or [{}])[0]).get(k))
        fl = {((per[n].get("stricter_topups") or [{}])[0]).get("floor") for n in per}
        hi = {next((r.get("floor") for r in reversed(per[n].get("stricter_topups") or []) if r.get("floor") is not None), None) for n in per}
        if len(hi) == 1 and hi != fl and None not in hi and _two(chk, last("win_rate")):
            s += (f" A top-up floor of {next(iter(hi)):.0f} would move the account's win rate from {_two(chk, first('win_rate'))} to "
                  f"{_two(chk, last('win_rate'))} and its growth from {_two(chk, first('cagr'))} to {_two(chk, last('cagr'))} a year, with "
                  f"the weekly minimum reached in {_two(chk, last('weeks_at_min'))} of weeks instead of {_two(chk, first('weeks_at_min'))}.")
        out.append(s)
    return out


def priority_brief(chk: dict | None) -> str | None:
    """One sentence for the research step: where the desk's win rate is lowest, so the day's designs aim there."""
    if not chk or not chk.get("periods"):
        return None
    tw, aw = _two(chk, lambda p: (p.get("topups") or {}).get("win")), _two(chk, lambda p: (p.get("aplus") or {}).get("win"))
    if not tw or not aw:
        return None
    return (f"Win rate first: the desk's lowest win rate is on quiet days. The weekly top-ups won {tw} (2008-2021 / 2022-now) "
            f"against {aw} for A+ setups, and no way of choosing among the same candidates wins more often in both periods "
            "(re-tested every Saturday in grading.priority_check). A strategy whose own setups win 75% or more on days "
            "with no A+ setup raises the desk's win rate the most: aim there first, win rate before profit.")


def weekly_evidence(tr: pd.DataFrame, split, G: dict, min_week: int, acct: dict | None) -> dict:
    """The evidence the daily reviews read all week, for one setup's scored trades (both periods): the ranking and
    fill check (selection_check), the account check (growth_check: capital at work, orders per free slot, position
    settings, top-up pace) and the win-rate-first check (priority_check: the order of a day's A+ setups, and the
    weekly top-ups against the A+ setups). Dec 3, 2026: it used to be worked out for the recalibrated setup only, inside
    calibrate_grades, so it was dropped on every Saturday the live setup was kept (Nov 21 and Nov 28 both)."""
    out = {}
    sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
    try:
        from . import selection_study as SSY
        out["selection_check"] = SSY.backtest_check(tr, split, sc, pw)
    except Exception as ex:  # noqa: BLE001
        out["selection_check"] = {"error": repr(ex)[:200]}
    try:
        from . import growth as GR
        sp = pd.Timestamp(split)
        parts = {"2008-2021": _one_per_ticker(tr[tr["signal_date"] < sp]), "2022-now": _one_per_ticker(tr[tr["signal_date"] >= sp])}
        on = G.get("topup_ok", True) and G.get("topup_floor") is not None and not G.get("topups_off")
        excl = sorted(set((G.get("topup_excluded") or {}).keys()) | set((G.get("topup_excluded_live") or {}).keys()))

        def sent_at(s, per_day):
            ap = s[(s["score"] >= sc) & (s["p"] >= pw)]
            if not on:
                return ap
            pk, _ = simulate_topups(s, sc, pw, float(G["topup_floor"]), float(G.get("topup_pwin", 0)), min_week, excl, per_day)
            return pd.concat([ap, pk])
        out["growth_check"] = GR.weekly_check(tr, split, sc, pw, acct, {k: sent_at(v, 1) for k, v in parts.items()},
                                              {n: {k: sent_at(v, n) for k, v in parts.items()} for n in (2, 3)} if on else None)
        out["growth_check"]["setups"] = "A+ and weekly top-ups" if on else "A+ only (weekly top-ups are off)"
        out["growth_check"]["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        try:  # Dec 3, 2026: what a tested week looks like per market condition, for the daily week check
            out["growth_check"]["week_ranges"] = GR.week_ranges({k: sent_at(v, 1) for k, v in parts.items()}, acct,
                                                                GR._calendar(tr), split)
        except Exception as ex:  # noqa: BLE001
            out["growth_check"]["week_ranges"] = {"error": repr(ex)[:200]}
    except Exception as ex:  # noqa: BLE001
        out["growth_check"] = {"error": repr(ex)[:200]}
    try:  # Dec 3, 2026: win rate first, asked again every week (see priority_check)
        from . import growth as GR
        sp = pd.Timestamp(split)
        parts = {"2008-2021": _one_per_ticker(tr[tr["signal_date"] < sp]), "2022-now": _one_per_ticker(tr[tr["signal_date"] >= sp])}
        on = G.get("topup_ok", True) and G.get("topup_floor") is not None and not G.get("topups_off")
        excl = sorted(set((G.get("topup_excluded") or {}).keys()) | set((G.get("topup_excluded_live") or {}).keys()))
        out["priority_check"] = priority_check(parts, sc, pw, G, min_week, acct, GR._calendar(tr), split, on, excl)
        out["priority_check"]["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    except Exception as ex:  # noqa: BLE001
        out["priority_check"] = {"error": repr(ex)[:200]}
    # when this week's evidence was worked out: the vault backup after it keeps every week's copy (engine/backup.py)
    out["evidence_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    return out


def _with_conditions(df: pd.DataFrame) -> pd.DataFrame:
    return df if "condition" in df else df.assign(condition=S.condition_series(df).values)


def _sent(post: pd.DataFrame, G: dict, min_week: int, pairs=frozenset()):
    """What the desk would have sent on 2022-now signals (every A+ setup plus the weekly top-ups) when the
    (strategy, condition) pairs in `pairs` are paused. Returns (sent, A+, top-ups, weeks)."""
    sig = post
    if pairs:
        sig = post[[(a, b) not in pairs for a, b in zip(post["strategy"], post["condition"])]]
    s = _one_per_ticker(sig)
    sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
    ap = s[(s["score"] >= sc) & (s["p"] >= pw)]
    if G.get("topup_ok", True) and G.get("topup_floor") is not None:
        pk, wk = simulate_topups(s, sc, pw, float(G["topup_floor"]), float(G.get("topup_pwin", 0)), min_week,
                                 list((G.get("topup_excluded") or {}).keys()))
    else:
        pk, wk = s.iloc[0:0], pd.Series(dtype=float)
    return pd.concat([ap, pk]), ap, pk, wk


def condition_report(trades: pd.DataFrame, split, G: dict, min_week: int = 5) -> dict:
    """Which strategies work in which market conditions, and whether pausing a strategy in a condition where
    it was weak on 2008-2021 would have made the 2022-now alerts better. A pause is adopted only if, on
    2022-now data it was not chosen on, the setups the desk sends win more often (+0.2 points or more) with an
    average trade at least 98% as good, keeping at least half of the trades."""
    t = _with_conditions(trades)
    split = pd.Timestamp(split)
    f = t[t["filled"] & t["ret"].notna()]
    table = {}
    for (name, cond), g in f.groupby(["strategy", "condition"]):
        table.setdefault(name, {})[cond] = {"train": _trade_stats(g[g["signal_date"] < split]),
                                            "oos": _trade_stats(g[g["signal_date"] >= split])}
    days = t.drop_duplicates("signal_date")
    share = {c: round(float(v), 3) for c, v in days["condition"].value_counts(normalize=True).items() if c}
    share_oos = {c: round(float(v), 3) for c, v in days[days["signal_date"] >= split]["condition"].value_counts(normalize=True).items() if c}
    post = t[t["signal_date"] >= split]
    out = {"rule": S.CONDITION_RULE, "labels": dict(S.CONDITION_LABEL), "share_of_days": share, "share_of_days_oos": share_oos,
           "table": table, "gates": {}, "gates_tested": []}
    if post.empty or not G.get("aplus_score"):
        out["all_weather"] = {name: S.all_weather(v, share) for name, v in table.items()}
        out["all_weather_rule"] = S.ALL_WEATHER_RULE
        return out
    sent, ap, pk, wk = _sent(post, G, min_week)
    out["aplus"] = {c: _trade_stats(g) for c, g in ap.groupby("condition")}
    out["topup"] = {c: _trade_stats(g) for c, g in pk.groupby("condition")}
    best = {}
    for cond in S.CONDITIONS:
        rows = [(n, (v.get(cond) or {}).get("oos") or {}) for n, v in table.items()]
        rows = [(n, o) for n, o in rows if (o.get("trades") or 0) >= 100 and (o.get("profit_factor") or 0) >= 1.15]
        best[cond] = [n for n, o in sorted(rows, key=lambda x: (-(x[1]["win_rate"] or 0), -(x[1]["avg_ret"] or 0)))]
    out["best"] = best
    # all-weather strategies hold up in every condition: they trade everywhere and are never paused on old data
    out["all_weather"] = {name: S.all_weather(v, share) for name, v in table.items()}
    out["all_weather_rule"] = S.ALL_WEATHER_RULE
    # pauses proposed by 2008-2021 alone, each kept only if it improves 2022-now
    cands = []
    for name, v in table.items():
        if out["all_weather"][name]["all_weather"]:
            continue
        for cond, d in v.items():
            tr_ = d.get("train") or {}
            if (tr_.get("trades") or 0) >= COND_GATE_TRAIN_N and ((tr_.get("win_rate") or 1) < COND_GATE_WIN
                                                                  or (tr_.get("profit_factor") or 9) < COND_GATE_PF):
                cands.append((tr_.get("win_rate") or 0, name, cond))
    base = _trade_stats(sent)
    adopted = set()
    for _, name, cond in sorted(cands):
        trial = frozenset(adopted | {(name, cond)})
        st = _trade_stats(_sent(post, G, min_week, trial)[0])
        ok = (base["trades"] and st["trades"] >= 0.5 * base["trades"] and st["win_rate"] >= base["win_rate"] + 0.002
              and (st["avg_ret"] or 0) >= 0.98 * (base["avg_ret"] or 0))
        trn = (table[name][cond].get("train") or {})
        out["gates_tested"].append({"strategy": name, "condition": cond, "adopted": bool(ok),
                                    "train": trn, "sent_before": base, "sent_after": st})
        if ok:
            adopted.add((name, cond))
            out["gates"].setdefault(name, {})[cond] = (
                f"won {100 * (trn.get('win_rate') or 0):.0f}% (profit factor {trn.get('profit_factor')}) in "
                f"{S.CONDITION_PLURAL[cond]} on 2008-2021; pausing it there lifted the 2022-now alerts from "
                f"{100 * base['win_rate']:.1f}% to {100 * st['win_rate']:.1f}% wins")
            base = st
    out["sent_oos"] = base
    return out


def _all_weather_line(pc: dict, P: dict) -> str:
    """One changelog line: which live strategies are all-weather and which depend on the market condition."""
    live = {n for n, v in (P.get("strategies") or {}).items() if v.get("enabled", True)}
    aw = pc.get("all_weather") or {}
    yes = [S.meta(n, P)["label"] for n, v in aw.items() if n in live and v.get("all_weather")]
    dep = [f"{S.meta(n, P)['label']} (weaker in " + " and ".join(
               S.CONDITION_PLURAL[c] + (f": {(v.get('weak_detail') or {})[c]}" if (v.get("weak_detail") or {}).get(c) else "")
               for c in v["weak"]) + ")"
           for n, v in aw.items() if n in live and not v.get("all_weather") and v.get("weak")]
    return ("All-weather (held up in every market condition, so they trade in any market and are never paused on old "
            "data): " + (", ".join(yes) or "none") + ". Condition-dependent: " + ("; ".join(dep) or "none") + ".")


def calibrate_grades(all_tr: pd.DataFrame, split, min_week=3, cal_end=CAL_END, topup_min_week=5,
                     prefer_win=False, risk: dict | None = None) -> dict:
    """Pick A+ cut-offs on the post-split trades (2022-now): the highest win rate whose average trade is at
    least +0.6% and that still produces enough setups per week across the universe.

    Honesty notes that travel with the result: the cut-offs were chosen on the same trades the headline
    figures describe, so `by_year` shows how the bar did in each calendar year, and `time_split` repeats the
    whole selection on the first half of the window (to cal_end) and measures that bar on the second half,
    which it never saw. Both are stored so the dashboard and the journal can show them."""
    post = all_tr[all_tr["signal_date"] >= split]
    fallback = {"aplus_score": 70, "aplus_pwin": 0.66, "min_week": min_week, "note": "fallback cut-offs"}
    best, near = _select_cutoffs(post, min_week, prefer_win, return_near=True)
    if best is None:
        return fallback
    growth, rule = [], ("strictest near-best bar (A+ on watch)" if prefer_win else "near-best bar covering most weeks")
    if not prefer_win and topup_min_week:
        g_pick, growth = _growth_pick(post, near, best, topup_min_week, risk)
        if g_pick is not None:
            best, rule = g_pick, "near-best A+ bar that grows the account most with its own weekly top-ups"
    wr, avg, sc, pw, per_week, n, cover = best
    t = post[post["ret"].notna() & post["filled"]]
    # realised win rate by score band: what the alert's Win % shows
    table = []
    for lo, hi in ((40, 54), (54, 62), (62, 66), (66, 70), (70, 74), (74, 78), (78, 82), (82, 86), (86, 90), (90, 101)):
        b = t[(t["score"] >= lo) & (t["score"] < hi) & (t["p"] >= pw)]
        if len(b) >= 40:
            table.append({"lo": lo, "hi": hi, "win": round(float((b["ret"] > 0).mean()), 4),
                          "avg": round(float(b["ret"].mean()), 5), "n": int(len(b))})
    table = _isotonic(table)
    ap = t[(t["score"] >= sc) & (t["p"] >= pw)]
    by_year = [{"year": int(y), "trades": int(len(g)), "win": round(float((g["ret"] > 0).mean()), 4),
                "avg": round(float(g["ret"].mean()), 5)} for y, g in ap.groupby(ap["signal_date"].dt.year)]
    out = {"aplus_score": sc, "aplus_pwin": pw, "min_week": min_week,
           "oos_aplus_win_rate": round(wr, 4), "oos_aplus_avg_ret": round(float(avg), 5),
           "oos_aplus_trades": int(n), "oos_aplus_signals_per_week": round(float(per_week), 1),
           "oos_weeks_with_min_setups": round(cover, 3), "score_win_table": table,
           "by_year": by_year, "aplus_bar_rule": rule, "aplus_bar_growth": growth,
           "oos_window": [str(post["signal_date"].min().date()), str(post["signal_date"].max().date())]}
    try:  # Dec 2, 2026: the ranking and fill evidence in both periods, refreshed every week (measurement only)
        from . import selection_study as SSY
        out["selection_check"] = SSY.backtest_check(all_tr, split, sc, pw)
    except Exception as ex:  # noqa: BLE001
        out["selection_check"] = {"error": repr(ex)[:200]}
    if cal_end is not None:
        cal_end = pd.Timestamp(cal_end)
        early, late = post[post["signal_date"] < cal_end], post[post["signal_date"] >= cal_end]
        if len(late[late["filled"] & late["ret"].notna()]) >= 200 and len(early) and len(late):
            ts = {"chosen_bar_late": _aplus_window(late, sc, pw, min_week),
                  "chosen_bar_early": _aplus_window(early, sc, pw, min_week)}
            e_best, e_near = _select_cutoffs(early, min_week, return_near=True)
            if e_best is not None and growth and topup_min_week:
                e_g, _ = _growth_pick(early, e_near, e_best, topup_min_week, risk)
                e_best = e_g or e_best
            if e_best is None:
                ts["early_selection"] = None
                ts["note"] = (f"Choosing the bar on {early['signal_date'].min().date()} to {cal_end.date()} alone found no cut-off "
                              "that cleared the +0.6% average-trade floor: setups earned little in that stretch.")
            else:
                e_wr, e_avg, e_sc, e_pw, _, e_n, _ = e_best
                ts["early_selection"] = {"aplus_score": e_sc, "aplus_pwin": e_pw, "trades": int(e_n), "win_rate": round(e_wr, 4),
                                         "avg_ret": round(float(e_avg), 5)}
                ts["early_bar_on_late"] = _aplus_window(late, e_sc, e_pw, min_week)
            out["time_split"] = ts
    out.update(calibrate_topups(post, sc, pw, topup_min_week, cal_end))
    return out


def run_backtest(data_dir, out_dir, split="2022-01-01", strategies=None, log=print, merge_state=None,
                 cal_end=CAL_END) -> dict:
    t0 = time.time()
    cal_end = pd.Timestamp(cal_end) if cal_end else None
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    split = pd.Timestamp(split)
    oldP = {}
    if merge_state:
        old = load_state(merge_state).get("params_doc") or {}
        oldP = old.get("params") or old
    w = D.load_history(data_dir)
    universe = D.load_universe(data_dir)
    log(f"history: {w['close'].shape[0]} days x {w['close'].shape[1]} tickers "
        f"({w['close'].index.min().date()} to {w['close'].index.max().date()})")
    ind = I.compute(w, universe)
    log(f"indicators done in {time.time() - t0:.0f}s")
    P = S.params_with_defaults(None)
    pre_changes = []
    # the desk's weekly minimum (top-ups are replayed against it) and whether A+ is on watch
    desk_min, prefer_win = 5, False
    # the account the simulations size like: your own settings (risk per trade, open positions, position cap)
    acct = {"max_open": int(P["risk"]["max_open"]), "risk_pct": float(P["risk"]["risk_pct"]),
            "max_position_pct": float(P["risk"]["max_position_pct"])}
    if merge_state:
        try:
            st_ = load_state(merge_state).get("settings") or {}
            desk_min = int(st_.get("min_setups_week", 5))
            acct.update({k: float(st_[s_]) for k, s_ in (("max_open", "max_open_positions"), ("risk_pct", "risk_pct"),
                                                         ("max_position_pct", "max_position_pct")) if st_.get(s_) is not None})
            acct["max_open"] = int(acct["max_open"])
        except Exception:
            desk_min = 5
        prefer_win = bool((oldP.get("grading") or {}).get("aplus_watch"))
    if merge_state:  # learn from real fills: stop slippage worse than assumed -> backtest with yours
        try:
            lp = ((load_state(merge_state).get("learning") or {}).get("portfolio") or {}).get("doc") or {}
            ss = lp.get("stop_slippage") or {}
            if (ss.get("n") or 0) >= 10 and ss.get("avg_pct") is not None and -float(ss["avg_pct"]) > P["risk"]["slippage_pct"]:
                P["risk"]["slippage_pct"] = round(-float(ss["avg_pct"]), 3)
                pre_changes.append(f"Backtests now assume {P['risk']['slippage_pct']:.2f}% slippage on stops and exits, "
                                   f"matching your last {ss['n']} stop fills.")
        except Exception as ex:
            log(f"learning/portfolio unavailable: {ex!r}")
    report = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "split": str(split.date()),
              "calibration_end": str(cal_end.date()) if cal_end is not None else None,
              "period": [str(w["close"].index.min().date()), str(w["close"].index.max().date())],
              "tickers": int(w["close"].shape[1]), "strategies": {}}
    pooled = []
    standalone_on, standalone_lost = {}, {}   # strategies graded on their own record: re-checked on this week's data

    def evaluate(name, res, spec=None):
        if spec is not None:  # a research strategy: its rules travel with the params
            P.setdefault("custom", {})[name] = {"spec": spec, "params": res["variant"], "label": spec.get("label"),
                                                "family": spec.get("family"), "about": spec.get("about"),
                                                "source": spec.get("source")}
            P["strategies"][name] = R.strategy_entry(spec, res["variant"], True)
            if spec.get("market_conditions"):  # a specialist: trades only in the market conditions it has proven itself in
                P["strategies"][name]["market_conditions"] = list(spec["market_conditions"])
        else:
            P["strategies"][name].update(res["variant"])
        tr = res["trades"]
        filled = tr[tr["filled"] & tr["ret"].notna()]
        tr_train, tr_test = tr[tr["signal_date"] < split], tr[tr["signal_date"] >= split]
        st_train, st_test, st_all = B.stats(tr_train), B.stats(tr_test), B.stats(tr)
        mdl = M.fit(filled, split_date=split)
        mdl["avg_hold"] = st_all.get("avg_hold")
        # p for every row from a train-only fit (honest OOS scores for grade calibration)
        train_only = M.fit(filled[filled["signal_date"] < split])
        feats = tr[S.FEATURES]
        tr = tr.assign(p=M.predict(train_only, feats))
        st0 = tr["stop0"] if "stop0" in tr.columns else tr["stop"]  # the planned stop, not one raised later
        rr = ((tr["target"] - tr["fill"]) / (tr["fill"] - st0)).where(tr["filled"],
              (tr["target"] - tr["limit"]) / (tr["limit"] - tr["stop"]))
        tr = tr.assign(score=M.score(tr["p"].values, feats, train_only, rr.fillna(1).values),
                       entry_close=(P["strategies"][name].get("entry_kind") == "close"))
        pooled.append(tr)
        enabled, checks, reason = S.enable_checks(st_train, st_test)
        graded = bool(spec is not None and spec.get("graded"))
        if graded and not enabled and all(c["ok"] for c in checks if c["key"] in ("train_win", "oos_pf", "oos_decay")):
            # judged on its graded setups (research.GRADED): the research gate below replays the desk with and
            # without it and keeps it only if the win rates hold and the account grows faster
            enabled = True
            reason = ("Active on its graded setups: its raw signals win often but with small gains, so only the ones that "
                      "clear the A+ or weekly top-up bar are ever sent; every Saturday the desk is replayed with and without "
                      "it, and it stays only if the win rates hold and the account grows faster.")
        oos_weeks = max(1.0, (ind["close"].index[-1] - split).days / 7.0)
        # honest per-strategy figures for display and the learning loop: out-of-sample
        if st_test.get("trades", 0) >= 100:
            mdl["base_rate"] = st_test["win_rate"]
            mdl["avg_win"], mdl["avg_loss"] = st_test["avg_win"], st_test["avg_loss"]
        P["strategies"][name]["enabled"] = bool(enabled)
        P.setdefault("models", {})[name] = mdl
        mt = S.meta(name, P)
        rec = {"enabled": bool(enabled), "variant": res["variant"], "train": st_train,
               "test_oos": st_test, "all": st_all, "yearly": B.yearly(tr).reset_index().to_dict("records"),
               "model_validation": mdl.get("validation"), "label": mt["label"], "family": mt["family"],
               "checks": checks, "status_reason": reason,
               "path": None if enabled else S.path_to_pass(st_train, st_test, oos_weeks)}
        if spec is not None:
            rec.update(custom=True, about=spec.get("about"), source=spec.get("source"),
                       rules=R.describe({**spec, "params": res["variant"], "grid": {}}),
                       market_conditions=list(spec.get("market_conditions") or []) or None, graded=graded)
        was_sa = ((oldP.get("strategies") or {}).get(name) or {}).get("standalone")
        if spec is not None and was_sa and (oldP.get("strategies") or {}).get(name, {}).get("enabled", True):
            # promoted on its own record (see STANDALONE): it keeps that status only while this week's data agrees
            try:
                sa = standalone_record(res["trades"], split)
            except Exception as ex:
                sa = {"ok": False, "checks": [{"key": "error", "label": f"own-record check failed: {ex!r}"[:200], "ok": False}]}
            if sa.get("ok") and set(sa["conditions"]) <= set(spec.get("market_conditions") or sa["conditions"]):
                P["strategies"][name]["standalone"] = {"p": sa["p"], "conditions": list(sa["conditions"]), "note": sa["note"],
                                                       "record": sa["record"], "at": (was_sa or {}).get("at"),
                                                       "rechecked": report["generated"]}
                P["strategies"][name]["market_conditions"] = list(sa["conditions"])
                P["strategies"][name]["enabled"] = True
                rec.update(enabled=True, standalone={"p": sa["p"], "conditions": list(sa["conditions"]), "record": sa["record"],
                                                     "checks": sa["checks"]},
                           status_reason="Active: " + sa["note"] + " Re-checked every Saturday.", path=None)
                standalone_on[name] = sa
            else:
                miss = ", ".join(c["label"].lower() for c in sa.get("checks", []) if not c.get("ok")) or "its record"
                standalone_lost[name] = (f"{mt['label']} is no longer graded on its own record ({miss} fell short on this week's "
                                         "data); it is judged like every other research strategy again.")
        report["strategies"][name] = rec
        log(f"  {name}: train win {st_train.get('win_rate')} avg {st_train.get('avg_ret')} PF "
            f"{st_train.get('profit_factor')} | OOS win {st_test.get('win_rate')} avg {st_test.get('avg_ret')} "
            f"PF {st_test.get('profit_factor')} n={st_test.get('trades')} | enabled={enabled}")

    for name in (strategies or list(GRIDS)):
        log(f"searching {name} ...")
        res = search_strategy(name, ind, P, split, log)
        if res is None:
            P["strategies"][name]["enabled"] = False
            report["strategies"][name] = {"enabled": False, "reason": "no trades", "status_reason": "Off: no trades in the backtest.",
                                          "label": S.STRATEGY_META[name]["label"], "family": S.STRATEGY_META[name]["family"]}
            continue
        evaluate(name, res)
    # research strategies: this week's candidates plus every research strategy promoted before
    research_docs = []
    if merge_state and not strategies:
        from .research import candidate_specs, evaluate_spec, retest_specs, search_spec
        from .scan import load_params as _load_live
        # ideas that fail only on 2022-now checks can pass as new data arrives: re-test them every week
        try:
            P_live, P_r, now_r = _load_live(load_state(merge_state), None), S.params_with_defaults(None), cal.now_pt()
            for spec in retest_specs(merge_state):
                d = evaluate_spec(spec, ind, P_r, P_live, split, now_r, by="weekly re-test", log=log)
                research_docs.append(d)
                log(f"  re-test {spec['id']}: {d['verdict']}")
        except Exception as ex:
            log(f"research re-tests failed: {ex!r}")
        try:
            cands = candidate_specs(merge_state, oldP, extra_results=research_docs, data_dir=data_dir)
        except Exception as ex:
            cands = {}
            log(f"research candidates unavailable: {ex!r}")
        for cid, spec in cands.items():
            errs = R.validate(spec)
            if errs:
                log(f"  skipping research strategy {cid}: {errs}")
                continue
            log(f"searching research strategy {cid} ...")
            try:
                res = search_spec(spec, ind, P, split, log)
            except Exception as ex:
                log(f"  {cid} failed: {ex!r}")
                continue
            if res is not None:
                evaluate(cid, res, spec)
    allp = pd.concat(pooled, ignore_index=True) if pooled else pd.DataFrame()
    sa_trades = allp[allp["strategy"].isin(list(standalone_on))].copy() if (standalone_on and not allp.empty) else pd.DataFrame()
    if not allp.empty:
        # own-record strategies are graded apart: they stay out of the pooled model fit, the A+ bar choice and the
        # research gate (their calm-market trades would bend a model built on market stress), and re-join the
        # live-vs-recalibrated replay below on both sides
        enabled_names = [n for n, v in report["strategies"].items() if v.get("enabled") and n not in standalone_on]

        def fit_and_grade(names):
            en_ = allp[allp["strategy"].isin(names)].copy()
            pm_ = None
            # pooled robust-factor model: fit on pre-split trades, win odds recalibrated out of sample
            try:
                pm_ = M.fit_pooled(en_, names, split, cal_end)
                p_, e_, ep_ = M.predict_pooled(pm_, en_[S.FEATURES], en_["strategy"].values)
                en_["p"], en_["e"], en_["e_pct"] = p_, e_, ep_
                en_["score"] = M.score_pooled(p_, ep_)
            except Exception as ex:  # keep the per-strategy scores if the pooled fit fails
                log(f"pooled model failed: {ex!r}")
                pm_ = None
            G_ = calibrate_grades(en_, split, cal_end=cal_end, topup_min_week=desk_min, prefer_win=prefer_win, risk=acct)
            for r_ in G_.get("aplus_bar_growth") or []:   # every bar the desk check replayed, so a choice can be audited from the log
                log(f"    bar {r_['aplus_score']}/{r_['aplus_pwin']}: A+ {100 * r_['aplus_win']:.1f}% of {r_['aplus_trades']}, top-ups {r_['topup_rule']} "
                    f"{100 * (r_.get('topup_win') or 0):.1f}%, sent {100 * (r_.get('sent_win') or 0):.1f}% of {r_.get('sent_trades')}, weeks {100 * (r_.get('weeks_at_min') or 0):.1f}%, "
                    f"account {100 * (r_.get('account_cagr') or 0):.1f}%/yr DD {100 * (r_.get('account_max_dd') or 0):.1f}%{' <- chosen' if r_.get('chosen') else ''}")
            return en_, pm_, G_

        en, pm, G = fit_and_grade(enabled_names)
        # research strategies must earn their place inside the A+ set, not just pass on their own
        research_on = [n for n in enabled_names if (P["strategies"].get(n) or {}).get("custom")]
        if research_on:
            base_names = [n for n in enabled_names if n not in research_on]
            en0, pm0, G0 = fit_and_grade(base_names) if base_names else (None, None, {})
            oos_ = en[(en["signal_date"] >= split) & en["ret"].notna() & en["filled"]]
            ap_ = oos_[(oos_["score"] >= G["aplus_score"]) & (oos_["p"] >= G["aplus_pwin"])]
            a_win = float(G.get("oos_aplus_win_rate") or 0)
            per, weak = {}, []
            for n in research_on:
                sub = ap_[ap_["strategy"] == n]
                w_ = float((sub["ret"] > 0).mean()) if len(sub) else None
                per[n] = {"aplus_trades_oos": int(len(sub)), "aplus_win_oos": round(w_, 4) if w_ is not None else None,
                          "aplus_avg_oos": round(float(sub["ret"].mean()), 5) if len(sub) else None}
                if len(sub) >= 30 and w_ < a_win - 0.03:
                    weak.append(n)
            # keep or raise the A+ win rate and what the A+ set earns, without thinning out the weekly setups
            better = (not G0) or research_gate_ok(G, G0)
            drop = research_on if not better else list(weak)
            # graded research strategies: replay the desk recalibrated with and without each one (its raw signals are
            # weak by design, so only the setups it would actually send, and what they do to the account, count)
            graded_why = {}
            g_on = [n for n in research_on if n not in drop
                    and (((P.get("custom") or {}).get(n) or {}).get("spec") or {}).get("graded")]
            if g_on:
                names_now = [n for n in enabled_names if n not in drop]
                en_w, _, G_w = (en, pm, G) if not drop else fit_and_grade(names_now)
                for n in g_on:
                    try:
                        en_x, _, G_x = fit_and_grade([m for m in names_now if m != n])
                        rw = desk_replay(en_w[en_w["signal_date"] >= split], G_w, desk_min, acct)
                        rx = desk_replay(en_x[en_x["signal_date"] >= split], G_x, desk_min, acct)
                        ok_g, ch_g = promote_gate(rx, rw, n)
                    except Exception as ex:  # can't show it helps: it doesn't trade
                        ok_g, ch_g = False, [{"key": "error", "label": f"replay failed: {ex!r}"[:200], "ok": False}]
                    per[n]["graded_gate"] = {"ok": ok_g, "checks": ch_g}
                    log(f"  graded gate {n}: {'kept' if ok_g else 'off'} " + "; ".join(
                        f"{c['key']} {c.get('base')} -> {c.get('new') if c['key'] != 'own' else (c.get('new') or {}).get('win_rate')}"
                        f"{'' if c['ok'] else ' FAIL'}" for c in ch_g))
                    if not ok_g:
                        drop.append(n)
                        graded_why[n] = ("Off: it is judged on its graded setups, and replaying the desk with and without it "
                                         "(both recalibrated) showed it would not help: " + "; ".join(
                                             c["label"].lower() for c in ch_g if not c["ok"]) + " fell short.")
            gkeys = ("aplus_score", "aplus_pwin", "oos_aplus_win_rate", "oos_aplus_avg_ret", "oos_aplus_trades",
                     "oos_aplus_signals_per_week", "oos_weeks_with_min_setups", "topup_floor", "topup_pwin",
                     "oos_topup_win_rate", "oos_topup_avg_ret", "oos_topup_trades", "oos_weeks_at_min")
            for n in research_on:  # each research strategy's own top-ups, judged apart from its A+ setups
                tb = (G.get("topup_by_strategy") or {}).get(n) or {}
                per[n].update(topup_trades_oos=tb.get("trades", 0), topup_win_oos=tb.get("win_rate"),
                              topup_avg_oos=tb.get("avg_ret"), topup_excluded=n in (G.get("topup_excluded") or {}))
            gate = {"with_research": {k: G.get(k) for k in gkeys}, "without_research": {k: G0.get(k) for k in gkeys},
                    "per_strategy": per, "dropped": drop}
            for n in drop:
                pn = per.get(n) or {}
                why = graded_why.get(n) or (f"Off: it passed every standalone check, but adding the research strategies didn't improve the A+ set "
                       f"on unseen data ({100 * a_win:.1f}% wins and {100 * float(G.get('oos_aplus_avg_ret') or 0):+.2f}% a trade with them vs "
                       f"{100 * float(G0.get('oos_aplus_win_rate') or 0):.1f}% and {100 * float(G0.get('oos_aplus_avg_ret') or 0):+.2f}% without)."
                       if not better else
                       f"Off: it passed every standalone check, but its A+-grade trades won only {100 * (pn.get('aplus_win_oos') or 0):.1f}% "
                       f"on unseen data vs {100 * a_win:.1f}% for the whole A+ set, so it would dilute the alerts.")
                P["strategies"][n]["enabled"] = False
                report["strategies"][n].update(enabled=False, status_reason=why + " Re-tested every Saturday.")
                log(f"  research gate: {n} off ({why})")
            if drop:
                enabled_names = [n for n in enabled_names if n not in drop]
                en, pm, G = (en0, pm0, G0) if set(drop) == set(research_on) and en0 is not None else fit_and_grade(enabled_names)
            for n in research_on:
                if n not in drop:
                    report["strategies"][n]["aplus_oos"] = per.get(n)
            report["research_gate"] = gate
        if pm is not None:
            P["models"]["_pooled"] = pm
            report["pooled_model"] = pm["validation"]
            log(f"pooled model: OOS AUC {pm['validation']['oos_auc']}, return corr {pm['validation']['oos_ret_corr']}")
        allp = en
        P["grading"].update(G)
        report["grading"] = G
        try:  # which strategies work in which market conditions, and validated pauses
            cr = condition_report(en, split, P["grading"], desk_min)
            report["conditions"] = cr
            P["conditions"] = {**{k: v for k, v in cr.items() if k != "gates_tested"},
                               "gates_tested": [{k: g[k] for k in ("strategy", "condition", "adopted")} for g in cr["gates_tested"]],
                               "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                               "source": "weekly recalibration"}
        except Exception as ex:
            log(f"market-condition report failed: {ex!r}")
        # score buckets (validates that a higher score = better setup)
        oos = en[(en["signal_date"] >= split) & en["ret"].notna()].copy()
        if len(oos) > 50:
            oos["bucket"] = pd.cut(oos["score"], [0, 50, 60, 70, 80, 90, 101], right=False)
            sb = oos.groupby("bucket", observed=True)["ret"].agg(trades="size", win_rate=lambda s: (s > 0).mean(), avg_ret="mean")
            report["score_buckets_oos"] = [{"bucket": str(k), **{kk: round(float(vv), 4) for kk, vv in r.items()}}
                                           for k, r in sb.iterrows()]
        # portfolio simulation, A+ only, $5k, 5 slots
        aplus = en[(en["score"] >= G["aplus_score"]) & (en["p"] >= G["aplus_pwin"])]
        for label, sub in (("all_years", aplus), ("oos", aplus[aplus["signal_date"] >= split]),
                           ("late", aplus[aplus["signal_date"] >= cal_end] if cal_end is not None else aplus.iloc[0:0])):
            if sub.empty:
                continue
            pf = B.portfolio(sub, 5000, acct["max_open"], acct["risk_pct"], acct["max_position_pct"])
            cv = pf.pop("curve", None)
            report.setdefault("portfolio", {})[label] = pf
            if label == "all_years" and cv is not None and len(cv):
                cv.assign(date=cv["date"].astype(str)).to_csv(out / "equity_curve.csv", index=False)
        allp.drop(columns=[c for c in ("t", "j", "fill_i", "exit_i") if c in allp]).to_parquet(out / "trades.parquet")
    P["version"] = int(time.time())
    P["updated"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    P["source"] = "backtest"
    changes = list(pre_changes)
    changes.extend(standalone_lost.values())
    if standalone_on:
        report["standalone"] = {n: {"p": v["p"], "conditions": v["conditions"], "record": v["record"]} for n, v in standalone_on.items()}
    if research_docs:
        report["research_retests"] = [{"idea": d.get("idea_id"), "verdict": d.get("verdict"), "summary": d.get("summary")}
                                      for d in research_docs]
        for d in research_docs:
            if d.get("verdict") == "candidate":
                changes.append(f"Research idea {d.get('label')} became a candidate on this week's data.")
    if merge_state:
        try:  # each grade's own live record, on top of this week's test
            from . import learnlog as LL_
            st_ = ((load_state(merge_state).get("learning") or {}).get("stats") or {}).get("doc")
            pol = LL_.topup_policy(st_, P["grading"])
            ex_live = LL_.topup_strategy_exclusions(st_, P["grading"])
            aw = LL_.aplus_watch(st_, P["grading"])
            P["grading"].update(topup_mode=pol["mode"], topup_excluded_live=ex_live)
            if aw:
                P["grading"]["aplus_watch"] = aw
            else:
                P["grading"].pop("aplus_watch", None)
            if pol["note"]:
                changes.append(pol["note"])
            for n_, why_ in ex_live.items():
                changes.append(f"{S.meta(n_, P)['label']} sends no top-ups for now: {why_}.")
            if aw:
                changes.append(aw["note"])
            if P.get("conditions"):
                gl = LL_.condition_gates_live(st_, P["conditions"])
                P["conditions"]["gates_live"] = gl
                for n_, cs_ in gl.items():
                    for c_, why_ in cs_.items():
                        changes.append(f"{S.meta(n_, P)['label']} paused in {S.CONDITION_PLURAL[c_]}: {why_}.")
        except Exception as ex:
            log(f"grade records unavailable: {ex!r}")
        oc_, nc_ = (oldP.get("conditions") or {}).get("gates") or {}, (P.get("conditions") or {}).get("gates") or {}
        pairs_ = lambda d: {(n, c) for n, v in d.items() for c in v}
        if pairs_(oc_) != pairs_(nc_):
            changes.append("Market-condition pauses validated on 2022-now data: " + (
                "; ".join(f"{S.meta(n_, P)['label']} in {S.CONDITION_PLURAL[c_]}" for n_, c_ in sorted(pairs_(nc_))) or "none") + ".")
        if (P.get("conditions") or {}).get("all_weather"):
            changes.append(_all_weather_line(P["conditions"], P))
        og_, ng_ = oldP.get("grading") or {}, P["grading"]
        if ng_.get("topup_ok") is False:
            changes.append(ng_.get("topup_note") or "Weekly top-ups are off: no top-up rule cleared the floors.")
        elif (og_.get("topup_floor"), og_.get("topup_pwin")) != (ng_.get("topup_floor"), ng_.get("topup_pwin")):
            changes.append(f"Weekly top-up bar: score {og_.get('topup_floor')} -> {ng_.get('topup_floor')}, model win "
                           f"{og_.get('topup_pwin', '-')} -> {ng_.get('topup_pwin')} (replayed top-ups won "
                           f"{100 * (ng_.get('oos_topup_win_rate') or 0):.1f}% of {ng_.get('oos_topup_trades')} on 2022-now data).")
        if set(og_.get("topup_excluded") or {}) != set(ng_.get("topup_excluded") or {}):
            changes.append("Strategies that send no top-ups (their own top-ups trailed on 2022-now data): "
                           + (", ".join(S.meta(n_, P)["label"] for n_ in ng_.get("topup_excluded") or {}) or "none") + ".")
        if oldP.get("live_adjust"):
            P["live_adjust"] = oldP["live_adjust"]  # keep what live trading has taught us
        for k in ("risk",):
            if isinstance(oldP.get(k), dict):
                P[k].update(oldP[k])
        for n, sp in P["strategies"].items():
            o = (oldP.get("strategies") or {}).get(n) or {}
            lab = S.meta(n, P)["label"]
            why = (report["strategies"].get(n) or {}).get("status_reason", "")
            if sp.get("custom") and not o:
                changes.append(f"Promoted research strategy {lab}: passed the recalibration and now trades live. {why}"
                               if sp.get("enabled") else f"Research candidate {lab} did not pass the recalibration. {why}")
                continue
            if o and o.get("enabled") != sp.get("enabled"):
                changes.append(f"{lab}: {'enabled' if sp.get('enabled') else 'disabled'} after recalibration. {why}")
            diff = {k: v for k, v in sp.items() if k not in ("enabled", "paused_reason") and o.get(k) != v}
            if o and diff:
                changes.append(f"{lab}: parameters now {json.dumps(diff, default=str)}.")
        og, ng = oldP.get("grading") or {}, P["grading"]
        if og and (og.get("aplus_score") != ng.get("aplus_score") or og.get("aplus_pwin") != ng.get("aplus_pwin")):
            changes.append(f"A+ cut-offs: score {og.get('aplus_score')} -> {ng.get('aplus_score')}, "
                           f"win {og.get('aplus_pwin')} -> {ng.get('aplus_pwin')}.")
    # Champion / challenger (Nov 12, 2026): the recalibrated setup replaces the live one only if replaying the desk
    # with it on the same 2022-now signals keeps the win rates, the weekly coverage, the growth and the drawdown.
    # A dry run on Nov 12 would have cut the weeks reaching 5 setups from 78% to 32% and growth from 25% to 19% a
    # year, through steps that each looked fine on their own.
    final_t = None
    if merge_state and not strategies and not allp.empty and (oldP.get("models") or {}).get("_pooled") \
            and (oldP.get("grading") or {}).get("aplus_score") and (P.get("models") or {}).get("_pooled"):
        try:
            P_old = S.params_with_defaults(copy.deepcopy(oldP))
            champ, champ_t = live_replay(ind, P_old, split, desk_min, acct, return_trades=True)
            ch_src = pd.concat([allp, sa_trades], ignore_index=True) if len(sa_trades) else allp.copy()
            ch_t = mark_entry(_score_live(ch_src, P["models"]["_pooled"], P), P)
            chall = desk_replay(ch_t[ch_t["signal_date"] >= split], P["grading"], desk_min, acct)
            ok_a, checks_a = adoption_gate(champ, chall)
            final_t = ch_t if ok_a else champ_t      # the scored trades of the setup that is live after this run
            keys_ = ("aplus", "topups", "sent", "sent_late", "weeks_at_min", "setups_per_week", "account")
            report["adoption"] = {"adopted": ok_a, "checks": checks_a, "live": {k: champ[k] for k in keys_},
                                  "recalibrated": {k: chall[k] for k in keys_}}
            log("adoption: " + ("recalibrated setup adopted" if ok_a else "live setup kept") + " | " + "; ".join(
                f"{c['key']} {c['live']} -> {c['new']}{'' if c['ok'] else ' FAIL'}" for c in checks_a))
            if not ok_a:
                miss = [c for c in checks_a if not c["ok"]]
                keep = (f"Weekly recalibration ran on fresh data, but its setup did not beat the live one when the desk was "
                        f"replayed on 2022-now signals with each: " + "; ".join(
                            f"{c['label']} {_pct(c['live'])} live vs {_pct(c['new'])}" for c in miss)
                        + ". The live setup stays (Saturday's run tries again next week; the daily promotion check can "
                          "still add single strategies that help).")
                would = [c_ for c_ in changes if c_ not in pre_changes][:6]
                changes = [keep] + (["Not adopted, for the record: " + " | ".join(would)] if would else [])
                for n_, rec_ in report["strategies"].items():
                    live_on = bool(((P_old.get("strategies") or {}).get(n_) or {}).get("enabled", False)) and n_ in (P_old.get("strategies") or {})
                    if bool(rec_.get("enabled")) != live_on:
                        rec_["status_reason"] = (("Active: the live setup is kept this week (the recalibrated setup did not beat it), "
                                                  "so it keeps trading. " if live_on else
                                                  "Off: the live setup is kept this week (the recalibrated setup did not beat it). ")
                                                 + "This week's test: " + str(rec_.get("status_reason") or ""))
                        rec_["enabled"] = live_on
                live_variant_stats(report, ind, P_old, split, log)
                report["grading_recalibrated"] = report.get("grading")
                report["grading"] = P_old.get("grading")
                P_old["version"], P_old["updated"] = P["version"], P["updated"]
                P_old["source"] = "backtest (live setup kept)"
                P = P_old
        except Exception as ex:  # the check must never stop the weekly run; say so instead
            log(f"champion/challenger check failed: {ex!r}")
            report["adoption"] = {"adopted": True, "error": repr(ex)[:300]}
            changes.append(f"The live-vs-recalibrated replay could not run ({ex!r}"[:200] + "), so the recalibrated setup was adopted unchecked.")
    try:  # the week's evidence for the daily reviews, for the setup that is live after this run (kept or adopted)
        ev_t = final_t if final_t is not None else (allp if not allp.empty else None)
        if not strategies and ev_t is not None and {"score", "p"} <= set(ev_t.columns) and (P.get("grading") or {}).get("aplus_score"):
            was_order = ((((P["grading"].get("priority_check") or (oldP.get("grading") or {}).get("priority_check") or {})
                           .get("verdicts") or {}).get("order") or {}).get("order")) or "score"
            ev = weekly_evidence(ev_t, split, P["grading"], desk_min, acct)
            P["grading"].update(ev)
            if isinstance(report.get("grading"), dict) and report["grading"] is not P["grading"]:
                report["grading"].update(ev)
            for line in (ev.get("growth_check") or {}).get("reading") or []:
                log("growth check: " + line)
            # Dec 3, 2026: win rate first. The order of a day's A+ setups lives in the engine; the week another order
            # starts winning more often in both periods is said once, in the changes, so it is acted on in the chat.
            pr = ev.get("priority_check") or {}
            for line in pr.get("reading") or []:
                log("win rate first: " + line)
            now_order = ((pr.get("verdicts") or {}).get("order") or {}).get("order")
            if now_order == "win odds" and was_order != "win odds":
                changes.append(next((x for x in pr.get("reading") or [] if x.startswith("Win rate first, the order")), ""))
            # Dec 3, 2026: the form of the automatic risk step-down follows this week's both-period test
            mode = (((ev.get("growth_check") or {}).get("verdicts") or {}).get("step_down") or {}).get("mode")
            was = (P.get("risk") or {}).get("step_down_mode") or "either"
            if mode in ("either", "both"):
                P.setdefault("risk", {})["step_down_mode"] = mode
                if mode != was:
                    why = next((x for x in (ev["growth_check"].get("reading") or []) if x.startswith("Risk step-down")), "")
                    changes.append(("The automatic risk step-down now needs both alarms (the account 8% or more below its peak and "
                                    "the last 20 trades under 60% winners) before it cuts the size. " if mode == "both" else
                                    "The automatic risk step-down is back to either alarm (the account 8% or more below its peak, "
                                    "or the last 20 trades under 60% winners). ") + why)
    except Exception as ex:  # noqa: BLE001  measurement only: never stops the weekly run
        log(f"weekly evidence failed: {ex!r}")
    report["changes"] = changes
    (out / "params.json").write_text(json.dumps(P, indent=1, default=str))
    (out / "backtest_report.json").write_text(json.dumps(report, indent=1, default=str))
    # dashboard documents
    cv_p = out / "equity_curve.csv"
    curve = []
    if cv_p.exists():
        cv = pd.read_csv(cv_p)
        step = max(1, len(cv) // 300)
        curve = cv.iloc[::step].round(2).to_dict("records")
    bt_doc = {k: v for k, v in report.items()}
    bt_doc["equity_curve"] = curve
    from . import bigdoc as BD   # one document holds 256 KB: the report's largest parts continue in detail documents
    bt_doc, bt_details = BD.split(bt_doc, "backtest_detail_" + cal.now_pt().strftime("%Y%m%d-%H%M"))
    (out / "doc_backtest.json").write_text(json.dumps(bt_doc, default=str))
    _save_params_doc(out, {"params": P, "updated_at": P["updated"],
                           "changelog_entry": changes or ["Weekly recalibration: no material changes."]}, merge_state)
    # Dec 6, 2026: the report's detail documents are saved BEFORE the main documents that name them (pre_writes.json,
    # its own step in the weekly prompt), so no reader ever finds strategy/backtest listing a document not yet saved.
    pre = []
    for d in bt_details:   # new documents every week (a fresh id), so they need no version
        fp = out / "docs" / "strategy" / f"{d['id']}.json"
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(json.dumps(d, default=str))
        pre.append({"op": "set", "collection": "strategy", "doc_id": d["id"], "file_path": str(fp.resolve())})
    (out / "pre_writes.json").write_text(json.dumps([pre[i:i + 45] for i in range(0, len(pre), 45)], indent=1))
    # re-tested research ideas: new (create-only) result documents
    rw = []
    for d in research_docs:
        fp = out / "docs" / "research_results" / f"{d['id']}.json"
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(json.dumps(d, default=str))
        rw.append({"op": "set", "collection": "research_results", "doc_id": d["id"], "file_path": str(fp.resolve())})
    (out / "research_writes.json").write_text(json.dumps([rw[i:i + 45] for i in range(0, len(rw), 45)], indent=1))
    log(f"backtest finished in {time.time() - t0:.0f}s")
    return report


# ----------------------------------------------------------------------------- learning

def shadow_outcome(a: dict, ind: dict) -> dict:
    """What happened to an entry alert if it had been placed exactly as sent."""
    tk = a.get("ticker")
    c = ind["close"]
    res = {"alert_id": a.get("id"), "ticker": tk, "strategy": a.get("strategy"), "status": "unknown"}
    if tk not in c.columns:
        return res
    j = c.columns.get_loc(tk)
    idx = c.index
    try:
        vf = pd.Timestamp(a.get("valid_for"))
    except Exception:
        return res
    if vf not in idx:
        res["status"] = "pending" if vf > idx[-1] else "no_session"
        return res
    d0 = idx.get_loc(vf)
    O, H, L, C = (ind[k].values[:, j] for k in ["open", "high", "low", "close"])
    entry, stop, tgt = float(a["entry"]), float(a["stop"]), float(a["target"])
    hold = int(a.get("hold_max_days") or 7)
    dyn = a.get("dyn_exit") or "none"
    at_close = a.get("entry_kind") == "close" or str(a.get("order", "")).lower().startswith("buy near the close")
    valid = max(1, int(a.get("valid_days") or 1))
    # fill: a buy-near-the-close alert is a limit at the alert price placed in the last minutes, so it fills at
    # that day's close only when the close is at or under that price. A close above it means the price lifted off
    # its low after the alert went out: the order as sent doesn't fill, and the setup no longer qualifies on the
    # final bar either (Nov 17, 2026: XLE sent at $63.16, closed $63.36; it used to be graded as bought at $63.36,
    # a trade the tested rule never takes). A limit fills on the first session
    # (within its validity) whose low trades through the limit (a touch is not a fill, as in the backtest),
    # at the better of the open and the limit
    fill_i, fill = -1, float("nan")
    if at_close:
        if np.isfinite(C[d0]) and C[d0] <= entry + 1e-9:
            fill_i, fill = d0, float(C[d0])
    else:
        for d in range(d0, min(d0 + valid, len(idx))):
            if np.isfinite(L[d]) and L[d] < entry:
                fill_i, fill = d, float(min(O[d], entry))
                break
    if fill_i < 0:
        res["status"] = "unfilled" if d0 + valid - 1 <= len(idx) - 1 else "pending"
        return res
    sma5, rsi2, max7 = ind["sma5"].values[:, j], ind["rsi2"].values[:, j], ind["max7c"].values[:, j]
    sma10 = ind["sma10"].values[:, j] if "sma10" in ind else None
    held = 0
    start = fill_i + 1 if at_close else fill_i
    for d in range(start, len(idx)):
        held += 1
        if d == fill_i:
            if L[d] <= stop:
                return {**res, "status": "closed", "fill": fill, "exit": stop, "reason": "stop", "held": held}
        else:
            if O[d] <= stop:
                return {**res, "status": "closed", "fill": fill, "exit": O[d], "reason": "stop", "held": held}
            if O[d] >= tgt:
                return {**res, "status": "closed", "fill": fill, "exit": O[d], "reason": "target", "held": held}
            if L[d] <= stop:
                return {**res, "status": "closed", "fill": fill, "exit": stop, "reason": "stop", "held": held}
            if H[d] >= tgt:
                return {**res, "status": "closed", "fill": fill, "exit": tgt, "reason": "target", "held": held}
        sig = ((dyn == "sma5" and C[d] > sma5[d]) or (dyn == "sma10" and sma10 is not None and C[d] > sma10[d]) or (dyn == "prev_high" and d > 0 and C[d] > H[d - 1])
               or (dyn == "high7" and C[d] >= max7[d]) or (dyn == "rsi2_70" and rsi2[d] > 70))
        if sig:
            return {**res, "status": "closed", "fill": fill, "exit": C[d], "reason": "signal", "held": held}
        if held >= hold:
            return {**res, "status": "closed", "fill": fill, "exit": C[d], "reason": "time", "held": held}
    return {**res, "status": "open", "fill": fill, "last": C[-1], "held": held}


def run_topups(data_dir, state_dir, out_dir, split="2022-01-01", log=print, now=None) -> dict:
    """Re-tunes the weekly top-ups between recalibrations, with the live strategies and the live model:
    replays every live strategy's signals since 2008 exactly as the scanner scores them, then runs the same
    top-up calibration as the weekly recalibration and applies each grade's live record. Writes
    doc_params.json (live params with the new top-up rule, for strategy/params) and topups_report.json."""
    from .scan import load_params
    from . import learnlog as LL
    now = now or cal.now_pt()
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state = load_state(state_dir)
    P = load_params(state, None)
    pm = (P.get("models") or {}).get("_pooled")
    if not (pm and pm.get("kind") == "pooled"):
        raise SystemExit("live params have no pooled model: run the weekly recalibration instead")
    w = D.load_history(data_dir)
    ind = I.compute(w, D.load_universe(data_dir))
    plans = S.all_plans(ind, P)
    trs = []
    for name, sp in P["strategies"].items():
        if not sp.get("enabled", True) or name not in plans:
            continue
        tr = B.simulate(plans[name], ind, P, include_unfilled=True)
        log(f"  {name}: {len(tr)} signals")
        if not tr.empty:
            trs.append(tr)
    t = pd.concat(trs, ignore_index=True)
    p_, e_, ep_ = M.predict_pooled(pm, t[S.FEATURES], t["strategy"].values, M.grading_offsets(P.get("live_adjust")))
    t["p"], t["score"] = p_, M.score_pooled(p_, ep_)
    t = mark_entry(t, P)
    post = t[t["signal_date"] >= pd.Timestamp(split)]
    G = P["grading"]
    desk_min = int((state.get("settings") or {}).get("min_setups_week", 5))
    old = {k: G.get(k) for k in ("topup_floor", "topup_pwin", "topup_excluded", "topup_mode", "oos_topup_win_rate")}
    res = calibrate_topups(post, float(G["aplus_score"]), float(G["aplus_pwin"]), desk_min, CAL_END)
    ap = _one_per_ticker(post)
    ap = ap[(ap["score"] >= G["aplus_score"]) & (ap["p"] >= G["aplus_pwin"])]
    try:
        Gc = {**G, **res}
        cr = condition_report(t, split, Gc, desk_min)
        P["conditions"] = {**{k: v for k, v in cr.items() if k != "gates_tested"},
                           "gates_tested": [{k: g[k] for k in ("strategy", "condition", "adopted")} for g in cr["gates_tested"]],
                           "updated": now.isoformat(timespec="seconds"), "source": "mid-week re-tune (live model)",
                           "gates_live": LL.condition_gates_live(((state.get("learning") or {}).get("stats") or {}).get("doc"), cr)}
    except Exception as ex:
        log(f"market-condition report failed: {ex!r}")
    res["aplus_check_live_model"] = {**_trade_stats(ap),  # the A+ bar in the same replay, for comparison
                                     "by_year": [{"year": int(y), **_trade_stats(g)} for y, g in ap.groupby(ap["signal_date"].dt.year)]}
    G.update(res)
    st_ = ((state.get("learning") or {}).get("stats") or {}).get("doc")
    pol = LL.topup_policy(st_, G)
    G.update(topup_mode=pol["mode"], topup_excluded_live=LL.topup_strategy_exclusions(st_, G))
    changes = []
    if not res.get("topup_ok"):
        changes.append(res.get("topup_note"))
    else:
        same = (old["topup_floor"], old["topup_pwin"]) == (res["topup_floor"], res["topup_pwin"])
        changes.append(
            f"Weekly top-ups re-tuned on their own (live strategies and model, replaying the exact {desk_min}-a-week rule on "
            f"{res['topup_by_year'][0]['year']}-now signals): "
            + (f"bar unchanged at score {res['topup_floor']}+ and model win {100 * res['topup_pwin']:.0f}%+. " if same else
               f"bar score {old['topup_floor']} -> {res['topup_floor']}, model win "
               f"{old['topup_pwin'] if old['topup_pwin'] is not None else 'not set'} -> {res['topup_pwin']:.2f}. ") +
            f"Replayed top-ups won {100 * res['oos_topup_win_rate']:.1f}% of {res['oos_topup_trades']} (average "
            f"{100 * res['oos_topup_avg_ret']:+.2f}%, profit factor {res['oos_topup_pf']}) and kept "
            f"{100 * res['oos_weeks_at_min']:.0f}% of weeks at {desk_min}+ setups (A+ alone: "
            f"{100 * (res['oos_weeks_at_min_aplus_only'] or 0):.0f}%).")
        if res.get("topup_excluded"):
            changes.append("No top-ups from: " + "; ".join(f"{S.meta(n, P)['label']} ({why})" for n, why in res["topup_excluded"].items()) + ".")
    if pol["note"]:
        changes.append(pol["note"])
    pc = P.get("conditions") or {}
    if pc.get("table"):
        tested = pc.get("gates_tested") or []
        changes.append("Market conditions learned for every live strategy (2008-2021 and 2022-now, per condition). "
                       + (f"Pauses adopted (they lifted 2022-now alerts): " + "; ".join(
                           f"{S.meta(n, P)['label']} in {S.CONDITION_PLURAL[c]}" for n, v in pc["gates"].items() for c in v)
                          if pc.get("gates") else
                          f"No pause adopted: {len(tested)} proposed by 2008-2021 results, none improved 2022-now alerts."))
        changes.append(_all_weather_line(pc, P))
    P["version"] = int(time.time())
    P["updated"] = now.isoformat(timespec="seconds")
    _save_params_doc(out, {"params": P, "updated_at": now.isoformat(timespec="seconds"), "changelog_entry": changes}, state_dir)
    (out / "topups_report.json").write_text(json.dumps({"before": old, "after": res, "changes": changes}, indent=1, default=str))
    return {"changes": changes, "topup_floor": res.get("topup_floor"), "topup_pwin": res.get("topup_pwin"),
            "win_rate": res.get("oos_topup_win_rate"), "trades": res.get("oos_topup_trades"),
            "weeks_at_min": res.get("oos_weeks_at_min"), "excluded": list((res.get("topup_excluded") or {}).keys())}


# ----------------------------------------------------------------------------- weekly tier check
# Nov 14, 2026: the desk scanned 605 tickers and went whole calm weeks without one A+ setup. The data feed now
# screens every US-listed stock and ETF daily and adds the liquid ones as an extension tier ("ext"). Every rule,
# the model and the bars stay calibrated on the core tier alone, so the extension tier is a clean test: tickers
# the model never saw. This check replays the live setup on both tiers and lets the extension tier trade only
# while its A+ setups win as often as the core's and the desk with it is at least as good as without it.
TIERS = {"min_aplus": 100,        # A+ setups on the extension tier (2022-now) before it can trade at all
         "slack_aplus": 0.02,     # its A+ win rate may trail the core's by at most this (2022-now and 2024-now)
         "slack_sent": 0.005,     # the desk with it: win rate of every setup sent may drop at most half a point
         "slack_topup": 0.01,     # ... and the weekly top-ups' win rate at most one point
         "slack_growth": 0.005, "slack_dd": 0.02,
         "strat_min": 100, "strat_gap": 0.05}   # a strategy whose A+ setups there trail its own on the core by 5+ points sits out


def _tier_rows(post: pd.DataFrame, G: dict, late=CAL_END, add: float = 0.0) -> dict:
    """A+ setups by tier. add = extra model win odds the extension tier's setups must clear (its own A+ bar)."""
    sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
    s = _one_per_ticker(post)
    ap = s[(s["score"] >= sc) & (s["p"] >= pw) & ((s["tier"] != "ext") | (s["p"] >= pw + float(add)))]
    out = {}
    for tier in ("core", "ext"):
        g = ap[ap["tier"] == tier]
        out[tier] = {"aplus": _trade_stats(g), "aplus_late": _trade_stats(g[g["signal_date"] >= pd.Timestamp(late)]),
                     "signals": _trade_stats(s[s["tier"] == tier]),
                     "by_year": [{"year": int(y), **_trade_stats(x)} for y, x in g.groupby(g["signal_date"].dt.year)],
                     "by_strategy": {n: _trade_stats(x) for n, x in g.groupby("strategy")}}
    return out


TIER_MULTS = (1.0, 0.75, 0.6, 0.5)   # position size on the extension tier, largest that passes first
# The extension tier's own A+ bar: extra model win odds its setups must clear, lowest that passes first. The model
# was never tuned on these tickers, so when its A+ setups there trail the original list's at the desk's bar, a
# higher bar is tried before the list is paused (Nov 14, 2026: 78.7% of 4,973 against 80.9% paused it outright).
TIER_PWIN_ADDS = (0.0, 0.02, 0.04, 0.06, 0.08, 0.10)


def _tier_pool(post: pd.DataFrame, G: dict, status: str, mult: float, add: float = 0.0) -> pd.DataFrame:
    """The signals the desk would see with the extension tier under `status` (see strategies.ext_rule)."""
    sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
    core = post["tier"] == "core"
    if status == "off":
        keep = core
    elif status == "on":
        keep = core | True
    else:
        # below its A+ bar (the desk's, plus `add` win odds) its rows are simply not there
        keep = core | ((post["score"] >= sc) & (post["p"] >= pw + float(add)))
        if status == "aplus_bull":
            keep &= core | (post["spy_above200"].astype(float) >= 0.5)
    out = post[keep]
    # the scan ranks the wider list after the original one (scan.build_entries), so it only fills free slots
    return out.assign(size_mult=np.where(out["tier"] == "ext", float(mult), 1.0), rank_last=(out["tier"] == "ext").values)


def tier_checks(rows: dict, core: dict, new: dict) -> list:
    """The checks one way of trading the extension tier must pass: its own A+ setups against the core's, then
    the desk replayed with it against the desk without it (see TIERS)."""
    q = TIERS
    ca, ea = rows["core"]["aplus"], rows["ext"]["aplus"]
    cl, el = rows["core"]["aplus_late"], rows["ext"]["aplus_late"]

    def chk(key, label, base, val, slack):
        return {"key": key, "label": label, "core": base, "with_ext": val,
                "ok": bool(val is not None and (base is None or val >= base - slack))}

    def g(d, a, b):
        return (d.get(a) or {}).get(b)
    return [
        chk("aplus_n", "A+ setups on the wider list, 2022-now", q["min_aplus"], ea["trades"], 0),
        chk("aplus_win", "A+ win rate on the wider list vs the original list, 2022-now", ca["win_rate"], ea["win_rate"], q["slack_aplus"]),
        chk("aplus_late", "A+ win rate on the wider list vs the original list, 2024-now", cl["win_rate"], el["win_rate"], q["slack_aplus"]),
        {"key": "aplus_avg", "label": "Average A+ trade on the wider list", "core": ca["avg_ret"], "with_ext": ea["avg_ret"],
         "ok": bool((ea["avg_ret"] or 0) > 0)},
        chk("sent_win", "Win rate of every setup sent", g(core, "sent", "win_rate"), g(new, "sent", "win_rate"), q["slack_sent"]),
        chk("late_win", "Win rate of every setup sent, 2024-now", g(core, "sent_late", "win_rate"), g(new, "sent_late", "win_rate"), q["slack_sent"]),
        chk("topup_win", "Weekly top-up win rate", g(core, "topups", "win_rate"), g(new, "topups", "win_rate"), q["slack_topup"]),
        chk("account_win", "Win rate of the trades the account takes", g(core, "account", "win_rate"), g(new, "account", "win_rate"), q["slack_sent"]),
        chk("growth", "Simulated account growth a year", g(core, "account", "cagr"), g(new, "account", "cagr"), q["slack_growth"]),
        chk("drawdown", "Worst drawdown", g(core, "account", "max_dd"), g(new, "account", "max_dd"), q["slack_dd"]),
    ]


# The lines the scan draws once and then never looked at again (owner, Nov 18, 2026: "if you trim or exclude tickers,
# you have to check back after a certain period, because those tickers might perform better later"). The screen
# itself re-admits tickers daily, but the scan's own cut-offs ($10 price, $30M a day for stocks, no leveraged ETFs)
# were fixed lines justified by one study each. Every tier check (Saturdays and on demand) now replays the live
# strategies on the names under those lines and reports how their A+ setups did against the names above them.
LEFT_OUT = {"min_price": 5.0, "min_dv_stock": 12e6, "min_dv_etf": 8e6, "gap": 0.02, "min_n": 150}


def left_out_check(ind, P_all, pm, t_in, split, log=print) -> dict:
    """A+ setups of the live strategies on names the scan's filters leave out, by reason, against the A+ setups
    on the names it scans. `worth_adding` names a group that kept up in both periods (within 2 points of the
    scanned names' win rate, 150+ setups each, a positive average trade): a prompt to lower that line, never an
    automatic change."""
    f0 = P_all["filters"]
    P_rel = copy.deepcopy(P_all)
    P_rel["filters"].update(min_price=LEFT_OUT["min_price"], min_dv_stock=LEFT_OUT["min_dv_stock"],
                            min_dv_etf=LEFT_OUT["min_dv_etf"], allow_leveraged=True, min_atr_pct=0.0)
    plans = S.all_plans(ind, P_rel)
    trs = [B.simulate(plans[n], ind, P_rel, include_unfilled=True) for n, sp in P_rel["strategies"].items()
           if sp.get("enabled", True) and n in plans]
    r = mark_entry(_score_live(pd.concat([x for x in trs if not x.empty], ignore_index=True), pm, P_rel), P_rel)
    G = P_all["grading"]
    r = r[r["filled"] & r["ret"].notna() & (r["score"] >= G["aplus_score"]) & (r["p"] >= G["aplus_pwin"])].copy()
    ti, ji = r["t"].to_numpy(int), r["j"].to_numpy(int)
    px, dv = ind["close"].to_numpy()[ti, ji], ind["dv20"].to_numpy()[ti, ji]
    def per_row(x):  # a per-ticker flag, or a day-by-ticker frame
        a = np.asarray(x)
        return (a[ti, ji] if a.ndim == 2 else a[ji]).astype(bool)
    stock, lev = per_row(ind["is_stock"]), per_row(ind["is_lev"])
    line = np.where(stock, f0["min_dv_stock"], f0["min_dv_etf"])
    quiet = (ind["atr10"].to_numpy()[ti, ji] / px) < float(f0.get("min_atr_pct") or 0)
    why = np.where(lev & (not f0.get("allow_leveraged", True)), "leveraged",
                   np.where(px < f0["min_price"], "price", np.where(dv < line, "volume", np.where(quiet, "quiet", "scanned"))))
    r["why"] = why
    sp_ = pd.Timestamp(split)

    def one(g):
        out = {}
        for k, m in (("train", g["signal_date"] < sp_), ("oos", g["signal_date"] >= sp_)):
            x = g.loc[m, "ret"]
            out[k] = {"n": int(len(x)), "win_rate": round(float((x > 0).mean()), 4) if len(x) else None,
                      "avg_ret": round(float(x.mean()), 5) if len(x) else None,
                      "days": int(g.loc[m, "signal_date"].nunique())}
        return out
    base = one(r[r["why"] == "scanned"])
    names = {"price": f"priced ${LEFT_OUT['min_price']:.0f} to ${f0['min_price']:.0f}",
             "volume": f"trading ${LEFT_OUT['min_dv_stock'] / 1e6:.0f}M to ${f0['min_dv_stock'] / 1e6:.0f}M a day",
             "leveraged": "leveraged ETFs",
             "quiet": f"moving under {100 * float(f0.get('min_atr_pct') or 0):.1f}% of their price a day"}
    groups, worth, parts = {}, [], []
    for k, label in names.items():
        g = one(r[r["why"] == k])
        ok = all((g[p]["n"] or 0) >= LEFT_OUT["min_n"] and g[p]["win_rate"] is not None and base[p]["win_rate"] is not None
                 and g[p]["win_rate"] >= base[p]["win_rate"] - LEFT_OUT["gap"]
                 and (g[p]["avg_ret"] or 0) >= 0.5 * (base[p]["avg_ret"] or 0) > 0
                 for p in ("train", "oos"))
        groups[k] = {**g, "label": label, "worth_adding": bool(ok)}
        if ok:
            worth.append(label)
        if g["oos"]["n"] or g["train"]["n"]:
            f_ = lambda d: f"{100 * d['win_rate']:.0f}% of {d['n']}" if d["n"] else "none"
            parts.append(f"{label} {f_(g['train'])} / {f_(g['oos'])}")
    f_ = lambda d: f"{100 * d['win_rate']:.0f}% of {d['n']}" if d["n"] else "none"
    text = ("Names the scan leaves out, re-checked (A+ setups there, 2008-2021 / 2022-now): " + ("; ".join(parts) or "none had setups")
            + f"; the names it scans: {f_(base['train'])} / {f_(base['oos'])}. "
            + (("Kept up in both periods: " + ", ".join(worth) + ". Replay the desk with that line moved before changing it.") if worth
               else "None kept up in both periods, so the lines stay."))
    log(text)
    return {"scanned": base, "groups": groups, "worth_adding": worth, "text": text,
            "relaxed": {k: LEFT_OUT[k] for k in ("min_price", "min_dv_stock", "min_dv_etf")}}


def run_tiers(data_dir, state_dir, out_dir, split="2022-01-01", log=print, now=None, params_path=None) -> dict:
    """Weekly tier check. Replays the live setup (or the just-recalibrated one in params_path, a doc_params.json)
    on every ticker in the feed and decides how the extension tier trades: the most permissive of "on",
    "aplus_only", "aplus_bull" (each at the largest position size that passes) whose checks all pass, else "off"
    (see TIERS). Writes tiers_report.json and tiers.json (the block for params["tiers"]); with params_path, also
    adds the block and a changelog line to that file, so the weekly recalibration saves them together."""
    from .scan import load_params
    now = now or cal.now_pt()
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state = load_state(state_dir)
    pdoc = None
    if params_path and pathlib.Path(params_path).exists():
        from . import bigdoc as BD   # Dec 6, 2026: a doc_params.json may be a main document saved against detail documents
        pdoc = BD.read_params_file(json.loads(pathlib.Path(params_path).read_text()),
                                   BD.saved_params(load_collection(state_dir, "strategy"))[1])
        P = S.params_with_defaults(pdoc.get("params") or pdoc)
    else:
        P = load_params(state, None)
    pm = (P.get("models") or {}).get("_pooled")
    info = D.universe_info(data_dir)
    uni = {k: info.get(k) for k in ("n", "core", "ext", "ext_stocks", "built", "source")}
    stamp = now.isoformat(timespec="seconds")
    if not info.get("ext"):
        block = {"ext": {"status": "off", "size_mult": 1.0, "checked": stamp, "by": "weekly tier check",
                         "reason": "The data feed has no wider list right now, so only the original list trades.", "universe": uni}}
    elif not (pm and pm.get("kind") == "pooled") or not (P.get("grading") or {}).get("aplus_score"):
        raise SystemExit("live params have no pooled model or A+ bar: run the weekly recalibration first")
    else:
        log(ensure_swap())
        w = D.load_history(data_dir, tier=None)
        ind = I.compute(w, D.load_universe(data_dir))
        log(f"history: {w['close'].shape[0]} days x {w['close'].shape[1]} tickers (both tiers)")
        P_all = copy.deepcopy(P)
        P_all["tiers"] = {"ext": {"status": "on"}}   # the replay needs the tier's signals whatever its status
        P_all["tiers_live"] = {}
        # one strategy's plan at a time (Nov 21, 2026: building every plan first ran an 8 GB machine out of memory)
        base = S.base_masks(ind, P_all)
        trs = []
        for n, sp in P_all["strategies"].items():
            if not sp.get("enabled", True):
                continue
            pl = S.build(n, ind, P_all, base)
            if pl is None:
                continue
            tr_ = B.simulate(pl, ind, P_all, include_unfilled=True)
            del pl
            if not tr_.empty:
                trs.append(tr_)
            gc.collect()
        del base
        t = mark_entry(_score_live(pd.concat(trs, ignore_index=True), pm, P_all), P_all)
        t["tier"] = t["ticker"].map(ind["tier"]).fillna("core").values
        del trs
        gc.collect()
        try:  # a check on the scan's fixed lines: it must never cost the tier check
            left_out = left_out_check(ind, P_all, pm, t, split, log=log)
        except Exception as ex:
            left_out = {"error": repr(ex)[:200], "text": f"The check of the names the scan leaves out failed this time ({ex!r})."[:240]}
            log(left_out["text"])
        del ind, w
        post = t[t["signal_date"] >= pd.Timestamp(split)]
        G = P["grading"]
        st_ = state.get("settings") or {}
        desk_min = int(st_.get("min_setups_week", 5))
        acct = {"max_open": int(st_.get("max_open_positions") or P["risk"]["max_open"]),
                "risk_pct": float(st_.get("risk_pct") or P["risk"]["risk_pct"]),
                "max_position_pct": float(st_.get("max_position_pct") or P["risk"]["max_position_pct"])}
        rows = _tier_rows(post, G)
        # strategy by strategy first: one that works on the original list but clearly not on the wider one (100+ A+
        # setups there, 5+ points behind its own A+ setups on the original list) does not trade the wider list
        excl = {}
        for n_, e_ in rows["ext"]["by_strategy"].items():
            c_ = rows["core"]["by_strategy"].get(n_) or {}
            if e_.get("trades", 0) >= TIERS["strat_min"] and c_.get("trades", 0) >= 30 \
                    and (e_.get("win_rate") or 0) < (c_.get("win_rate") or 0) - TIERS["strat_gap"]:
                excl[n_] = (f"its A+ setups on the wider list won {100 * e_['win_rate']:.0f}% of {e_['trades']} against "
                            f"{100 * c_['win_rate']:.0f}% of {c_['trades']} on the original list")
        if excl:
            post = post[~((post["tier"] == "ext") & post["strategy"].isin(list(excl)))]
            rows_all, rows = rows, _tier_rows(post, G)
            rows["ext"]["by_strategy_before_exclusions"] = rows_all["ext"]["by_strategy"]
            log("  not on the wider list: " + "; ".join(f"{k} ({v})" for k, v in excl.items()))
        slim = lambda d: {k: d.get(k) for k in ("aplus", "topups", "sent", "sent_late", "weeks_at_min", "setups_per_week", "account")}
        core = desk_replay(_tier_pool(post, G, "off", 1.0), G, desk_min, acct)
        tried, pick = [], None
        rows0, add_pick = rows, 0.0   # rows0: at the desk's own A+ bar, for the record
        for add in TIER_PWIN_ADDS:
            rows_a = rows0 if add == 0 else _tier_rows(post, G, add=add)
            own_fail = False
            for status in (("on", "aplus_only", "aplus_bull") if add == 0 else ("aplus_only", "aplus_bull")):
                for mult in TIER_MULTS:
                    d = desk_replay(_tier_pool(post, G, status, mult, add), G, desk_min, acct)
                    checks = tier_checks(rows_a, core, d)
                    ok = all(c["ok"] for c in checks)
                    tried.append({"status": status, "size_mult": mult, "pwin_add": add, "ok": ok,
                                  "missed": [c["label"] for c in checks if not c["ok"]], "desk": slim(d)})
                    log(f"  {status} x{mult}{f' bar +{add:.2f}' if add else ''}: {'passes' if ok else 'misses ' + '; '.join(tried[-1]['missed'])}")
                    if ok:
                        pick = (status, mult, checks, d)
                        break
                    own_fail = any(c["key"].startswith("aplus_") and not c["ok"] for c in checks)
                    if own_fail:
                        break   # its own A+ setups fail at this bar: no size or status fixes that, a higher bar may
                if pick or own_fail:
                    break
            if pick:
                rows, add_pick = rows_a, add
                break
            if (rows_a["ext"]["aplus"].get("trades") or 0) < TIERS["min_aplus"]:
                break   # too few setups left to judge: a higher bar only leaves fewer
        ea, ca = rows["ext"]["aplus"], rows["core"]["aplus"]
        own = (f"its A+ setups won {100 * (ea['win_rate'] or 0):.1f}% of {ea['trades']} on tickers the model was never tuned on "
               f"(original list: {100 * (ca['win_rate'] or 0):.1f}% of {ca['trades']})")
        if add_pick:
            e0 = rows0["ext"]["aplus"]
            pw_ = float(G["aplus_pwin"])
            own = (f"at the desk's own A+ bar its setups won {100 * (e0['win_rate'] or 0):.1f}% of {e0['trades']} on tickers the model "
                   f"was never tuned on, behind the original list's {100 * (ca['win_rate'] or 0):.1f}% of {ca['trades']}, so it gets a "
                   f"higher bar (model win odds of {100 * (pw_ + add_pick):.0f}%+ instead of {100 * pw_:.0f}%+), where they won "
                   f"{100 * (ea['win_rate'] or 0):.1f}% of {ea['trades']}")
        if pick:
            status, mult, checks, d = pick
            how = {"on": "trades like the original list", "aplus_only": "sends A+ setups only (no weekly top-ups)",
                   "aplus_bull": "sends A+ setups only, and only while SPY is above its 200-day average"}[status]
            size = "" if mult >= 1 else f", at {round(100 * mult)}% of the usual position size"
            less, seen_ = [], set()
            for x in [y for y in tried if y.get("pwin_add", 0) == add_pick]:   # one line per looser way at the bar chosen
                if not x["ok"] and x["status"] != status:
                    seen_.add(x["status"])
                    less = [y for y in less if y["status"] != x["status"]] + [x]
            if mult < 1:
                less += [x for x in tried if not x["ok"] and x["status"] == status and x.get("pwin_add", 0) == add_pick][:1]
            why = (" Looser ways were replayed first and missed: " + "; ".join(
                f"{S.TIER_LABEL[x['status']]}{' at any size' if x['status'] != status else ' at full size'} "
                f"({', '.join(m[0].lower() + m[1:] for m in x['missed'])})" for x in less) + ".") if less else ""
            reason = (f"The wider list {how}{size}: {own}, and the desk replayed with it kept its win rates, growth and drawdown "
                      f"(account growth {100 * (d['account'].get('cagr') or 0):.1f}% a year vs {100 * (core['account'].get('cagr') or 0):.1f}%, "
                      f"worst drawdown {100 * (d['account'].get('max_dd') or 0):.1f}% vs {100 * (core['account'].get('max_dd') or 0):.1f}%).{why}")
        else:
            status, mult, d = "off", 1.0, None
            checks = tier_checks(rows, core, tried[-1]["desk"]) if tried else []
            hi = max((x.get("pwin_add", 0) for x in tried), default=0)
            reason = (f"The wider list stays paused: {own}, but no way of trading it kept the desk's results"
                      + (f", even with its own A+ bar raised by up to {100 * hi:.0f} points of model win odds" if hi else "")
                      + f" (last tried: {S.TIER_LABEL[tried[-1]['status']]} missed {', '.join(m[0].lower() + m[1:] for m in tried[-1]['missed'])})." if tried else
                      "The wider list stays paused: nothing could be replayed.")
        if excl and status != "off":
            reason += (" Strategies that sit out on the wider list: " + "; ".join(
                f"{S.meta(k, P)['label']} ({v})" for k, v in excl.items()) + ".")
        block = {"ext": {"status": status, "size_mult": mult, "pwin_add": float(add_pick) if status != "off" else 0.0,
                         "checked": stamp, "by": "weekly tier check", "reason": reason,
                         "excluded": excl, "checks": checks, "tiers": rows, "tried": [{k: v for k, v in x.items() if k != "desk"} for x in tried],
                         "desk": {"core": slim(core), "with_ext": slim(d) if d else None}, "universe": uni}}
        if add_pick and status != "off":
            block["ext"]["tiers_at_desk_bar"] = {"ext": {k: rows0["ext"].get(k) for k in ("aplus", "aplus_late")}}
        block["ext"]["left_out"] = left_out
        block["ext"]["reason"] = reason = reason + " " + left_out["text"]
        log(f"extension tier: {status} x{mult}{f' bar +{add_pick:.2f}' if add_pick else ''}. {reason}")
    line = "Wider list (weekly tier check): " + block["ext"]["reason"]
    (out / "tiers.json").write_text(json.dumps(block, default=str))
    prev = ((P.get("tiers") or {}).get("ext") or {})
    changed = ((prev.get("status"), prev.get("size_mult"), float(prev.get("pwin_add") or 0))
               != (block["ext"]["status"], block["ext"].get("size_mult"), float(block["ext"].get("pwin_add") or 0)))
    live_doc = state.get("params_doc") or {}
    base = None if pdoc is not None else copy.deepcopy(live_doc.get("params") or live_doc)
    tgt = (pdoc.get("params") if isinstance(pdoc.get("params"), dict) else pdoc) if pdoc is not None else base
    # Hold windows (Dec 12, 2026; see holds.py): checked here because this step runs in the weekly recalibration and
    # in every checks run, on the parameters about to be saved, so a change is saved with them and through the gate.
    hold_line, hold_rep, limit_line, limit_rep, ind_c = None, None, None, None, None
    if tgt and (tgt.get("models") or {}).get("_pooled") and (tgt.get("grading") or {}).get("aplus_score"):
        try:
            from . import holds as HO
            w = ind = None                                   # the wide-list frames are no longer needed
            gc.collect()
            st_h = state.get("settings") or {}
            Pc = S.params_with_defaults(copy.deepcopy(tgt))
            acct_h = {"max_open": int(st_h.get("max_open_positions") or Pc["risk"]["max_open"]),
                      "risk_pct": float(st_h.get("risk_pct") or Pc["risk"]["risk_pct"]),
                      "max_position_pct": float(st_h.get("max_position_pct") or Pc["risk"]["max_position_pct"])}
            ind_c = I.compute(D.load_history(data_dir), D.load_universe(data_dir))
            hold_rep = HO.check(ind_c, Pc, int(st_h.get("min_setups_week", 5)), acct_h, split, now, log)
            for n_, h_ in (hold_rep.get("holds") or {}).items():
                HO.set_hold(tgt, n_, h_, stamp)
            hold_line = hold_rep.get("line")
            (out / "holds_report.json").write_text(json.dumps(hold_rep, indent=1, default=str))
        except Exception as e:   # the tier check's own result is still saved
            hold_line = f"Hold windows could not be checked in this run ({type(e).__name__}: {str(e)[:160]}); they stay as they are."
            log(hold_line)
        # Buy limits (Dec 17, 2026; see limits.py): the same place and the same gate, after the holds, on the
        # parameters with any hold change already in them.
        try:
            from . import limits as LM
            w = ind = None
            gc.collect()
            st_h = state.get("settings") or {}
            Pl = S.params_with_defaults(copy.deepcopy(tgt))
            acct_l = {"max_open": int(st_h.get("max_open_positions") or Pl["risk"]["max_open"]),
                      "risk_pct": float(st_h.get("risk_pct") or Pl["risk"]["risk_pct"]),
                      "max_position_pct": float(st_h.get("max_position_pct") or Pl["risk"]["max_position_pct"])}
            if ind_c is None:
                ind_c = I.compute(D.load_history(data_dir), D.load_universe(data_dir))
            limit_rep = LM.check(ind_c, Pl, int(st_h.get("min_setups_week", 5)), acct_l, split, now, log)
            for n_, k_ in (limit_rep.get("limits") or {}).items():
                LM.set_limit(tgt, n_, k_, stamp)
            limit_line = limit_rep.get("line")
            (out / "limits_report.json").write_text(json.dumps(limit_rep, indent=1, default=str))
        except Exception as e:
            limit_line = f"Buy limits could not be checked in this run ({type(e).__name__}: {str(e)[:160]}); they stay as they are."
            log(limit_line)
        # Strategy coverage (Dec 18, 2026; see coverage.py): which live strategies send A+ setups and top-ups, and in
        # which market conditions, on the parameters as they now stand. For the Strategy lab; changes nothing.
        try:
            from . import coverage as CV
            if ind_c is None:
                ind_c = I.compute(D.load_history(data_dir), D.load_universe(data_dir))
            st_c = state.get("settings") or {}
            Pc = S.params_with_defaults(copy.deepcopy(tgt))
            acct_c = {"max_open": int(st_c.get("max_open_positions") or Pc["risk"]["max_open"]),
                      "risk_pct": float(st_c.get("risk_pct") or Pc["risk"]["risk_pct"]),
                      "max_position_pct": float(st_c.get("max_position_pct") or Pc["risk"]["max_position_pct"])}
            tgt["coverage"] = CV.build(ind_c, Pc, split, int(st_c.get("min_setups_week", 5)), acct_c, now, tgt.get("coverage"))
            cv = tgt["coverage"]
            log(f"Coverage: {cv['active']} live strategies, {cv['sends_aplus']} send A+ setups, {cv['sends_topups']} send top-ups.")
        except Exception as e:
            log(f"Strategy coverage could not be built in this run ({type(e).__name__}: {str(e)[:160]}); the last one stays.")
    extra_lines = [x for x in (hold_line, limit_line) if x]
    (out / "tiers_report.json").write_text(json.dumps({"tiers": block, "changelog": " ".join([line] + extra_lines),
                                                       "holds": {k: (hold_rep or {}).get(k) for k in ("adopted", "holds", "proposed")},
                                                       "limits": {k: (limit_rep or {}).get(k) for k in ("adopted", "limits", "proposed")}},
                                                      indent=1, default=str))
    if pdoc is not None:  # the weekly recalibration's document: add the block, it is saved with everything else
        tgt["tiers"] = block
        if isinstance(pdoc.get("changelog_entry"), list):
            pdoc["changelog_entry"].append(line)
            pdoc["changelog_entry"].extend(extra_lines)
        if pathlib.Path(params_path).name == "doc_params.json":   # saved as it will be written (whole, or against details)
            _save_params_doc(pathlib.Path(params_path).parent, pdoc, state_dir)
        else:
            pathlib.Path(params_path).write_text(json.dumps(pdoc, default=str))
    else:  # run on its own: the live params with the block added, ready to save as strategy/params
        if base:
            base["tiers"] = block
            base["version"], base["updated"] = int(time.time()), stamp
            _save_params_doc(out, {"params": base, "updated_at": stamp,
                                   "changelog_entry": [line] + extra_lines}, state_dir)
    return {"status": block["ext"]["status"], "size_mult": block["ext"].get("size_mult"),
            "pwin_add": block["ext"].get("pwin_add", 0.0), "changed": bool(changed),
            "reason": block["ext"]["reason"], "changelog": line, "holds": hold_line, "limits": limit_line}


# ----------------------------------------------------------------------------- own-record (standalone) A+ strategies
# See model.apply_standalone. A strategy is graded on its own record only while that record is A+ grade by every
# measure below, in both the design years and the unseen years, counted by signal day as well as by trade
# (setups fired on the same day rise and fall together, so 1,500 trades on 50 days are 50 pieces of evidence).
STANDALONE = {"win": 0.75,          # win rate, 2008-2021 and 2022-now, in each market condition it trades
              "day_win": 0.75,      # the same with every signal day counting once
              "oos_trades": 300, "oos_days": 40, "train_days": 80,
              "cond_trades": 100,   # trades in a market condition (each period) before it can trade there
              "oos_pf": 1.4, "oos_avg": 0.004,
              "train_pf": 1.30, "train_avg": 0.002,   # the payoff must be there in 2008-2021 too (the live rule's own floors)
              "year_win": 0.60, "year_days": 5,   # no calendar year with 5+ signal days below 60%
              "haircut": 0.02, "p_cap": 0.80}     # win estimate shown and graded on: the weakest measure minus 2 points


def _pf_at_least(st: dict, need: float) -> bool:
    """Profit factor check; no losing trade at all (profit factor undefined) passes when the average is positive."""
    pf = st.get("profit_factor")
    return (pf is None and (st.get("avg_ret") or 0) > 0 and (st.get("trades") or 0) > 0) or (pf or 0) >= need


def _day_win(f: pd.DataFrame):
    if f.empty:
        return None
    return float(f.groupby("signal_date")["ret"].apply(lambda x: float((x > 0).mean())).mean())


def standalone_record(tr: pd.DataFrame, split) -> dict:
    """Does this strategy's own tested record make its setups A+ (see STANDALONE)? Returns
    {"ok", "p", "conditions", "checks", "record", "note"}."""
    q = STANDALONE
    split = pd.Timestamp(split)
    f = tr[tr["filled"] & tr["ret"].notna()]
    out = {"ok": False, "p": None, "conditions": [], "checks": [], "record": {}, "note": ""}
    if f.empty or not {"spy_above200", "vix_ratio", "spy_ret5"} <= set(f.columns):
        return out
    f = _with_conditions(f) if "condition" not in f.columns else f

    def win(g):
        return float((g["ret"] > 0).mean()) if len(g) else None
    conds = []
    for c, g in f.groupby("condition"):
        a, b = g[g["signal_date"] < split], g[g["signal_date"] >= split]
        if len(a) >= q["cond_trades"] and len(b) >= q["cond_trades"] and win(a) >= q["win"] and win(b) >= q["win"] \
                and _pf_at_least(_trade_stats(b), 1.25):
            conds.append(str(c))
    if not conds:
        out["checks"] = [{"key": "conditions", "label": f"A market condition where it won {round(100 * q['win'])}%+ in both periods "
                          f"({q['cond_trades']}+ trades each)", "value": None, "ok": False}]
        return out
    g = f[f["condition"].isin(conds)]
    a, b = g[g["signal_date"] < split], g[g["signal_date"] >= split]
    sa_, sb_ = _trade_stats(a), _trade_stats(b)
    da, db = a["signal_date"].nunique(), b["signal_date"].nunique()
    dwa, dwb = _day_win(a), _day_win(b)
    yrs = []
    for y, x in g.groupby(g["signal_date"].dt.year):
        if x["signal_date"].nunique() >= q["year_days"]:
            yrs.append((int(y), win(x)))
    worst = min(yrs, key=lambda t: t[1]) if yrs else None

    def chk(key, label, value, need, ok):
        return {"key": key, "label": label, "value": value, "need": need, "ok": bool(ok)}
    checks = [
        chk("train_win", "Win rate 2008-2021", sa_.get("win_rate"), f">= {round(100 * q['win'])}%", (sa_.get("win_rate") or 0) >= q["win"]),
        chk("oos_win", "Win rate 2022-now (unseen data)", sb_.get("win_rate"), f">= {round(100 * q['win'])}%", (sb_.get("win_rate") or 0) >= q["win"]),
        chk("train_day_win", "Win rate by signal day 2008-2021", round(dwa, 4) if dwa is not None else None, f">= {round(100 * q['day_win'])}%", (dwa or 0) >= q["day_win"]),
        chk("oos_day_win", "Win rate by signal day 2022-now", round(dwb, 4) if dwb is not None else None, f">= {round(100 * q['day_win'])}%", (dwb or 0) >= q["day_win"]),
        chk("oos_trades", "Trades 2022-now", sb_.get("trades", 0), f">= {q['oos_trades']}", sb_.get("trades", 0) >= q["oos_trades"]),
        chk("oos_days", "Signal days 2022-now", int(db), f">= {q['oos_days']}", db >= q["oos_days"]),
        chk("train_days", "Signal days 2008-2021", int(da), f">= {q['train_days']}", da >= q["train_days"]),
        # Nov 16, 2026: a calm-market momentum idea won 78% in 2008-2021 with profit factor 1.2 and six years that
        # lost money on average, and passed every check here. A+ means the payoff as well as the win rate, in both periods.
        chk("train_pf", "Profit factor 2008-2021", sa_.get("profit_factor"), f">= {q['train_pf']:.2f}", _pf_at_least(sa_, q["train_pf"])),
        chk("train_avg", "Average trade 2008-2021", sa_.get("avg_ret"), f">= +{100 * q['train_avg']:.1f}%", (sa_.get("avg_ret") or 0) >= q["train_avg"]),
        chk("oos_pf", "Profit factor 2022-now", sb_.get("profit_factor"), f">= {q['oos_pf']}", _pf_at_least(sb_, q["oos_pf"])),
        chk("oos_avg", "Average trade 2022-now", sb_.get("avg_ret"), f">= +{100 * q['oos_avg']:.1f}%", (sb_.get("avg_ret") or 0) >= q["oos_avg"]),
        chk("worst_year", "Weakest calendar year" + (f" ({worst[0]})" if worst else ""), round(worst[1], 4) if worst else None,
            f">= {round(100 * q['year_win'])}%", worst is None or worst[1] >= q["year_win"]),
    ]
    ok = all(c["ok"] for c in checks)
    keys = ("trades", "win_rate", "avg_ret", "profit_factor")
    rec = {"conditions": conds, "train": {**{k: sa_.get(k) for k in keys}, "days": int(da), "day_win": round(dwa, 4) if dwa is not None else None},
           "oos": {**{k: sb_.get(k) for k in keys}, "days": int(db), "day_win": round(dwb, 4) if dwb is not None else None},
           "worst_year": {"year": worst[0], "win_rate": round(worst[1], 4)} if worst else None}
    out.update(checks=checks, record=rec, conditions=conds)
    if ok:
        pv = min(q["p_cap"], min(sa_["win_rate"], sb_["win_rate"], dwa, dwb) - q["haircut"])
        where = " and ".join(S.CONDITION_PLURAL[c] for c in conds)
        out.update(ok=True, p=round(float(pv), 3), note=(
            f"A+ on this strategy's own tested record in {where}: its setups won {100 * sb_['win_rate']:.0f}% of "
            f"{sb_['trades']:,} on unseen 2022-now data ({db} signal days) and {100 * sa_['win_rate']:.0f}% of {sa_['trades']:,} "
            f"in 2008-2021, so it is graded on that record rather than on the pooled model's score."))
    return out


# ----------------------------------------------------------------------------- daily promotion check
# Nov 12, 2026: research found candidates every day but they waited for Saturday, so a strong idea found on a
# Monday sat out the whole week. The daily promotion check puts a candidate live the next trading day when
# replaying the desk with it (live model and bars unchanged, so nothing else about the alerts moves) keeps the
# A+ and top-up win rates, keeps the weekly coverage and grows the simulated account faster. Win rate first:
# any drop beyond half a point in a win rate blocks it, whatever the growth.
# own_min / own_min_days (Nov 18, 2026): a candidate's own setups in the desk replay must number 60+ on 30+ signal days.
# At 30 setups a mid-week check put Bearish Engulfing Day Bought as a Dip live on 39 setups (82% won, raw rule 62%,
# growth +0.2 points a year): 39 results cannot tell an 82% strategy from a 70% one, and win rate comes first.
PROMOTE = {"slack_win": 0.005, "slack_weeks": 0.005, "slack_dd": 0.02, "own_min": 60, "own_min_days": 30, "own_slack": 0.01,
           "max_per_day": 2}


def desk_replay(post: pd.DataFrame, G: dict, min_week: int, acct: dict, cal_end=CAL_END, keep_rows: bool = False) -> dict:
    """The desk on 2022-now signals with fixed bars, the way the scanner sends: every A+ setup, plus the weekly
    top-ups to the pace (best-scored first, excluded strategies never), sized like your account."""
    from .research import graded_bars
    s = _one_per_ticker(post)
    sc, pw = float(G["aplus_score"]), float(G["aplus_pwin"])
    ap = s[(s["score"] >= sc) & (s["p"] >= pw)]
    floor, tpw, kind = graded_bars(G)
    if kind == "topup" and not G.get("topups_off"):
        if str(G.get("topup_mode") or "normal") == "tight":
            floor, tpw = max(floor, sc - 8), max(tpw, pw)
        excl = set((G.get("topup_excluded") or {}).keys()) | set((G.get("topup_excluded_live") or {}).keys())
        pk, wk = simulate_topups(s, sc, pw, floor, tpw, min_week, sorted(excl))
    else:  # A+ only: the same replay with no top-up band, for the weekly counts
        pk, wk = simulate_topups(s, sc, pw, float("inf"), 1.0, min_week)
    sent = pd.concat([ap, pk])
    pf = B.portfolio(sent, 5000, int(acct["max_open"]), float(acct["risk_pct"]), float(acct["max_position_pct"]))
    pf.pop("curve", None)
    late = sent[sent["signal_date"] >= pd.Timestamp(cal_end)]
    out = {"aplus": _trade_stats(ap), "topups": _trade_stats(pk), "sent": _trade_stats(sent), "sent_late": _trade_stats(late),
           "weeks_at_min": round(float((wk >= min_week).mean()), 4) if len(wk) else 0.0,
           "setups_per_week": round(len(sent) / max(1, len(wk)), 2),
           "account": {k: pf.get(k) for k in ("cagr", "max_dd", "win_rate", "trades", "final")},
           "by_strategy": {n: _trade_stats(g) for n, g in sent.groupby("strategy")}}
    if keep_rows:  # for the promotion gate's like-for-like top-up check and the coverage view; keys starting "_" are never saved
        cols = [c for c in ("ticker", "signal_date", "filled", "ret", "strategy", "condition") if c in sent.columns]
        out["_topups"] = pk[cols].copy()
        out["_aplus"] = ap[cols].copy()
    return out


ADOPT = {"slack_win": 0.005, "slack_growth": 0.005, "slack_weeks": 0.02, "slack_dd": 0.02}


def ensure_swap(gb: int = 8, path: str = "/tmp/sd_swapfile", meminfo: str = "/proc/meminfo") -> str:
    """The tier check loads every ticker in the feed (about 2,000) and peaks near the memory of an 8 GB run machine;
    on Sat Nov 21, 2026 it was killed on its first try and the run had to add swap by hand. Adds a swap file when
    there is little memory and no swap. Never raises: it returns a line for the log."""
    try:
        info = {}
        for ln in open(meminfo):
            k, v = ln.split(":", 1)
            info[k] = int(v.split()[0]) // 1024   # MB
        if info.get("SwapTotal", 0) >= 2048 or info.get("MemAvailable", 0) >= 14_000:
            return f"memory: {info.get('MemAvailable')} MB free, {info.get('SwapTotal')} MB swap; nothing to add"
        import subprocess
        cmds = [["fallocate", "-l", f"{gb}G", path], ["chmod", "600", path], ["mkswap", path], ["swapon", path]]
        for c in cmds:
            r = subprocess.run(c, capture_output=True, text=True)
            if r.returncode != 0:
                return f"memory: could not add swap ({' '.join(c)}: {(r.stderr or r.stdout).strip()[:120]}); going on without it"
        return f"memory: added {gb} GB of swap at {path} ({info.get('MemAvailable')} MB was free)"
    except Exception as ex:
        return f"memory: swap check skipped ({ex!r})"[:200]


def live_variant_stats(report: dict, ind: dict, P_live: dict, split, log=print) -> list:
    """When the live setup is kept, a strategy's report entry must describe the variant that keeps trading, not the
    refit's. Nov 21, 2026: ETF Close-at-Low Snapback's refit picked a limit-order variant that failed the 8-point
    check (76.6% -> 66.9%) and the weekly sanity check nearly switched off the live buy-at-the-close variant
    (76.2% / 73.0%, profit factor 1.48). Each live strategy whose parameters differ from the refit's is re-tested
    as it is live; the refit's figures move to rec["refit"]. Returns the names re-tested."""
    done = []
    live_s = P_live.get("strategies") or {}
    names = [n for n, rec in (report.get("strategies") or {}).items()
             if rec.get("enabled") and not rec.get("custom") and n in live_s
             and _variant_differs(rec.get("variant"), live_s[n])]
    if not names:
        return done
    try:
        plans = S.all_plans(ind, P_live)
    except Exception as ex:
        log(f"live variant re-test unavailable: {ex!r}")
        return done
    sp_ = pd.Timestamp(split)
    for n in names:
        if n not in plans:
            continue
        try:
            tr = B.simulate(plans[n], ind, P_live, include_unfilled=True)
            rec = report["strategies"][n]
            rec["refit"] = {k: rec.get(k) for k in ("variant", "train", "test_oos", "all", "checks")}
            st_tr, st_te = B.stats(tr[tr["signal_date"] < sp_]), B.stats(tr[tr["signal_date"] >= sp_])
            enabled, checks, _ = S.enable_checks(st_tr, st_te)
            rec.update(train=st_tr, test_oos=st_te, all=B.stats(tr), checks=checks, stats_of="live variant",
                       variant={k: v for k, v in live_s[n].items() if k not in ("enabled", "paused_reason")},
                       live_variant_passes=bool(enabled))
            done.append(n)
            log(f"  {n}: live variant re-tested ({st_tr.get('win_rate')} / {st_te.get('win_rate')})")
        except Exception as ex:
            log(f"  {n}: live variant re-test failed: {ex!r}")
    return done


def _variant_differs(variant, live: dict) -> bool:
    if not isinstance(variant, dict):
        return False
    return any(live.get(k) != v for k, v in variant.items() if k not in ("enabled", "paused_reason"))


def live_replay(ind: dict, P_live: dict, split, min_week: int, acct: dict, return_trades: bool = False):
    """The desk as it stands (live params, model and bars) replayed on 2022-now signals. return_trades: also the
    scored trades of both periods, for the weekly evidence."""
    pm = P_live["models"]["_pooled"]
    plans = S.all_plans(ind, P_live)
    trs = [B.simulate(plans[n], ind, P_live, include_unfilled=True) for n, sp in P_live["strategies"].items()
           if sp.get("enabled", True) and n in plans]
    trs = [x for x in trs if not x.empty]
    t = mark_entry(_score_live(pd.concat(trs, ignore_index=True), pm, P_live), P_live)
    rep_ = desk_replay(t[t["signal_date"] >= pd.Timestamp(split)], P_live["grading"], min_week, acct)
    return (rep_, t) if return_trades else rep_


def adoption_gate(live: dict, new: dict) -> tuple[bool, list]:
    """Does the recalibrated setup (new) do at least as well as the live one on the same signals? Win rates first
    (A+, every setup sent, and 2024-now), then the weekly coverage (kept when the new setup still reaches the minimum
    in TOPUP_COVER_TARGET of weeks), the growth and the drawdown (see ADOPT)."""
    q = ADOPT

    def row(key, label, a, b, slack):
        lv, nv = (live.get(a) or {}).get(b) if b else live.get(a), (new.get(a) or {}).get(b) if b else new.get(a)
        return {"key": key, "label": label, "live": lv, "new": nv,
                "ok": bool(lv is None or (nv is not None and nv >= lv - slack))}

    def weeks_row():
        # Dec 3, 2026 (win rate first): the weekly minimum is a pace to keep, so a recalibrated setup that still reaches
        # it in TOPUP_COVER_TARGET of weeks passes this line even when the live one reaches it in more. The win rates,
        # the growth and the drawdown are each still checked against the live setup.
        r = row("weeks", "weeks reaching the weekly minimum", "weeks_at_min", None, q["slack_weeks"])
        if not r["ok"] and r["new"] is not None and r["new"] >= TOPUP_COVER_TARGET:
            r.update(ok=True, note=f"still at the minimum in {100 * TOPUP_COVER_TARGET:.0f}%+ of weeks")
        return r
    checks = [row("aplus_win", "A+ win rate", "aplus", "win_rate", q["slack_win"]),
              row("sent_win", "win rate of every setup sent", "sent", "win_rate", q["slack_win"]),
              row("late_win", "win rate of every setup sent, 2024-now", "sent_late", "win_rate", q["slack_win"]),
              weeks_row(),
              row("growth", "simulated account growth a year", "account", "cagr", q["slack_growth"]),
              row("drawdown", "worst drawdown", "account", "max_dd", q["slack_dd"])]
    return all(c["ok"] for c in checks), checks


def promote_gate(base: dict, new: dict, name: str) -> tuple[bool, list]:
    """Checks a replay with the candidate against the replay without it (see PROMOTE)."""
    q = PROMOTE

    def g(d, a, b):
        return (d.get(a) or {}).get(b)

    def no_drop(key, label, a, b, slack):
        bv, nv = g(base, a, b), g(new, a, b)
        ok = bv is None or (nv is not None and nv >= bv - slack)
        return {"key": key, "label": label, "base": bv, "new": nv, "ok": bool(ok)}
    own = new["by_strategy"].get(name) or {"trades": 0}
    ref = g(base, "topups", "win_rate") or g(base, "sent", "win_rate") or 0.0
    bc, nc = g(base, "account", "cagr"), g(new, "account", "cagr")
    bd, nd = g(base, "account", "max_dd"), g(new, "account", "max_dd")
    # Dec 15, 2026: like for like. A candidate whose A+ setups fill a week leaves fewer top-ups to send, and one that
    # sends former top-ups as A+ takes them out of the top-up group. Either way the group that is left can average
    # lower although no trade the desk sends got worse (the calm-bear month-end dip: A+ 82.9% -> 83.6%, every setup
    # sent 81.6% -> 82.6%, weeks at the minimum 96.1% -> 97.3%, top-ups 71.1% -> 70.3% only because calm-bear weeks
    # no longer needed their top-ups). So when the plain comparison fails, the new top-ups are compared with the SAME
    # trades in the old replay (the top-ups both replays send): only top-ups the candidate newly brings in can fail it.
    # The A+ guard and the every-setup guard still judge everything the desk sends.
    tu = no_drop("topup_win", "Weekly top-up win rate 2022-now", "topups", "win_rate", q["slack_win"])
    bt, nt = base.get("_topups"), new.get("_topups")
    if not tu["ok"] and bt is not None and nt is not None and len(bt) and len(nt):
        nk = set(zip(nt["ticker"], nt["signal_date"]))
        both = pd.Series([k in nk for k in zip(bt["ticker"], bt["signal_date"])], index=bt.index)
        f = bt[both.values]
        f = f[f["filled"] & f["ret"].notna()]
        if len(f) >= 50:
            like = round(float((f["ret"] > 0).mean()), 4)
            tu.update(like_for_like=like, same_trades=int(len(f)), no_longer_sent_as_top_ups=int((~both).sum()),
                      ok=bool(tu["new"] is not None and tu["new"] >= like - q["slack_win"]))
    checks = [
        no_drop("aplus_win", "A+ win rate 2022-now", "aplus", "win_rate", q["slack_win"]),
        tu,
        no_drop("sent_win", "Win rate of every setup sent, 2022-now", "sent", "win_rate", q["slack_win"]),
        no_drop("late_win", "Win rate of every setup sent, 2024-now", "sent_late", "win_rate", q["slack_win"]),
        {"key": "weeks", "label": "Weeks reaching the weekly minimum", "base": base["weeks_at_min"], "new": new["weeks_at_min"],
         "ok": new["weeks_at_min"] >= base["weeks_at_min"] - q["slack_weeks"]},
        {"key": "growth", "label": "Simulated account growth a year", "base": bc, "new": nc,
         "ok": nc is not None and (bc is None or nc > bc)},
        {"key": "drawdown", "label": "Worst drawdown", "base": bd, "new": nd,
         "ok": nd is not None and (bd is None or nd >= bd - q["slack_dd"])},
        {"key": "own", "label": f"Its own setups in the replay ({q['own_min']}+ on {q['own_min_days']}+ signal days)",
         "base": round(ref, 4), "new": own,
         "ok": own.get("trades", 0) >= q["own_min"] and (own.get("days") is None or own["days"] >= q["own_min_days"])
         and (own.get("win_rate") or 0) >= ref - q["own_slack"] and (own.get("avg_ret") or 0) > 0},
    ]
    return all(c["ok"] for c in checks), checks


def _score_live(t: pd.DataFrame, pm: dict, P_: dict) -> pd.DataFrame:
    """Scores setups exactly as the scanner grades them (live pooled model; live adjustments only where they make grading stricter)."""
    offs = M.grading_offsets(P_.get("live_adjust"))
    p_, e_, ep_ = M.predict_pooled(pm, t[S.FEATURES], t["strategy"].values, offs)
    p_, sc_, _ = M.apply_standalone(P_, t["strategy"].values, p_, M.score_pooled(p_, ep_), offs)  # own-record strategies
    return t.assign(p=p_, score=sc_)


def _pct(v, signed=False):
    return "n/a" if v is None else (f"{100 * v:+.1f}%" if signed else f"{100 * v:.1f}%")


def run_promote(data_dir, state_dir, out_dir, split="2022-01-01", log=print, now=None, ids=None) -> dict:
    """Daily promotion check (see PROMOTE). Writes promote_report.json always, and doc_params.json (the live
    params with the promoted strategies added, for strategy/params) only when a candidate passes."""
    from .research import latest_results, load_ideas, load_results
    from .scan import load_params
    now = now or cal.now_pt()
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state = load_state(state_dir)
    P = load_params(state, None)
    pm = (P.get("models") or {}).get("_pooled")
    report = {"at": now.isoformat(timespec="seconds"), "promoted": [], "candidates": []}

    def done(note):
        report["note"] = note
        (out / "promote_report.json").write_text(json.dumps(report, indent=1, default=str))
        return report
    if not (pm and pm.get("kind") == "pooled"):
        return done("The live params have no pooled model yet, so promotion waits for the weekly recalibration.")
    G = P["grading"]
    st_ = state.get("settings") or {}
    min_week = int(st_.get("min_setups_week", 5))
    acct = {"max_open": int(st_.get("max_open_positions", P["risk"]["max_open"])),
            "risk_pct": float(st_.get("risk_pct", P["risk"]["risk_pct"])),
            "max_position_pct": float(st_.get("max_position_pct", P["risk"]["max_position_pct"]))}
    ideas, latest = load_ideas(state_dir), latest_results(load_results(state_dir))
    cands = []
    for iid, r in latest.items():
        if (ids and iid not in ids) or r.get("verdict") != "candidate" or iid in P["strategies"]:
            continue
        if not (ideas.get(iid) or {}).get("spec"):
            continue
        key = ((r.get("graded") or {}).get("periods", {}).get("oos", {}).get("win_rate") if r.get("graded_ok") else None) \
            or (r.get("specialist") or {}).get("oos", {}).get("win_rate") or (r.get("oos") or {}).get("win_rate") or 0
        cands.append((float(key), iid, r))
    cands.sort(key=lambda x: -x[0])
    if not cands:
        return done("No research candidate is waiting.")
    split = pd.Timestamp(split)
    w = D.load_history(data_dir)
    ind = I.compute(w, D.load_universe(data_dir))

    def scored(t, P_):
        return mark_entry(_score_live(t, pm, P_), P_)
    plans = S.all_plans(ind, P)
    live = [B.simulate(plans[n], ind, P, include_unfilled=True) for n, sp in P["strategies"].items()
            if sp.get("enabled", True) and n in plans]
    live = [x for x in live if not x.empty]
    if not live:
        return done("The live strategies produced no signals to replay, so nothing was promoted.")
    t_live = scored(pd.concat(live, ignore_index=True), P)
    post = t_live[t_live["signal_date"] >= split]
    base = desk_replay(post, G, min_week, acct, keep_rows=True)
    report["base"] = {k: v for k, v in base.items() if k != "by_strategy" and not k.startswith("_")}
    log(f"desk replay without candidates: A+ {base['aplus']}, top-ups {base['topups']}, weeks at min {base['weeks_at_min']}, "
        f"account {base['account']}")
    P_new, changes, cards = copy.deepcopy(P), [], {}
    for _, iid, r in cands:
        if len(report["promoted"]) >= PROMOTE["max_per_day"]:
            break
        spec = dict(ideas[iid]["spec"])
        variant = r.get("variant") or {}
        if r.get("graded_ok"):
            spec["graded"] = True
            spec.pop("market_conditions", None)
        elif r.get("market_conditions"):
            spec["market_conditions"] = list(r["market_conditions"])
        P_c = copy.deepcopy(P_new)
        P_c.setdefault("custom", {})[iid] = {"spec": spec, "params": variant, "label": spec.get("label"),
                                             "family": spec.get("family"), "about": spec.get("about"), "source": spec.get("source")}
        P_c["strategies"][iid] = R.strategy_entry(spec, variant, True)
        if spec.get("market_conditions"):
            P_c["strategies"][iid]["market_conditions"] = list(spec["market_conditions"])
        try:
            pl = S.build(iid, ind, P_c)
            tr = B.simulate(pl, ind, P_c, include_unfilled=True) if pl is not None else pd.DataFrame()
        except Exception as ex:
            report["candidates"].append({"id": iid, "ok": False, "note": f"could not build its rules: {ex!r}"[:300]})
            continue
        if tr.empty:
            report["candidates"].append({"id": iid, "ok": False, "note": "no signals in the replay"})
            continue
        t_c = scored(tr, P_c)
        post_c = pd.concat([post, t_c[t_c["signal_date"] >= split]], ignore_index=True)
        new = desk_replay(post_c, G, min_week, acct, keep_rows=True)
        ok, checks = promote_gate(base, new, iid)
        lab = spec.get("label") or iid
        sa = None
        if not ok:
            # graded by the pooled model it could not help; is its own record A+ grade (see STANDALONE)? Then replay
            # the desk with its setups sent as A+ in the market conditions where that record holds.
            # Nov 16, 2026: this used to be skipped for a candidate judged on its graded setups. A calm-market idea
            # bought at the close is never a weekly top-up and the pooled model grades none of it A+, so such a
            # candidate added no setups to the replay and was never checked on its own record either. Every
            # candidate now gets both routes; the standards are the same.
            try:
                sa_try = standalone_record(tr, split)
                if sa_try["ok"]:
                    spec_s = {**{k: v for k, v in spec.items() if k != "graded"}, "market_conditions": list(sa_try["conditions"])}
                    P_s = copy.deepcopy(P_new)
                    P_s.setdefault("custom", {})[iid] = {"spec": spec_s, "params": variant, "label": spec.get("label"),
                                                         "family": spec.get("family"), "about": spec.get("about"), "source": spec.get("source")}
                    P_s["strategies"][iid] = R.strategy_entry(spec_s, variant, True)
                    P_s["strategies"][iid]["market_conditions"] = list(sa_try["conditions"])
                    P_s["strategies"][iid]["standalone"] = {"p": sa_try["p"], "conditions": list(sa_try["conditions"]),
                                                            "note": sa_try["note"], "record": sa_try["record"],
                                                            "at": now.isoformat(timespec="seconds")}
                    pl_s = S.build(iid, ind, P_s)
                    tr_s = B.simulate(pl_s, ind, P_s, include_unfilled=True) if pl_s is not None else pd.DataFrame()
                    if not tr_s.empty:
                        t_s = scored(tr_s, P_s)
                        post_s = pd.concat([post, t_s[t_s["signal_date"] >= split]], ignore_index=True)
                        new_s = desk_replay(post_s, G, min_week, acct, keep_rows=True)
                        ok_s, checks_s = promote_gate(base, new_s, iid)
                        log(f"  {iid} on its own record ({', '.join(sa_try['conditions'])}, p {sa_try['p']}): "
                            f"{'PROMOTE' if ok_s else 'not yet'} " + "; ".join(
                                f"{c['key']} {c['base']} -> {c['new'] if c['key'] != 'own' else (c['new'] or {}).get('win_rate')} "
                                f"{'ok' if c['ok'] else 'FAIL'}" for c in checks_s))
                        if ok_s:
                            ok, checks, new, sa, spec, P_c, tr, post_c = True, checks_s, new_s, sa_try, spec_s, P_s, tr_s, post_s
                        else:
                            sa = {**sa_try, "ok": False, "gate": checks_s}
                else:
                    sa = sa_try
            except Exception as ex:
                log(f"  {iid}: own-record check failed: {ex!r}")
        rec = {"id": iid, "label": lab, "ok": ok, "graded": bool(spec.get("graded")),
               "market_conditions": spec.get("market_conditions"), "checks": checks,
               "with": {k: v for k, v in new.items() if k != "by_strategy" and not k.startswith("_")}, "own": new["by_strategy"].get(iid)}
        if sa is not None:
            rec["standalone"] = {k: sa.get(k) for k in ("ok", "p", "conditions", "checks", "record", "gate") if sa.get(k) is not None}
        report["candidates"].append(rec)
        log(f"  {iid}: {'PROMOTE' if ok else 'not yet'} " + "; ".join(f"{c['key']} {c['base']} -> {c['new'] if c['key'] != 'own' else (c['new'] or {}).get('win_rate')} {'ok' if c['ok'] else 'FAIL'}" for c in checks))
        if not ok:
            continue
        filled = tr[tr["filled"] & tr["ret"].notna()]
        st_tr, st_te, st_all = B.stats(tr[tr["signal_date"] < split]), B.stats(tr[tr["signal_date"] >= split]), B.stats(tr)
        mdl = M.fit(filled, split_date=split)
        mdl["avg_hold"] = st_all.get("avg_hold")
        if st_te.get("trades", 0) >= 100:
            mdl["base_rate"] = st_te["win_rate"]
            mdl["avg_win"], mdl["avg_loss"] = st_te["avg_win"], st_te["avg_loss"]
        P_c.setdefault("models", {})[iid] = mdl
        own = new["by_strategy"].get(iid) or {}
        P_c["strategies"][iid]["promoted"] = {
            "at": now.isoformat(timespec="seconds"), "by": "daily promotion check", "graded": bool(spec.get("graded")),
            "research_result": r.get("id"), "replay_without": {k: base[k] for k in ("aplus", "topups", "sent", "weeks_at_min", "account")},
            "replay_with": {k: new[k] for k in ("aplus", "topups", "sent", "weeks_at_min", "account")}, "own": own}
        how = ("judged on its graded setups, the only ones the desk sends" if spec.get("graded") else
               ("graded on its own tested record, so its setups are A+ in "
                f"{' and '.join(S.CONDITION_PLURAL[c] for c in spec['market_conditions'])}: "
                f"{_pct((sa['record'].get('oos') or {}).get('win_rate'))} of {(sa['record'].get('oos') or {}).get('trades')} won on unseen "
                f"2022-now data over {(sa['record'].get('oos') or {}).get('days')} signal days, "
                f"{_pct((sa['record'].get('train') or {}).get('win_rate'))} in 2008-2021") if sa is not None and sa.get("ok") else
               f"trading only in {' and '.join(S.CONDITION_PLURAL[c] for c in spec['market_conditions'])}"
               if spec.get("market_conditions") else
               "it passed its research checks, then the desk replay judged it on the setups the desk would send")
        changes.append(
            f"Promoted {lab} mid-week ({how}). Replaying the desk on 2022-now signals with the live model and bars, adding it: "
            f"A+ win rate {_pct(base['aplus']['win_rate'])} -> {_pct(new['aplus']['win_rate'])}, weekly top-ups "
            f"{_pct(base['topups']['win_rate'])} -> {_pct(new['topups']['win_rate'])}, every setup sent "
            f"{_pct(base['sent']['win_rate'])} -> {_pct(new['sent']['win_rate'])}, weeks reaching {min_week}+ setups "
            f"{_pct(base['weeks_at_min'])} -> {_pct(new['weeks_at_min'])}, simulated account growth "
            f"{_pct(base['account']['cagr'])} -> {_pct(new['account']['cagr'])} a year (worst drawdown "
            f"{_pct(base['account']['max_dd'])} -> {_pct(new['account']['max_dd'])}). Its own setups in the replay: "
            f"{own.get('trades', 0)} on {own.get('days') or 'n/a'} signal days, {_pct(own.get('win_rate'))} won, average "
            f"{_pct(own.get('avg_ret'), True)}. "
            "It trades from the next scan; Saturday's recalibration re-checks it with everything refit.")
        report["promoted"].append({"id": iid, "label": lab, "graded": bool(spec.get("graded")),
                                   "train": {k: st_tr.get(k) for k in ("trades", "win_rate", "avg_ret", "profit_factor")},
                                   "oos": {k: st_te.get(k) for k in ("trades", "win_rate", "avg_ret", "profit_factor")}})
        # its strategy card, so the Strategies tab shows it like every other live strategy until Saturday refits all
        _, raw_checks, _ = S.enable_checks(st_tr, st_te)
        gchk = [c for c in ((r.get("graded") or {}).get("checks") or []) if c["key"].startswith("g_")] if spec.get("graded") else []
        cards[iid] = {"enabled": True, "variant": variant, "train": st_tr, "test_oos": st_te, "all": st_all,
                      "yearly": B.yearly(tr).reset_index().to_dict("records"), "label": lab, "family": spec.get("family"),
                      "checks": ([c for c in raw_checks if c["key"] in ("train_win", "oos_pf", "oos_decay")] + gchk) if spec.get("graded") else raw_checks,
                      "standalone": ({"p": sa["p"], "conditions": list(sa["conditions"]), "record": sa["record"], "checks": sa["checks"]}
                                     if sa is not None and sa.get("ok") else None),
                      "status_reason": (f"Active since {now.strftime('%b %-d')} (daily promotion check): "
                                        + ("judged on its graded setups, the only ones the desk sends. " if spec.get("graded") else "")
                                        + ((sa.get("note") or "") + " " if sa is not None and sa.get("ok") else "")
                                        + f"Replaying the desk with it kept the A+ and top-up win rates and raised simulated "
                                          f"account growth {_pct(base['account']['cagr'])} -> {_pct(new['account']['cagr'])} a year. "
                                          "Saturday's recalibration re-checks it."),
                      "custom": True, "about": spec.get("about"), "source": spec.get("source"), "graded": bool(spec.get("graded")),
                      "rules": R.describe({**spec, "params": variant, "grid": {}}), "market_conditions": spec.get("market_conditions"),
                      "promoted": {"at": now.isoformat(timespec="seconds"), "by": "daily promotion check"}}
        P_new, post, base = P_c, post_c, new
    if not report["promoted"]:
        def why_not(c):
            if not c.get("checks"):
                return f"{c['id']}: {c.get('note')}"
            s_ = f"{c.get('label', c['id'])} missed " + ", ".join(k["label"].lower() for k in c["checks"] if not k["ok"])
            sa_ = c.get("standalone") or {}   # the second route: A+ on its own tested record
            bad = [k["label"].lower() for k in sa_.get("checks") or [] if not k.get("ok")]
            if bad:
                s_ += " (own record: missed " + ", ".join(bad) + ")"
            elif sa_.get("gate"):
                s_ += " (own record is A+ grade, but the desk replayed with those setups missed " + ", ".join(
                    k["label"].lower() for k in sa_["gate"] if not k.get("ok")) + ")"
            return s_
        return done("No candidate passed the promotion check today: " + "; ".join(why_not(c) for c in report["candidates"]) + ".")
    P_new["version"] = int(time.time())
    P_new["updated"] = now.isoformat(timespec="seconds")
    _save_params_doc(out, {"params": P_new, "updated_at": now.isoformat(timespec="seconds"), "changelog_entry": changes}, state_dir)
    from . import bigdoc as BD
    bt_, bt_head, bt_det = BD.load(load_collection(state_dir, "strategy"), "backtest")
    if bt_ and isinstance(bt_.get("strategies"), dict):  # the same document with the new cards added
        bt_ = copy.deepcopy(bt_)
        bt_["strategies"].update(cards)
        bt_ = BD.resplit(bt_, bt_head, bt_det)   # this run can only save the main document
        from . import storage as ST
        for k in ("research_retests", "equity_curve", "conditions"):   # last resort until the weekly run splits it again
            if ST.doc_bytes(bt_) <= ST.DOC_SAFE:
                break
            if bt_.pop(k, None) is not None:
                bt_.setdefault("trimmed", []).append(k)
        bt_.setdefault("promotions", []).append({"at": now.isoformat(timespec="seconds"), "ids": list(cards), "changes": changes})
        (out / "doc_backtest.json").write_text(json.dumps(bt_, default=str))
    report["changes"] = changes
    return done(" ".join(changes))


def pick_group(a: dict) -> str:
    """Where an alert stood when it was sent: one of the first three top picks, next in line, or optional."""
    from .scan import PLACE_FIRST
    try:
        rank = int(a.get("rank")) if a.get("rank") is not None and not a.get("also_qualified") else None
    except (TypeError, ValueError):
        rank = None
    return "optional" if rank is None else ("first" if rank <= PLACE_FIRST else "next")


def pick_scorecard(alerts: list, shadow: list) -> dict:
    """The selection rule tested on live results, every day: how the first three top picks, the next in line and
    the optional A+ setups did on paper (every sent setup, placed or not, graded as if placed exactly as sent).
    Owner, Nov 23, 2026: show the best ones first, and never stop testing: the optional ones are graded too."""
    grp = {str(a.get("id")): pick_group(a) for a in alerts if a.get("grade_kind", "aplus") != "watch"}
    day = {str(a.get("id")): str(a.get("valid_for") or "")[:10] for a in alerts}
    out = {k: {"n": 0, "wins": 0, "ret": 0.0} for k in ("first", "next", "optional")}
    by_day = {}
    for s in shadow:
        g = grp.get(str(s.get("alert_id")))
        if g is None or s.get("status") != "closed":
            continue
        try:
            r = float(s["exit"]) / float(s["fill"]) - 1
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        o = out[g]
        o["n"] += 1
        o["wins"] += int(r > 0)
        o["ret"] += r
        by_day.setdefault(day.get(str(s.get("alert_id")), ""), {"first": [], "below": []})[
            "first" if g == "first" else "below"].append(r)
    for o in out.values():
        n = o["n"]
        o["win_rate"] = round(o["wins"] / n, 3) if n else None
        o["avg_ret"] = round(o.pop("ret") / n, 4) if n else None
        if not n:
            o.pop("ret", None)
    # Dec 2, 2026: the three groups above mix days. Optional setups exist only on crowded days (on Nov 20-Dec 1,
    # washout days whose dips all bounced), while a quiet day has only one or two top picks, so the top picks looked
    # 30 points behind (65% of 20 against 96%) although on the days that had both they earned more (+2.6% against
    # +2.1%, ahead on 5 of 6 days). The ranking is judged inside the same day; quiet days are reported apart.
    f_same, b_same, ahead, days, quiet = [], [], 0, 0, []
    for d, v in by_day.items():
        if v["first"] and v["below"]:
            days += 1
            f_same += v["first"]
            b_same += v["below"]
            ahead += int(np.mean(v["first"]) > np.mean(v["below"]))
        elif v["first"]:
            quiet += v["first"]

    def rec(rs):
        return {"n": len(rs), "wins": sum(r > 0 for r in rs), "win_rate": round(float(np.mean([r > 0 for r in rs])), 3)
                if rs else None, "avg_ret": round(float(np.mean(rs)), 4) if rs else None}
    out["same_day"] = {"days": days, "first_ahead_days": ahead, "first": rec(f_same), "below": rec(b_same)}
    out["quiet_days"] = rec(quiet)
    return out


def pick_scorecard_line(sc: dict, min_n: int = 10) -> str | None:
    names = (("first", "top picks #1-3"), ("next", "next in line"), ("optional", "optional A+ setups"))
    bits = [f"{lab} won {100 * sc[k]['win_rate']:.0f}% of {sc[k]['n']} (average {100 * sc[k]['avg_ret']:+.1f}%)"
            for k, lab in names if (sc.get(k) or {}).get("n", 0) >= min_n]
    if len(bits) < 2:
        return None
    f, o = sc.get("first") or {}, sc.get("optional") or {}
    sd, qd = sc.get("same_day") or {}, sc.get("quiet_days") or {}
    tail = ""
    if sd.get("days"):
        sf, sb = sd["first"], sd["below"]
        tail += (f" On the {sd['days']} day(s) with both, the top picks won {100 * sf['win_rate']:.0f}% of {sf['n']} "
                 f"(average {100 * sf['avg_ret']:+.1f}%) against {100 * sb['win_rate']:.0f}% of {sb['n']} ranked below them "
                 f"(average {100 * sb['avg_ret']:+.1f}%), ahead on {sd['first_ahead_days']} of {sd['days']} days.")
        if qd.get("n"):
            tail += (f" On quiet days with only top picks they won {qd['wins']} of {qd['n']} "
                     f"(average {100 * qd['avg_ret']:+.1f}%).")
        # the rule is up for review only when it loses inside the same day, on enough days to mean something
        if sd["days"] >= 10 and sf["n"] >= 30 and sf["win_rate"] < sb["win_rate"] - 0.05 and sf["avg_ret"] < sb["avg_ret"] \
                and sd["first_ahead_days"] < sd["days"] / 2:
            tail += " The top picks are behind the setups ranked below them inside the same days: the ranking rule is up for review."
    elif f.get("n", 0) >= 30 and o.get("n", 0) >= 30 and f["win_rate"] < o["win_rate"] - 0.05 and f["avg_ret"] < o["avg_ret"]:
        tail = " The top picks are behind the optional ones on both counts: the ranking rule is up for review."
    return "Selection check (every sent setup, graded as if placed): " + "; ".join(bits) + "." + tail


def _review_params_writes(out, writes, state_dir, state, P, changes, now, journal, jid) -> None:
    """The daily review's strategy/params write (into `writes`, its one chunk). Dec 6, 2026: past bigdoc.PARAMS_SPLIT_AT
    the parameters are re-based: new detail documents first and the main document, all in this chunk."""
    from .scan import _write
    from . import bigdoc as BD
    saved_head, _saved_docs = BD.saved_params(load_collection(state_dir, "strategy"))
    rebase_due = (bool(saved_head) and not ((saved_head.get("params") or {}).get("detail_docs"))
                  and BD._b(saved_head) > BD.PARAMS_SPLIT_AT)        # saved whole and grown past the line, unchanged today
    if changes or rebase_due:
        if changes:
            P["version"] = int(time.time())
            P["updated"] = now.isoformat(timespec="seconds")
            doc = {"params": P, "updated_at": now.isoformat(timespec="seconds"),
                   "changelog_entry": changes}
        else:
            doc = copy.deepcopy(state.get("params_doc") or {})
        # Dec 6, 2026: past bigdoc.PARAMS_SPLIT_AT the review re-bases the parameters: new detail documents and the main
        # document in this one chunk (all or nothing), and the detail documents copied into the state folder so the same
        # run's promotion check (which refreshes only strategy/params) finds them.
        head, details = BD.rebase_params(doc, BD.params_detail_id(now))
        for d in details:
            _write(out, writes, "set", "strategy", d["id"], d)     # new documents (a fresh id): no version
            sp = pathlib.Path(state_dir) / "strategy" / f"{d['id']}.json"
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(d, default=str))
        if details:
            journal.setdefault("notes_engine", []).append(
                f"strategy/params re-based: {BD._b(doc):,} bytes whole, saved as a {BD._b(head):,}-byte main document and "
                f"{len(details)} detail document{'s' if len(details) != 1 else ''} ({', '.join(d['id'] for d in details)}).")
            (out / "docs" / "journal" / f"{jid}.json").write_text(json.dumps(journal, default=str))   # the saved entry says so too
        # existing doc: the session reads strategy/params first and fills in if_version
        _write(out, writes, "set", "strategy", "params", head)
        writes[-1]["if_version"] = "VERSION_OF_strategy/params (get it first; omit only if the doc does not exist)"


def run_learning(data_dir, state_dir, out_dir, now=None) -> dict:
    now = now or cal.now_pt()
    out = pathlib.Path(out_dir)
    (out / "docs").mkdir(parents=True, exist_ok=True)
    state = load_state(state_dir)
    from .scan import load_params, _write
    P = load_params(state, None)
    w = D.load_daily(data_dir)
    w, _early = D.drop_unfinished_bars(w, cal.last_completed_session(now))  # a bar counts once its session is over
    ind = I.compute({k: v.iloc[-400:] for k, v in w.items()}, D.load_universe(data_dir))
    alerts = [v["doc"] for v in state["alerts"].values() if v["doc"].get("type") == "entry"]
    shadow = [shadow_outcome(a, ind) for a in alerts]
    sh = pd.DataFrame([s for s in shadow if s.get("status") == "closed"])
    if not sh.empty:
        sh["ret"] = sh["exit"] / sh["fill"] - 1
    trades = [v["doc"] for v in state["trades"].values()]
    from .portfolio import merged_closed_trades
    closed_list = merged_closed_trades(trades)  # a position sold in parts counts once
    closed = pd.DataFrame(closed_list)
    if not closed.empty:
        closed["ret"] = closed["exit_price"].astype(float) / closed["entry_price"].astype(float) - 1
    from . import learnlog as LL
    prev_stats = ((state.get("learning") or {}).get("stats") or {}).get("doc")
    # the watchlist: next-best setups the scans listed but did not send, graded on paper
    scans = [v["doc"] for v in (state.get("scans") or {}).values()]
    watch = LL.watch_from_scans(scans, alerts)
    wshadow = [shadow_outcome(a, ind) for a in watch]
    from . import export as EX
    complete = EX.alerts_complete(state_dir, len(state["alerts"]))  # windowed by date: older months keep what was learned
    stats = LL.stats_doc(prev_stats, alerts, shadow, closed_list, complete, now, watch, wshadow)
    by = {}
    changes, insights = [], []
    for name in P["strategies"]:
        mdl = P.get("models", {}).get(name) or {}
        base = float(mdl.get("base_rate", 0.65))
        s_sub = sh[sh["strategy"] == name] if not sh.empty else pd.DataFrame()
        l_sub = closed[closed["strategy"] == name] if not closed.empty else pd.DataFrame()
        sn, sw = len(s_sub), int((s_sub["ret"] > 0).sum()) if len(s_sub) else 0
        ln, lw = len(l_sub), int((l_sub["ret"] > 0).sum()) if len(l_sub) else 0
        # the permanent record (every month ever graded, live fills double, 6-month half-life)
        n_w, w_w = LL.weighted_record(stats["months"], name, now)
        n_eff, w_eff = int(round(n_w)), int(round(w_w))
        exp_p = np.mean([a.get("win_pct", 100 * base) for a in alerts if a.get("strategy") == name] or [100 * base]) / 100
        old = float(P.get("live_adjust", {}).get(name, {}).get("offset", 0.0))
        new = M.live_offset(base, w_eff, n_eff) if n_eff else 0.0
        by[name] = {"shadow_n": sn, "shadow_wins": sw, "live_n": ln, "live_wins": lw,
                    "expected_win": round(exp_p, 3), "base_rate": base, "offset_old": round(old, 3),
                    "offset_new": round(new, 3), "record_n": n_eff, "record_wins": w_eff,
                    "shadow_avg_ret": round(float(s_sub["ret"].mean()), 4) if sn else None,
                    "live_avg_ret": round(float(l_sub["ret"].mean()), 4) if ln else None}
        if abs(new - old) >= 0.02:
            P.setdefault("live_adjust", {})[name] = {"offset": round(new, 3), "n": n_eff, "wins": w_eff,
                                                     "updated": now.isoformat(timespec="seconds")}
            changes.append(f"{S.meta(name, P)['label']}: win-probability offset {old:+.2f} -> {new:+.2f} "
                           f"(record {w_eff}/{n_eff} weighted vs {base:.0%} backtest).")
        if n_eff >= 25:
            wr = w_eff / n_eff
            if wr < exp_p - 0.12:
                insights.append(f"{S.meta(name, P)['label']} is under-performing: {wr:.0%} live/shadow vs "
                                f"{exp_p:.0%} expected over {n_eff} weighted trades. Scores are being discounted.")
            if wr < 0.5 and P["strategies"][name].get("enabled", True):
                P["strategies"][name]["enabled"] = False
                P["strategies"][name]["paused_reason"] = (f"Paused by live results: {wr:.0%} win rate over {n_eff} weighted "
                                                          f"trades (live fills count double) is below the 50% floor, "
                                                          f"{now.date().isoformat()}.")
                changes.append(f"Paused {S.meta(name, P)['label']}: {wr:.0%} win rate over {n_eff} trades "
                               "is below the 50% floor. It will be re-tested at the weekly recalibration.")
    # A+ setups, weekly top-ups and the watchlist are graded apart; each grade's rules follow its own record
    gs = stats.get("grade_summary") or {}
    G_ = P["grading"]
    exp_ap, exp_tu = G_.get("oos_aplus_win_rate"), LL._expected_topup(G_)

    def _line(g, r, tested):
        if not r.get("n") and not r.get("live_n"):
            return None
        bits = [f"{LL.GRADE_LABEL[g]}: {r['wins']} of {r['n']} graded won" + (f" ({r['win_rate']:.0%}, average {100 * (r['avg_ret'] or 0):+.2f}%)" if r.get("n") else "")]
        if r.get("live_n"):
            bits.append(f"your trades {r['live_wins']} of {r['live_n']}")
        if tested:
            bits.append(f"tested {tested:.0%}")
        if (r.get("weighted_n") or 0) < (LL.APLUS_MIN_N if g == "aplus" else LL.TOPUP_MIN_N) and g != "watch":
            bits.append("too few results yet for the record to change the rules")
        return "; ".join(bits) + "."
    for g, tested in (("aplus", exp_ap), ("topup", exp_tu if G_.get("topup_ok", True) else None), ("watch", None)):
        ln = _line(g, gs.get(g) or {}, tested)
        if ln:
            insights.append(ln)
    pol = LL.topup_policy(stats, G_)
    old_mode = G_.get("topup_mode") if G_.get("topup_mode") in ("normal", "tight", "off") else "normal"
    if pol["mode"] != old_mode:
        G_["topup_mode"] = pol["mode"]
        changes.append(pol["note"] or (f"Weekly top-ups back to their normal rule: their record recovered to "
                                       f"{(pol['record'] or 0):.0%} over {pol['n']:.0f} weighted results."))
    ex_live = LL.topup_strategy_exclusions(stats, G_)
    old_ex = G_.get("topup_excluded_live") or {}
    if set(ex_live) != set(old_ex):
        G_["topup_excluded_live"] = ex_live
        for n_ in set(ex_live) - set(old_ex):
            changes.append(f"{S.meta(n_, P)['label']} sends no top-ups for now: {ex_live[n_]}.")
        for n_ in set(old_ex) - set(ex_live):
            changes.append(f"{S.meta(n_, P)['label']} can send top-ups again: its top-up record recovered.")
    aw = LL.aplus_watch(stats, G_)
    if bool(aw) != bool(G_.get("aplus_watch")):
        if aw:
            G_["aplus_watch"] = aw
            changes.append(aw["note"])
        else:
            G_.pop("aplus_watch", None)
            changes.append("A+ record back in line with its test: the A+ watch is lifted.")
    # the wider list on its own A+ record (the weekly tier check decides how it trades; this can only pause it)
    ext_pol = LL.ext_live_policy(stats, G_)
    old_ext = ((P.get("tiers_live") or {}).get("ext") or {})
    if bool(ext_pol) != bool(old_ext.get("status") == "off"):
        if ext_pol:
            P["tiers_live"] = {"ext": {**ext_pol, "at": now.isoformat(timespec="seconds")}}
            changes.append(ext_pol["reason"])
        else:
            P["tiers_live"] = {}
            changes.append("The wider list's own A+ record is back in line with its test: its pause is lifted.")
    # market conditions: today's, how each grade and strategy has done in it, and live pauses
    mk = ind["market"].iloc[-1]
    cond_today = S.condition_of(mk.get("spy_above200"), mk.get("vix_ratio"), mk.get("spy_ret5"))
    PC = P.get("conditions") or {}
    if cond_today:
        lab = S.CONDITION_LABEL[cond_today]
        bits = []
        for g, nm in (("aplus", "A+"), ("topup", "top-ups")):
            d = ((gs.get(g) or {}).get("by_condition") or {}).get(cond_today) or {}
            if d.get("n"):
                bits.append(f"{nm} {d['wins']} of {d['n']} won here")
        best = [S.meta(n_, P)["label"] for n_ in ((PC.get("best") or {}).get(cond_today) or [])[:3]]
        tested = (PC.get("aplus") or {}).get(cond_today) or {}
        aw_t = [S.meta(n_, P)["label"] for n_, v_ in (PC.get("all_weather") or {}).items()
                if v_.get("all_weather") and ((P.get("strategies") or {}).get(n_) or {}).get("enabled", True)]
        insights.append(f"Today's market: {lab.lower()}. " + (f"Your record in it: {', '.join(bits)}. " if bits else "")
                        + (f"Tested 2022-now in this condition: A+ setups won {100 * tested['win_rate']:.0f}% of {tested['trades']}. " if tested.get("trades") else "")
                        + (f"Strongest strategies here: {', '.join(best)}. " if best else "")
                        + (f"All-weather in testing (they hold up in every condition, so they keep trading in any market): {', '.join(aw_t)}." if aw_t else ""))
    aw_live = LL.all_weather_live(stats)
    aw_lag, feat_gaps = [], []                   # passed to the weak-spot tracker with the other findings
    for n_, v_ in aw_live.items():
        tested_aw = ((PC.get("all_weather") or {}).get(n_) or {}).get("all_weather")
        if v_["all_weather"] and len(v_["tested"]) >= 3:
            insights.append(f"{S.meta(n_, P)['label']} is proving all-weather live: it held up in "
                            f"{', '.join(S.CONDITION_PLURAL[c] for c in v_['tested'])}"
                            + (" (as tested)." if tested_aw else " (testing had it condition-dependent)."))
        elif v_["weak"] and tested_aw:
            aw_lag.append((n_, S.meta(n_, P)["label"], [S.CONDITION_PLURAL[c] for c in v_["weak"]]))
            insights.append(f"{S.meta(n_, P)['label']} tested all-weather but its own record lags in "
                            f"{' and '.join(S.CONDITION_PLURAL[c] for c in v_['weak'])}: watched, paused there only on clear evidence.")
    if PC.get("table"):
        gl = LL.condition_gates_live(stats, PC)
        old_gl = PC.get("gates_live") or {}
        flat = lambda d: {(n_, c_) for n_, v_ in d.items() for c_ in v_}
        if flat(gl) != flat(old_gl):
            P["conditions"]["gates_live"] = gl
            for n_, c_ in sorted(flat(gl) - flat(old_gl)):
                changes.append(f"{S.meta(n_, P)['label']} paused in {S.CONDITION_PLURAL[c_]}: {gl[n_][c_]}.")
            for n_, c_ in sorted(flat(old_gl) - flat(gl)):
                changes.append(f"{S.meta(n_, P)['label']} trades again in {S.CONDITION_PLURAL[c_]}: its record there recovered.")
    journal_grades = {g: {k: v for k, v in (gs.get(g) or {}).items() if k not in ("exits",)} for g in LL.GRADES}
    for g in journal_grades.values():
        g["by_strategy"] = {n_: {k: r.get(k) for k in ("n", "wins", "win_rate", "avg_ret", "live_n", "live_wins")}
                            for n_, r in (g.get("by_strategy") or {}).items()}
    by_cond = {n_: r.get("by_condition") for n_, r in (stats.get("summary") or {}).items() if r.get("by_condition")}
    grade_rules = {"market_condition": cond_today, "aplus_score": G_.get("aplus_score"), "aplus_pwin": G_.get("aplus_pwin"),
                   "topup_floor": G_.get("topup_floor"), "topup_pwin": G_.get("topup_pwin"),
                   "topup_mode": G_.get("topup_mode", "normal"), "topup_ok": G_.get("topup_ok", True),
                   "topup_excluded": sorted((G_.get("topup_excluded") or {}).keys()),
                   "topup_excluded_live": sorted((G_.get("topup_excluded_live") or {}).keys()),
                   "aplus_watch": bool(G_.get("aplus_watch")), "tested_aplus": exp_ap, "tested_topup": exp_tu}
    # feature diagnostics on recent shadow results
    if not sh.empty and len(sh) >= 12:
        amap = {a.get("id"): a for a in alerts}
        rows = []
        for _, r in sh.iterrows():
            f = (amap.get(r["alert_id"]) or {}).get("features") or {}
            rows.append({**f, "win": r["ret"] > 0})
        fd = pd.DataFrame(rows)
        for col, label in (("vix_ratio", "VIX vs its 20-day average"), ("rsi2", "RSI(2) at signal"),
                           ("dist200", "distance above the 200-day"), ("spy_above200", "SPY above 200-day"),
                           ("sector_up", "sector trend up")):
            if col in fd and fd[col].notna().sum() >= 10 and fd["win"].nunique() == 2:
                mw, ml = fd.loc[fd["win"], col].median(), fd.loc[~fd["win"], col].median()
                if pd.notna(mw) and pd.notna(ml) and abs(mw - ml) > 0.15 * (abs(mw) + abs(ml) + 1e-9):
                    insights.append(f"Winners vs losers differ on {label}: median {mw:.2f} vs {ml:.2f}.")
                    feat_gaps.append(f"{label}: median {mw:.2f} for winners vs {ml:.2f} for losers")
    # headline stats
    def agg(df):
        if df is None or df.empty:
            return {"n": 0}
        return {"n": int(len(df)), "win_rate": round(float((df["ret"] > 0).mean()), 3),
                "avg_ret": round(float(df["ret"].mean()), 4)}
    worked = []
    if not sh.empty:
        top = sh.sort_values("ret", ascending=False).head(3)
        worked = [f"{r.ticker} ({S.meta(r.strategy, P)['label']}) {100 * r.ret:+.1f}% via {r.reason}"
                  for r in top.itertuples() if r.ret > 0]
        bad = sh.sort_values("ret").head(3)
        didnt = [f"{r.ticker} ({S.meta(r.strategy, P)['label']}) {100 * r.ret:+.1f}% via {r.reason}"
                 for r in bad.itertuples() if r.ret <= 0]
    else:
        didnt = []
    ledger = [v["doc"] for v in state["ledger"].values()]
    # the backtest's fill rate per strategy (how often its limit order fills), to compare your real fills with
    from . import bigdoc as BD
    bt_doc = BD.load(state.get("strategy") or {}, "backtest")[0] or {}
    fill_rates = {}
    for name, rep in (bt_doc.get("strategies") or {}).items():
        fr = ((rep or {}).get("test_oos") or {}).get("fill_rate")
        fr = fr if fr is not None else ((rep or {}).get("all") or {}).get("fill_rate")
        if fr is not None:
            fill_rates[name] = float(fr)
    picks = pick_scorecard(alerts, shadow)
    pl = pick_scorecard_line(picks)
    if pl:
        insights.append(pl)
    sel_study = None
    try:  # Dec 2, 2026: the ranking and fill study, every day (measurement only: a failure never costs a review)
        from . import selection_study as SSY
        _rows = SSY._rows(alerts, ind)
        _f = SSY.fills(_rows, ind, fill_rates)
        _r = SSY.ranking(_rows)
        sel_study = {"same_day": _r["same_day"], "day_weighted": _r["day_weighted"], "by_rank": _r["by_rank"],
                     "quiet_days": _r["sparse_days_<=8"], "win_loss_contrast": dict(list(_r["win_loss_contrast"].items())[:8]),
                     "fills": {k: v for k, v in _f.items() if k != "orders"},
                     "backtest": (P.get("grading") or {}).get("selection_check"),   # both periods, from the weekly run
                     "missed_orders": [{k: o[k] for k in ("day", "ticker", "strategy", "reach", "low_vs_limit_atr",
                                                          "open_vs_limit_pct")} for o in _f["orders"] if o["owner"] != "filled"][-20:]}
    except Exception as ex:  # noqa: BLE001
        sel_study = {"error": repr(ex)[:200]}
    night = None
    try:  # measurement only: a failure here must never cost a review
        night = LL.overnight_watch(ind, alerts, shadow)
        if night.get("line"):
            insights.append(night["line"])
    except Exception as ex:
        night = {"error": repr(ex)[:200]}
    # Dec 4, 2026 (the owner, two days before 23/5 trading began): "monitor, track, and record how this performs ...
    # learn if you need to calibrate any of the strategies based on timing of entries and exits ... provide daily
    # updates during the summary". Every sent setup graded as sent and with other timings on the night, pre-market
    # and after-hours prices the feed keeps (engine/sessions.py); kept for good in learning/timing, the lines go to
    # the journal and the owner's evening summary. A timing is only proposed by the written rule, never changed here.
    timing_doc = None
    try:
        from . import sessions as SS
        sdf = SS.load(data_dir)
        if sdf.empty:
            tl = ["23/5 trading: the price feed has no session summaries yet (sessions/ on the data branch), so there "
                  "is no timing reading today." + (" Tell Claude in the Swing Desk chat." if now.date() >= cal.NIGHT_SESSION_FIRST_DAY
                                                   else " The feed's first sessions run fills in the last 60 days.")]
        else:
            timing_ext = SS.load_extvol(data_dir)       # Nasdaq's pre-market and after-hours volume (Dec 13, 2026)
            timing_doc = SS.study(alerts, ind, sdf, SS.merge_timing(state.get("learning")), now, ext=timing_ext)
            tl = timing_doc.get("lines") or []
        insights += tl
        night = night if isinstance(night, dict) else {}
        night["timing"] = {"lines": tl, **({k: timing_doc.get(k) for k in ("summary", "verdict", "sessions_since")}
                                           if timing_doc else {})}
        if timing_doc and (timing_doc.get("days") or {}):
            night["timing"]["market"] = timing_doc["days"].get(max(timing_doc["days"]))
    except Exception as ex:  # noqa: BLE001
        timing_doc = None
        night = night if isinstance(night, dict) else {}
        night["timing"] = {"error": repr(ex)[:200], "lines": [f"23/5 timing study failed: {ex!r}"[:200]
                                                              + " Tell Claude in the Swing Desk chat."]}
        insights.append(night["timing"]["lines"][0])
    port = LL.portfolio_stats(alerts, shadow, trades, ledger, now.date().isoformat(), P, fill_rates)
    port["updated_at"] = now.isoformat(timespec="seconds")
    insights += [f"Portfolio: {x}" for x in port.get("lessons", [])]
    day = now.date().isoformat()
    # Dec 3, 2026 (the owner: "keep growing the portfolio"): the account as a whole, every day: its own results today,
    # this week, this month, this year and in total, the last five sessions against tested weeks in the same market
    # condition (the early warning), how much of it was at work, and the A+ setups that filled on paper while a slot
    # stood empty (engine/growth.py). SPY is one reference line and triggers nothing (owner, Dec 3, 7:40 PM).
    # Measurement only: a failure here never costs a review.
    acct_doc, acct_view, growth_flags = None, None, []
    try:
        from . import growth as GR
        done_s = [d.date().isoformat() for d in w["close"].index]
        acct_doc = GR.account(trades, ledger, state.get("settings") or {}, w["close"], w["close"].index[-1].date(),
                              ((state.get("learning") or {}).get("account") or {}).get("doc"))
        idle = GR.left_idle(alerts, shadow, trades, state.get("settings") or {}, done_s, since=(acct_doc or {}).get("since"))
        sizing = GR.sizing_gap(alerts, state.get("settings") or {}, done_s)
        perf, week = {}, {}
        if acct_doc:
            perf = GR.performance(acct_doc, trades)
            week = GR.week_check(acct_doc, trades, cond_today,
                                 ((P.get("grading") or {}).get("growth_check") or {}).get("week_ranges"))
            acct_doc.setdefault("summary", {})["periods"] = perf.get("periods")
            acct_doc["summary"]["week_check"] = week or None
        acct_view = {**((acct_doc or {}).get("summary") or {}), "free_slots": {k: v for k, v in idle.items() if k != "days"},
                     "sizing": sizing}
        for line in (perf.get("line"), week.get("line"), ((acct_doc or {}).get("summary") or {}).get("line"),
                     idle.get("line"), sizing.get("line")):
            if line:
                insights.append(line)
        growth_flags = GR.flags((acct_doc or {}).get("summary"), idle, port, (P.get("grading") or {}).get("growth_check"),
                                sizing, week)
        acct_view["settings_rules_met"] = [f_["title"] + " (" + f_["measure"] + ")" for f_ in growth_flags if f_.get("chat")]
    except Exception as ex:  # noqa: BLE001
        acct_view = {"error": repr(ex)[:200]}
    journal = {"id": day, "date": day, "created_at": now.isoformat(timespec="seconds"),
               "shadow": agg(sh), "live": agg(closed), "by_strategy": by, "worked": worked,
               "didnt_work": didnt, "by_grade": journal_grades, "grade_rules": grade_rules,
               "market_condition": cond_today, "by_condition": by_cond, "all_weather_live": aw_live,
               "by_pick": picks, "selection_study": sel_study, "overnight_watch": night, "account": acct_view,
               "insights": insights or ["No statistically meaningful drift yet."],
               "changes": changes or ["No parameter changes today."], "params_version": P.get("version")}
    try:
        from . import version as _ver
        journal["engine"] = _ver.info()          # which engine wrote this review, and whether its copy was whole
    except Exception:  # noqa: BLE001
        pass
    try:  # the list the scans cover, checked every day: size by tier, today's additions and removals, its source
        ui = D.universe_info(data_dir)
        ui.update(ext_status=S.ext_status(P), ext_label=S.TIER_LABEL.get(S.ext_status(P)), ext_size_mult=S.ext_rule(P)["size_mult"])
        journal["universe"] = ui
        line = f"List scanned: {ui['n']:,} stocks and ETFs ({ui['core']:,} on the original list"
        if ui.get("ext"):
            line += f" + {ui['ext']:,} on the wider list, which is {ui['ext_label']}"
            if ui["ext_size_mult"] < 1 and ui["ext_status"] != "off":
                line += f" at {round(100 * ui['ext_size_mult'])}% size"
            if S.ext_rule(P).get("pwin_add") and ui["ext_status"] != "off":
                line += f", behind its own A+ bar ({100 * S.ext_rule(P)['pwin_add']:.0f} points more model win odds)"
        line += ")."
        if ui.get("added") or ui.get("dropped"):
            line += (f" Today's screen added {ui['added']}" + (f" ({', '.join(ui['added_tickers'][:8])}{'...' if ui['added'] > 8 else ''})" if ui.get("added_tickers") else "")
                     + f" and dropped {ui['dropped']}" + (f" ({', '.join(ui['dropped_tickers'][:8])}{'...' if ui['dropped'] > 8 else ''})" if ui.get("dropped_tickers") else "") + ".")
        if ui.get("trending"):
            line += (f" {ui['trending']} of the wider list are smaller companies trading heavily right now"
                     + (f" ({', '.join(ui['trending_tickers'][:8])}{'...' if ui['trending'] > 8 else ''})" if ui.get("trending_tickers") else "") + ".")
        ts_ = (stats or {}).get("tier_summary") or {}
        if (ts_.get("ext") or {}).get("n"):
            e_, c_ = ts_["ext"], ts_.get("core") or {}
            line += (f" A+ setups graded so far: wider list {e_['wins']} of {e_['n']} won"
                     + (f", original list {c_['wins']} of {c_['n']}" if c_.get("n") else "") + ".")
        journal["insights"].append(line)
        warn = []
        if ui.get("mode") == "wide" and not (300 <= int(ui.get("ext_stocks") or 0) <= 1650):
            warn.append(f"the wider list has {ui.get('ext_stocks')} stocks (expected 300 to 1,650)")
        if ui.get("mode") == "wide" and ui.get("source") and "nasdaq-screener" not in str(ui["source"]):
            warn.append(f"the wider list came from a fallback today ({ui['source']})")
        if ui.get("built") and str(ui["built"]) < (now.date() - dt.timedelta(days=4)).isoformat():
            warn.append(f"the list was last rebuilt on {ui['built']}")
        if warn:
            journal["universe_warning"] = "List check: " + "; ".join(warn) + "."
    except Exception as ex:
        journal["universe_warning"] = f"List check could not run: {ex!r}"[:200]
    try:  # Dec 12, 2026 (the owner): the real trades, read every day, losses first (engine/traderecord.py)
        from . import traderecord as TRR
        tr_rec = TRR.record(closed_list, {n_: S.meta(n_, P)["label"] for n_ in P["strategies"]})
        journal["trade_record"] = tr_rec
        if tr_rec.get("line"):
            journal["insights"].append(tr_rec["line"])
        growth_flags = list(growth_flags or []) + list(tr_rec.get("flags") or [])
    except Exception as ex:  # noqa: BLE001
        journal["trade_record"] = {"error": repr(ex)[:200]}
    ws_doc = None
    try:  # Dec 2, 2026: every weakness this review finds is tracked until it is studied and acted on (engine/weakspots.py)
        from . import weakspots as WSP
        ws_prev = ((state.get("learning") or {}).get("weakspots") or {}).get("doc")
        promos = [str(x.get("at"))[:10] for x in (bt_doc.get("promotions") or []) if x.get("at")]
        extra = {"overnight_flags": (night or {}).get("flags") or [], "all_weather_lag": aw_lag, "feature_gaps": feat_gaps,
                 "last_promotion": max(promos) if promos else None, "growth_flags": growth_flags,
                 "close_through": len([x for x in port.get("lessons", []) if "buy-near-the-close order(s) recorded as not filled" in x])}
        found = WSP.detect(picks, port, by, journal_grades, grade_rules, cond_today,
                           {n_: S.meta(n_, P)["label"] for n_ in P["strategies"]}, now.date(), extra)
        ws_doc, ws_sum = WSP.update(ws_prev, found, now.date())
        journal["weak_spots"] = ws_sum["open"]
        if ws_sum["line"]:
            journal["insights"].append(ws_sum["line"])
        if ws_sum["escalations"]:
            journal["weak_spot_escalations"] = ws_sum["escalations"]
            journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning")] + ws_sum["escalations"] if x)
    except Exception as ex:  # noqa: BLE001
        journal["weak_spots"] = {"error": repr(ex)[:200]}
    try:  # Dec 3, 2026: did the last review reach its last step? (engine/docs.py marks it in learning/review_log)
        from . import docs as DOCS_
        miss = DOCS_.unfinished_review(((state.get("learning") or {}).get("review_log") or {}).get("doc"),
                                       [d.date().isoformat() for d in w["close"].index], day)
        if miss:
            journal["review_check"] = miss
            journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning"), miss] if x)
        for f_ in growth_flags:                  # a settings rule was met: the chat is told once, when the item opens or reopens
            it_ = ((ws_doc or {}).get("items") or {}).get(f_.get("key")) or {}
            if f_.get("chat") and day in (it_.get("first_seen"), it_.get("reopened")):
                met = f_["title"] + " (" + f_["measure"] + ")"
                journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning"),
                                                                 f"Settings check: {met}. Tell Claude in the Swing Desk chat."] if x)
    except Exception as ex:  # noqa: BLE001
        journal["review_check"] = f"could not run: {ex!r}"[:200]
    storage_doc = prev_st = None
    try:  # what the database holds and how fast it grows; a warning reaches the owner the same way a list warning does
        from . import storage as ST
        prev_st = (ST.PF.load_collection(state_dir, "learning").get("storage") or {}).get("doc")
        storage_doc, st_line, st_warn = ST.report(state_dir, prev_st, now)
        journal.setdefault("insights", insights).append(st_line)
        journal["storage"] = {k: storage_doc[k] for k in ("estimate", "largest", "export_calls", "warnings")}
        if st_warn:
            journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning")] + st_warn if x)
    except Exception as ex:
        journal["storage"] = {"error": repr(ex)[:200]}
    timing_saves = []                            # Dec 7, 2026: the setups in monthly compressed parts (engine/sessions.py)
    if timing_doc:
        try:
            from . import sessions as SS
            t_head, t_parts, t_prob = SS.timing_writes(timing_doc, state.get("learning"))
            if t_prob:
                journal.setdefault("notes_engine", []).extend(t_prob)
                journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning")] + t_prob if x)
            else:
                timing_saves = list(t_parts.items()) + [(SS.TIMING_HEAD, t_head)]   # the parts first, all in one batch
        except Exception as ex:  # noqa: BLE001  (a record that cannot be split is said, never a lost review)
            msg = f"23/5 timing study not saved: {ex!r}"[:200] + " Tell Claude in the Swing Desk chat."
            journal.setdefault("notes_engine", []).append(msg)
            journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning"), msg] if x)
    writes = []
    jid = now.strftime("%Y-%m-%d-%H%M")
    journal["id"] = jid
    _write(out, writes, "set", "journal", jid, journal)
    _review_params_writes(out, writes, state_dir, state, P, changes, now, journal, jid)
    for did, doc in ((("stats", LL.pack_stats(stats)), ("portfolio", port)) + ((("storage", storage_doc),) if storage_doc else ())
                     + ((("weakspots", ws_doc),) if ws_doc else ()) + ((("account", acct_doc),) if acct_doc else ())
                     + tuple(timing_saves)):
        _write(out, writes, "set", "learning", did, doc)
        if (state.get("learning") or {}).get(did) or (did == "storage" and prev_st):
            writes[-1]["if_version"] = f"VERSION_OF_learning/{did} (get it first)"
    try:                                         # Dec 1, 2026: the permanent calibration log (engine/memory.py)
        from . import memory as MEM
        upd = MEM.log_update(state_dir, state.get("params_doc"), now)
        if upd:
            ldoc, lver = upd
            _write(out, writes, "set", "learning", ldoc["id"], ldoc)
            if lver is not None or (state.get("learning") or {}).get(ldoc["id"]):
                writes[-1]["if_version"] = int(lver) if lver is not None else f"VERSION_OF_learning/{ldoc['id']} (get it first)"
    except Exception as ex:                      # a log that cannot be built is said, never a lost review
        journal.setdefault("notes_engine", []).append(f"calibration log not updated: {ex!r}"[:200])
    (out / "writes.json").write_text(json.dumps([writes], indent=1))
    (out / "journal.json").write_text(json.dumps(journal, indent=1, default=str))
    return {"journal": day, "changes": len(changes), "insights": len(insights), "writes": len(writes)}


# ----------------------------------------------------------------------------- journal entry of the on-demand checks
# Nov 14, 2026: the checks run composed its journal entry by hand from the report files. One run looked for the
# wider list's result under a key that did not exist; two later runs the same day could not save their entry at all,
# because the day's document already existed and a plain "set" of an existing document is refused without its
# version. The engine now builds the whole entry, merges it into the day's document when there is one, and tells
# the run which version to pin, so the run only saves a file and confirms it.
def _read_json(p):
    try:
        return json.loads(pathlib.Path(p).read_text())
    except Exception:
        return None


def _find_doc(folder, doc_id: str):
    """(doc, version) of an ArtifactData export of journal/<doc_id> somewhere under `folder`, else (None, None)."""
    from .portfolio import _unwrap
    if not folder or not pathlib.Path(folder).exists():
        return None, None
    for f in sorted(pathlib.Path(folder).rglob("*.json")):
        raw = _read_json(f)
        if not isinstance(raw, dict) or raw.get("exists") is False:
            continue
        doc, ver = _unwrap(raw)
        if isinstance(doc, dict) and (doc.get("id") == doc_id or f.stem == doc_id) and (doc.get("date") or doc.get("insights")):
            return doc, (int(ver) if ver else None)
    return None, None


NO_CHANGE = "No change: no candidate passed and the wider list keeps its status."


def checks_note(promo_dir=None, tiers_dir=None, rs_dir=None, prev_dir=None, issues_file=None, now=None) -> dict:
    """The journal document for one promotion-and-tier checks run: {"doc_id", "doc", "if_version"}.
    Every text comes from the engine's own report files, read in a fixed order of fall-backs, so nothing is looked
    up by hand. A run later the same day is merged into the day's document: its result becomes the headline, the
    day's changes accumulate, and each run stays listed under "runs"."""
    now = now or cal.now_pt()
    stamp, day = now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d")
    doc_id = f"{day}-checks"
    P_ = lambda d, name: (pathlib.Path(d) / name) if d else None
    promo = _read_json(P_(promo_dir, "promote_report.json")) if promo_dir else None
    tiers = _read_json(P_(tiers_dir, "tiers_report.json")) if tiers_dir else None
    saved = next((d for d in (_read_json(P_(promo_dir, "doc_params.json")) if promo_dir else None,
                              _read_json(P_(tiers_dir, "doc_params.json")) if tiers_dir else None) if d), None)
    ce = (saved or {}).get("changelog_entry") or []
    changes = [str(x) for x in ([ce] if isinstance(ce, str) else ce) if x] or [NO_CHANGE]
    insights = []
    rs = _read_json(P_(rs_dir, "result.json")) if rs_dir else None
    if rs and rs.get("results"):
        labels = {}
        for f in sorted((pathlib.Path(rs_dir) / "docs" / "research_results").glob("*.json")):
            d_ = _read_json(f) or {}
            labels[d_.get("idea_id")] = d_.get("label")
        insights.append(f"{len(rs['results'])} queued research idea{'s were' if len(rs['results']) != 1 else ' was'} tested first: "
                        + "; ".join(f"{labels.get(r.get('idea')) or r.get('idea')} ({r.get('verdict')})" for r in rs["results"]) + ".")
    insights.append(str(promo["note"]) if promo and promo.get("note") else "The promotion check wrote no result this run.")
    ext = ((tiers or {}).get("tiers") or {}).get("ext") or ((((saved or {}).get("params") or {}).get("tiers") or {}).get("ext")) or {}
    wl = (tiers or {}).get("changelog") or (("Wider list: " + str(ext["reason"])) if ext.get("reason") else None)
    insights.append(str(wl) if wl else "The tier check wrote no result this run, so the wider list keeps its status.")
    issues = []
    if issues_file and pathlib.Path(issues_file).exists():
        issues = [ln.strip() for ln in pathlib.Path(issues_file).read_text().splitlines() if ln.strip()]
    # each run's record: what it changed, any insight that is not just one of those changes again, and its problems
    extra = [x for x in insights if not any(c in x or x in c for c in changes)]
    real = [c for c in changes if c != NO_CHANGE]
    run = {"at": stamp, "n_changes": len(real), **({"insights": extra} if extra else {}), **({"issues": issues} if issues else {})}
    prev, ver = _find_doc(prev_dir, doc_id)
    if prev:
        doc = dict(prev)
        runs = list(prev.get("runs") or [])
        before = [c for c in (prev.get("changes") or []) if c != NO_CHANGE]
        if not runs:   # a document written before runs were listed: its content is the first run
            pi = [x for x in (prev.get("insights") or []) if not any(c in x or x in c for c in before)]
            runs.append({"at": prev.get("created_at"), "n_changes": len(before), **({"insights": pi} if pi else {}),
                         **({"issues": list(prev["issues"])} if prev.get("issues") else {})})
        runs.append(run)
        # the day's changes add up in the entry itself; a run's record only counts its own, so the entry stays small
        doc.update(id=doc_id, date=prev.get("date") or day, updated_at=stamp, insights=insights, runs=runs[-12:],
                   changes=list(dict.fromkeys(before + real)) or [NO_CHANGE])
        doc.pop("issues", None)   # the banner follows the latest run; earlier problems stay under "runs"
    else:
        doc = {"id": doc_id, "date": day, "created_at": stamp, "updated_at": stamp, "changes": changes, "insights": insights, "runs": [run]}
    if issues:
        doc["issues"] = issues
    return {"doc_id": doc_id, "doc": doc, "if_version": ver, "exists": bool(prev)}


def run_checksnote(promo_dir, tiers_dir, rs_dir, prev_dir, issues_file, out_dir, verify_dir=None, now=None) -> dict:
    """Writes <out>/journal.json (the document to "set" as journal/<doc_id>) and returns what the run needs to save it.
    With verify_dir (a fresh export of the saved document) it only checks that the save landed."""
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fp = out / "journal.json"
    if verify_dir:
        want = _read_json(fp) or {}
        got, ver = _find_doc(verify_dir, str(want.get("id")))
        ok = bool(got and want.get("updated_at") and got.get("updated_at") == want.get("updated_at"))
        return {"saved": ok, "result": "saved" if ok else "NOT SAVED", "doc_id": want.get("id"), "version": ver}
    note = checks_note(promo_dir, tiers_dir, rs_dir, prev_dir, issues_file, now)
    fp.write_text(json.dumps(note["doc"], indent=1, default=str))
    # "exists" says whether today's entry was found in the export; the export file does not always carry the
    # version (Nov 14, 2026: it did not, and the run had to notice), so the run pins the version its own "get" reported
    return {"doc_id": note["doc_id"], "file_path": str(fp.resolve()), "exists": note["exists"], "if_version": note["if_version"],
            "runs_today": len(note["doc"].get("runs") or [])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["backtest", "learn", "topups", "promote", "tiers", "checksnote"])
    ap.add_argument("--params", default=None, help="tiers: a doc_params.json to check and add the result to (default: the live params in --state)")
    ap.add_argument("--ids", default=None, help="promote: comma list of research ideas to check (default: every candidate)")
    ap.add_argument("--data", default=None)
    ap.add_argument("--promo", default=None, help="checksnote: the promotion check's output folder")
    ap.add_argument("--tiers", default=None, help="checksnote: the tier check's output folder")
    ap.add_argument("--rs", default=None, help="checksnote: the queued-ideas test output folder")
    ap.add_argument("--prev", default=None, help="checksnote: folder holding an export of today's journal document, if any")
    ap.add_argument("--issues", default=None, help="checksnote: text file, one run problem per line")
    ap.add_argument("--verify", default=None, help="checksnote: folder holding a fresh export of the saved document")
    ap.add_argument("--state", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--split", default="2022-01-01")
    ap.add_argument("--only", default=None, help="comma list of strategies")
    ap.add_argument("--merge-state", default=None, help="dashboard state export to keep live adjustments from")
    ap.add_argument("--cal-end", default=CAL_END, help="start of the holdout window (cut-offs are chosen before it)")
    a = ap.parse_args()
    if a.cmd == "checksnote":
        print(json.dumps(run_checksnote(a.promo, a.tiers, a.rs, a.prev, a.issues, a.out, verify_dir=a.verify), indent=1, default=str))
        return
    if not a.data:
        ap.error("--data is required for " + a.cmd)
    if a.cmd == "backtest":
        rep = run_backtest(a.data, a.out, a.split, a.only.split(",") if a.only else None, merge_state=a.merge_state,
                           cal_end=a.cal_end or None)
        print(json.dumps({k: v for k, v in rep.items() if k != "strategies"}, indent=1, default=str))
    elif a.cmd == "topups":
        print(json.dumps(run_topups(a.data, a.state, a.out, a.split), indent=1, default=str))
    elif a.cmd == "tiers":
        print(json.dumps(run_tiers(a.data, a.state, a.out, a.split, params_path=a.params), indent=1, default=str))
    elif a.cmd == "promote":
        rep = run_promote(a.data, a.state, a.out, a.split, ids=a.ids.split(",") if a.ids else None)
        print(json.dumps({k: rep.get(k) for k in ("note", "promoted")}, indent=1, default=str))
    else:
        print(json.dumps(run_learning(a.data, a.state, a.out), indent=1, default=str))


if __name__ == "__main__":
    main()
