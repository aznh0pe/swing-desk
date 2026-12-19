"""Buy-limit check: does a strategy's limit sit too deep (orders miss winners) or too shallow?

Dec 17, 2026. The weak spot "limit orders fill less often than tested" led the daily review to test a shallower limit
for the sharp-correction panic strategy: 0.1 ATR under the close instead of 0.3 filled 72.5% / 77.5% of its orders
against 58.7% / 62.5% and won 75.2% / 77.6% against 74.3% / 77.0% (2008-2021 / 2022-now). A research test could only
file that as "redundant with the live rule" (every signal is the live rule's), so the finding sat in the run's problems
until the adoption gate was run by hand from the chat; the weekly search could not find it either, because the rule's
grid held only 0.3 and 0.6 (ops/studies/dec17_limit). So the limit is now checked by rule, like the hold window
(holds.py), in the tier step of the daily review (since Dec 18), the weekly recalibration and any checks run:
  * every enabled strategy that buys at "close - k x ATR" is simulated with k moved by STEPS, orders that never fill
    included;
  * a new limit is proposed only when, in both 2008-2021 and 2022-now, the filled trades win more often (WIN points or
    more) and each signal earns at least as much (the sum of the returns over every order sent, filled or not: a deeper
    limit that only looks better per fill fails here), and the weekly search's own objective on 2008-2021 is not lower;
    among several, the one with the best objective;
  * a proposal is adopted only if replaying the desk with it passes the weekly recalibration's own adoption gate
    (win rates, weekly coverage, growth, drawdown): one at a time, the largest win-rate gain first, each against the
    desk with the changes kept so far.
An adopted limit is also added to the rule's own search grid, so the weekly search can choose it."""
from __future__ import annotations

import copy
import re

import pandas as pd

from . import backtest as B
from . import calendar as cal
from . import strategies as S

LIMITS = {"steps": (-0.2, -0.1, 0.1, 0.2),   # ATR moved per test, both directions
          "min": 0.0, "max": 1.0,            # 0 = a limit at the close
          "min_trades": 100,                 # filled trades needed in each period, live and new
          "win": 0.005,                      # both periods: win rate up half a point or more
          "cooldown_days": 28}               # a strategy's limit is changed at most once in four weeks
SPLIT = "2022-01-01"
_PH = re.compile(r"^close-\{(\w+)\}\*atr10$")
_LIT = re.compile(r"^close-(\d+(?:\.\d+)?)\*atr10$")


def _price(cu: dict) -> str | None:
    en = (cu.get("spec") or {}).get("entry") or {}
    return str(en.get("price") or "").replace(" ", "") if en.get("kind") == "limit_next" else None


def get_limit(P: dict, name: str) -> float | None:
    """How many ATR under the close the strategy's buy limit sits; None when it buys at the close or its limit is not a
    plain ATR offset (those are not checked)."""
    sp = (P.get("strategies") or {}).get(name) or {}
    cu = (P.get("custom") or {}).get(name)
    if cu is not None:
        pr = _price(cu)
        if not pr:
            return None
        m = _PH.match(pr)
        if m:
            v = (cu.get("params") or {}).get(m.group(1), ((cu.get("spec") or {}).get("params") or {}).get(m.group(1)))
            return None if v is None else float(v)
        m = _LIT.match(pr)
        return float(m.group(1)) if m else None
    if sp.get("entry_kind", "limit_next") != "limit_next" or "k_atr" not in sp:
        return None
    return float(sp["k_atr"])


def set_limit(P: dict, name: str, k: float, stamp: str | None = None) -> None:
    """A research strategy's limit is in its params (or written into its price), a built-in one's is k_atr. The new
    value joins the rule's search grid so the weekly search can choose it."""
    old, k = get_limit(P, name), round(float(k), 2)
    cu = (P.get("custom") or {}).get(name)
    if cu is not None:
        pr = _price(cu) or ""
        m = _PH.match(pr)
        if m:
            cu.setdefault("params", {})[m.group(1)] = k
            grid = (cu.get("spec") or {}).get("grid")
            if isinstance(grid, dict) and isinstance(grid.get(m.group(1)), list) and k not in grid[m.group(1)]:
                grid[m.group(1)] = sorted(set(grid[m.group(1)]) | {k})
        elif _LIT.match(pr):
            cu["spec"]["entry"]["price"] = f"close - {k}*atr10"
    elif name in (P.get("strategies") or {}):
        P["strategies"][name]["k_atr"] = k
    if stamp and name in (P.get("strategies") or {}):
        P["strategies"][name]["limit_change"] = {"at": stamp, "from": old, "to": k}


