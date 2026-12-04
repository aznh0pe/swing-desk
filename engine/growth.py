"""Is the account growing as fast as its own setups allow?

Dec 3, 2026 (the owner: "keep growing the portfolio ... identify any opportunities and optimizations that haven't
been utilized"). Until this module the desk graded every setup and every trade but never the account as a whole: it
could not say whether the account beat simply holding SPY, how much of the money was at work, or how many slots
stood empty while A+ setups filled on paper. And the weekly account simulation (backtest.portfolio) assumed every
setup of a day has an order and the best-scored fills are kept, while an owner with three free slots places three
orders and about two of them fill.

account()           daily review: the account's value day by day (ledger plus open positions at the close), its
                    time-weighted return against the same money put into SPY on the same days, how much of it was
                    invested and how many position slots were in use. Kept in learning/account: the last
                    RECOMPUTE sessions are worked out again on every run (a trade recorded late is picked up), older
                    days are kept as they were, and whole years older than last year are folded into one line each,
                    so the document stays small for good.
left_idle()         daily review: A+ setups that would have filled on a day a slot stayed free, by why the slot was
                    empty (no order placed / order placed and the price never came down / nothing to place).
placement_replay()  the tested setups through the account with the orders it really has to place.
weekly_check()      weekly recalibration: placement_replay at several orders-per-free-slot settings and at several
                    position counts and sizes, in both periods, plus where the account has room (days with a free
                    slot and no A+ setup, by market condition). Evidence: the position count, size and risk are the
                    owner's settings and the desk never changes them.
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd

FLOW_TYPES = ("initial", "deposit", "withdrawal", "income")   # money in or out by the owner; "pnl" is the trading result
WINDOW = 10        # sessions in the "lately" figures
RECOMPUTE = 60     # sessions worked out again on every run
BENCH = "SPY"
PLACE_MULTS = (1.0, 1.5, 2.0, 3.0)
# Dec 3, 2026, 7:40 PM (the owner): the portfolio is judged on its own results, day, week, month, year and in total,
# not on how SPY did. The "trails SPY over 20 sessions" weak spot is gone: over a few weeks it measured how much the
# market rallied, and an account about 40% invested lags every rally by design. SPY stays one reference line on the
# total (over a year it says whether the desk earned more than an index fund) and triggers nothing.
# The early warning is the week: every day the last WEEK_SESSIONS sessions are compared with tested weeks in the same
# market condition (week_ranges, from the account replay); worse than 9 in 10 of them is a weak spot ("bad_week").
WEEK_SESSIONS = 5            # a week: the last five sessions, judged every day
WEEK_MIN_TRADES = 4          # closed trades before a week's win rate is judged
WEEK_MIN_WINDOWS = 30        # tested weeks a market condition needs before its own range is used
# What a tested week looked like on the Nov 14, 2026 book (week_ranges), used until the weekly run writes its own
# (grading.growth_check.week_ranges). On those tested weeks the bad-week rule fired on 10-14% of weeks in every
# market condition and period ("flag_share"): about 1 week in 9, as meant.
DEFAULT_WEEK_RANGES: dict = {"sessions": 5, "min_trades": 4, "periods": {"2008-2021": {"bear_calm": {"windows": 273, "ret": {"p05": -0.0173, "p10": -0.0058, "p25": 0.0011, "p50": 0.0074}, "neg_share": 0.1758, "judged": 137, "win": {"p05": 0.2857, "p10": 0.4714, "p25": 0.5714, "p50": 0.75}, "flag_share": 0.1062}, "bear_stress": {"windows": 223, "ret": {"p05": -0.0805, "p10": -0.0534, "p25": -0.0205, "p50": -0.0008}, "neg_share": 0.5067, "judged": 121, "win": {"p05": 0.0, "p10": 0.1429, "p25": 0.25, "p50": 0.5}, "flag_share": 0.1211}, "bull_calm": {"windows": 2215, "ret": {"p05": -0.0159, "p10": -0.0087, "p25": 0.0, "p50": 0.0055}, "neg_share": 0.2293, "judged": 1063, "win": {"p05": 0.2857, "p10": 0.4, "p25": 0.5714, "p50": 0.75}, "flag_share": 0.1111}, "bull_stress": {"windows": 560, "ret": {"p05": -0.0432, "p10": -0.0322, "p25": -0.0107, "p50": 0.0}, "neg_share": 0.45, "judged": 241, "win": {"p05": 0.1429, "p10": 0.25, "p25": 0.4, "p50": 0.6}, "flag_share": 0.1143}, "all": {"windows": 3271, "ret": {"p05": -0.0308, "p10": -0.014, "p25": -0.0014, "p50": 0.0043}, "neg_share": 0.2816, "judged": 1562, "win": {"p05": 0.25, "p10": 0.3333, "p25": 0.5, "p50": 0.75}, "flag_share": 0.1076}}, "2022-now": {"bear_calm": {"windows": 146, "ret": {"p05": -0.015, "p10": -0.0092, "p25": -0.0001, "p50": 0.0054}, "neg_share": 0.2534, "judged": 88, "win": {"p05": 0.3567, "p10": 0.5, "p25": 0.5929, "p50": 0.75}, "flag_share": 0.1164}, "bear_stress": {"windows": 127, "ret": {"p05": -0.0364, "p10": -0.0185, "p25": -0.0029, "p50": 0.003}, "neg_share": 0.2992, "judged": 72, "win": {"p05": 0.2275, "p10": 0.3333, "p25": 0.5, "p50": 0.75}, "flag_share": 0.1024}, "bull_calm": {"windows": 738, "ret": {"p05": -0.0123, "p10": -0.0046, "p25": 0.0015, "p50": 0.0091}, "neg_share": 0.1802, "judged": 407, "win": {"p05": 0.4, "p10": 0.5, "p25": 0.6667, "p50": 0.8333}, "flag_share": 0.1111}, "bull_stress": {"windows": 204, "ret": {"p05": -0.0342, "p10": -0.0216, "p25": -0.0111, "p50": 0.0}, "neg_share": 0.4608, "judged": 90, "win": {"p05": 0.25, "p10": 0.3286, "p25": 0.4286, "p50": 0.6667}, "flag_share": 0.1373}, "all": {"windows": 1215, "ret": {"p05": -0.0202, "p10": -0.0116, "p25": 0.0, "p50": 0.0065}, "neg_share": 0.2486, "judged": 657, "win": {"p05": 0.3333, "p10": 0.4286, "p25": 0.6, "p50": 0.8}, "flag_share": 0.1202}}}, "about": "Every run of 5 sessions in the tested account (the setups the desk sends, the owner's settings): 'ret' is what its closed trades made as a share of the account, 'win' the share of them that won (runs with 4+ closed). The daily week check compares the live last 5 sessions with these.", "source": "Nov 14, 2026 book (tested; 7 positions, 14% cap, 2% risk; A+ and weekly top-ups)"}
IDLE_MIN, IDLE_WIN = 5, 0.70                   # 5+ A+ setups left without an order on free-slot days, 70%+ won
PLACE_GAIN = 1.15                              # more orders per free slot grew the tested account 15%+ faster, both periods
LIVE_MIN_TRADES = 100                          # closed live trades before more risk per trade is even considered
STEP_DOWN_DD_SLACK = 0.01                      # "both alarms" may not deepen the worst drawdown by more than a point


def _d(v) -> str:
    return str(v or "")[:10]


def _f(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if x == x else default
    except (TypeError, ValueError):
        return default


def _pos_key(t: dict):
    return t.get("parent_id") or t.get("id")


def _entry_day(t: dict) -> str:
    return _d(t.get("entry_date") or t.get("opened_at"))


def _exit_day(t: dict) -> str | None:
    if t.get("status") != "closed":
        return None
    return _d(t.get("exit_date") or t.get("closed_at")) or None


def max_open_of(settings: dict | None) -> int:
    s = settings or {}
    return int(_f(s.get("max_open_positions") or s.get("max_open"), 5) or 5)


# ----------------------------------------------------------------------------- the account, day by day
def _rows(trades: list, ledger: list, settings: dict, close: pd.DataFrame, sessions: list[str], bench: str) -> dict:
    """One row per session: value at the close, the owner's money in or out, cost of the open positions, how many,
    and the benchmark's close."""
    led = [(_d(l.get("date") or l.get("created_at") or l.get("at")), _f(l.get("amount")), l.get("type")) for l in ledger]
    if not any(t == "initial" for _, _, t in led):       # the same rule as portfolio.funds(): no ledger entry yet
        first = min([d for d, _, _ in led if d] + [e for e in (_entry_day(t) for t in trades) if e] + sessions[:1])
        led.append((first, _f((settings or {}).get("initial_balance"), 5000.0), "initial"))
    led = sorted((d, a, t) for d, a, t in led if d)
    idx = {d: i for i, d in enumerate(sessions)}
    book = np.zeros(len(sessions))
    flow = np.zeros(len(sessions))
    before = 0.0                                           # money and results from before the first session shown
    for d, a, t in led:
        i = next((idx[s] for s in sessions if s >= d), None)   # a weekend entry counts on the next session
        if d < sessions[0]:
            before += a
            continue
        if i is None:
            continue
        book[i] += a
        if t in FLOW_TYPES:
            flow[i] += a
    book = before + np.cumsum(book)
    cl = close.reindex(pd.to_datetime(sessions))
    spy = cl[bench].values if bench in cl.columns else np.full(len(sessions), np.nan)
    cost = np.zeros(len(sessions))
    gain = np.zeros(len(sessions))
    keys = [set() for _ in sessions]
    for t in trades:
        e, x = _entry_day(t), _exit_day(t)
        sh, ep = _f(t.get("shares")), _f(t.get("entry_price"))
        if not e or sh <= 0 or ep <= 0 or (t.get("status") not in ("open", "closed")):
            continue
        px = cl[t.get("ticker")].values if t.get("ticker") in cl.columns else None
        for i, s in enumerate(sessions):
            if s < e or (x is not None and s >= x):       # held at the close of s: bought by then, not yet sold
                continue
            cost[i] += sh * ep
            keys[i].add(_pos_key(t))
            if px is not None and px[i] == px[i]:
                gain[i] += sh * (px[i] - ep)
    return {"sessions": sessions, "value": book + gain, "flow": flow, "cost": cost, "n": np.array([len(k) for k in keys]),
            "spy": spy, "net_flows": float(sum(a for _, a, t in led if t in FLOW_TYPES))}


