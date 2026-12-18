"""The desk's permanent learning record (written by the daily review, read by every later run).

learning/stats      monthly tallies per strategy: every graded alert (shadow) and real trade (live),
                    split by calm vs stressed market. Months are kept forever, so evidence is never
                    forgotten even after old alerts fall out of an export.
learning/portfolio  execution and portfolio lessons: how often orders fill, entry and stop slippage,
                    realized results vs. the alerts' estimates, what skipped setups and setups beyond
                    your free slots did, income taken. Stop slippage feeds the weekly backtest.
"""
from __future__ import annotations

import copy
import json
import datetime as dt

import numpy as np

from .strategies import CONDITIONS, CONDITION_LABEL, CONDITION_PLURAL, all_weather, condition_of_features

HALF_LIFE_MONTHS = 6.0  # older evidence counts less, never zero
STRESS_VIX, STRESS_SPY5 = 1.10, -0.014


def stressed(f: dict) -> bool:
    try:
        return float(f.get("vix_ratio") or 0) >= STRESS_VIX or float(f.get("spy_ret5") or 0) <= STRESS_SPY5
    except Exception:
        return False


def _blank():
    return {"shadow_n": 0, "shadow_wins": 0, "shadow_ret": 0.0, "live_n": 0, "live_wins": 0, "live_ret": 0.0,
            "stress_n": 0, "stress_wins": 0, "calm_n": 0, "calm_wins": 0, "exits": {}}


def _cadd(c: dict, cond, ret: float, live: bool = False) -> None:
    """Adds one result to a cell's per-market-condition breakdown."""
    if not cond:
        return
    d = c.setdefault("cond", {}).setdefault(cond, {"n": 0, "wins": 0, "ret": 0.0, "live_n": 0, "live_wins": 0, "live_ret": 0.0})
    k = "live_" if live else ""
    d[k + "n"] += 1
    d[k + "wins"] += int(ret > 0)
    d[k + "ret"] = round(d[k + "ret"] + ret, 5)


# Results of setups sent in the same week rise and fall together (Nov 14, 2026: across 2022-now, A+ outcomes in one
# signal week correlate about 0.25), so 14 wins from one rebound week are worth about 3 independent results, not 14.
# Every cell remembers how many results each week gave ("wk"), and every weighted count the rules use is scaled by
# the cell's share of independent evidence: sum over weeks of n / (1 + (n - 1) * CLUSTER_RHO), over n.
CLUSTER_RHO = 0.25


def _wk_add(c: dict, day) -> None:
    try:
        y, w, _ = dt.date.fromisoformat(str(day)[:10]).isocalendar()
    except Exception:
        return
    k = f"{y}-W{w:02d}"
    wk = c.setdefault("wk", {})
    wk[k] = wk.get(k, 0) + 1


def eff(c: dict) -> float:
    """Share of a cell's results that count as independent evidence (1.0 for cells stored before weeks were kept).
    A folded year keeps its weeks as two sums ("wk_ind": the independent share of each week added up, "wk_tot": the
    results), which is all this needs."""
    wk = (c or {}).get("wk") or {}
    tot = sum(wk.values()) + float((c or {}).get("wk_tot") or 0)
    if not tot:
        return 1.0
    return (sum(n / (1.0 + (n - 1) * CLUSTER_RHO) for n in wk.values() if n > 0) + float((c or {}).get("wk_ind") or 0)) / tot


def monthly_tallies(alerts: list, shadow: list, closed_trades: list) -> dict:
    amap = {a.get("id"): a for a in alerts}
    out: dict = {}
    for s in shadow:
        if s.get("status") != "closed" or not s.get("fill"):
            continue
        a = amap.get(s.get("alert_id")) or {}
        m, st = str(a.get("valid_for", ""))[:7], s.get("strategy") or a.get("strategy")
        if len(m) != 7 or not st:
            continue
        ret = float(s["exit"]) / float(s["fill"]) - 1
        c = out.setdefault(m, {}).setdefault(st, _blank())
        c["shadow_n"] += 1
        c["shadow_wins"] += int(ret > 0)
        c["shadow_ret"] += ret
        _wk_add(c, a.get("valid_for"))
        reg = "stress" if stressed(a.get("features") or {}) else "calm"
        c[reg + "_n"] += 1
        c[reg + "_wins"] += int(ret > 0)
        r = s.get("reason") or "other"
        c["exits"][r] = c["exits"].get(r, 0) + 1
        _cadd(c, condition_of_features(a.get("features")), ret)
    for t in closed_trades:
        try:
            ret = float(t["exit_price"]) / float(t["entry_price"]) - 1
        except Exception:
            continue
        m, st = str(t.get("exit_date") or t.get("entry_date") or "")[:7], t.get("strategy")
        if len(m) != 7 or not st:
            continue
        c = out.setdefault(m, {}).setdefault(st, _blank())
        c["live_n"] += 1
        c["live_wins"] += int(ret > 0)
        c["live_ret"] += ret
        _cadd(c, t.get("market_condition") or condition_of_features((amap.get(t.get("alert_id")) or {}).get("features")), ret, live=True)
    for cells in out.values():
        for c in cells.values():
            c["shadow_ret"], c["live_ret"] = round(c["shadow_ret"], 5), round(c["live_ret"], 5)
    return out


def merge_months(prev: dict, fresh: dict, export_complete: bool, oldest_month: str | None) -> dict:
    """Fresh tallies replace months the export fully covers; older months keep what was learned."""
    months = dict(prev or {})
    for m, v in fresh.items():
        if export_complete or oldest_month is None or m > oldest_month or m not in months:
            months[m] = v
    return dict(sorted(months.items()))


def _age_months(m: str, now) -> float:
    y, mo = int(m[:4]), (7 if m[5:] == "Y" else int(m[5:7]))     # "YYYY-Y": a folded year, aged from mid-year
    return max(0.0, (now.year - y) * 12 + (now.month - mo))


def weighted_record(months: dict, strategy: str, now) -> tuple[float, float]:
    """(weighted trades, weighted wins): live fills count double, older months fade with a 6-month half-life,
    and results bunched in one week count as the independent evidence they are (see CLUSTER_RHO)."""
    n = w = 0.0
    for m, cells in (months or {}).items():
        c = (cells or {}).get(strategy)
        if not c:
            continue
        wt = 0.5 ** (_age_months(m, now) / HALF_LIFE_MONTHS) * eff(c)
        n += wt * (c.get("shadow_n", 0) + 2 * c.get("live_n", 0))
        w += wt * (c.get("shadow_wins", 0) + 2 * c.get("live_wins", 0))
    return n, w


