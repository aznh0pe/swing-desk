"""The record of the owner's real trades, read every day, losses first.

Dec 12, 2026 (the owner: track the actual trades, every one: fills, win rate, profit and loss, profit factor, and
learn from them daily). Five trades in a row had lost 5 to 15% each, all at the end of their hold window, and the
daily review only said the week was inside the tested range. It measured win rates and returns but not the size of
the losses against the wins, the profit factor, how each trade ended, or a losing streak. This does, and turns a
streak or lopsided losses into weak spots the review has to study and act on the same day (weakspots.py).
Fills are tracked by the portfolio record (portfolio.py: limit orders placed, filled, missed and why)."""
from __future__ import annotations

STREAK = 3          # losing trades in a row that make a weak spot
LOSS_X = 2.0        # average loss this many times the average win, on LOSS_MIN losses or more
LOSS_MIN = 4
LAST = 10           # the recent window
HOW = ("Break the losers down by how they ended, by strategy and by the market at entry, and compare each strategy with its "
       "tested record and exit mix (the checks run's holds_report, strategy/backtest). A rule changes only through a test "
       "that holds in 2008-2021 and 2022-now plus the adoption gate. Dec 12, 2026 study (ops/studies/loss_control): selling "
       "earlier (a selloff exit, a 200-day exit, selling a position still under water on day 3 to 5, a shorter hold, a "
       "tighter stop) lowered the win rate and the profit factor in both periods; two more sessions before the time stop "
       "raised both for five calm-market strategies and passed the gate.")


def kind(reason) -> str:
    r = str(reason or "").lower()
    for key, words in (("target", ("target",)), ("stop", ("stop filled", "stop hit", "stopped")), ("time stop", ("time",)),
                       ("exit signal", ("signal", "exit")), ("news", ("news",))):
        if any(w in r for w in words):
            return key
    return "manual" if r else "other"


def _pf(rows) -> float | None:
    w = sum(float(t.get("pnl") or 0) for t in rows if float(t.get("pnl") or 0) > 0)
    l = -sum(float(t.get("pnl") or 0) for t in rows if float(t.get("pnl") or 0) <= 0)
    return round(w / l, 2) if l > 0 else None


def _pct(t) -> float:
    if t.get("pnl_pct") is not None:
        return float(t["pnl_pct"])
    return 100 * (float(t["exit_price"]) / float(t["entry_price"]) - 1)


def record(closed: list, labels: dict | None = None) -> dict:
    labels = labels or {}
    rows = sorted([t for t in closed or [] if t.get("exit_price") and t.get("entry_price")],
                  key=lambda t: (str(t.get("exit_date") or ""), str(t.get("closed_at") or ""), str(t.get("entry_date") or "")))
    n = len(rows)
    if not n:
        return {"n": 0, "flags": []}
    wins = [t for t in rows if float(t.get("pnl") or 0) > 0]
    losses = [t for t in rows if float(t.get("pnl") or 0) <= 0]
    aw = sum(_pct(t) for t in wins) / len(wins) if wins else None
    al = sum(_pct(t) for t in losses) / len(losses) if losses else None
    streak = []
    for t in reversed(rows):
        if float(t.get("pnl") or 0) > 0:
            break
        streak.insert(0, t)
    last = rows[-LAST:]
    exits = {}
    for t in rows:
        e = exits.setdefault(kind(t.get("exit_reason")), {"n": 0, "wins": 0, "pnl": 0.0, "pct": 0.0})
        e["n"] += 1
        e["wins"] += float(t.get("pnl") or 0) > 0
        e["pnl"] = round(e["pnl"] + float(t.get("pnl") or 0), 2)
        e["pct"] += _pct(t)
    for e in exits.values():
        e["avg_pct"] = round(e.pop("pct") / e["n"], 2)
    by = {}
    for t in rows:
        s = by.setdefault(t.get("strategy") or "?", [])
        s.append(t)
    by_strategy = {k: {"label": labels.get(k, k), "n": len(v), "wins": sum(float(t.get("pnl") or 0) > 0 for t in v),
                       "pnl": round(sum(float(t.get("pnl") or 0) for t in v), 2), "profit_factor": _pf(v),
                       "worst_pct": round(min(_pct(t) for t in v), 2)} for k, v in by.items()}
    worst = min(rows, key=_pct)
    out = {"n": n, "wins": len(wins), "win_rate": round(len(wins) / n, 4), "profit_factor": _pf(rows),
           "pnl": round(sum(float(t.get("pnl") or 0) for t in rows), 2),
           "avg_win_pct": round(aw, 2) if aw is not None else None, "avg_loss_pct": round(al, 2) if al is not None else None,
           "payoff": round(aw / -al, 2) if aw and al else None,
           "worst": {"ticker": worst.get("ticker"), "pct": round(_pct(worst), 2), "pnl": worst.get("pnl"), "exit": kind(worst.get("exit_reason"))},
           "loss_streak": {"n": len(streak), "pnl": round(sum(float(t.get("pnl") or 0) for t in streak), 2),
                           "trades": [{"ticker": t.get("ticker"), "pct": round(_pct(t), 2), "exit": kind(t.get("exit_reason")),
                                       "strategy": t.get("strategy")} for t in streak[-8:]]},
           "last": {"n": len(last), "wins": sum(float(t.get("pnl") or 0) > 0 for t in last), "profit_factor": _pf(last),
                    "pnl": round(sum(float(t.get("pnl") or 0) for t in last), 2)},
           "exits": exits, "by_strategy": by_strategy, "how_to_study": HOW, "flags": []}
    pf = out["profit_factor"]
    line = (f"Trades (every closed trade): {len(wins)} of {n} won ({100 * len(wins) / n:.0f}%), profit factor "
            f"{pf if pf is not None else 'n/a (no loss yet)'}")
    if aw is not None and al is not None:
        line += f", average win {aw:+.1f}% against average loss {al:+.1f}%"
    line += (f"; the last {len(last)}: {out['last']['wins']} won, profit factor "
             f"{out['last']['profit_factor'] if out['last']['profit_factor'] is not None else 'n/a'} "
             f"({'+' if out['last']['pnl'] >= 0 else '-'}${abs(out['last']['pnl']):,.0f}).")
    ts = exits.get("time stop")
    if ts and ts["n"]:
        line += f" Time stops: {ts['wins']} of {ts['n']} won, {ts['avg_pct']:+.1f}% on average."
    if len(streak) >= STREAK:
        names = ", ".join(f"{t.get('ticker')} {_pct(t):+.1f}%" for t in streak[-6:])
        kinds = sorted({kind(t.get("exit_reason")) for t in streak})
        out["flags"].append({"key": "loss_streak", "kind": "weak spot", "title": "Losing trades in a row",
                             "measure": f"{len(streak)} in a row ({names}), -${abs(out['loss_streak']['pnl']):,.0f}; ended by: {', '.join(kinds)}"})
        line += f" {len(streak)} losses in a row now."
    if len(losses) >= LOSS_MIN and aw and al and -al >= LOSS_X * aw:
        out["flags"].append({"key": "loss_size", "kind": "weak spot", "title": "Losses much larger than wins",
                             "measure": (f"average loss {al:+.1f}% against average win {aw:+.1f}% on {len(losses)} losses; profit factor "
                                         f"{pf}, last {len(last)} trades {out['last']['profit_factor']}; worst {worst.get('ticker')} "
                                         f"{_pct(worst):+.1f}%")})
    out["line"] = line
    return out
