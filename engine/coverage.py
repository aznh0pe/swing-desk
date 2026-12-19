"""Strategy coverage: which live strategies actually send A+ setups and weekly top-ups, and in which market conditions.

Dec 18, 2026. The owner asked the Strategy lab to show how many strategies are active for A+ setups and for top-ups,
how many are being tested, near passing or rejected, and the same for the last 7 days, so he can see how well the
live strategies cover the market and how well research is turning ideas into live strategies. The research counts
come straight from the research log (the dashboard counts them); this module adds what only a replay can tell:
replaying the desk as it stands (live strategies, model, bars and top-up rule) on 2022-now signals, which strategies'
setups go out as A+, which as top-ups, and how many A+ strategies each market condition has. A week like Dec 14-18
(a rally in a quiet bear market, no A+ setup) shows up here as a thin quiet-bear column.

Built in the tier step of every daily review (since Dec 18), the weekly recalibration and any checks run, saved as params["coverage"] with a short
daily history (one row a day, 60 days) for the 7-day view."""
from __future__ import annotations

import pandas as pd

from . import calendar as cal
from . import strategies as S

CONDS = ("bull_calm", "bull_stress", "bear_calm", "bear_stress")
MIN_SENT = 10        # A+ setups (or top-ups) in the 2022-now replay before a strategy counts as sending them
MIN_IN_COND = 5      # A+ setups in a market condition before a strategy counts as covering it
HISTORY_DAYS = 60


def _wr(df: pd.DataFrame) -> tuple[int, float | None]:
    f = df[df["filled"] & df["ret"].notna()] if len(df) else df
    return int(len(df)), (round(float((f["ret"] > 0).mean()), 4) if len(f) else None)


def active_names(P: dict) -> list[str]:
    return sorted(n for n, sp in (P.get("strategies") or {}).items() if sp.get("enabled", True) and not sp.get("paused"))


def summarize(aplus: pd.DataFrame, topups: pd.DataFrame, P: dict, cond_days: dict, now) -> dict:
    """aplus / topups: the replay's sent rows (strategy, signal_date, filled, ret, condition)."""
    active = active_names(P)
    gates = {}
    for src in ("gates", "gates_live"):
        for n, v in ((P.get("conditions") or {}).get(src) or {}).items():
            gates.setdefault(n, set()).update((v or {}).keys())
    excl = set(((P.get("grading") or {}).get("topup_excluded") or {}).keys()) | set(((P.get("grading") or {}).get("topup_excluded_live") or {}).keys())
    by = {}
    for n in active:
        a, t = aplus[aplus["strategy"] == n], topups[topups["strategy"] == n]
        na, wa = _wr(a)
        nt, wt = _wr(t)
        ac = {c: int((a["condition"] == c).sum()) for c in CONDS if not a.empty}
        by[n] = {"label": S.meta(n, P).get("label", n), "aplus": na, "aplus_win": wa, "topups": nt, "topup_win": wt,
                 "aplus_by_condition": {c: k for c, k in ac.items() if k}, "paused_in": sorted(gates.get(n, ())),
                 "topup_excluded": n in excl,
                 "sends_aplus": na >= MIN_SENT, "sends_topups": nt >= MIN_SENT and n not in excl}
    weeks_total = max(1, sum(cond_days.values())) / 5
    by_cond = {}
    for c in CONDS:
        a = aplus[aplus["condition"] == c]
        n_a, w_a = _wr(a)
        strats = sorted(n for n, r in by.items() if r["aplus_by_condition"].get(c, 0) >= MIN_IN_COND and c not in r["paused_in"])
        days = int(cond_days.get(c, 0))
        a_days = int(a["signal_date"].nunique()) if len(a) else 0
        by_cond[c] = {"sessions": days, "sessions_with_aplus": a_days,
                      "share_with_aplus": round(a_days / days, 3) if days else None, "share_of_sessions": round(days / max(1, sum(cond_days.values())), 3),
                      "aplus_strategies": len(strats), "strategies": strats, "aplus_setups": n_a, "aplus_win": w_a,
                      "aplus_per_week": round(n_a / max(1, days) * 5, 2) if days else None}
    sends_a = sorted(n for n, r in by.items() if r["sends_aplus"])
    sends_t = sorted(n for n, r in by.items() if r["sends_topups"])
    neither = sorted(n for n, r in by.items() if not r["sends_aplus"] and not r["sends_topups"])
    stamp = now.isoformat(timespec="seconds")
    return {"at": stamp, "window": "2022-now", "min_sent": MIN_SENT, "min_in_condition": MIN_IN_COND,
            "active": len(active), "sends_aplus": len(sends_a), "sends_topups": len(sends_t),
            "aplus_and_topups": len(set(sends_a) & set(sends_t)), "neither": len(neither),
            "by_strategy": by, "by_condition": by_cond, "weeks": round(weeks_total, 1),
            "rule": (f"Replays the desk as it stands on 2022-now signals. A strategy counts as sending A+ setups (or top-ups) "
                     f"when {MIN_SENT}+ of its setups went out that way, and as covering a market condition when {MIN_IN_COND}+ of "
                     "its A+ setups came in it and it is not paused there.")}


def with_history(cov: dict, prev: dict | None, today: str) -> dict:
    hist = [h for h in ((prev or {}).get("history") or []) if h.get("date") != today]
    hist.append({"date": today, "active": cov["active"], "sends_aplus": cov["sends_aplus"], "sends_topups": cov["sends_topups"],
                 "by_condition": {c: cov["by_condition"][c]["aplus_strategies"] for c in CONDS}})
    cov["history"] = sorted(hist, key=lambda h: h["date"])[-HISTORY_DAYS:]
    return cov


def build(ind: dict, P: dict, split, min_week: int, acct: dict, now=None, prev: dict | None = None) -> dict:
    from . import calibrate as C
    now = now or cal.now_pt()
    split = pd.Timestamp(split)
    _, t = C.live_replay(ind, P, split, min_week, acct, return_trades=True)
    post = C._with_conditions(t[t["signal_date"] >= split])
    rep = C.desk_replay(post, P["grading"], min_week, acct, keep_rows=True)
    mk = ind["market"]
    cd = S.condition_series(mk[mk.index >= split]).value_counts().to_dict()
    cov = summarize(rep["_aplus"], rep["_topups"], P, {c: int(cd.get(c, 0)) for c in CONDS}, now)
    return with_history(cov, prev, now.date().isoformat())