def account(trades: list, ledger: list, settings: dict, close: pd.DataFrame, today, prev: dict | None = None,
            bench: str = BENCH) -> dict | None:
    """The learning/account document: the account against the same money in SPY, and how much of it was at work."""
    today_s = today.isoformat() if hasattr(today, "isoformat") else _d(today)
    all_s = [d.date().isoformat() for d in pd.to_datetime(close.index) if d.date().isoformat() <= today_s]
    if not all_s:
        return None
    led_days = [_d(l.get("date") or l.get("created_at") or l.get("at")) for l in ledger]
    starts = [d for d in led_days if d] + [e for e in (_entry_day(t) for t in trades) if e]
    if not starts:
        return None
    start = min(starts)
    prev = prev or {}
    kept = {r[0]: r for r in prev.get("days") or []}
    years = dict(prev.get("years") or {})
    sessions = [s for s in all_s if s >= start]
    if not sessions:
        return None
    # work out the newest RECOMPUTE sessions again; older days come from the stored document as they were
    cut = sessions[-RECOMPUTE] if len(sessions) > RECOMPUTE else sessions[0]
    have_older = all(s in kept for s in sessions if s < cut) and (start >= all_s[0] or bool(kept) or bool(years))
    if not have_older:
        cut = sessions[0]
    fresh = [s for s in sessions if s >= cut]
    r = _rows(trades, ledger, settings, close, fresh, bench)
    rows = [kept[s] for s in sorted(kept) if s < cut and s >= start]
    rows += [[s, round(float(r["value"][i]), 2), round(float(r["flow"][i]), 2), round(float(r["cost"][i]), 2),
              int(r["n"][i]), (round(float(r["spy"][i]), 4) if r["spy"][i] == r["spy"][i] else None)]
             for i, s in enumerate(fresh)]
    # whole years older than last year are folded into one line each
    this_year = int(today_s[:4])
    old = sorted({x[0][:4] for x in rows if int(x[0][:4]) < this_year - 1})
    for y in old:
        yr = [x for x in rows if x[0][:4] == y]
        base = _carry(years, y)
        fac = _factors(yr, base)
        years[y] = {"factor": fac["factor"], "spy_factor": fac["spy_factor"], "sessions": len(yr),
                    "invested_sum": round(sum(x[3] / x[1] for x in yr if x[1] > 0), 4), "positions_sum": int(sum(x[4] for x in yr)),
                    "cost_sum": round(sum(x[3] for x in yr), 2),
                    "end_value": yr[-1][1], "end_spy": fac["last_spy"], "end_units": fac["units"], "first": yr[0][0], "last": yr[-1][0]}
        rows = [x for x in rows if x[0][:4] != y]
    doc = {"id": "account", "days": rows, "years": years, "since": (min([v["first"] for v in years.values()] + [rows[0][0]]) if rows else None),
           "bench": bench, "max_open": max_open_of(settings), "net_flows": round(float(r["net_flows"]), 2)}
    doc["summary"] = summary(doc)
    return doc


def _carry(years: dict, before_year: str) -> dict:
    """Where the account stood at the end of the years folded before `before_year`."""
    ys = sorted(y for y in years if y < before_year)
    if not ys:
        return {}
    last = years[ys[-1]]
    return {"value": last["end_value"], "spy": last["end_spy"], "units": last["end_units"],
            "factor": float(np.prod([years[y]["factor"] for y in ys])),
            "spy_factor": float(np.prod([years[y]["spy_factor"] for y in ys if years[y].get("spy_factor")]) or 1.0)}


def _factors(rows: list, base: dict | None = None) -> dict:
    """Time-weighted growth of the account and of the benchmark over `rows` (money moved in or out counts at the
    start of its day), and the benchmark units the same money would hold."""
    base = base or {}
    pv, ps, units = base.get("value"), base.get("spy"), _f(base.get("units"))
    fac, sfac = 1.0, 1.0
    for d, v, f, c, n, s in rows:
        start_v = (pv or 0.0) + f
        if start_v > 0:
            fac *= v / start_v
        if s is not None:
            ref = ps if ps else s                          # the first day's money buys at that day's close
            units += f / ref
            if ps:
                sfac *= s / ps
            ps = s
        pv = v
    return {"factor": round(fac, 6), "spy_factor": round(sfac, 6), "units": round(units, 6), "last_spy": ps}


def summary(doc: dict) -> dict:
    """The figures the journal and the dashboard show, from the stored days and folded years."""
    rows, years = doc.get("days") or [], doc.get("years") or {}
    if not rows:
        return {}
    base = _carry(years, "9999")
    fac = _factors(rows, base)
    factor = fac["factor"] * (base.get("factor") or 1.0)
    spy_factor = fac["spy_factor"] * (base.get("spy_factor") or 1.0)
    value = rows[-1][1]
    mirror = fac["units"] * fac["last_spy"] if fac["last_spy"] else None
    flows = _f(doc.get("net_flows"))                     # the owner's money in, net of money and income taken out
    traded = [x for x in rows if x[4] > 0]
    first_trade = traded[0][0] if traded else None
    since_tr = [x for x in rows if first_trade and x[0] >= first_trade]
    n_all = len(since_tr) + sum(v.get("sessions") or 0 for v in years.values())
    inv_all = sum(x[3] / x[1] for x in since_tr if x[1] > 0) + sum(v.get("invested_sum") or 0.0 for v in years.values())
    pos_all = sum(x[4] for x in since_tr) + sum(v.get("positions_sum") or 0 for v in years.values())
    cost_all = sum(x[3] for x in since_tr) + sum(v.get("cost_sum") or 0.0 for v in years.values())
    last = rows[-WINDOW:]
    mo = int(doc.get("max_open") or 5)
    out = {"since": doc.get("since"), "sessions": len(rows) + sum(v.get("sessions") or 0 for v in years.values()),
           "asof": rows[-1][0], "value": round(value, 2), "gain": round(value - flows, 2),
           "return": round(factor - 1, 5),
           "spy_return": round(spy_factor - 1, 5) if fac["last_spy"] else None,
           "spy_value": round(mirror, 2) if mirror is not None else None,
           "invested": {"avg": round(inv_all / n_all, 4) if n_all else None,
                        "lately": round(float(np.mean([x[3] / x[1] for x in last if x[1] > 0] or [0.0])), 4),
                        "today": round(rows[-1][3] / rows[-1][1], 4) if rows[-1][1] > 0 else None},
           "positions": {"max": mo, "avg": round(pos_all / n_all, 1) if n_all else None,
                         "lately": round(float(np.mean([x[4] for x in last])), 1), "today": int(rows[-1][4]),
                         "free_slot_days_lately": int(sum(1 for x in last if x[4] < mo)), "window": len(last)},
           "return_on_invested": round((value - flows) / (cost_all / n_all), 5) if n_all and cost_all > 0 else None}
    if out["spy_return"] is not None:
        out["ahead"] = round(out["return"] - out["spy_return"], 5)
    # Dec 3, 2026: the first live reading showed 13 positions and 143% of the account invested on Nov 20, and 10 and
    # 107% on Dec 1, against a limit of 7: more than the settings allow, and above 100% the account is borrowing. The
    # line said only how often a slot was free. Now it also says how often more was open than the settings allow.
    share = lambda x: x[3] / x[1] if x[1] > 0 else 0.0
    over = [x for x in last if x[4] > mo or share(x) > 1.0]
    if over:
        top = max(over, key=lambda x: (share(x), x[4]))
        out["over_limit"] = {"days_lately": len(over), "window": len(last), "day": top[0], "positions": int(top[4]),
                             "invested": round(share(top), 4)}
    out["line"] = account_line(out)
    return out


def _pp(x, signed=True) -> str:
    return (f"{100 * x:+.1f}%" if signed else f"{100 * x:.0f}%") if x is not None else "?"


def _day_label(d: str) -> str:
    try:
        t = dt.date.fromisoformat(d)
        return f"{t.strftime('%b')} {t.day}" + (f", {t.year}" if t.year != dt.date.today().year else "")
    except ValueError:
        return d


def _pr(x) -> str:
    """A return with enough decimals to show a small day: +0.04%, -0.31%, +1.2%."""
    return "?" if x is None else (f"{100 * x:+.2f}%" if abs(x) < 0.01 else f"{100 * x:+.1f}%")