def _cell(tr: pd.DataFrame) -> dict | None:
    """One period, orders that never filled included."""
    tr = tr[~tr["filled"] | tr["ret"].notna()] if len(tr) else tr     # a filled trade still open has no result yet
    if not len(tr):
        return None
    f = tr[tr["filled"]]
    if not len(f):
        return {"signals": int(len(tr)), "trades": 0}
    w, l = f[f["ret"] > 0]["ret"], f[f["ret"] <= 0]["ret"]
    return {"signals": int(len(tr)), "trades": int(len(f)), "fill_rate": round(float(len(f) / len(tr)), 4),
            "win_rate": round(float((f["ret"] > 0).mean()), 4), "avg_ret": round(float(f["ret"].mean()), 5),
            "profit_factor": round(float(w.sum() / -l.sum()), 3) if len(l) and l.sum() < 0 else None,
            "per_signal": round(float(f["ret"].sum() / len(tr)), 5)}


def _both(tr: pd.DataFrame, split) -> dict:
    from .calibrate import objective
    if not len(tr):
        return {"2008-2021": None, "2022-now": None, "objective": -1.0}
    a = tr[tr["signal_date"] < split]
    return {"2008-2021": _cell(a), "2022-now": _cell(tr[tr["signal_date"] >= split]),
            "objective": round(float(objective(B.stats(a))), 4)}


def judge(a: dict, b: dict, q: dict = LIMITS) -> tuple[bool, str]:
    """Does the new limit (b) beat the live one (a)? In both periods the filled trades win more often and each signal
    earns at least as much; and the weekly search's objective on 2008-2021 is not lower."""
    for per in ("2008-2021", "2022-now"):
        x, y = a.get(per), b.get(per)
        if not x or not y or min(x.get("trades", 0), y.get("trades", 0)) < q["min_trades"]:
            return False, f"fewer than {q['min_trades']} tested trades in {per}"
        if y["win_rate"] - x["win_rate"] < q["win"]:
            return False, f"win rate {100 * x['win_rate']:.1f}% -> {100 * y['win_rate']:.1f}% in {per}"
        if y["per_signal"] < x["per_signal"]:
            return False, f"return per signal {100 * x['per_signal']:.2f}% -> {100 * y['per_signal']:.2f}% in {per}"
    if (b.get("objective") if b.get("objective") is not None else -1) < (a.get("objective") if a.get("objective") is not None else -1):
        return False, f"the weekly search's objective on 2008-2021 {a.get('objective')} -> {b.get('objective')}"
    return True, "wins more often and earns at least as much per signal in both periods"


def measure(ind: dict, P: dict, split=SPLIT, now=None, q: dict = LIMITS) -> dict:
    """Every enabled strategy with a plain ATR limit: its live limit and each step away from it."""
    now = now or cal.now_pt()
    split = pd.Timestamp(split)
    plans = S.all_plans(ind, P)
    rows, proposed = [], {}
    for name, sp in P["strategies"].items():
        if not sp.get("enabled", True) or name not in plans:
            continue
        k, plan = get_limit(P, name), plans[name]
        if k is None or plan.get("entry_kind") != "limit_next":
            continue
        base = ind["close"] - k * ind["atr10"]
        if not base.round(6).equals(plan["limit"].reindex_like(base).round(6)):
            continue                                   # the plan's limit is not this offset after all: not checked
        live = _both(B.simulate(plan, ind, P, include_unfilled=True), split)
        row = {"strategy": name, "label": S.meta(name, P).get("label", name), "limit": k, "live": live, "tried": []}
        last = (sp.get("limit_change") or {}).get("at")
        if last and (now.date() - pd.Timestamp(last).date()).days < q["cooldown_days"]:
            row.update(ok=False, why=f"limit changed on {str(last)[:10]}: checked again after {q['cooldown_days']} days")
            rows.append(row)
            continue
        best = None
        for st in q["steps"]:
            kn = round(k + st, 2)
            if kn < q["min"] or kn > q["max"]:
                continue
            new = _both(B.simulate({**plan, "limit": ind["close"] - kn * ind["atr10"]}, ind, P, include_unfilled=True), split)
            ok, why = judge(live, new, q)
            row["tried"].append({"limit": kn, **new, "ok": ok, "why": why})
            if ok and (best is None or new["objective"] > best[1]["objective"]):
                best = (kn, new)
        if best:
            proposed[name] = best[0]
            row.update(ok=True, to=best[0], why="wins more often and earns at least as much per signal in both periods")
        else:
            row.update(ok=False, why="no other limit wins more often and earns as much per signal in both periods")
        rows.append(row)
    return {"rows": rows, "proposed": proposed}


