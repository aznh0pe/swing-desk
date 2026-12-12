"""Hold-window check: is a strategy's time stop selling trades that were about to recover?

Dec 12, 2026. The owner called out five losses in a row. Every one was a
time stop: held to the last day of its hold window under water and sold there; no stop was reached. The study in
ops/studies/loss_control tested what the desk could have done, on 2008-2021 and 2022-now:
  * selling earlier made things worse everywhere: an exit when the market turned to a selloff, an exit on the first
    close under the 200-day, selling a position still under water on day 3, 4 or 5, a 5-session hold limit and stops
    at 70% or 50% of their distance each took 1 to 20 points off the win rate and lowered the profit factor;
  * a filter on a market just back above its 200-day would have removed trades that won as often as the rest;
  * two MORE sessions before the time stop raised the win rate and the profit factor in both periods for the five
    calm-market strategies (Fear-Fade pair, gap-down reclaim, the two 20-day reclaim thrusts): their time stops were
    selling recoveries. Replaying the desk with those holds: A+ win rate 81.0% -> 82.6%, profit factor 2.03 -> 2.26,
    simulated growth 43% -> 46% a year, worst drawdown 8.5% -> 8.2%.
So the hold window is now checked by rule, every week and on every checks run, like every other parameter:
a strategy gets STEP more sessions (at most MAX) only when that raises both its win rate and its profit factor in
both periods, and the whole set is adopted only if replaying the desk with it passes the weekly recalibration's own
adoption gate (win rates, weekly coverage, growth, drawdown). Shorter windows are measured too and reported."""
from __future__ import annotations

import copy

import pandas as pd

from . import backtest as B
from . import calendar as cal
from . import strategies as S

HOLDS = {"step": 2, "max": 12,          # sessions added per change; the rule format's longest hold
         "min_trades": 100,             # tested trades needed in each period
         "win": 0.005, "pf": 0.02,      # both periods: win rate up half a point and profit factor up 0.02 or more
         "cooldown_days": 28}           # a strategy's hold is changed at most once in four weeks
SPLIT = "2022-01-01"


def _cell(g: pd.DataFrame) -> dict | None:
    if not len(g):
        return None
    w, l = g[g["ret"] > 0]["ret"], g[g["ret"] <= 0]["ret"]
    return {"trades": int(len(g)), "win_rate": round(float((g["ret"] > 0).mean()), 4), "avg_ret": round(float(g["ret"].mean()), 5),
            "profit_factor": round(float(w.sum() / -l.sum()), 3) if len(l) and l.sum() < 0 else None,
            "avg_loss": round(float(l.mean()), 4) if len(l) else None,
            "time_stops": round(float((g["reason"] == "time").mean()), 4)}


def _both(tr: pd.DataFrame, split) -> dict:
    f = tr[tr["filled"] & tr["ret"].notna()] if len(tr) else tr
    if not len(f):
        return {"2008-2021": None, "2022-now": None}
    return {"2008-2021": _cell(f[f["signal_date"] < split]), "2022-now": _cell(f[f["signal_date"] >= split])}


def _placeholder(v) -> str | None:
    return v[1:-1] if isinstance(v, str) and v.startswith("{") and v.endswith("}") else None


def get_hold(P: dict, name: str) -> int | None:
    cu = (P.get("custom") or {}).get(name) or {}
    mh = (cu.get("spec") or {}).get("max_hold")
    if _placeholder(mh):                         # "{hold}": the tuned value is in the strategy's params
        mh = (cu.get("params") or {}).get(_placeholder(mh), ((cu.get("spec") or {}).get("params") or {}).get(_placeholder(mh)))
    h = mh if isinstance(mh, (int, float)) else (P["strategies"].get(name) or {}).get("max_hold")
    return int(h) if isinstance(h, (int, float)) else None


def set_hold(P: dict, name: str, hold: int, stamp: str | None = None) -> None:
    """A research strategy's plan is built from its spec, a built-in one's from its parameters: set both."""
    old = get_hold(P, name)
    cu = (P.get("custom") or {}).get(name)
    if cu is not None:
        mh = (cu.get("spec") or {}).get("max_hold")
        if _placeholder(mh):
            cu.setdefault("params", {})[_placeholder(mh)] = int(hold)
        elif "spec" in cu:
            cu["spec"]["max_hold"] = int(hold)
    if name in P["strategies"]:
        P["strategies"][name]["max_hold"] = int(hold)
        if stamp:
            P["strategies"][name]["hold_change"] = {"at": stamp, "from": old, "to": int(hold)}


def judge(a: dict, b: dict, q: dict = HOLDS) -> tuple[bool, str]:
    """Does the longer hold (b) beat the live one (a) in both periods, on win rate AND profit factor?"""
    for per in ("2008-2021", "2022-now"):
        x, y = a.get(per), b.get(per)
        if not x or not y or x["trades"] < q["min_trades"]:
            return False, f"fewer than {q['min_trades']} tested trades in {per}"
        if y["win_rate"] - x["win_rate"] < q["win"]:
            return False, f"win rate {100 * x['win_rate']:.1f}% -> {100 * y['win_rate']:.1f}% in {per}"
        if x["profit_factor"] is None or y["profit_factor"] is None or y["profit_factor"] - x["profit_factor"] < q["pf"]:
            return False, f"profit factor {x['profit_factor']} -> {y['profit_factor']} in {per}"
    return True, "win rate and profit factor up in both periods"


