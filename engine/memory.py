"""What the desk knows from its own history, in the form the daily research reads it.

Dec 1, 2026 (the owner: "if you don't look at all this information and data, how can you get better?"): the history
is kept (the research log and its index, the learning record, the lessons and principles, the trades, the vault),
but the daily research saw only the ideas, the lessons and today's condition. `research next` now also prints:
  - "track_record": every strategy's real results so far, from learning/stats (all-time, the last 3 months, live
    trades, average return, by market condition, the best and worst condition), so a design starts from what has
    actually worked and what has not;
  - "calibration_log": every parameter change the desk has made in the last CAL_DAYS days, from the permanent
    calibration log (learning/changes_YYYY), so the research knows what was just tuned and why.

The calibration log: every daily review adds the changelog of the strategy parameters it finds (the one saved by
the last daily review, promotion check, checks run or weekly recalibration), once per save, into
learning/changes_<year> (compressed, one document a year, about 40 KB). It is never trimmed.
"""
from __future__ import annotations

import datetime as dt

from . import archive as AR
from .portfolio import load_collection

CAL_DAYS = 60


def _rate(w, n):
    return f"{w}/{n} ({100 * w / n:.0f}%)" if n else "none yet"


def track_record(state_dir, labels: dict | None = None) -> list:
    """One line per strategy with a graded result, most results first."""
    st = (load_collection(state_dir, "learning").get("stats") or {}).get("doc") or {}
    out = []
    for name, r in sorted((st.get("summary") or {}).items(), key=lambda kv: -int(kv[1].get("all_n") or 0)):
        conds = {c: v for c, v in (r.get("by_condition") or {}).items() if (v.get("n") or 0) >= 5}
        best = max(conds.items(), key=lambda kv: kv[1].get("win_rate") or 0, default=None)
        worst = min(conds.items(), key=lambda kv: kv[1].get("win_rate") or 1, default=None)
        avg = r.get("all_avg_ret")
        line = (f"{(labels or {}).get(name, name)}: graded {_rate(r.get('all_wins', 0), r.get('all_n', 0))} since "
                f"{r.get('first_month')}, last 3 months {_rate(r.get('recent_wins', 0), r.get('recent_n', 0))}, "
                f"your trades {_rate(r.get('live_wins', 0), r.get('live_n', 0))}"
                + (f", average {100 * avg:+.2f}% a setup" if avg is not None else ""))
        if best and worst and best[0] != worst[0]:
            line += (f"; best in {best[0]} {_rate(best[1]['wins'], best[1]['n'])}, weakest in {worst[0]} "
                     f"{_rate(worst[1]['wins'], worst[1]['n'])}")
        out.append(line)
    return out


def _log_docs(state_dir) -> dict:
    return {k: v for k, v in load_collection(state_dir, "learning").items() if k.startswith("changes_")}


CAL_LINES = 40


def calibration_log(state_dir, now=None, days: int = CAL_DAYS, limit: int = CAL_LINES) -> list:
    """The parameter changes of the last `days` days, newest first: "<date>: <line>" (at most `limit` lines, then
    one line saying how many older ones the log holds)."""
    now = now or dt.datetime.now()
    cut = (now.date() - dt.timedelta(days=days)).isoformat()
    rows = [r for v in _log_docs(state_dir).values() for r in AR.rows(v["doc"]) if str(r.get("at", ""))[:10] >= cut]
    lines = [f"{str(r['at'])[:10]}: {line}" for r in sorted(rows, key=lambda r: str(r.get("at")), reverse=True)
             for line in (r.get("lines") or [])]
    if len(lines) > limit:
        lines = lines[:limit] + [f"... and {len(lines) - limit} older changes of the last {days} days in learning/changes_<year>"]
    return lines


def log_update(state_dir, params_doc: dict | None, now) -> tuple[dict, object] | None:
    """(the year's calibration log document to save, its version or None) when the saved parameters carry a
    changelog not logged yet; None otherwise."""
    if not params_doc or not params_doc.get("updated_at"):
        return None
    lines = [str(x) for x in (params_doc.get("changelog_entry") or []) if str(x).strip()]
    at = str(params_doc["updated_at"])
    if not lines:
        return None
    year = at[:4] if at[:4].isdigit() else str(now.year)
    did = f"changes_{year}"
    docs = _log_docs(state_dir)
    seen = {r.get("id") for v in docs.values() for r in AR.rows(v["doc"])}
    if at in seen:
        return None
    cur = docs.get(did)
    rows = (AR.rows(cur["doc"]) if cur else []) + [{"id": at, "at": at, "lines": lines}]
    doc = AR.with_rows({"id": did, "kind": "calibration_log", "year": year, "updated_at": now.isoformat(timespec="seconds"),
                        "about": "Every change to the strategy parameters, as saved with them (one row per save). Kept for good."},
                       rows)
    return doc, (cur or {}).get("version") if cur else None