def summary(months: dict, now, firsts: dict | None = None) -> dict:
    """Per-strategy all-time, last-3-months and calm/stress records for the dashboard (firsts: the month each
    strategy was first graded, kept apart since old years are folded)."""
    out = {}
    for m, cells in (months or {}).items():
        recent = _age_months(m, now) < 3
        for st, c in (cells or {}).items():
            r = out.setdefault(st, {"all_n": 0, "all_wins": 0, "all_ret": 0.0, "recent_n": 0, "recent_wins": 0,
                                    "stress_n": 0, "stress_wins": 0, "calm_n": 0, "calm_wins": 0,
                                    "live_n": 0, "live_wins": 0, "first_month": m})
            r["all_n"] += c.get("shadow_n", 0)
            r["all_wins"] += c.get("shadow_wins", 0)
            r["all_ret"] += c.get("shadow_ret", 0.0)
            if recent:
                r["recent_n"] += c.get("shadow_n", 0)
                r["recent_wins"] += c.get("shadow_wins", 0)
            for k in ("stress_n", "stress_wins", "calm_n", "calm_wins", "live_n", "live_wins"):
                r[k] += c.get(k, 0)
            r["first_month"] = min(r["first_month"], m)
            _cond_acc(r.setdefault("_cond", {}), c, 0.5 ** (_age_months(m, now) / HALF_LIFE_MONTHS) * eff(c))
    for st, r in out.items():
        r["first_month"] = (firsts or {}).get(st) or (r["first_month"][:4] if r["first_month"].endswith("-Y") else r["first_month"])
        tot = r.pop("all_ret")
        r["all_avg_ret"] = round(tot / r["all_n"], 5) if r["all_n"] else None
        r["by_condition"] = _cond_fin(r.pop("_cond", {}))
    return out


def _cond_acc(acc: dict, c: dict, wt: float) -> None:
    """Adds a cell's per-condition results to an accumulator (with the weighted record the rules use)."""
    for cond, d in (c.get("cond") or {}).items():
        a = acc.setdefault(cond, {"n": 0, "wins": 0, "ret": 0.0, "live_n": 0, "live_wins": 0, "live_ret": 0.0, "wn": 0.0, "ww": 0.0})
        for k in ("n", "wins", "ret", "live_n", "live_wins", "live_ret"):
            a[k] += d.get(k, 0)
        a["wn"] += wt * (d.get("n", 0) + 2 * d.get("live_n", 0))
        a["ww"] += wt * (d.get("wins", 0) + 2 * d.get("live_wins", 0))


def _cond_fin(acc: dict) -> dict:
    out = {}
    for cond in CONDITIONS:
        a = acc.get(cond)
        if not a:
            continue
        n, ln = a["n"], a["live_n"]
        out[cond] = {"n": n, "wins": a["wins"], "win_rate": round(a["wins"] / n, 4) if n else None,
                     "avg_ret": round(a["ret"] / n, 5) if n else None, "live_n": ln, "live_wins": a["live_wins"],
                     "live_avg_ret": round(a["live_ret"] / ln, 5) if ln else None,
                     "weighted_n": round(a["wn"], 1), "weighted_win_rate": round(a["ww"] / a["wn"], 4) if a["wn"] else None}
    return out