def _usd(x) -> str:
    return f"{'+' if x >= 0 else '-'}${abs(x):,.0f}"


def account_line(s: dict) -> str:
    inv, pos = s.get("invested") or {}, s.get("positions") or {}
    line = f"Account: ${s.get('value', 0):,.0f}, {_pp(s.get('return'))} since {_day_label(str(s.get('since')))}"
    if s.get("gain") is not None:
        line += f" ({_usd(s['gain'])} after money moved in or out)"
    line += "."
    if inv.get("avg") is not None:
        line += (f" On average {_pp(inv['avg'], False)} of the account was invested, in {pos.get('avg')} of {pos.get('max')} "
                 f"positions; over the last {pos.get('window')} sessions {_pp(inv.get('lately'), False)} in {pos.get('lately')} "
                 "positions.")
    # Dec 3, 2026: the line used to end "with a free slot on N of them", counted at the close, next to the "Free slots:"
    # line, which counts the slots open while orders could be placed: the first live entry said 6 and 4 for the same
    # ten sessions. The free-slot count is said once, by the "Free slots:" line (left_idle).
    ov = s.get("over_limit")
    if ov:
        line += (f" On {ov['days_lately']} of them more was open than the settings allow: the most was {ov['positions']} positions "
                 f"and {_pp(ov['invested'], False)} of the account on {_day_label(str(ov['day']))} (the limit is {pos.get('max')} "
                 "positions, and above 100% the account is borrowing).")
    if s.get("return_on_invested") is not None and inv.get("avg") is not None and inv["avg"] < 0.9:
        line += f" The money that was invested earned {_pp(s['return_on_invested'])}."
    if s.get("spy_return") is not None and s.get("spy_value") is not None:
        line += (f" For reference only (it changes nothing): the same money held in SPY since "
                 f"{_day_label(str(s.get('since')))} would be ${s['spy_value']:,.0f} ({_pp(s['spy_return'])}).")
    return line


# ----------------------------------------------------------------------------- the portfolio's own results
PERIOD_LABEL = {"day": "today", "week": "this week", "month": "this month", "year": "this year", "total": "since"}


def closed_trades(trades: list) -> list:
    """Every closed part of a trade, oldest first: its day, position, dollars and cost (the trade's own "pnl" when
    it has one, as the dashboard uses it)."""
    out = []
    for t in trades or []:
        x = _exit_day(t)
        e, xp, sh = _f(t.get("entry_price")), _f(t.get("exit_price")), _f(t.get("shares"))
        if not x or e <= 0 or xp <= 0:
            continue
        pnl = _f(t.get("pnl"), sh * (xp - e)) if t.get("pnl") is not None else sh * (xp - e)
        out.append({"day": x, "key": _pos_key(t), "ticker": t.get("ticker"),
                    "strategy": t.get("strategy_label") or t.get("strategy") or "unknown", "pnl": pnl, "cost": sh * e})
    return sorted(out, key=lambda r: r["day"])


def positions_of(parts: list) -> list:
    """Closed parts merged into trades the way the dashboard counts them (a position sold in parts is one trade;
    it won when its parts made money together): {day (last part), ticker, strategy, pnl, ret}."""
    by = {}
    for c in parts:
        g = by.get(c["key"])
        if g is None:
            by[c["key"]] = dict(c)
            continue
        g["pnl"] += c["pnl"]
        g["cost"] += c["cost"]
        g["day"] = max(g["day"], c["day"])
    out = [{**g, "ret": g["pnl"] / g["cost"] if g["cost"] > 0 else 0.0} for g in by.values()]
    return sorted(out, key=lambda r: r["day"])


def _period_start(key: str, asof: str) -> str:
    d = dt.date.fromisoformat(asof)
    return {"day": asof, "week": (d - dt.timedelta(days=d.weekday())).isoformat(), "month": asof[:7] + "-01",
            "year": asof[:4] + "-01-01"}.get(key, "")


def performance(doc: dict, trades: list) -> dict:
    """The portfolio's own results today, this week (from Monday), this month, this year and since its first day:
    the return after money moved in or out (marked at each close, open positions included), the profit in dollars,
    and the trades closed in the period, won and lost. Owner, Dec 3, 2026: "how the portfolio is doing every day and
    how it's performing each week, month, year and total in aggregate"."""
    rows, years = doc.get("days") or [], doc.get("years") or {}
    if not rows:
        return {}
    asof = rows[-1][0]
    parts = [c for c in closed_trades(trades) if c["day"] <= asof]
    s = doc.get("summary") or summary(doc)
    out = []
    for key in ("day", "week", "month", "year", "total"):
        lo = _period_start(key, asof)
        if key == "total":
            first, ret, pnl = s.get("since") or rows[0][0], s.get("return"), s.get("gain")
        else:
            pr = [x for x in rows if x[0] >= lo]
            prev = [x for x in rows if x[0] < lo]
            base = {"value": prev[-1][1]} if prev else _carry(years, "9999")
            fac = _factors(pr, {"value": base.get("value")} if base.get("value") else {})
            first, ret = pr[0][0], fac["factor"] - 1
            pnl = pr[-1][1] - (base.get("value") or 0.0) - sum(x[2] for x in pr)
        cl = positions_of([c for c in parts if c["day"] >= lo])     # the period's closed parts, then merged, as the dashboard does
        won = sum(1 for c in cl if c["pnl"] > 0)
        out.append({"key": key, "from": first, "to": asof, "return": round(float(ret or 0.0), 5), "pnl": round(float(pnl or 0.0), 2),
                    "closed": len(cl), "won": won, "win_rate": round(won / len(cl), 4) if cl else None,
                    "realized": round(sum(c["pnl"] for c in cl), 2),
                    "avg_ret": round(float(np.mean([c["ret"] for c in cl])), 5) if cl else None})
    return {"asof": asof, "periods": out, "line": performance_line(out)}


def performance_line(periods: list) -> str:
    tot = next((p for p in periods if p["key"] == "total"), None)
    parts = []
    for p in periods:
        if p["key"] in ("week", "month", "year") and tot and p["from"] == tot["from"]:
            continue                                   # it started before the account: the same as the total
        name = (f"since {_day_label(str(p['from']))}" if p["key"] == "total" else PERIOD_LABEL[p["key"]])
        tr = (f"no trades closed" if not p["closed"] else
              f"{p['won']} of {p['closed']} closed trade{'s' if p['closed'] != 1 else ''} won"
              + (f" ({_pp(p['win_rate'], False)})" if p["key"] == "total" else ""))
        parts.append(f"{name} {_pr(p['return'])} ({_usd(p['pnl'])}), {tr}")
    return "Performance (the portfolio's own results, after money moved in or out): " + "; ".join(parts) + "."


# ----------------------------------------------------------------------------- the week, against tested weeks
def _range_for(ranges: dict | None, condition: str | None) -> tuple[dict | None, str | None]:
    """The tested range for this market condition: 2022-now when it has enough weeks, else 2008-2021, else every
    condition together since 2022."""
    per = (ranges or {}).get("periods") or {}
    for name in ("2022-now", "2008-2021"):
        r = (per.get(name) or {}).get(condition or "")
        if r and (r.get("windows") or 0) >= WEEK_MIN_WINDOWS:
            return r, f"{name}, {condition}"
    for name in ("2022-now", "2008-2021"):
        r = (per.get(name) or {}).get("all")
        if r and r.get("windows"):
            return r, f"{name}, every market condition"
    return None, None


