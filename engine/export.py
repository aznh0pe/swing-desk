"""The exact ArtifactData calls that export the dashboard state for a run, printed one per line.

    python3 -m engine.export plan <task> --artifact <url> --out <dir>     task: scan | learning | checks | weekly | housekeeping

Nov 27, 2026: the daily review's housekeeping asked for every scan document in one sorted query (limit 1000) and
the reply was refused as too large (resource_exhausted: 81 scans, about 3.5 MB). A sorted query is a single page
however large it gets, and the alerts export (sorted, limit 1000, about 3.5 KB an alert) had grown to the same size.
The rules here, so no export can outgrow a reply again:
  - every collection is exported in pages: "query" or "list" with a page size chosen for its documents, and the
    cursor each result returns is passed back until there is none, every page into the same out_dir;
  - the collections that grow every day (alerts, scans) are exported for a date window, never whole;
  - a sorted query is used only for a handful of documents (the newest few scans);
  - a page that is still refused as too large is asked for again at half the size;
  - a date filter is written the way the run's tool takes it, as a triple: "where": [["created_at", ">=", "2026-09-29"]]
    (Nov 28, 2026: the first real run of a plan was refused the same filter written as an object).
The task prompts only say "run export plan <task> and make every call it prints", so an export can change with an
engine publish and no prompt rollout.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib

from . import calendar as cal

# page sizes: what a page of each collection can weigh at worst stays far under the size that was refused
PAGE = {"alerts": 100,            # about 3.5 KB each: about 350 KB a page
        "scans": 5,               # up to 240 KB each (scan.DOC_LIMIT): 1.2 MB a page at worst
        "research_results": 25, "strategy": 5, "learning": 5,   # strategy/params, strategy/backtest and learning/lessons are 100-170 KB each
        "runs": 100, "journal": 10, "archive": 5}
DEFAULT_PAGE = 50
ALERTS_DAYS = 60          # alerts a run reads: open orders, fills, withdrawals and graded results all fall well inside
LEARN_SCANS_DAYS = 14     # the scans the daily review reads (their watchlist setups are graded on paper)
NEWEST_SCANS = 6          # the scans a scan run reads (so a later news check never softens an earlier caution)
KEEP_SCAN_DAYS = 60       # scan documents kept in the dashboard (it shows the newest 40)
ARCHIVE_ALERTS_DAYS = 120  # full alert documents kept; older ones are folded into compact monthly archive documents
RESULTS_KEEP_DAYS = 90    # a research result replaced by a newer one of the same idea is kept whole this long
JOURNAL_DAYS = 14         # journal entries the review exports, only to measure how fast the journal grows
DESK_START = dt.date(2026, 11, 5)
MARKER = "_export.json"   # written next to the export: which collections are windowed, from which date

TASKS = {
    "scan": {"list": ["config", "ledger", "trades", "strategy"], "alerts": True, "newest_scans": True},
    "learning": {"list": ["trades", "ledger", "strategy", "config", "learning", "research", "research_results"],
                 "alerts": True, "scans_days": LEARN_SCANS_DAYS, "journal_days": JOURNAL_DAYS},
    "checks": {"list": ["strategy", "config", "learning", "research", "research_results", "trades", "ledger"], "alerts": True},
    "weekly": {"list": ["strategy", "config", "learning", "research", "research_results"]},
    "housekeeping": {"old_scans": KEEP_SCAN_DAYS, "list": ["runs"], "old_alerts": ARCHIVE_ALERTS_DAYS},
}

PAGING = ("paged: while the result returns a cursor (nextCursor), make the same call again with that cursor added "
          "(query.cursor), into the same out_dir, until it returns none")
HALVE = "if a page is refused as too large, ask for that page again with half the limit"
NO_WHERE = ("if the tool does not take a where filter, export the whole collection instead with action \"list\" and "
            "the same limit, paged")


def _since(today: dt.date, days: int) -> str:
    return (today - dt.timedelta(days=days)).isoformat()


def plan(task: str, artifact: str, out: str, today: dt.date | None = None) -> tuple[list[str], dict]:
    if task not in TASKS:
        raise SystemExit(f"unknown task {task!r}: one of {', '.join(TASKS)}")
    today = today or cal.now_pt().date()
    spec, calls, marker = TASKS[task], [], {"task": task, "made": today.isoformat(), "windows": {}}

    def call(action, coll, query, note):
        calls.append(f'ArtifactData action "{action}" on url {artifact}, collection "{coll}", '
                     f'query {json.dumps(query, separators=(", ", ": "))}, out_dir "{out}" ({note})')

    for c in spec.get("list", []):
        call("list", c, {"limit": PAGE.get(c, DEFAULT_PAGE)}, f"{PAGING}; {HALVE}")
    if spec.get("alerts"):
        since = _since(today, ALERTS_DAYS)
        call("query", "alerts", {"where": [["created_at", ">=", since]], "limit": PAGE["alerts"]},
             f"alerts created in the last {ALERTS_DAYS} days, {PAGING}; {HALVE}; {NO_WHERE}")
        marker["windows"]["alerts"] = {"field": "created_at", "since": since}
    if spec.get("newest_scans"):
        call("query", "scans", {"order_by": {"field": "started_at", "direction": "desc"}, "limit": NEWEST_SCANS},
             f"the newest {NEWEST_SCANS} scans, one page; if it is refused as too large, run it again with limit 3")
        marker["windows"]["scans"] = {"newest": NEWEST_SCANS}
    if spec.get("scans_days"):
        since = _since(today, spec["scans_days"])
        call("query", "scans", {"where": [["started_at", ">=", since]], "limit": PAGE["scans"]},
             f"scans of the last {spec['scans_days']} days, {PAGING}; {HALVE}; {NO_WHERE}")
        marker["windows"]["scans"] = {"field": "started_at", "since": since}
    if spec.get("old_scans"):
        before = _since(today, spec["old_scans"])
        call("query", "scans", {"where": [["started_at", "<", before]], "limit": PAGE["scans"]},
             f"only the scans older than {spec['old_scans']} days, the ones housekeeping deletes, {PAGING}; {HALVE}; {NO_WHERE}")
        marker["windows"]["scans"] = {"field": "started_at", "before": before}
    if spec.get("journal_days"):
        since = _since(today, spec["journal_days"])
        call("query", "journal", {"where": [["date", ">=", since]], "limit": PAGE["journal"]},
             f"journal entries of the last {spec['journal_days']} days, {PAGING}; {HALVE}; if the tool does not take a "
             "where filter, skip this call")
        marker["windows"]["journal"] = {"field": "date", "since": since}
    if spec.get("old_alerts") and (today - DESK_START).days > RESULTS_KEEP_DAYS:   # nothing is old enough before then
        if (today - DESK_START).days > spec["old_alerts"]:
            before = _since(today, spec["old_alerts"])
            call("query", "alerts", {"where": [["created_at", "<", before]], "limit": PAGE["alerts"]},
                 f"only the alerts older than {spec['old_alerts']} days, the ones housekeeping archives, {PAGING}; {HALVE}; "
                 "if the tool does not take a where filter, skip this call")
            marker["windows"]["alerts"] = {"field": "created_at", "before": before}
        for m in archive_months(today):
            call("query", "archive", {"where": [["month", "==", m]], "limit": PAGE["archive"]},
                 f"the archive documents of {m}, {PAGING}; {HALVE}; if the tool does not take a where filter, skip this call")
        marker["archive_months"] = archive_months(today)
    return calls, marker


def archive_months(today: dt.date) -> list:
    """The months whose alerts or replaced research results can be passing their archive age today: the month of
    the nearer cut-off and the three before it."""
    d = today - dt.timedelta(days=min(ARCHIVE_ALERTS_DAYS, RESULTS_KEEP_DAYS))
    out = []
    for _ in range(4):
        out.append(d.strftime("%Y-%m"))
        d = d.replace(day=1) - dt.timedelta(days=1)
    return out


def read_marker(state_dir) -> dict:
    try:
        return json.loads((pathlib.Path(state_dir) / MARKER).read_text())
    except Exception:
        return {}


def alerts_complete(state_dir, n_alerts: int) -> bool:
    """Does the export hold every alert ever written? Not when it was windowed by date (the learning stats then keep
    the months it does not cover). Exports made before the plan existed: sorted with limit 1000."""
    m = read_marker(state_dir)
    if m:
        return "alerts" not in (m.get("windows") or {})
    return n_alerts < 1000


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["plan"])
    ap.add_argument("task", choices=sorted(TASKS))
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--out", required=True, help="the out_dir every call writes into")
    a = ap.parse_args(argv)
    calls, marker = plan(a.task, a.artifact, a.out)
    pathlib.Path(a.out).mkdir(parents=True, exist_ok=True)
    (pathlib.Path(a.out) / MARKER).write_text(json.dumps(marker, indent=1))
    print(f"EXPORT PLAN ({a.task}): make every call below, in order, exactly as printed. Never replace one with a "
          "single sorted query for a whole collection: replies of a few MB are refused.")
    for i, c in enumerate(calls, 1):
        print(f"CALL {i}/{len(calls)}: {c}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