def portfolio_stats(alerts: list, shadow: list, trades: list, ledger: list, today: str, P: dict,
                    fill_rates: dict | None = None) -> dict:
    """Execution and portfolio record. Alert statuses you set on the dashboard:
    filled (or a trade) = the order filled; placed = order working / not yet resolved;
    unfilled = you placed it and the limit never filled; cancelled = you placed it and cancelled it
    (a withdrawn setup, or your choice); skipped = you chose not to place it.
    Fill rate counts filled / (filled + unfilled + still-placed): a cancelled order never had its full chance.
    "Skipped" is your choice only (plus orders you cancelled by choice), never an order that didn't fill."""
    smap = {s.get("alert_id"): s for s in shadow}
    fill_rates = fill_rates or {}
    past = [a for a in alerts if str(a.get("valid_for", "")) <= today and a.get("type") == "entry"]

    def order_state(a):
        st = a.get("status")
        if st == "filled" or a.get("trade_id"):
            return "filled"
        if st == "placed":  # not resolved on the dashboard: the grader knows whether the limit ever traded through
            return "unfilled" if (smap.get(a.get("id")) or {}).get("status") == "unfilled" else "placed"
        return st or "new"

    ostate = {a.get("id"): order_state(a) for a in past}
    placed = [a for a in past if ostate[a.get("id")] in ("placed", "filled", "unfilled")]
    filled = [a for a in past if ostate[a.get("id")] == "filled"]
    unfilled = [a for a in past if ostate[a.get("id")] == "unfilled"]
    cancelled = [a for a in past if ostate[a.get("id")] == "cancelled"]
    # still marked placed although the grader says the limit traded through: probably filled, never recorded
    unrecorded = [a for a in past if ostate[a.get("id")] == "placed"
                  and (smap.get(a.get("id")) or {}).get("status") in ("closed", "open")]

    def sret(a):
        s = smap.get(a.get("id")) or {}
        return float(s["exit"]) / float(s["fill"]) - 1 if s.get("status") == "closed" and s.get("fill") else None

    def rec(rows):
        rs = [r for r in rows if r is not None]
        return {"n": len(rs), "win_rate": round(float(np.mean([r > 0 for r in rs])), 3) if rs else None,
                "avg_ret": round(float(np.mean(rs)), 5) if rs else None}

    entry_gap = [float(a["actual_price"]) / float(a["entry"]) - 1 for a in filled
                 if a.get("actual_price") and a.get("entry")]
    from .portfolio import merged_closed_trades
    closed = merged_closed_trades(trades)  # a position sold in parts counts once
    stop_exits = [float(t["exit_price"]) / float(t["stop"]) - 1 for t in closed
                  if str(t.get("exit_reason", "")).lower().startswith("stop") and t.get("stop")]
    live_rets = [float(t["exit_price"]) / float(t["entry_price"]) - 1 for t in closed]
    amap = {a.get("id"): a for a in alerts}
    expected = [float((amap.get(t.get("alert_id")) or {}).get("win_pct") or t.get("win_pct") or 0) / 100 for t in closed]
    gaps = []
    for t in closed:
        s = smap.get(t.get("alert_id")) or {}
        if s.get("status") == "closed" and s.get("fill"):
            gaps.append((float(t["exit_price"]) / float(t["entry_price"]) - 1) - (float(s["exit"]) / float(s["fill"]) - 1))
    beyond = [sret(a) for a in past if str(a.get("capacity_note", "")).startswith("Ranked #")]
    within = [sret(a) for a in past if a.get("rank") and not str(a.get("capacity_note", "")).startswith("Ranked #")]
    # "skipped" is a choice; a setup that reached the owner too late (dashboard: Didn't see it in time) is a delivery
    # problem and is counted on its own (Nov 16, 2026: XOP, an A+ buy-near-the-close setup, was live for 33 minutes)
    missed = [a for a in past if a.get("missed")]
    skipped = [sret(a) for a in past if (ostate[a.get("id")] == "skipped" and not a.get("missed"))
               or (ostate[a.get("id")] == "cancelled" and not a.get("withdrawn"))]
    # unfilled orders the grader counts as filled: the low traded through the limit on the order's day,
    # so a resting day order at the alert price should have filled (an execution gap worth checking)
    through = [a for a in unfilled if (smap.get(a.get("id")) or {}).get("status") in ("closed", "open")]
    def _at_close(a):
        return a.get("entry_kind") == "close" or str(a.get("order", "")).lower().startswith("buy near the close")
    # the tested fill rate is a morning-limit number: the backtest buys every buy-near-the-close setup at the close,
    # while a real one is a limit at the alert price that doesn't fill when the price lifts (Nov 17, 2026: XLE).
    # So the comparison with the backtest counts morning limit orders only.
    lim_placed = [a for a in placed if not _at_close(a)]
    lim_filled = [a for a in lim_placed if ostate[a.get("id")] == "filled"]
    # Dec 2, 2026 (owner: "You should be handling this and optimizing it"): a limit order that did not fill is one of
    # two things. Either the price never traded below the limit (the grader's "unfilled": the market did not come
    # back down, nothing to fix in how the order was placed), or it did and the order still did not fill (an
    # execution miss worth checking). On Dec 2 all 10 misses of 24 orders were the first kind (9 never reached the
    # limit, 1 only touched it), mostly on rebound days that opened far above the limits, while the review told
    # the owner to check how the orders went in.
    lim_missed = [a for a in lim_placed if ostate[a.get("id")] != "filled"]
    never_down = [a for a in lim_missed if (smap.get(a.get("id")) or {}).get("status") == "unfilled"]
    exec_miss = [a for a in lim_missed if (smap.get(a.get("id")) or {}).get("status") in ("closed", "open")]
    exp_fill = [float(fill_rates[a.get("strategy")]) for a in lim_placed if fill_rates.get(a.get("strategy")) is not None]
    by_st = {}
    for a in placed:
        r = by_st.setdefault(a.get("strategy") or "?", {"placed": 0, "filled": 0, "expected": fill_rates.get(a.get("strategy"))})
        r["placed"] += 1
        r["filled"] += int(ostate[a.get("id")] == "filled")
    taken = [sret(a) for a in filled]
    income = -sum(float(l.get("amount") or 0) for l in ledger if l.get("type") == "income")
    profit = sum(float(l.get("amount") or 0) for l in ledger if l.get("type") == "pnl")
    doc = {
        "orders": {"setups_past": len(past), "placed": len(placed), "filled": len(filled),
                   "unfilled": len(unfilled), "cancelled": len(cancelled),
                   "fill_rate": round(len(filled) / len(placed), 3) if placed else None,
                   "expected_fill_rate": round(float(np.mean(exp_fill)), 3) if exp_fill else None,
                   "limit_orders": {"placed": len(lim_placed), "filled": len(lim_filled),
                                    "fill_rate": round(len(lim_filled) / len(lim_placed), 3) if lim_placed else None,
                                    "missed_price_never_down": len(never_down), "missed_traded_through": len(exec_miss),
                                    "missed_days": len({str(a.get("valid_for")) for a in never_down})},
                   "close_orders": {"placed": len(placed) - len(lim_placed), "filled": len(filled) - len(lim_filled)},
                   "by_strategy": by_st,
                   "unfilled_through_limit": [{"ticker": a.get("ticker"), "day": a.get("valid_for"), "limit": a.get("entry")}
                                              for a in through],
                   "probably_filled_unrecorded": [{"ticker": a.get("ticker"), "day": a.get("valid_for"), "limit": a.get("entry")}
                                                  for a in unrecorded],
                   "not_seen_in_time": [{"ticker": a.get("ticker"), "day": a.get("valid_for"), "grade": a.get("grade"),
                                         "at_close": a.get("entry_kind") == "close", "result": sret(a)} for a in missed]},
        "entry_vs_alert": {"n": len(entry_gap), "avg_pct": round(100 * float(np.mean(entry_gap)), 3) if entry_gap else None},
        "stop_slippage": {"n": len(stop_exits), "avg_pct": round(100 * float(np.mean(stop_exits)), 3) if stop_exits else None,
                          "assumed_pct": -float(P.get("risk", {}).get("slippage_pct", 0.05))},
        "realized": {**rec(live_rets), "expected_win_rate": round(float(np.mean(expected)), 3) if expected else None,
                     "avg_r": round(float(np.mean([float(t["r_mult"]) for t in closed if t.get("r_mult") is not None])), 2)
                     if any(t.get("r_mult") is not None for t in closed) else None,
                     "vs_alert_as_sent_pct": round(100 * float(np.mean(gaps)), 3) if gaps else None},
        "taken": rec(taken), "skipped": rec(skipped), "within_slots": rec(within), "beyond_slots": rec(beyond),
        "income_taken": round(income, 2), "realized_pnl": round(profit, 2),
    }
    lessons = []
    eg, ss, rz = doc["entry_vs_alert"], doc["stop_slippage"], doc["realized"]
    if eg["n"] >= 5 and eg["avg_pct"] is not None and eg["avg_pct"] > 0.05:
        lessons.append(f"Fills average {eg['avg_pct']:+.2f}% versus the alert price over {eg['n']} trades: paying up "
                       "costs edge, so keep the limit at the alert price.")
    if ss["n"] >= 5 and ss["avg_pct"] is not None and ss["avg_pct"] < ss["assumed_pct"]:
        lessons.append(f"Stops filled {ss['avg_pct']:.2f}% past the stop price on average ({ss['n']} stops), worse than "
                       f"the {ss['assumed_pct']:.2f}% the backtest assumes; the weekly recalibration will use your figure.")
    if rz["n"] >= 10 and rz["win_rate"] is not None and rz["expected_win_rate"]:
        d = rz["win_rate"] - rz["expected_win_rate"]
        lessons.append(f"Your closed trades won {100 * rz['win_rate']:.0f}% vs {100 * rz['expected_win_rate']:.0f}% "
                       f"expected over {rz['n']} trades ({'ahead of' if d >= 0 else 'behind'} plan by {abs(100 * d):.0f} pts).")
    if rz.get("vs_alert_as_sent_pct") is not None and rz["n"] >= 10 and rz["vs_alert_as_sent_pct"] < -0.3:
        lessons.append(f"Trades as you managed them returned {rz['vs_alert_as_sent_pct']:+.2f}% per trade less than the "
                       "same alerts followed exactly; sticking to the stop, target and exit rules would have done better.")
    b, wn = doc["beyond_slots"], doc["within_slots"]
    if b["n"] >= 15 and wn["n"] >= 15 and b["win_rate"] is not None and wn["win_rate"] is not None:
        if b["win_rate"] >= wn["win_rate"] and (b["avg_ret"] or 0) > 0.005:
            lessons.append(f"Setups ranked beyond your free slots won {100 * b['win_rate']:.0f}% ({b['n']} setups), as well "
                           f"as the ones within them ({100 * wn['win_rate']:.0f}%): more open positions at a smaller size "
                           "each would have captured them.")
    o = doc["orders"]
    thr_lim, thr_cl = [a for a in through if not _at_close(a)], [a for a in through if _at_close(a)]
    if thr_lim:
        names = ", ".join(f"{a.get('ticker')} {a.get('valid_for')}" for a in thr_lim)
        lessons.append(f"{len(thr_lim)} order(s) recorded as not filled traded through the limit on their day ({names}): "
                       "a day limit order at the alert price, placed before the open, should have filled. "
                       "Check the order's price, time in force and when it went in.")
    if thr_cl:
        # only closes at or under the alert price get here: the grader no longer counts a close above it as a fill
        names = ", ".join(f"{a.get('ticker')} {a.get('valid_for')}" for a in thr_cl)
        lessons.append(f"{len(thr_cl)} buy-near-the-close order(s) recorded as not filled closed at or under the alert "
                       f"price ({names}): a limit at that price in the last 10 minutes of the session should have "
                       "filled. Check the order's price and how late it went in.")
    if missed:
        names = ", ".join(f"{a.get('ticker')} {a.get('valid_for')}" for a in missed)
        rs = [r for r in (sret(a) for a in missed) if r is not None]
        lessons.append(f"{len(missed)} setup(s) reached you too late to act on ({names})"
                       + (f"; {sum(r > 0 for r in rs)} of {len(rs)} graded since would have won" if rs else "")
                       + ". A buy-near-the-close setup is sent about 12:27 PM PT and can only be bought until the 1:00 PM close: "
                       "tell the Swing Desk chat if the phone alert or email came late, so the timing can be fixed.")
    if unrecorded:
        names = ", ".join(f"{a.get('ticker')} {a.get('valid_for')}" for a in unrecorded)
        lessons.append(f"Probably filled but not recorded ({names}): the low traded through the limit. If you hold it, "
                       "press Mark done (filled) on the dashboard so the scans watch its exits.")
    lo = o["limit_orders"]
    if lo["placed"] >= 10 and lo["fill_rate"] is not None and o["expected_fill_rate"] is not None \
            and lo["fill_rate"] < o["expected_fill_rate"] - 0.15:
        nd, ex = lo.get("missed_price_never_down", 0), lo.get("missed_traded_through", 0)
        head = (f"Your limit orders filled {100 * lo['fill_rate']:.0f}% of the time vs {100 * o['expected_fill_rate']:.0f}% "
                f"in the backtest ({lo['placed']} orders).")
        if ex == 0:
            lessons.append(head + f" Every miss was a price that never traded below the limit ({nd} of "
                           f"{lo['placed'] - lo['filled']}, on {lo.get('missed_days', 0)} day(s)), and every order whose "
                           "price traded through filled: the orders are placed right, nothing to change on your side. "
                           "Unfilled orders cost trades, not money; the desk measures how far each missed price stayed "
                           "above its limit, and every checks run tests each strategy's limit a little shallower and deeper "
                           "(engine/limits.py): one moves only if it then wins more often in both test periods and the "
                           "desk replay passes the adoption gate.")
        else:
            lessons.append(head + f" {nd} miss(es) were prices that never traded below the limit; {ex} traded through "
                           "it and still did not fill: check those orders' price and when they went in (see unfilled "
                           "orders that traded through).")
    sk = doc["skipped"]
    if sk["n"] >= 10 and sk["win_rate"] is not None and sk["win_rate"] >= 0.7:
        lessons.append(f"Setups you skipped won {100 * sk['win_rate']:.0f}% ({sk['n']} setups); trusting A+ setups pays.")
    doc["lessons"] = lessons
    return doc