def week_check(doc: dict, trades: list, condition: str | None, ranges: dict | None = None) -> dict:
    """The last WEEK_SESSIONS sessions against tested weeks in the same market condition, every day. Realized
    results on both sides (the trades closed in the window, as a share of the account when it began), so the live
    week and the tested weeks are measured the same way. Worse than 9 in 10 tested weeks, by the share of trades
    won (with WEEK_MIN_TRADES closed) or by the result, is a weak spot: something is wrong, and the daily review
    studies it strategy by strategy the same day. Never a reason to send fewer A+ setups."""
    rows = doc.get("days") or []
    if len(rows) <= WEEK_SESSIONS:
        return {}
    win_rows = rows[-WEEK_SESSIONS:]
    lo, hi, base = win_rows[0][0], win_rows[-1][0], rows[-WEEK_SESSIONS - 1][1]
    cl = positions_of([c for c in closed_trades(trades) if lo <= c["day"] <= hi])
    won = sum(1 for c in cl if c["pnl"] > 0)
    realized = sum(c["pnl"] for c in cl)
    ret = realized / base if base > 0 else 0.0
    by = {}
    for c in cl:
        b = by.setdefault(c["strategy"], {"strategy": c["strategy"], "closed": 0, "won": 0, "pnl": 0.0})
        b["closed"] += 1
        b["won"] += int(c["pnl"] > 0)
        b["pnl"] += c["pnl"]
    out = {"from": lo, "to": hi, "condition": condition, "closed": len(cl), "won": won,
           "win_rate": round(won / len(cl), 4) if cl else None, "realized": round(realized, 2), "return": round(ret, 5),
           "by_strategy": sorted(({**v, "pnl": round(v["pnl"], 2)} for v in by.values()), key=lambda v: v["pnl"])}
    rng, src = _range_for(ranges or DEFAULT_WEEK_RANGES, condition)
    worse = []
    if rng:
        out["tested"] = {"from": src, **{k: rng.get(k) for k in ("windows", "ret", "judged", "win", "neg_share")}}
        if len(cl) >= WEEK_MIN_TRADES and (rng.get("judged") or 0) >= 20 and out["win_rate"] < (rng.get("win") or {}).get("p10", -1):
            worse.append(f"{won} of {len(cl)} closed trades won, where 9 in 10 tested weeks had at least "
                         f"{_pp(rng['win']['p10'], False)}")
        if ret < (rng.get("ret") or {}).get("p10", -9):
            worse.append(f"the closed trades came to {_pr(ret)} of the account, where 9 in 10 tested weeks did better "
                         f"than {_pr(rng['ret']['p10'])}")
    out["worse_than_tested"] = bool(worse)
    from . import strategies as S
    cname = S.CONDITION_LABEL.get(condition, condition) if condition else "this market"
    cname = cname[:1].lower() + cname[1:] if cname else cname
    head = (f"Week check (the last {WEEK_SESSIONS} sessions, {_day_label(lo)} to {_day_label(hi)}, {cname}): "
            + (f"{won} of {len(cl)} closed trades won, {_pr(ret)} of the account realized." if cl else "no trades closed."))
    if not rng:
        out["line"] = head + " No tested range yet."
    elif worse:
        lost = [f"{b['strategy']} {b['won']} of {b['closed']} ({_usd(b['pnl'])})" for b in out["by_strategy"] if b["pnl"] < 0][:4]
        out["measure"] = "; ".join(worse) + f" ({src})"
        out["line"] = (head + " WORSE than 9 in 10 tested weeks in this market: " + "; ".join(worse) + ". Something is "
                       "wrong; the daily review studies it strategy by strategy today"
                       + (f" (losses: {', '.join(lost)})" if lost else "") + ".")
    else:
        w10, r10 = (rng.get("win") or {}).get("p10"), (rng.get("ret") or {}).get("p10")
        out["line"] = (head + f" Inside the tested range: 9 in 10 tested weeks in this market won at least "
                       f"{_pp(w10, False)} of their trades and did better than {_pr(r10)}.")
    return out


def week_ranges(sent: dict, acct: dict | None, calendar: pd.Series, split) -> dict:
    """What a tested week looks like, per period and market condition: every run of WEEK_SESSIONS sessions in the
    account replay of the setups the desk sends (the owner's settings, one order per free slot), with the share of
    the account its closed trades made (realized) and the share of them that won (weeks with WEEK_MIN_TRADES closed).
    sent: {"2008-2021": frame, "2022-now": frame}. Percentiles p05, p10, p25, p50."""
    acct = {"max_open": 5, "risk_pct": 1.25, "max_position_pct": 25.0, **{k: v for k, v in (acct or {}).items() if v is not None}}
    split = pd.Timestamp(split)
    q = lambda a: {f"p{int(100 * x):02d}": round(float(np.quantile(a, x)), 4) for x in (0.05, 0.10, 0.25, 0.50)}
    out = {"sessions": WEEK_SESSIONS, "min_trades": WEEK_MIN_TRADES, "periods": {},
           "about": ("Every run of 5 sessions in the tested account (the setups the desk sends, the owner's settings): "
                     "'ret' is what its closed trades made as a share of the account, 'win' the share of them that won "
                     "(runs with 4+ closed). The daily week check compares the live last 5 sessions with these.")}
    for name, s in (sent or {}).items():
        if s is None or s.empty:
            continue
        cl = calendar[calendar.index < split] if name == "2008-2021" else calendar[calendar.index >= split]
        if cl.empty:
            continue
        closes = []
        placement_replay(s, int(acct["max_open"]), float(acct["risk_pct"]), float(acct["max_position_pct"]), 1.0, cl,
                         closes=closes)
        if not closes:
            continue
        days = pd.DatetimeIndex(sorted(pd.to_datetime(cl.index)))
        c = pd.DataFrame(closes, columns=["ex", "pnl", "win"])
        pos = days.searchsorted(pd.to_datetime(c["ex"]))
        keep = pos < len(days)
        pnl_d, n_d, w_d = np.zeros(len(days)), np.zeros(len(days)), np.zeros(len(days))
        np.add.at(pnl_d, pos[keep], c["pnl"].values[keep])
        np.add.at(n_d, pos[keep], 1)
        np.add.at(w_d, pos[keep], c["win"].values[keep].astype(float))
        k = WEEK_SESSIONS
        cp, cn, cw = (np.concatenate([[0.0], np.cumsum(x)]) for x in (pnl_d, n_d, w_d))
        start = 5000.0
        j = np.arange(k, len(days) + 1)                    # a window ends on day j-1 and covers days j-k .. j-1
        pnl_w, n_w, w_w = cp[j] - cp[j - k], cn[j] - cn[j - k], cw[j] - cw[j - k]
        base = start + cp[j - k]
        ret_w = np.where(base > 0, pnl_w / base, 0.0)
        cond = np.asarray(cl.reindex(days).values, dtype=object)[j - 1]
        per = {}
        for key in sorted({str(x) for x in cond if x is not None and x == x}) + ["all"]:
            m = np.ones(len(j), bool) if key == "all" else (cond == key)
            if m.sum() < 5:
                continue
            judged = m & (n_w >= WEEK_MIN_TRADES)
            per[key] = {"windows": int(m.sum()), "ret": q(ret_w[m]), "neg_share": round(float((ret_w[m] < 0).mean()), 4),
                        "judged": int(judged.sum()),
                        "win": q(w_w[judged] / n_w[judged]) if judged.sum() >= 5 else None,
                        "flag_share": None}
            # how often the live rule would have fired on these tested weeks (it should be close to 1 in 10)
            if per[key]["win"]:
                f = (judged & (w_w / np.maximum(n_w, 1) < per[key]["win"]["p10"])) | (m & (ret_w < per[key]["ret"]["p10"]))
                per[key]["flag_share"] = round(float(f[m].mean()), 4)
        out["periods"][name] = per
    return out


# ----------------------------------------------------------------------------- setups left while a slot was free
def left_idle(alerts: list, shadow: list, trades: list, settings: dict, sessions: list[str], window: int = WINDOW,
              since: str | None = None) -> dict:
    """Over the last `window` finished sessions: on the days a slot stayed empty, why. `sessions` are the finished
    sessions, oldest first (ISO dates); `since`: the account's first day (earlier sessions are not its days)."""
    smap = {s.get("alert_id"): s for s in shadow}
    sessions = [d for d in sessions if not since or d >= since]
    mo = max_open_of(settings)
    days, left = [], []
    tot = {"free_slot_days": 0, "slot_days_free": 0, "orders_never_reached": 0, "days_nothing_to_place": 0}
    for d in sessions[-window:]:
        held = {_pos_key(t) for t in trades if _entry_day(t) and _entry_day(t) < d
                and (t.get("status") == "open" or (_exit_day(t) or "") >= d)}
        bought = {_pos_key(t) for t in trades if _entry_day(t) == d} - held
        free = max(0, mo - len(held) - len(bought))
        ap = [a for a in alerts if _d(a.get("valid_for")) == d and a.get("type", "entry") == "entry"
              and a.get("grade") == "A+" and a.get("status") != "superseded"]
        ordered_miss, no_order = 0, []
        for a in ap:
            if a.get("trade_id") or a.get("status") == "filled":
                continue
            sh = (smap.get(a.get("id")) or {}).get("status")
            if a.get("status") in ("placed", "unfilled", "cancelled"):
                ordered_miss += int(sh == "unfilled")     # the order was in and the price never came down to it
            elif sh in ("closed", "open"):
                no_order.append(a)                        # no order, and it would have filled
        row = {"day": d, "held": len(held), "bought": len(bought), "free_after": free, "aplus": len(ap),
               "orders_never_reached": ordered_miss, "would_have_filled_no_order": len(no_order)}
        days.append(row)
        if free <= 0:
            continue
        tot["free_slot_days"] += 1
        tot["slot_days_free"] += free
        tot["orders_never_reached"] += ordered_miss
        if not ap:
            tot["days_nothing_to_place"] += 1
        no_order.sort(key=lambda a: (a.get("rank") is None, _f(a.get("rank"), 999), -_f(a.get("score"))))
        for a in no_order[:free]:                          # only as many as there were empty slots
            s = smap.get(a.get("id")) or {}
            ret = (float(s["exit"]) / float(s["fill"]) - 1) if s.get("status") == "closed" and s.get("fill") else None
            left.append({"day": d, "ticker": a.get("ticker"), "strategy": a.get("strategy"), "rank": a.get("rank"),
                         "optional": bool(a.get("also_qualified")), "ret": round(ret, 5) if ret is not None else None,
                         "pct_of_capital": a.get("pct_of_capital")})
    graded = [x for x in left if x["ret"] is not None]
    wins = sum(1 for x in graded if x["ret"] > 0)
    out = {"window": len(days), **tot, "max_open": mo, "setups_left": len(left), "graded": len(graded), "wins": wins,
           "win_rate": round(wins / len(graded), 4) if graded else None,
           "avg_ret": round(float(np.mean([x["ret"] for x in graded])), 5) if graded else None,
           "account_effect": round(sum(x["ret"] * _f(x.get("pct_of_capital")) / 100 for x in graded), 5) if graded else None,
           "optional_share": round(sum(1 for x in left if x["optional"]) / len(left), 3) if left else None,
           "left": left[-30:], "days": days}
    out["line"] = idle_line(out)
    return out