def _fmt(P: dict, name: str, k: float) -> str:
    return f"{S.meta(name, P).get('label', name)} {get_limit(P, name):g} -> {k:g} ATR under the close"


def check(ind: dict, P: dict, desk_min: int, acct: dict, split=SPLIT, now=None, log=print) -> dict:
    """The whole check. Returns {"adopted", "limits", "line", "rows", "gate"}; when adopted, P is changed in place."""
    from . import calibrate as C
    now = now or cal.now_pt()
    stamp = now.isoformat(timespec="seconds")
    m = measure(ind, P, split, now)
    rep = {"at": stamp, "rule": ("A strategy's buy limit moves (by 0.1 or 0.2 ATR, either way) only when the filled trades then win "
                                 f"{100 * LIMITS['win']:.1f} points more often and each signal earns at least as much in both 2008-2021 and "
                                 "2022-now, and replaying the desk with the change passes the adoption gate."),
           "rows": m["rows"], "proposed": m["proposed"], "adopted": False, "limits": {}}
    if not m["proposed"]:
        rep["line"] = (f"Buy limits checked ({len(m['rows'])} strategies with a limit under the close): no other limit wins more "
                       "often and earns as much per signal in both periods, so none changed.")
        return rep
    split_ = pd.Timestamp(split)
    live = C.live_replay(ind, P, split_, desk_min, acct)
    keys = ("aplus", "sent", "sent_late", "weeks_at_min", "account")

    def replay(props: dict):
        Pn = copy.deepcopy(P)
        for n, k in props.items():
            set_limit(Pn, n, k, stamp)
        return C.live_replay(ind, Pn, split_, desk_min, acct)

    # One at a time, the largest win-rate gain first, each against the desk with the changes kept so far: a change that
    # passes only in the company of a better one (Dec 17: two did, beside the panic strategy's) is not kept.
    by_row = {r["strategy"]: r for r in m["rows"]}
    gain = lambda n: min(next(t for t in by_row[n]["tried"] if t["limit"] == m["proposed"][n])[p]["win_rate"]
                         - by_row[n]["live"][p]["win_rate"] for p in ("2008-2021", "2022-now"))
    passed, base, new, checks, steps = {}, live, live, [], []
    for n in sorted(m["proposed"], key=gain, reverse=True):
        new1 = replay({**passed, n: m["proposed"][n]})
        ok1, checks1 = C.adoption_gate(base, new1)
        steps.append({"strategy": n, "to": m["proposed"][n], "passes": bool(ok1),
                      "missed": [f"{c['label']} {c['live']} -> {c['new']}" for c in checks1 if not c["ok"]]})
        if ok1:
            passed[n], base, new, checks = m["proposed"][n], new1, new1, checks1
        elif not passed:
            checks = checks1
    rep["gate"] = {"passes": bool(passed), "checks": checks, "live": {k: live.get(k) for k in keys},
                   "new": {k: new.get(k) for k in keys}, "one_at_a_time": steps}
    a, b = live.get("aplus") or {}, new.get("aplus") or {}
    desk = (f"desk replay 2022-now: A+ win rate {100 * (a.get('win_rate') or 0):.1f}% -> {100 * (b.get('win_rate') or 0):.1f}%, "
            f"profit factor {a.get('profit_factor')} -> {b.get('profit_factor')}, growth {100 * ((live.get('account') or {}).get('cagr') or 0):.1f}% -> "
            f"{100 * ((new.get('account') or {}).get('cagr') or 0):.1f}% a year, worst drawdown "
            f"{100 * ((live.get('account') or {}).get('max_dd') or 0):.1f}% -> {100 * ((new.get('account') or {}).get('max_dd') or 0):.1f}%")
    if passed:
        names = ", ".join(_fmt(P, n, k) for n, k in passed.items())
        left = [S.meta(n, P).get("label", n) for n in m["proposed"] if n not in passed]
        for n, k in passed.items():
            set_limit(P, n, k, stamp)
        rep.update(adopted=True, limits=passed,
                   line=(f"Buy limits moved (each then wins more often and earns at least as much per signal in both periods): {names}. "
                         f"Passed the adoption gate: {desk}. Applies to new setups; orders already sent keep their limit."
                         + (f" Not moved (the desk replay missed the gate with each): {', '.join(left)}." if left else "")))
    else:
        names = "; ".join(f"{_fmt(P, x['strategy'], x['to'])} ({', '.join(x['missed']) or 'gate missed'})" for x in steps)
        rep["line"] = (f"Buy limits checked: {len(m['proposed'])} did better alone in both periods, but the desk replayed with each "
                       f"missed the adoption gate, so nothing changed: {names}.")
    log(rep["line"])
    return rep