# ----------------------------------------------------------------------------- grades: A+ and weekly top-ups
# The two kinds of setup the desk sends are tracked, tested and tuned apart:
#   aplus  setups that clear the A+ bar (always sent);
#   topup  setups sent only to keep a week on its minimum pace (the best ones below the A+ bar);
#   watch  the next-best setups a scan listed but did not send (the watchlist), graded on paper so the
#          top-up band keeps learning even in weeks that need no top-ups.
GRADES = ("aplus", "topup", "watch")
GRADE_LABEL = {"aplus": "A+", "topup": "Weekly top-up", "watch": "Watchlist (not sent)"}

TOPUP_MIN_N = 8         # weighted top-up results (independent evidence, see CLUSTER_RHO) before their record may change the rule
TOPUP_OFF_WIN = 0.60    # under this the top-ups stop
TOPUP_TIGHT_GAP = 0.07  # this far under the tested top-up win rate, top-ups must clear the A+ win estimate
STRAT_TOPUP_MIN_N = 6   # weighted top-ups of one strategy before its own record counts
STRAT_PRIOR_N = 20      # its record is shrunk toward the tested top-up win rate with this weight
STRAT_TOPUP_GAP = 0.08  # a strategy this far under (after shrinkage) stops sending top-ups
APLUS_MIN_N = 15        # weighted A+ results before the A+ record is judged
APLUS_GAP = 0.10        # this far under the tested A+ win rate puts A+ on watch
WATCH_KEEP_DAYS = 75    # watchlist ids remembered this long, so each paper result counts once


# ----------------------------------------------------------------------------- overnight ("23/5") trading watch
# From Dec 6, 2026 US exchanges trade a night session (9 PM to 4 AM ET). The strategies' rules are built on
# regular-session daily bars and the official open and close, none of which change, so nothing is re-tuned on day
# one. What could drift is how the open behaves once prices adjust all night: the size of the opening gap, whether
# a gap down still gets bought back during the day, and how far under the open the day's low sits (which is what
# fills the desk's limit orders). Nobody knows yet, so the daily review measures it: the same three readings for
# the 120 sessions before the launch and for every session since, in units of each ticker's own average range so
# a calmer or wilder market does not pass for a change in behaviour, beside the desk's own fills and results.
# It flags a shift for review after 20 sessions; it never changes a rule by itself.
NIGHT_BASE_SESSIONS, NIGHT_MIN_SESSIONS = 120, 20
NIGHT_SHIFT = {"gap_atr": 0.25, "open_to_low_atr": 0.20, "dip_bounce": 0.08, "fill_rate": 0.15}


def _open_stats(ind: dict, rows) -> dict | None:
    """Opening behaviour over the given sessions (boolean mask on the bars' index), across every ticker."""
    import pandas as pd
    n = int(pd.Series(rows).sum())
    if n < 1:
        return None
    O, C, L, A = ind["open"], ind["close"], ind["low"], ind["atr10"].shift(1)
    A = A.where(A > 0)
    gap = (O - C.shift(1)) / A
    depth = (O - L) / A
    g, d = gap.loc[rows], depth.loc[rows]
    dips = g <= -0.5
    up = (C.loc[rows] > O.loc[rows]).where(dips)
    nd = int(dips.sum().sum())
    return {"sessions": n,
            "gap_atr": round(float(g.abs().median(axis=1).mean()), 3),
            "open_to_low_atr": round(float(d.median(axis=1).mean()), 3),
            "dip_bounce": round(float(up.sum().sum() / nd), 3) if nd >= 50 else None, "dip_days": nd}