def idle_line(o: dict) -> str | None:
    if not o.get("free_slot_days"):
        return None
    line = (f"Free slots: a position slot stayed empty on {o['free_slot_days']} of the last {o['window']} sessions "
            f"({o['slot_days_free']} slot-days).")
    if o.get("setups_left"):
        line += f" {o['setups_left']} A+ setup(s) with no order would have filled into them"
        if o.get("graded"):
            line += (f": {o['wins']} of {o['graded']} graded so far won, {_pp(o['avg_ret'])} on average"
                     + (f", about {_pp(o['account_effect'])} of the account at their sizes" if o.get("account_effect") else ""))
        line += "."
    if o.get("orders_never_reached"):
        line += f" {o['orders_never_reached']} order(s) were placed and the price never came down to the limit."
    if o.get("days_nothing_to_place"):
        line += f" On {o['days_nothing_to_place']} of those days there was no A+ setup to place."
    return line


# ----------------------------------------------------------------------------- whole shares on a small account
SIZING_SESSIONS = 20


def sizing_gap(alerts: list, settings: dict, sessions: list[str], window: int = SIZING_SESSIONS) -> dict:
    """How much smaller the alerts' positions are than the owner's settings ask for, because shares are whole.
    Dec 3, 2026: the tested account sizes every position to the dollar; a real order is whole shares, rounded down
    (1.97 shares wanted is 1 share bought). On the tested 2022-now setups that makes a $5,000 account's positions 12%
    smaller on average (28.1 instead of 31.9 points a year); at $25,000 the difference is under 1 point. Measured
    here for the record, not as a fault: rounding up was tested the same day on both periods and left alone (see the
    written rules above weekly risk_verdict)."""
    s = settings or {}
    rp, mp = _f(s.get("risk_pct"), 2.0), _f(s.get("max_position_pct"), 14.0)
    first = sessions[-window] if len(sessions) >= window else (sessions[0] if sessions else "")
    changed = _d(s.get("updated_at"))                      # alerts sized before the settings last changed are not comparable
    rows = []
    for a in alerts:
        if a.get("type", "entry") != "entry" or a.get("status") == "superseded" or _d(a.get("valid_for")) < first:
            continue
        sh, entry, tot, pct = _f(a.get("shares")), _f(a.get("entry")), _f(a.get("total_cost")), _f(a.get("pct_of_capital"))
        if sh <= 0 or a.get("fractional") or a.get("size_note"):
            continue                                       # a size limited by free cash, or a fractional order, is another matter
        want = _f(a.get("shares_wanted"))                  # written with the alert since Dec 3, 2026: exact
        if want <= 0:                                      # older alerts: worked back from the settings in force
            per = _f(a.get("risk_per_share")) or (entry - _f(a.get("stop")))
            if min(entry, tot, pct, per) <= 0 or (changed and _d(a.get("created_at")) <= changed):
                continue
            capital = tot / (pct / 100)
            want = min(capital * rp / 100 / per, capital * mp / 100 / entry)
        if want > 0:
            rows.append((sh / want, want, sh))
    if not rows:
        return {"n": 0}
    r = np.array([x[0] for x in rows])
    out = {"n": len(rows), "avg_size_vs_settings": round(float(r.mean()), 3), "quarter_smaller_or_more": round(float((r <= 0.75).mean()), 3),
           "median_shares_wanted": round(float(np.median([x[1] for x in rows])), 2),
           "median_shares_sent": float(np.median([x[2] for x in rows])), "risk_pct": rp, "max_position_pct": mp, "sessions": window}
    if out["avg_size_vs_settings"] < 0.97:
        out["line"] = (f"Sizing: whole shares made the positions of the last {out['n']} alerts {100 * (1 - out['avg_size_vs_settings']):.0f}% "
                       f"smaller on average than your {rp:g}% risk and {mp:g}% cap ask for (the middle alert wanted "
                       f"{out['median_shares_wanted']} shares and sent {out['median_shares_sent']:g}). That is by design: rounding up was "
                       "tested on both periods on Dec 3, 2026 and left alone (it put a third to half of the trades above the risk "
                       "setting and lowered growth per point of drawdown in both); the gap closes as the account grows.")
    return out


# ----------------------------------------------------------------------------- the tested setups through the account
def _one_per_day(sent: pd.DataFrame) -> pd.DataFrame:
    s = sent.sort_values(["signal_date", "score"], ascending=[True, False])
    return s.drop_duplicates(["signal_date", "ticker"], keep="first")


def placement_replay(sent: pd.DataFrame, max_open: int = 7, risk_pct: float = 2.0, max_pos_pct: float = 14.0,
                     place_mult: float | None = 1.0, calendar: pd.Series | None = None, start_capital: float = 5000.0,
                     fills_by: str = "score", seed: int = 7, step_down: dict | None = None, closes: list | None = None) -> dict:
    """The account day by day on tested setups (filled or not), with the orders it really has to place.

    place_mult None: every setup of the day has an order and the best-scored fills are kept (what
    backtest.portfolio assumes). place_mult k: orders go to the first ceil(free slots x k) setups in score order;
    the ones that fill are taken in score order (fills_by "random": in no particular order, since real fills come
    by time of day, not by score) until the slots are full, and the orders still working are cancelled.
    calendar: market condition per trading day (index: dates), so days without any setup count as days too.
    step_down: the scans' automatic risk step-down (portfolio.GOVERNOR plus "mode": "either" or "both"), replayed
    on the account's own realised record: its drawdown from its peak and the last `window` closed trades.
    closes: a list to receive (exit date, profit, won) for every closed trade (week_ranges reads it)."""
    need = ["signal_date", "ticker", "score", "filled", "ret", "fill", "stop", "exit_date"]
    tr = _one_per_day(sent[[c for c in need + ["stop0"] if c in sent.columns]])
    if tr.empty:
        return {"trades": 0}
    stop_col = "stop0" if "stop0" in tr.columns else "stop"
    groups = {d: g for d, g in tr.groupby("signal_date", sort=True)}
    cal = calendar if calendar is not None else pd.Series(dtype=object)
    days = sorted(set(groups) | set(pd.to_datetime(cal.index)))
    days = [d for d in days if tr["signal_date"].min() <= d <= tr["signal_date"].max()]
    rng = np.random.default_rng(seed)
    capital, open_pos, curve, taken = float(start_capital), [], [], []
    c = {"days": 0, "free_days": 0, "full_days": 0, "idle_no_setup": 0, "slot_empty_days": 0, "empty_setups_left": 0,
         "orders": 0, "fills": 0, "fills_past_slots": 0, "inv_sum": 0.0, "pos_sum": 0, "down_days": 0}
    by_cond = {}
    sd, peak, closed, down = step_down or None, float(start_capital), [], False
    for day in days:
        still = []
        for ex, pnl, dollars in sorted(open_pos, key=lambda x: x[0]):
            if ex <= day:
                capital += pnl
                peak = max(peak, capital)
                closed.append(pnl > 0)
                curve.append((ex, capital))
                if closes is not None:
                    closes.append((ex, pnl, pnl > 0))
            else:
                still.append((ex, pnl, dollars))
        open_pos = still
        rp = risk_pct
        if sd:                                             # as portfolio.risk_governor decides it, with its own way back
            dd_now = (peak - capital) / peak if peak > 0 else 0.0
            w = int(sd["window"])
            wr = (sum(closed[-w:]) / w) if len(closed) >= w else None
            dd_bad = dd_now >= sd["dd_step_down"] or (down and dd_now > sd["dd_restore"])
            wr_bad = wr is not None and (wr < sd["win_step_down"] or (down and wr < sd["win_restore"]))
            down = (dd_bad and wr_bad) if sd.get("mode") == "both" else (dd_bad or wr_bad)
            c["down_days"] += int(down)
            if down:
                rp = min(risk_pct, float(sd["floor_pct"]))
        free = max_open - len(open_pos)
        c["days"] += 1
        c["pos_sum"] += len(open_pos)
        c["inv_sum"] += sum(x[2] for x in open_pos) / capital if capital > 0 else 0.0
        cond = cal.get(day) if len(cal) else None
        bc = by_cond.setdefault(cond or "unknown", {"days": 0, "free_days": 0, "idle_no_setup": 0, "free_sum": 0})
        bc["days"] += 1
        g = groups.get(day)
        if free <= 0:
            c["full_days"] += 1
            continue
        c["free_days"] += 1
        bc["free_days"] += 1
        bc["free_sum"] += free
        if g is None:
            c["idle_no_setup"] += 1
            bc["idle_no_setup"] += 1
            continue
        rows = list(g.itertuples(index=False))
        n_orders = len(rows) if place_mult is None else min(len(rows), int(math.ceil(free * place_mult - 1e-9)))
        placed = rows[:n_orders]
        c["orders"] += n_orders
        fills = [r for r in placed if bool(r.filled) and r.ret == r.ret and (r.fill - getattr(r, stop_col)) > 0]
        c["fills"] += len(fills)
        if fills_by == "random" and len(fills) > free:
            fills = [fills[i] for i in rng.permutation(len(fills))]
        take = fills[:free]
        c["fills_past_slots"] += len(fills) - len(take)
        for r in take:
            risk_ps = r.fill - getattr(r, stop_col)
            dollars = min(capital * rp / 100 / risk_ps * r.fill, capital * max_pos_pct / 100)
            pnl = dollars * r.ret
            open_pos.append((r.exit_date, pnl, dollars))
            taken.append((day, r.ret, pnl))
        if len(take) < free:
            c["slot_empty_days"] += 1
            c["empty_setups_left"] += int(len(rows) > n_orders)
    for ex, pnl, dollars in sorted(open_pos, key=lambda x: x[0]):
        capital += pnl
        curve.append((ex, capital))
        if closes is not None:
            closes.append((ex, pnl, pnl > 0))
    if not taken:
        return {"trades": 0}
    cv = pd.DataFrame(curve, columns=["date", "equity"]).sort_values("date")
    dd = float((cv["equity"] / cv["equity"].cummax() - 1).min()) if len(cv) else 0.0
    years = max((days[-1] - days[0]).days / 365.25, 0.25)
    cagr = (capital / start_capital) ** (1 / years) - 1 if capital > 0 else -1.0
    rets = np.array([x[1] for x in taken])
    n = c["days"]
    return {"trades": int(len(taken)), "win_rate": round(float((rets > 0).mean()), 4), "avg_ret": round(float(rets.mean()), 5),
            "cagr": round(float(cagr), 4), "max_dd": round(dd, 4), "trades_per_year": round(len(taken) / years, 1),
            "orders": int(c["orders"]), "fill_share": round(c["fills"] / c["orders"], 4) if c["orders"] else None,
            "fills_past_slots": int(c["fills_past_slots"]),
            "avg_invested": round(c["inv_sum"] / n, 4), "avg_positions": round(c["pos_sum"] / n, 2),
            "free_slot_days": round(c["free_days"] / n, 4), "idle_no_setup_days": round(c["idle_no_setup"] / n, 4),
            "slot_left_empty_days": round(c["slot_empty_days"] / n, 4),
            "stepped_down_days": round(c["down_days"] / n, 4) if sd else None,
            "empty_while_setups_had_no_order": round(c["empty_setups_left"] / c["slot_empty_days"], 4) if c["slot_empty_days"] else None,
            "by_condition": {k: {"days": v["days"], "free_slot_days": round(v["free_days"] / v["days"], 4),
                                 "idle_no_setup_days": round(v["idle_no_setup"] / v["days"], 4),
                                 "avg_free_slots": round(v["free_sum"] / v["days"], 2)}
                             for k, v in by_cond.items() if v["days"]}}