def measure(ind: dict, P: dict, split=SPLIT, now=None, q: dict = HOLDS) -> dict:
    """Every enabled strategy with its live hold and STEP sessions more (and STEP fewer, for the record)."""
    now = now or cal.now_pt()
    split = pd.Timestamp(split)
    plans = S.all_plans(ind, P)
    rows, proposed = [], {}
    for name, sp in P["strategies"].items():
        if not sp.get("enabled", True) or name not in plans:
            continue
        plan = plans[name]
        h = int(plan["max_hold"])
        live = _both(B.simulate(plan, ind, P), split)
        row = {"strategy": name, "label": S.meta(name, P).get("label", name), "hold": h, "live": live}
        if h - q["step"] >= 2:
            row["shorter"] = {"hold": h - q["step"], **_both(B.simulate({**plan, "max_hold": h - q["step"]}, ind, P), split)}
        last = (sp.get("hold_change") or {}).get("at")
        if h + q["step"] > q["max"]:
            row.update(ok=False, why=f"already at {h} sessions (the longest is {q['max']})")
        elif last and (now.date() - pd.Timestamp(last).date()).days < q["cooldown_days"]:
            row.update(ok=False, why=f"hold changed on {str(last)[:10]}: checked again after {q['cooldown_days']} days")
        else:
            longer = _both(B.simulate({**plan, "max_hold": h + q["step"]}, ind, P), split)
            ok, why = judge(live, longer, q)
            row.update(longer={"hold": h + q["step"], **longer}, ok=ok, why=why)
            if ok:
                proposed[name] = h + q["step"]
        rows.append(row)
    return {"rows": rows, "proposed": proposed}


def check(ind: dict, P: dict, desk_min: int, acct: dict, split=SPLIT, now=None, log=print) -> dict:
    """The whole check. Returns {"adopted", "holds", "line", "rows", "gate"}; when adopted, P is changed in place."""
    from . import calibrate as C
    now = now or cal.now_pt()
    stamp = now.isoformat(timespec="seconds")
    m = measure(ind, P, split, now)
    rep = {"at": stamp, "rule": (f"A strategy's hold window gets {HOLDS['step']} more sessions (at most {HOLDS['max']}) only when that raises "
                                 f"its win rate by {100 * HOLDS['win']:.1f} points and its profit factor by {HOLDS['pf']} or more in both "
                                 "2008-2021 and 2022-now, and replaying the desk with every such change passes the adoption gate."),
           "rows": m["rows"], "proposed": m["proposed"], "adopted": False, "holds": {}}
    if not m["proposed"]:
        rep["line"] = ("Hold windows (time stops) checked: no strategy wins more often and earns more with a longer hold in both "
                       "periods, so none changed.")
        return rep
    Pn = copy.deepcopy(P)
    for name, h in m["proposed"].items():
        set_hold(Pn, name, h, stamp)
    split_ = pd.Timestamp(split)
    live = C.live_replay(ind, P, split_, desk_min, acct)
    new = C.live_replay(ind, Pn, split_, desk_min, acct)
    ok, checks = C.adoption_gate(live, new)
    keys = ("aplus", "sent", "sent_late", "weeks_at_min", "account")
    rep["gate"] = {"passes": bool(ok), "checks": checks, "live": {k: live.get(k) for k in keys}, "new": {k: new.get(k) for k in keys}}
    names = ", ".join(f"{S.meta(n, P).get('label', n)} {get_hold(P, n)} -> {h} sessions" for n, h in m["proposed"].items())
    a, b = live.get("aplus") or {}, new.get("aplus") or {}
    desk = (f"desk replay 2022-now: A+ win rate {100 * (a.get('win_rate') or 0):.1f}% -> {100 * (b.get('win_rate') or 0):.1f}%, "
            f"profit factor {a.get('profit_factor')} -> {b.get('profit_factor')}, growth {100 * ((live.get('account') or {}).get('cagr') or 0):.0f}% -> "
            f"{100 * ((new.get('account') or {}).get('cagr') or 0):.0f}% a year, worst drawdown "
            f"{100 * ((live.get('account') or {}).get('max_dd') or 0):.1f}% -> {100 * ((new.get('account') or {}).get('max_dd') or 0):.1f}%")
    if ok:
        for name, h in m["proposed"].items():
            set_hold(P, name, h, stamp)
        rep.update(adopted=True, holds=dict(m["proposed"]),
                   line=(f"Hold windows lengthened (their time stops were selling trades that recovered; each wins more often "
                         f"and has a higher profit factor with the longer hold in both periods): {names}. Passed the adoption gate: {desk}. "
                         "Applies to new setups; open positions keep the hold they were sent with."))
    else:
        missed = "; ".join(f"{c['label']} {c['live']} -> {c['new']}" for c in checks if not c["ok"])
        rep["line"] = (f"Hold windows checked: {names} each did better alone in both periods, but the desk replayed with them "
                       f"missed the adoption gate ({missed}), so nothing changed.")
    log(rep["line"])
    return rep