def _desk_stats(pairs: list) -> dict:
    """The desk's own orders and results for (alert, shadow outcome) pairs."""
    lim = [(a, s) for a, s in pairs if a.get("entry_kind") != "close"
           and not str(a.get("order", "")).lower().startswith("buy near the close")
           and s.get("status") in ("closed", "open", "unfilled")]
    filled = [(a, s) for a, s in lim if s.get("status") != "unfilled"]
    at_open = sum(1 for a, s in filled if s.get("fill") is not None and a.get("entry") is not None
                  and float(s["fill"]) < float(a["entry"]) - 1e-9)
    ap = [s for a, s in pairs if grade_of(a) == "aplus" and s.get("status") == "closed"]
    wins = sum(1 for s in ap if float(s["exit"]) > float(s["fill"]))
    return {"limit_orders": len(lim), "limit_filled": len(filled),
            "fill_rate": round(len(filled) / len(lim), 3) if lim else None, "filled_at_open": at_open,
            "aplus_graded": len(ap), "aplus_wins": wins,
            "aplus_win_rate": round(wins / len(ap), 3) if ap else None}


def overnight_watch(ind: dict, alerts: list, shadow: list, start=None) -> dict:
    """Opening behaviour and the desk's results before and since overnight trading began (see the note above)."""
    import pandas as pd
    from . import calendar as cal
    start = pd.Timestamp(start or cal.NIGHT_SESSION_FIRST_DAY)
    idx = ind["close"].index
    pre, post = idx < start, idx >= start
    base = pre.copy()
    if pre.sum() > NIGHT_BASE_SESSIONS:
        base[: int(pre.sum()) - NIGHT_BASE_SESSIONS] = False
    pairs = list(zip(alerts, shadow))
    key = start.date().isoformat()
    out = {"start": key, "sessions_since": int(post.sum()), "before": _open_stats(ind, base),
           "since": _open_stats(ind, post),
           "desk": {"before": _desk_stats([p for p in pairs if str(p[0].get("valid_for", "")) < key]),
                    "since": _desk_stats([p for p in pairs if str(p[0].get("valid_for", "")) >= key])},
           "flags": [], "line": None}
    b, s, n = out["before"], out["since"], out["sessions_since"]
    if not n or not b or not s:
        return out
    pct = lambda x: "n/a" if x is None else f"{100 * x:.0f}%"
    line = (f"Overnight (23/5) trading watch, {n} session{'s' if n != 1 else ''} in: the typical opening gap is "
            f"{s['gap_atr']:.2f} of a day's average range ({b['gap_atr']:.2f} in the {b['sessions']} sessions before), "
            f"{pct(s['dip_bounce'])} of gap-down days closed above their open ({pct(b['dip_bounce'])} before), and the "
            f"day's low sat {s['open_to_low_atr']:.2f} of that range under the open ({b['open_to_low_atr']:.2f} before).")
    ds, db = out["desk"]["since"], out["desk"]["before"]
    if ds["limit_orders"]:
        line += (f" Limit orders since: {ds['limit_filled']} of {ds['limit_orders']} filled"
                 + (f" ({pct(db['fill_rate'])} before)" if db["limit_orders"] else "") + ".")
    if ds["aplus_graded"]:
        line += f" A+ setups graded since: {ds['aplus_wins']} of {ds['aplus_graded']} won."
    if n < NIGHT_MIN_SESSIONS:
        line += f" Too early to judge: {NIGHT_MIN_SESSIONS} sessions are needed."
    else:
        fl = out["flags"]
        for k, what in (("gap_atr", "opening gaps are"), ("open_to_low_atr", "the dip under the open is")):
            if b[k] and abs(s[k] / b[k] - 1) >= NIGHT_SHIFT[k]:
                fl.append(f"{what} {'larger' if s[k] > b[k] else 'smaller'} ({b[k]:.2f} to {s[k]:.2f})")
        if s["dip_bounce"] is not None and b["dip_bounce"] is not None \
                and abs(s["dip_bounce"] - b["dip_bounce"]) >= NIGHT_SHIFT["dip_bounce"]:
            fl.append(f"gap-down days are bought back {'more' if s['dip_bounce'] > b['dip_bounce'] else 'less'} often "
                      f"({pct(b['dip_bounce'])} to {pct(s['dip_bounce'])})")
        if ds["limit_orders"] >= 30 and db["limit_orders"] >= 30 \
                and abs(ds["fill_rate"] - db["fill_rate"]) >= NIGHT_SHIFT["fill_rate"]:
            fl.append(f"limit orders fill {'more' if ds['fill_rate'] > db['fill_rate'] else 'less'} often "
                      f"({pct(db['fill_rate'])} to {pct(ds['fill_rate'])})")
        line += (" Shift to review in the Swing Desk chat before any rule changes: " + "; ".join(fl) + "."
                 if fl else " No shift worth acting on.")
    out["line"] = line
    return out


def grade_of(doc) -> str:
    d = doc or {}
    if d.get("grade_kind") in GRADES:
        return d["grade_kind"]
    return "topup" if d.get("topup_note") or d.get("grade") == "A" else "aplus"


def _cell():
    return {"shadow_n": 0, "shadow_wins": 0, "shadow_ret": 0.0, "live_n": 0, "live_wins": 0, "live_ret": 0.0,
            "stress_n": 0, "stress_wins": 0, "calm_n": 0, "calm_wins": 0, "exits": {}}


def _add_shadow(c: dict, ret: float, alert: dict, reason) -> None:
    c["shadow_n"] += 1
    c["shadow_wins"] += int(ret > 0)
    c["shadow_ret"] += ret
    _wk_add(c, (alert or {}).get("valid_for"))
    reg = "stress" if stressed((alert or {}).get("features") or {}) else "calm"
    c[reg + "_n"] += 1
    c[reg + "_wins"] += int(ret > 0)
    r = reason or "other"
    c["exits"][r] = c["exits"].get(r, 0) + 1
    _cadd(c, condition_of_features((alert or {}).get("features")), ret)


def _round(c: dict) -> dict:
    c["shadow_ret"], c["live_ret"] = round(c["shadow_ret"], 5), round(c["live_ret"], 5)
    return c