def _calendar(all_tr: pd.DataFrame) -> pd.Series:
    """Market condition per day, from every tested signal (nearly every trading day has one)."""
    from . import strategies as S
    cols = ["spy_above200", "vix_ratio", "spy_ret5"]
    if not set(cols) <= set(all_tr.columns):
        return pd.Series(dtype=object)
    day = all_tr.groupby("signal_date")[cols].first()
    cal = pd.Series(S.condition_series(day).values, index=day.index)
    if len(cal):                                           # a thin book (few signal days): every weekday counts as a day
        bd = pd.bdate_range(cal.index.min(), cal.index.max())
        if len(cal) < 0.8 * len(bd):
            cal = cal.reindex(bd).ffill()
    return cal


def settings_grid(acct: dict) -> list:
    """Position counts and sizes that put about the same share of the account to work as the owner's settings do."""
    mo, mp, rp = int(acct["max_open"]), float(acct["max_position_pct"]), float(acct["risk_pct"])
    total = mo * mp
    grid = []
    for n in sorted({max(3, mo - 2), mo, mo + 3, mo * 2}):
        grid.append({"max_open": n, "max_position_pct": round(total / n, 1), "risk_pct": rp, "yours": n == mo})
    for r in sorted({max(0.5, rp / 2), rp * 1.5} - {rp}):
        grid.append({"max_open": mo, "max_position_pct": mp, "risk_pct": r, "yours": False})
    return grid


_KEEP = ("trades", "win_rate", "cagr", "max_dd", "orders", "fill_share", "avg_invested", "avg_positions", "free_slot_days",
         "idle_no_setup_days", "slot_left_empty_days")      # kept small: this lives in strategy/params


def weekly_check(all_tr: pd.DataFrame, split, sc: float, pw: float, acct: dict | None, sent: dict | None = None,
                 pace: dict | None = None) -> dict:
    """Both periods: what the desk sends replayed through the account at several orders-per-free-slot settings, at
    several position counts and sizes, and at faster weekly top-up paces, plus where the account has room.
    sent: {"2008-2021": frame, "2022-now": frame} of every setup the desk sends (A+ and weekly top-ups, filled or
    not); without it the A+ setups alone are used. pace: {top-ups per weekday: the same two frames at that pace}.
    Measurement only."""
    acct = {"max_open": 5, "risk_pct": 1.25, "max_position_pct": 25.0, **{k: v for k, v in (acct or {}).items() if v is not None}}
    split = pd.Timestamp(split)
    ap = all_tr[(all_tr["score"] >= sc) & (all_tr["p"] >= pw)]
    cal = _calendar(all_tr)
    out = {"bar": {"score": float(sc), "pwin": float(pw)}, "account": {k: acct[k] for k in ("max_open", "risk_pct", "max_position_pct")},
           "setups": "A+ and weekly top-ups" if sent else "A+ only",
           "about": ("Every setup the desk sends (filled or not) replayed through the account. \"orders_per_free_slot\" is "
                     "how many orders go in for each free slot (in score order; fills are taken until the slots are full "
                     "and the rest are cancelled); \"every setup\" is the weekly account simulation's own assumption. "
                     "\"pace\" is how many setups a weekday the weekly top-ups fill up to (the live rule is one). In "
                     "2008-2021 the win model was fitted on the same trades, so compare rows inside a period, not the "
                     "periods with each other. Position count, size and risk are the owner's settings."),
           "periods": {}}
    for name, m_ap, m_cal in (("2008-2021", ap["signal_date"] < split, cal.index < split),
                              ("2022-now", ap["signal_date"] >= split, cal.index >= split)):
        sub = (sent or {}).get(name) if sent else ap[m_ap]
        cl = cal[m_cal]
        if sub is None or sub.empty:
            continue
        kw = dict(max_open=int(acct["max_open"]), risk_pct=float(acct["risk_pct"]), max_pos_pct=float(acct["max_position_pct"]), calendar=cl)
        place = []
        for k in (None,) + PLACE_MULTS:
            r = placement_replay(sub, place_mult=k, **kw)
            place.append({"orders_per_free_slot": "every setup" if k is None else k, **{x: r.get(x) for x in _KEEP}})
        base = placement_replay(sub, place_mult=1.0, **kw)
        grid = []
        for g in settings_grid(acct):
            r = base if g["yours"] else placement_replay(sub, place_mult=1.0, max_open=g["max_open"], risk_pct=g["risk_pct"],
                                                        max_pos_pct=g["max_position_pct"], calendar=cl)
            grid.append({**g, **{x: r.get(x) for x in ("trades", "win_rate", "cagr", "max_dd", "avg_invested", "free_slot_days")}})
        rows = [{"per_weekday": 1, **{x: base.get(x) for x in ("trades", "win_rate", "cagr", "max_dd", "avg_invested", "avg_positions")}}]
        for n, frames in sorted((pace or {}).items()):
            f = (frames or {}).get(name)
            if f is None or f.empty:
                continue
            r = placement_replay(f, place_mult=1.0, **kw)
            rows.append({"per_weekday": int(n), **{x: r.get(x) for x in ("trades", "win_rate", "cagr", "max_dd", "avg_invested", "avg_positions")}})
        from .portfolio import GOVERNOR
        sd_rows = []
        for mode in ("off", "either", "both"):
            r = base if mode == "off" else placement_replay(sub, place_mult=1.0, step_down={**GOVERNOR, "mode": mode}, **kw)
            sd_rows.append({"mode": mode, **{x: r.get(x) for x in ("trades", "cagr", "max_dd", "stepped_down_days")}})
        out["periods"][name] = {"placement": place, "settings": grid, "pace": rows, "step_down": sd_rows,
                                "room_by_condition": base.get("by_condition")}
    full = {k: v for k, v in (("risk", risk_verdict(out)), ("step_down", step_down_verdict(out))) if v}
    out["reading"] = reading(out) + [v["sentence"] for v in full.values()]
    out["verdicts"] = {k: {x: y for x, y in v.items() if x not in ("rows", "sentence")} for k, v in full.items()}
    return out


def _row(rows: list, key, val):
    return next((r for r in rows or [] if r.get(key) == val), None) or {}


def _same(rows: list, g: dict) -> dict:
    return next((r for r in rows or [] if all(r.get(k) == g.get(k) for k in ("max_open", "max_position_pct", "risk_pct"))), {})


def reading(chk: dict) -> list:
    """The check in plain sentences, with both periods side by side."""
    ps = chk.get("periods") or {}
    a, b = ps.get("2008-2021") or {}, ps.get("2022-now") or {}
    if not a or not b:
        return []

    def pl(p, k, f="cagr"):
        return _row(p["placement"], "orders_per_free_slot", k).get(f)

    def yr(v):
        return f"{100 * (v or 0):.1f}%"
    mo = chk["account"]["max_open"]
    out = ["With the live rules and your settings: "
           + "; ".join(f"{name}, {_pp(pl(p, 1.0, 'avg_invested'), False)} of the account invested on average "
                       f"({pl(p, 1.0, 'avg_positions')} of {mo} positions), growing {yr(pl(p, 1.0))} a year, worst drawdown "
                       f"{_pp(pl(p, 1.0, 'max_dd'))}" for name, p in (("2008-2021", a), ("2022-now", b))) + ".",
           f"Orders per free slot (2008-2021 / 2022-now, growth a year): one {yr(pl(a, 1.0))} / {yr(pl(b, 1.0))}; two, cancelling "
           f"what is still working once the slots are full, {yr(pl(a, 2.0))} / {yr(pl(b, 2.0))}; an order on every setup (the weekly "
           f"simulation's own assumption) {yr(pl(a, 'every setup'))} / {yr(pl(b, 'every setup'))}."]
    for n in sorted({r["per_weekday"] for r in (a.get("pace") or []) + (b.get("pace") or [])} - {1}):
        ra, rb = _row(a.get("pace"), "per_weekday", n), _row(b.get("pace"), "per_weekday", n)
        if ra and rb:
            out.append(f"Top-up pace: up to {n} setups a weekday instead of one (2008-2021 / 2022-now): {yr(ra.get('cagr'))} / "
                       f"{yr(rb.get('cagr'))} a year, worst drawdown {_pp(ra.get('max_dd'))} / {_pp(rb.get('max_dd'))}, "
                       f"{_pp(ra.get('win_rate'), False)} / {_pp(rb.get('win_rate'), False)} of trades won.")
    ya, yb = _row(a.get("settings"), "yours", True), _row(b.get("settings"), "yours", True)
    for g in b.get("settings") or []:
        if g.get("yours"):
            continue
        ga = _same(a.get("settings"), g)
        if not ga:
            continue
        both = (g.get("cagr") or -9) > (yb.get("cagr") or -9) and (ga.get("cagr") or -9) > (ya.get("cagr") or -9)
        out.append(f"Settings: {g['max_open']} positions at up to {g['max_position_pct']:g}% each, risk {g['risk_pct']:g}% "
                   f"(2008-2021 / 2022-now): {yr(ga.get('cagr'))} / {yr(g.get('cagr'))} a year, worst drawdown "
                   f"{_pp(ga.get('max_dd'))} / {_pp(g.get('max_dd'))}; "
                   + ("faster than yours in both periods." if both else "not faster than yours in both periods."))
    return out


# ----------------------------------------------------------------------------- the written rules for the risk settings
# Dec 3, 2026, 12:55 PM. The owner, on the two things the desk had left to him (risk per trade, whole-share rounding):
# "you're the professional here. use data, research, facts, insights, and everything to factor the best decision".
# So these are decided by rules written down here and judged on both periods, never by a hunch and never by one period:
#   * risk per trade moves up only when the next step (1.5x the setting) grew the tested account faster AND kept at
#     least as much growth per point of worst drawdown in BOTH periods, and the live record has LIVE_MIN_TRADES closed
#     trades winning in line with their test. On Dec 3 (Nov 14 book) 3% against 2% gave 13.2% / 47.9% a year against
#     12.5% / 36.6%, with growth per point of drawdown down from 0.64 to 0.52 and from 4.98 to 4.36: it stays at 2%,
#     which is where that ratio peaks since 2022 (4.60 at 1.5%, 4.74 at 2.5%) and where growth flattens before it;
#   * whole shares stay rounded down: rounding up when the risk stayed within 1.15x the setting added 0.2 and 1.6 points
#     a year on a $5,000 account, deepened the worst drawdown in both periods, lowered growth per point of drawdown in
#     both (1.36 to 1.32, 4.43 to 4.03) and put 35% and 52% of the trades above the risk setting;
#   * the automatic risk step-down needs BOTH alarms only when that grows the tested account at least as fast as either
#     alarm in both periods without a worst drawdown more than a point deeper; the weekly run decides it on the live book.
def _per_dd(g, dd):
    return round(g / abs(dd), 2) if g is not None and dd and abs(dd) > 1e-9 else None


def risk_verdict(chk: dict | None) -> dict | None:
    """Does the tested record support more risk per trade? The tested half of the written rule, both periods."""
    ps = (chk or {}).get("periods") or {}
    rows = {}
    for name in ("2008-2021", "2022-now"):
        grid = (ps.get(name) or {}).get("settings") or []
        y = _row(grid, "yours", True)
        ups = [g for g in grid if y and not g.get("yours") and g.get("max_open") == y.get("max_open")
               and g.get("max_position_pct") == y.get("max_position_pct") and (g.get("risk_pct") or 0) > (y.get("risk_pct") or 0)]
        if not y or not ups:
            return None
        up = min(ups, key=lambda g: g["risk_pct"])
        a, b = _per_dd(y.get("cagr"), y.get("max_dd")), _per_dd(up.get("cagr"), up.get("max_dd"))
        if a is None or b is None:
            return None
        rows[name] = {"risk": y["risk_pct"], "growth": y["cagr"], "worst_drawdown": y["max_dd"], "per_drawdown": a,
                      "up_risk": up["risk_pct"], "up_growth": up["cagr"], "up_worst_drawdown": up["max_dd"], "up_per_drawdown": b}
    r1, r2 = rows["2008-2021"], rows["2022-now"]
    faster = all(r["up_growth"] > r["growth"] for r in rows.values())
    kept = all(r["up_per_drawdown"] >= r["per_drawdown"] for r in rows.values())
    nums = (f"at {r1['up_risk']:g}% the tested account grew {100 * r1['up_growth']:.1f}% / {100 * r2['up_growth']:.1f}% a year "
            f"(2008-2021 / 2022-now) against {100 * r1['growth']:.1f}% / {100 * r2['growth']:.1f}%, with growth per point of worst "
            f"drawdown at {r1['up_per_drawdown']} / {r2['up_per_drawdown']} against {r1['per_drawdown']} / {r2['per_drawdown']}")
    if faster and kept:
        sent = (f"Risk per trade: {nums}. The tested half of the rule for a step up is met; it also needs {LIVE_MIN_TRADES} "
                "closed live trades winning in line with their test, and is decided from the Swing Desk chat.")
    else:
        sent = (f"Risk per trade stays at {r1['risk']:g}%: {nums}. A step up needs faster growth and at least as much growth per "
                f"point of drawdown in both periods, and {LIVE_MIN_TRADES} closed live trades winning in line with their test.")
    return {"step_up_passes_the_test": bool(faster and kept), "faster_in_both": bool(faster),
            "growth_per_drawdown_kept_in_both": bool(kept), "live_trades_needed": LIVE_MIN_TRADES, "rows": rows, "sentence": sent}


def step_down_verdict(chk: dict | None) -> dict | None:
    """Which form of the automatic risk step-down the tested record supports: "both" alarms only when it grew the
    account at least as fast as "either" in both periods and its worst drawdown is no more than a point deeper."""
    ps = (chk or {}).get("periods") or {}
    rows = {}
    for name in ("2008-2021", "2022-now"):
        by = {r.get("mode"): r for r in (ps.get(name) or {}).get("step_down") or []}
        if not {"off", "either", "both"} <= set(by) or any(by[m].get("cagr") is None or by[m].get("max_dd") is None for m in by):
            return None
        rows[name] = by
    ok = all(r["both"]["cagr"] >= r["either"]["cagr"] and r["both"]["max_dd"] >= r["either"]["max_dd"] - STEP_DOWN_DD_SLACK
             for r in rows.values())
    a, b = rows["2008-2021"], rows["2022-now"]

    def two(m, k, pct=True):
        return f"{100 * a[m][k]:.1f}% / {100 * b[m][k]:.1f}%"
    sent = (f"Risk step-down (2008-2021 / 2022-now): with either alarm the tested account grew {two('either', 'cagr')} a year "
            f"(worst drawdown {two('either', 'max_dd')}); needing both alarms {two('both', 'cagr')} ({two('both', 'max_dd')}); "
            f"with no step-down {two('off', 'cagr')} ({two('off', 'max_dd')}). "
            + ("Both alarms it is: at least as fast in both periods, and no more than a point deeper." if ok else
               "Either alarm stays: needing both did not hold in both periods."))
    return {"mode": "both" if ok else "either", "rows": {n: {m: {k: r[m].get(k) for k in ("cagr", "max_dd", "stepped_down_days")}
                                                             for m in ("off", "either", "both")} for n, r in rows.items()},
            "sentence": sent}


def pace_gain(chk: dict | None) -> dict | None:
    """Did a faster top-up pace grow the tested account 15%+ faster in BOTH periods, without a drawdown more than 3
    points deeper or a win rate more than 2 points lower in either? (The desk's own rule, so a pass is tested work
    for the research step, never a change by itself.)"""
    ps = (chk or {}).get("periods") or {}
    if not {"2008-2021", "2022-now"} <= set(ps):
        return None
    best = None
    for n in sorted({r["per_weekday"] for p in ps.values() for r in p.get("pace") or []} - {1}):
        rows, ok = {}, True
        for name, p in ps.items():
            one, more = _row(p.get("pace"), "per_weekday", 1), _row(p.get("pace"), "per_weekday", n)
            if not one.get("cagr") or not more.get("cagr") or one["cagr"] <= 0:
                ok = False
                break
            rows[name] = {"one": one["cagr"], "more": more["cagr"], "dd_one": one.get("max_dd"), "dd_more": more.get("max_dd")}
            ok = ok and more["cagr"] >= one["cagr"] * PLACE_GAIN and (more.get("max_dd") or 0) >= (one.get("max_dd") or 0) - 0.03 \
                and (more.get("win_rate") or 0) >= (one.get("win_rate") or 0) - 0.02
        if ok and best is None:
            best = {"per_weekday": n, "rows": rows}
    return best