def grade_tallies(alerts: list, shadow: list, closed_trades: list) -> dict:
    """{month: {grade: {strategy: cell}}} for the setups the desk sent: each alert's paper result in its
    session's month, your real trades in their exit month."""
    amap = {a.get("id"): a for a in alerts}
    out: dict = {}
    for s in shadow:
        if s.get("status") != "closed" or not s.get("fill"):
            continue
        a = amap.get(s.get("alert_id"))
        m = str((a or {}).get("valid_for", ""))[:7]
        st = s.get("strategy") or (a or {}).get("strategy")
        if not a or len(m) != 7 or not st:
            continue
        ret = float(s["exit"]) / float(s["fill"]) - 1
        _add_shadow(out.setdefault(m, {}).setdefault(grade_of(a), {}).setdefault(st, _cell()), ret, a, s.get("reason"))
    for t in closed_trades:
        a = amap.get(t.get("alert_id"))
        g = t.get("grade_kind") if t.get("grade_kind") in GRADES else (grade_of(a) if a else None)
        m, st = str(t.get("exit_date") or t.get("entry_date") or "")[:7], t.get("strategy")
        if not g or len(m) != 7 or not st:
            continue  # grade unknown (its alert left the export): the month already on record keeps it
        try:
            ret = float(t["exit_price"]) / float(t["entry_price"]) - 1
        except Exception:
            continue
        c = out.setdefault(m, {}).setdefault(g, {}).setdefault(st, _cell())
        c["live_n"] += 1
        c["live_wins"] += int(ret > 0)
        c["live_ret"] += ret
        _cadd(c, t.get("market_condition") or condition_of_features((a or {}).get("features")), ret, live=True)
    for cells in out.values():
        for g in cells.values():
            for c in g.values():
                _round(c)
    return out


def watch_from_scans(scans: list, alerts: list) -> list:
    """The watchlist setups the scans listed but did not send: once per session, ticker and strategy."""
    sent = {(str(a.get("valid_for")), a.get("ticker")) for a in alerts}
    out: dict = {}
    for sc in sorted(scans or [], key=lambda x: str(x.get("started_at") or "")):
        for e in sc.get("near_misses") or []:
            tk, vf = e.get("ticker"), e.get("valid_for")
            if not tk or not vf or (str(vf), tk) in sent or e.get("entry") is None:
                continue
            wid = f"w_{vf}_{tk}_{e.get('strategy')}"
            out.setdefault(wid, {**e, "id": wid, "grade_kind": "watch", "type": "watch"})
    return list(out.values())


def accumulate_watch(prev_doc: dict | None, watch: list, wshadow: list, now) -> tuple[dict, dict]:
    """Paper results of the watchlist, each added once: the scans that list them are pruned later, so the
    months here are never rebuilt, only added to."""
    months = copy.deepcopy((prev_doc or {}).get("watch_months") or {})
    ids = dict((prev_doc or {}).get("watch_ids") or {})
    cutoff = (now.date() - dt.timedelta(days=WATCH_KEEP_DAYS)).isoformat()
    amap = {a["id"]: a for a in watch or []}
    for s in wshadow or []:
        a = amap.get(s.get("alert_id"))
        if not a or s.get("status") != "closed" or not s.get("fill") or a["id"] in ids:
            continue
        vf = str(a.get("valid_for"))
        if vf < cutoff:
            continue
        ret = float(s["exit"]) / float(s["fill"]) - 1
        c = months.setdefault(vf[:7], {}).setdefault(a.get("strategy") or "?", _cell())
        _add_shadow(c, ret, a, s.get("reason"))
        _round(c)
        ids[a["id"]] = vf
    return dict(sorted(months.items())), {k: v for k, v in ids.items() if v >= cutoff}


def _acc():
    return {"n": 0, "wins": 0, "ret": 0.0, "live_n": 0, "live_wins": 0, "live_ret": 0.0, "stress_n": 0,
            "stress_wins": 0, "calm_n": 0, "calm_wins": 0, "wn": 0.0, "ww": 0.0, "exits": {}, "cond": {}}


def _add_acc(r: dict, c: dict, wt: float) -> None:
    r["n"] += c.get("shadow_n", 0)
    r["wins"] += c.get("shadow_wins", 0)
    r["ret"] += c.get("shadow_ret", 0.0)
    for k in ("live_n", "live_wins", "live_ret", "stress_n", "stress_wins", "calm_n", "calm_wins"):
        r[k] += c.get(k, 0)
    wt = wt * eff(c)   # results bunched in one week are not independent evidence
    r["wn"] += wt * (c.get("shadow_n", 0) + 2 * c.get("live_n", 0))
    r["ww"] += wt * (c.get("shadow_wins", 0) + 2 * c.get("live_wins", 0))
    for k, v in (c.get("exits") or {}).items():
        r["exits"][k] = r["exits"].get(k, 0) + v
    _cond_acc(r["cond"], c, wt)


def _fin(r: dict) -> dict:
    n, ln = r["n"], r["live_n"]
    return {"n": n, "wins": r["wins"], "win_rate": round(r["wins"] / n, 4) if n else None,
            "avg_ret": round(r["ret"] / n, 5) if n else None,
            "live_n": ln, "live_wins": r["live_wins"], "live_win_rate": round(r["live_wins"] / ln, 4) if ln else None,
            "live_avg_ret": round(r["live_ret"] / ln, 5) if ln else None,
            "stress_n": r["stress_n"], "stress_wins": r["stress_wins"], "calm_n": r["calm_n"], "calm_wins": r["calm_wins"],
            "weighted_n": round(r["wn"], 1), "weighted_win_rate": round(r["ww"] / r["wn"], 4) if r["wn"] else None,
            "exits": r["exits"], "by_condition": _cond_fin(r["cond"])}


def grade_summary(grade_months: dict, watch_months: dict, now) -> dict:
    """Per grade: all-time, last 3 months, calm vs stressed, your trades, the weighted record the rules use
    (real fills count double, 6-month half-life) and the same per strategy."""
    trees = {"aplus": {m: (c or {}).get("aplus") or {} for m, c in (grade_months or {}).items()},
             "topup": {m: (c or {}).get("topup") or {} for m, c in (grade_months or {}).items()},
             "watch": watch_months or {}}
    out = {}
    for g, tree in trees.items():
        tot, rec, by, first = _acc(), _acc(), {}, None
        for m, cells in sorted(tree.items()):
            if not cells:
                continue
            age = _age_months(m, now)
            wt = 0.5 ** (age / HALF_LIFE_MONTHS)
            first = first or m
            for st, c in cells.items():
                _add_acc(tot, c, wt)
                _add_acc(by.setdefault(st, _acc()), c, wt)
                if age < 3:
                    _add_acc(rec, c, wt)
        r = _fin(tot)
        r.update(first_month=first, label=GRADE_LABEL[g], recent={k: _fin(rec)[k] for k in ("n", "wins", "win_rate", "avg_ret")},
                 by_strategy={st: _fin(v) for st, v in sorted(by.items())})
        out[g] = r
    return out


def _expected_topup(G: dict) -> float:
    if G.get("oos_topup_win_rate"):
        return float(G["oos_topup_win_rate"])
    a = G.get("oos_aplus_win_rate")
    return float(a) - 0.06 if a else 0.69


def topup_policy(stats: dict | None, G: dict) -> dict:
    """normal / tight / off for the weekly top-ups, from their own weighted record against their tested win rate.
    tight = only top-ups that also clear the A+ win estimate; off = no top-ups. Applied daily and weekly."""
    t = ((stats or {}).get("grade_summary") or {}).get("topup") or {}
    exp = _expected_topup(G)
    n, wr = float(t.get("weighted_n") or 0), t.get("weighted_win_rate")
    base = {"mode": "normal", "expected": round(exp, 4), "record": wr, "n": n, "note": ""}
    if n < TOPUP_MIN_N or wr is None:
        return base
    if wr < TOPUP_OFF_WIN:
        return {**base, "mode": "off",
                "note": (f"Weekly top-ups stopped: they won {wr:.0%} over {n:.0f} weighted results (real trades count double), "
                         f"under the {TOPUP_OFF_WIN:.0%} floor; tested {exp:.0%}. The watchlist keeps being graded, and they "
                         "return once the record recovers or the losing stretch ages out.")}
    if wr < exp - TOPUP_TIGHT_GAP:
        return {**base, "mode": "tight",
                "note": (f"Weekly top-ups now need the full A+ win estimate: they won {wr:.0%} over {n:.0f} weighted results "
                         f"vs {exp:.0%} tested.")}
    return base


def topup_strategy_exclusions(stats: dict | None, G: dict) -> dict:
    """{strategy: reason} for strategies whose own top-ups trail the tested top-up win rate (record shrunk
    toward the tested rate, so a few unlucky results don't exclude a strategy)."""
    by = ((((stats or {}).get("grade_summary") or {}).get("topup") or {}).get("by_strategy")) or {}
    exp = _expected_topup(G)
    out = {}
    for st, r in by.items():
        n, wr = float(r.get("weighted_n") or 0), r.get("weighted_win_rate")
        if n < STRAT_TOPUP_MIN_N or wr is None:
            continue
        shr = (wr * n + exp * STRAT_PRIOR_N) / (n + STRAT_PRIOR_N)
        if shr < exp - STRAT_TOPUP_GAP:
            out[st] = (f"its own top-ups won {wr:.0%} over {n:.0f} weighted results (all top-ups tested at {exp:.0%}); "
                       "it can still send A+ setups")
    return out


def aplus_watch(stats: dict | None, G: dict) -> dict | None:
    """A+ setups well under their tested win rate: the weekly recalibration then picks the stricter A+ bar."""
    a = ((stats or {}).get("grade_summary") or {}).get("aplus") or {}
    exp = G.get("oos_aplus_win_rate")
    n, wr = float(a.get("weighted_n") or 0), a.get("weighted_win_rate")
    if not exp or n < APLUS_MIN_N or wr is None or wr >= float(exp) - APLUS_GAP:
        return None
    return {"record": round(wr, 4), "n": round(n, 1), "expected": float(exp),
            "note": (f"A+ setups won {wr:.0%} over {n:.0f} weighted results vs {float(exp):.0%} tested: the weekly "
                     "recalibration will favour the stricter A+ bar until the record recovers.")}


COND_MIN_N = 8         # weighted results of one strategy in one market condition before its own record counts
COND_PRIOR_N = 20      # shrunk toward the strategy's tested win rate in that condition with this weight
COND_GAP = 0.10        # this far under (after shrinkage), or under 58%, the strategy pauses in that condition
COND_MIN_N_AW = 14     # an all-weather strategy (held up in every condition in testing) needs more live evidence
COND_PRIOR_N_AW = 40   # ... and its tested record weighs twice as much before one condition can pause it


def condition_gates_live(stats: dict | None, conditions: dict | None) -> dict:
    """{strategy: {condition: reason}} where a strategy's own record in a market condition (all its graded
    setups and your trades, shrunk toward its tested win rate there) has fallen clearly short. A strategy the
    tests found all-weather needs more live results, and its tested record counts double, before one market
    condition can pause it: it has held up everywhere, so a short streak is more likely noise."""
    table = (conditions or {}).get("table") or {}
    aw_all = (conditions or {}).get("all_weather") or {}
    out = {}
    for st, r in ((stats or {}).get("summary") or {}).items():
        aw = bool((aw_all.get(st) or {}).get("all_weather"))
        min_n, prior_n = (COND_MIN_N_AW, COND_PRIOR_N_AW) if aw else (COND_MIN_N, COND_PRIOR_N)
        for cond, d in (r.get("by_condition") or {}).items():
            n, wr = float(d.get("weighted_n") or 0), d.get("weighted_win_rate")
            if n < min_n or wr is None:
                continue
            prior = ((((table.get(st) or {}).get(cond) or {}).get("oos")) or {}).get("win_rate") or 0.65
            shr = (wr * n + float(prior) * prior_n) / (n + prior_n)
            if shr < max(0.58, float(prior) - COND_GAP):
                out.setdefault(st, {})[cond] = (f"its own setups won {wr:.0%} over {n:.0f} weighted results in "
                                                f"{CONDITION_PLURAL[cond]} (tested {float(prior):.0%} there"
                                                + ("; all-weather in testing, so it needed more evidence" if aw else "") + ")")
    return out


def all_weather_live(stats: dict | None, min_n: float = COND_MIN_N) -> dict:
    """{strategy: verdict} from each strategy's own live and paper record per market condition (weighted, 6-month
    half-life): which strategies are proving all-weather live. A condition counts once it has `min_n` weighted
    results; it needs 3 tested conditions before a verdict means anything."""
    out = {}
    for st, r in ((stats or {}).get("summary") or {}).items():
        bc = {c: {"oos": {"trades": float(d.get("weighted_n") or 0), "win_rate": d.get("weighted_win_rate")}}
              for c, d in (r.get("by_condition") or {}).items()}
        v = all_weather(bc, q={"oos_n": min_n, "train_n": 10 ** 9})
        if len(v["tested"]) >= 2:
            out[st] = v
    return out


EXT_MIN_N = 8          # weighted A+ results from the wider list before its own record can pause it
EXT_GAP = 0.12         # this far under the tested A+ win rate (or under 60%) the wider list pauses


def tier_tallies(alerts: list, shadow: list) -> dict:
    """{month: {tier: cell}} for the A+ setups the desk sent, by the list they came from (core / ext)."""
    amap = {a.get("id"): a for a in alerts}
    out: dict = {}
    for s in shadow:
        if s.get("status") != "closed" or not s.get("fill"):
            continue
        a = amap.get(s.get("alert_id"))
        m = str((a or {}).get("valid_for", ""))[:7]
        if not a or len(m) != 7 or grade_of(a) != "aplus":
            continue
        ret = float(s["exit"]) / float(s["fill"]) - 1
        _add_shadow(out.setdefault(m, {}).setdefault("ext" if a.get("tier") == "ext" else "core", _cell()), ret, a, s.get("reason"))
    for cells in out.values():
        for c in cells.values():
            _round(c)
    return out