def more_positions(chk: dict | None) -> dict | None:
    """A larger position count (at the same total) that grew the tested account faster than the settings in BOTH
    periods without a worst drawdown more than 3 points deeper in either; None when there is none."""
    ps = (chk or {}).get("periods") or {}
    a, b = (ps.get("2008-2021") or {}).get("settings") or [], (ps.get("2022-now") or {}).get("settings") or []
    ya, yb = _row(a, "yours", True), _row(b, "yours", True)
    if not ya or not yb:
        return None
    best = None
    for g in b:
        ga = _same(a, g)
        if g.get("yours") or not ga or g.get("risk_pct") != yb.get("risk_pct") or (g.get("max_open") or 0) <= (yb.get("max_open") or 0):
            continue
        if (g.get("cagr") or -9) > (yb.get("cagr") or -9) and (ga.get("cagr") or -9) > (ya.get("cagr") or -9) \
                and (g.get("max_dd") or -9) >= (yb.get("max_dd") or 0) - 0.03 and (ga.get("max_dd") or -9) >= (ya.get("max_dd") or 0) - 0.03:
            if best is None or g["cagr"] > best["b"]:
                best = {"max_open": g["max_open"], "max_position_pct": g["max_position_pct"], "a": ga["cagr"], "b": g["cagr"],
                        "ya": ya["cagr"], "yb": yb["cagr"]}
    return best


def placement_gain(chk: dict | None) -> dict | None:
    """Did more orders per free slot grow the tested account faster in BOTH periods (and not at a deeper drawdown)?"""
    ps = (chk or {}).get("periods") or {}
    if not {"2008-2021", "2022-now"} <= set(ps):
        return None
    best = None
    for k in PLACE_MULTS[1:]:
        ok, rows = True, {}
        for name, p in ps.items():
            one, more = _row(p.get("placement"), "orders_per_free_slot", 1.0), _row(p.get("placement"), "orders_per_free_slot", k)
            if not one.get("cagr") or not more.get("cagr") or one["cagr"] <= 0:
                ok = False
                break
            rows[name] = {"one": one["cagr"], "more": more["cagr"], "dd_one": one.get("max_dd"), "dd_more": more.get("max_dd")}
            ok = ok and more["cagr"] >= one["cagr"] * PLACE_GAIN and (more.get("max_dd") or 0) >= (one.get("max_dd") or 0) - 0.03
        if ok and (best is None or min(r["more"] / r["one"] for r in rows.values()) > min(r["more"] / r["one"] for r in best["rows"].values())):
            best = {"orders_per_free_slot": k, "rows": rows}
    return best


def room_brief(chk: dict | None, live: dict | None) -> dict:
    """For the research step: where a new strategy can add to the account."""
    from . import strategies as S
    out = {"what": ("Where a new strategy can add to the account. The tested account is mostly idle on quiet days and "
                    "full on selloff days, so a new strategy grows it when its setups come, at A+ quality, on days with "
                    "free slots and nothing to place; on a crowded day its setups only count if they outrank the picks "
                    "already taken (the promotion check asks for higher simulated account growth, not more setups)."),
           "tested": [], "live": (live or {}).get("line")}
    mo = ((chk or {}).get("account") or {}).get("max_open")
    for name in ("2008-2021", "2022-now"):
        p = ((chk or {}).get("periods") or {}).get(name) or {}
        one = _row(p.get("placement"), "orders_per_free_slot", 1.0)
        if not one:
            continue
        conds = sorted((p.get("room_by_condition") or {}).items(), key=lambda kv: -(kv[1].get("days") or 0))
        out["tested"].append(
            f"{name}: {_pp(one.get('avg_invested'), False)} of the account invested on average ({one.get('avg_positions')} of {mo} "
            "positions). " + "; ".join(
                f"{S.CONDITION_PLURAL.get(c, c)} ({v['days']} days): {v['avg_free_slots']} slots free on average, a free slot "
                f"and nothing to place on {_pp(v.get('idle_no_setup_days'), False)} of days" for c, v in conds if c in S.CONDITION_PLURAL) + ".")
    return out


# ----------------------------------------------------------------------------- what the daily review flags
def flags(acct_summary: dict | None, idle: dict | None, port: dict | None, growth_check: dict | None,
          sizing: dict | None = None, week: dict | None = None) -> list:
    """Weak spots and unused opportunities in the account's growth, each {key, title, measure, kind}. An item with
    "chat": True is a settings decision whose written rule has just been met: it is made from the Swing Desk chat.
    Whole-share rounding (`sizing`) is measured but never flagged: it was tested and decided on Dec 3, 2026."""
    out = []
    s, i, p = acct_summary or {}, idle or {}, port or {}
    if (week or {}).get("worse_than_tested"):
        # Dec 3, 2026 (the owner): a bad week is the early warning, judged against tested weeks in the same market
        # condition. It replaces "the account trails SPY", which judged the desk on the market's rally.
        out.append({"key": "bad_week", "kind": "weak spot", "title": "A week worse than 9 in 10 tested weeks in this market",
                    "measure": f"{week['from']} to {week['to']}: {week['measure']}"})
    if (i.get("graded") or 0) >= IDLE_MIN and (i.get("win_rate") or 0) >= IDLE_WIN:
        out.append({"key": "idle_capital", "kind": "opportunity", "title": "A+ setups filled on paper while a slot stood empty",
                    "measure": f"{i['setups_left']} with no order on {i['free_slot_days']} free-slot days of the last {i['window']} "
                               f"sessions: {i['wins']} of {i['graded']} won, {_pp(i['avg_ret'])} average"
                               + (f", about {_pp(i['account_effect'])} of the account" if i.get("account_effect") else "")
                               + (f"; {i['orders_never_reached']} placed orders never reached" if i.get("orders_never_reached") else "")})
    b, w = p.get("beyond_slots") or {}, p.get("within_slots") or {}
    more = more_positions(growth_check)
    if (b.get("n") or 0) >= 15 and (w.get("n") or 0) >= 15 and b.get("win_rate") is not None and w.get("win_rate") is not None \
            and b["win_rate"] >= w["win_rate"] and (b.get("avg_ret") or 0) > 0.005 and more:
        # live setups beyond the slots win as often, AND the tested account grew faster with more positions in both
        # periods: only then is the position count worth a decision (Dec 3, 2026: 10 at 9.8% was not faster in either)
        out.append({"key": "capacity", "kind": "opportunity", "chat": True,
                    "title": "More positions at a smaller size grew the tested account faster in both periods",
                    "measure": f"{more['max_open']} positions at {more['max_position_pct']:g}%: {100 * more['a']:.1f}% / {100 * more['b']:.1f}% a year "
                               f"(2008-2021 / 2022-now) vs {100 * more['ya']:.1f}% / {100 * more['yb']:.1f}% for the settings; live, setups beyond "
                               f"the slots won {_pp(b['win_rate'], False)} of {b['n']} vs {_pp(w['win_rate'], False)} of {w['n']} inside them"})
    rv = ((growth_check or {}).get("verdicts") or {}).get("risk") or {}
    rz = p.get("realized") or {}
    if rv.get("step_up_passes_the_test") and (rz.get("n") or 0) >= int(rv.get("live_trades_needed") or LIVE_MIN_TRADES) \
            and rz.get("win_rate") is not None and rz.get("expected_win_rate") and rz["win_rate"] >= rz["expected_win_rate"] - 0.02:
        out.append({"key": "risk_per_trade", "kind": "opportunity", "chat": True,
                    "title": "The written rule for more risk per trade is met",
                    "measure": f"tested: faster and at least as much growth per point of drawdown in both periods; live: {rz['n']} closed "
                               f"trades won {_pp(rz['win_rate'], False)} vs {_pp(rz['expected_win_rate'], False)} expected"})
    g = placement_gain(growth_check)
    if g:
        r1, r2 = g["rows"]["2008-2021"], g["rows"]["2022-now"]
        out.append({"key": "orders_per_slot", "kind": "opportunity", "title": "More orders than free slots grew the tested account faster in both periods",
                    "measure": f"{g['orders_per_free_slot']:g} orders per free slot: {100 * r1['more']:.0f}% a year vs {100 * r1['one']:.0f}% "
                               f"with one (2008-2021), {100 * r2['more']:.0f}% vs {100 * r2['one']:.0f}% (2022-now)"})
    pg = pace_gain(growth_check)
    if pg:
        r1, r2 = pg["rows"]["2008-2021"], pg["rows"]["2022-now"]
        out.append({"key": "topup_pace", "kind": "opportunity", "title": "A faster weekly top-up pace grew the tested account faster in both periods",
                    "measure": f"{pg['per_weekday']} a weekday: {100 * r1['more']:.0f}% a year vs {100 * r1['one']:.0f}% (2008-2021), "
                               f"{100 * r2['more']:.0f}% vs {100 * r2['one']:.0f}% (2022-now)"})
    return out