def tier_summary(tier_months: dict, now) -> dict:
    by = {}
    for m, cells in sorted((tier_months or {}).items()):
        wt = 0.5 ** (_age_months(m, now) / HALF_LIFE_MONTHS)
        for tier, c in (cells or {}).items():
            _add_acc(by.setdefault(tier, _acc()), c, wt)
    return {t: {k: v for k, v in _fin(r).items() if k not in ("exits", "by_condition")} for t, r in by.items()}


def ext_live_policy(stats: dict | None, G: dict) -> dict | None:
    """Pauses the wider list on its own A+ record: None while it holds up (or has too few results), else
    {"status": "off", "reason", "record", "n"}. It returns by itself once the record recovers or ages out."""
    e = ((stats or {}).get("tier_summary") or {}).get("ext") or {}
    exp = float(G.get("oos_aplus_win_rate") or 0.75)
    n, wr = float(e.get("weighted_n") or 0), e.get("weighted_win_rate")
    if n < EXT_MIN_N or wr is None or wr >= max(0.60, exp - EXT_GAP):
        return None
    return {"status": "off", "record": round(wr, 4), "n": round(n, 1),
            "reason": (f"The wider list is paused on its own record: its A+ setups won {wr:.0%} over {n:.0f} weighted results "
                       f"(tested A+ {exp:.0%}). The original list keeps trading; the wider list returns once its record "
                       "recovers or the losing stretch ages out.")}


# Dec 1, 2026 (the owner: keep every result forever and use it every day): the record grows by about 20 KB a month
# (a cell per strategy, grade and month), so learning/stats would have passed the 256 KB a document may hold within
# a year. The last STATS_MONTHLY months stay month by month (the rules weigh months with a 6-month half-life); older
# whole years are folded into one cell per year ("YYYY-Y", every count and sum added, nothing dropped; past
# STATS_YEARS such years the oldest joins the next, where it weighs nothing but still counts all-time), and the
# month-by-month maps are stored compressed (packed_z, read back by portfolio.load_collection). Every weekly backup
# keeps the doc as it was that week, so the month-by-month detail of folded years stays in the vault.
STATS_MONTHLY = 12
STATS_YEARS = 5           # folded years kept apart; an older one joins the next (all-time totals are never lost)
STATS_MAPS = ("months", "grade_months", "watch_months", "tier_months")


def _deep_add(a: dict, b: dict) -> dict:
    """a + b, leaf by leaf (numbers added, dicts merged), as a new dict. A cell's week counts ("wk", keyed by week)
    become two sums once folded (see eff): the weeks of a folded year never meet again."""
    out = dict(a)
    for k, v in b.items():
        if k == "wk" and isinstance(v, dict):      # a folded cell keeps its weeks as two sums (see eff)
            out["wk_ind"] = round(float(out.get("wk_ind") or 0) + sum(n / (1.0 + (n - 1) * CLUSTER_RHO) for n in v.values() if n > 0), 4)
            out["wk_tot"] = int(out.get("wk_tot") or 0) + sum(v.values())
            continue
        if isinstance(v, dict):
            out[k] = _deep_add(out.get(k) if isinstance(out.get(k), dict) else {}, v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(out.get(k), (int, float)):
            out[k] = round(out[k] + v, 6) if isinstance(v, float) or isinstance(out[k], float) else out[k] + v
        elif k not in out:
            out[k] = v
    return out


def fold_years(tree: dict, now) -> dict:
    """Months of whole years that are all older than STATS_MONTHLY months, added into one "YYYY-Y" cell each."""
    out = {}
    for m, cells in sorted((tree or {}).items()):
        y = m[:4]
        whole_year_old = len(m) == 7 and m[4] == "-" and m[5:].isdigit() and \
            (now.year * 12 + now.month) - (int(y) * 12 + 12) >= STATS_MONTHLY
        key = f"{y}-Y" if whole_year_old else m
        out[key] = _deep_add(out.get(key) or {}, cells or {}) if key != m else cells
    years = sorted(k for k in out if k.endswith("-Y"))
    while len(years) > STATS_YEARS:              # the oldest year joins the next (it weighs nothing by then; totals stay)
        out[years[1]] = _deep_add(out.pop(years[0]), out[years[1]])
        years = years[1:]
    return dict(sorted(out.items()))


def pack_stats(doc: dict) -> dict:
    """The document as saved: the month-by-month maps compressed (portfolio.load_collection unpacks packed_z)."""
    import base64
    import zlib
    maps = {k: doc[k] for k in STATS_MAPS if k in doc}
    raw = json.dumps(maps, separators=(",", ":"), default=str).encode()
    return {**{k: v for k, v in doc.items() if k not in STATS_MAPS},
            "packed_z": base64.b64encode(zlib.compress(raw, 9)).decode(), "packed_keys": sorted(maps)}


def stats_doc(prev_doc: dict | None, alerts: list, shadow: list, closed_trades: list, export_complete: bool, now,
              watch: list | None = None, wshadow: list | None = None) -> dict:
    fresh = monthly_tallies(alerts, shadow, closed_trades)
    oldest = min((str(a.get("valid_for", ""))[:7] for a in alerts if a.get("valid_for")), default=None)
    months = merge_months((prev_doc or {}).get("months") or {}, fresh, export_complete, oldest)
    prev_gm = {m: c for m, c in ((prev_doc or {}).get("grade_months") or {}).items()
               if isinstance(c, dict) and all(isinstance(v, dict) and "shadow_n" not in v for v in c.values())}
    gm = merge_months(prev_gm, grade_tallies(alerts, shadow, closed_trades), export_complete, oldest)
    wm, wids = accumulate_watch(prev_doc, watch or [], wshadow or [], now)
    tm = merge_months((prev_doc or {}).get("tier_months") or {}, tier_tallies(alerts, shadow), export_complete, oldest)
    firsts = dict((prev_doc or {}).get("first_months") or {})
    for m, cells in months.items():
        if not m.endswith("-Y"):
            for st in cells or {}:
                firsts[st] = min(firsts.get(st, m), m)
    months, gm, wm, tm = (fold_years(t, now) for t in (months, gm, wm, tm))
    return {"updated_at": now.isoformat(timespec="seconds"), "months": months, "summary": summary(months, now, firsts),
            "first_months": dict(sorted(firsts.items())),
            "grade_months": gm, "watch_months": wm, "watch_ids": wids, "grade_summary": grade_summary(gm, wm, now),
            "tier_months": tm, "tier_summary": tier_summary(tm, now), "cluster_rho": CLUSTER_RHO,
            "half_life_months": HALF_LIFE_MONTHS,
            "about": ("Monthly tallies of every graded alert (shadow) and real trade (live) per strategy, kept "
                      "permanently; score adjustments use them with live fills counted double and a 6-month half-life. "
                      "grade_months splits the same record into A+ setups and weekly top-ups (per strategy); "
                      "watch_months grades the watchlist setups that were listed but not sent.")}
