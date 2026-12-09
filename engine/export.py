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
PAGE = {"alerts": 300,            # about 3.5 KB each: about 1 MB a page
        "scans": 5,               # up to 240 KB each (scan.DOC_LIMIT): 1.2 MB a page at worst
        "research_results": 60, "research": 200, "strategy": 5, "learning": 5,   # strategy/params, strategy/backtest and learning/lessons are 100-170 KB each
        "runs": 100, "journal": 10, "archive": 8, "docs": 5, "lessons": 5,   # archive parts and lesson documents are under 150 KB
        "trades": 500, "ledger": 500}     # under 1 KB each (Dec 1, 2026: about 1,000 a year; 50 a page made every scan's export grow)
DEFAULT_PAGE = 50
ALERTS_DAYS = 60          # alerts a run reads: open orders, fills, withdrawals and graded results all fall well inside
LEARN_SCANS_DAYS = 14     # the scans the daily review reads (their watchlist setups are graded on paper)
NEWEST_SCANS = 6          # the scans a scan run reads (so a later news check never softens an earlier caution)
KEEP_SCAN_DAYS = 30       # scan documents kept in the dashboard (it shows the newest 40); older ones go whole to the vault
ARCHIVE_ALERTS_DAYS = 120  # full alert documents kept; older ones are folded into compact monthly archive documents
RESULTS_KEEP_DAYS = 90    # a research result replaced by a newer one of the same idea is kept whole this long
JOURNAL_DAYS = 14         # journal entries the review exports, only to measure how fast the journal grows
JOURNAL_KEEP_DAYS = 120   # journal documents kept whole in the log; older ones go to archive/journal-* (Dec 1, 2026)
RESEARCH_HOT_DAYS = 90    # a settled research idea (last test older than this) goes to the vault + the research index
DESK_START = dt.date(2026, 11, 5)
MARKER = "_export.json"   # written next to the export: which collections are windowed, from which date

TASKS = {
    "scan": {"list": ["config", "ledger", "trades", "strategy"], "alerts": True, "newest_scans": True},
    "learning": {"list": ["trades", "ledger", "strategy", "config", "learning", "research", "research_results", "docs"],
                 "alerts": True, "scans_days": LEARN_SCANS_DAYS, "journal_days": JOURNAL_DAYS, "research_index": True,
                 "digests": True},
    "checks": {"list": ["strategy", "config", "learning", "research", "research_results", "trades", "ledger"], "alerts": True,
               "research_index": True},
    "weekly": {"list": ["strategy", "config", "learning", "research", "research_results"], "research_index": True,
               "recent_lessons": 45},                    # lessons moved out of learning/lessons lately, for the principles
    "housekeeping": {"old_scans": KEEP_SCAN_DAYS, "list": ["runs"], "old_alerts": ARCHIVE_ALERTS_DAYS,
                     "old_journal": JOURNAL_KEEP_DAYS, "research_index": True, "vault": True},
    "docs": {"list": ["docs"], "digests": True},
    # Dec 8, 2026: every collection whole, for the file copy of the database (engine/snapshot.py); "lessons" may be empty
    "snapshot": {"list": ["config", "trades", "ledger", "strategy", "learning", "lessons", "research", "research_results",
                          "journal", "docs", "archive", "alerts", "scans", "runs"], "vault_all": True},
    # Dec 4, 2026 (the owner: everything that needs him goes to the Swing Desk chat): the attention digest reads the last
    # two days of runs, two weeks of alerts, the receipts and four small learning documents (engine/attention.py)
    "attention": {"list": ["config", "runs"], "alerts_days": 14, "scans_days": 2, "journal_days": 4,
                  "get": [("learning", "account"), ("learning", "weakspots"), ("learning", "questions"), ("learning", "review_log")]},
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
    if spec.get("alerts") or spec.get("alerts_days"):
        days = spec.get("alerts_days") or ALERTS_DAYS
        since = _since(today, days)
        call("query", "alerts", {"where": [["created_at", ">=", since]], "limit": PAGE["alerts"]},
             f"alerts created in the last {days} days, {PAGING}; {HALVE}; {NO_WHERE}")
        marker["windows"]["alerts"] = {"field": "created_at", "since": since}
    for coll, did in spec.get("get", []):
        calls.append(f'ArtifactData action "get" on url {artifact}, collection "{coll}", doc_id "{did}", out_dir "{out}" '
                     f'(one small document; it may not exist yet, then go on)')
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
             f"only the scans older than {spec['old_scans']} days, the ones housekeeping moves to the vault, {PAGING}; {HALVE}; {NO_WHERE}")
        marker["windows"]["scans"] = {"field": "started_at", "before": before}
    if spec.get("journal_days"):
        since = _since(today, spec["journal_days"])
        call("query", "journal", {"where": [["date", ">=", since]], "limit": PAGE["journal"]},
             f"journal entries of the last {spec['journal_days']} days, {PAGING}; {HALVE}; if the tool does not take a "
             "where filter, skip this call")
        marker["windows"]["journal"] = {"field": "date", "since": since}
    if spec.get("recent_lessons"):
        since = _since(today, spec["recent_lessons"])
        call("query", "lessons", {"where": [["archived_at", ">=", since]], "limit": PAGE["learning"]},
             f"lesson documents moved out of learning/lessons in the last {spec['recent_lessons']} days (usually none), "
             f"{PAGING}; {HALVE}; if the tool does not take a where filter, skip this call")
    if spec.get("research_index"):
        call("query", "archive", {"where": [["kind", "==", "research_index"]], "limit": PAGE["archive"]},
             f"the research index (one small row per settled idea), {PAGING}; {HALVE}; {NO_WHERE}")
    if spec.get("digests"):
        for d in (f"digest-journal-{today.year}", f"digest-ops-{today.year}", f"digest-journal-{today.year - 1}",
                  f"digest-ops-{today.year - 1}"):     # last year's too: December's entries leave the doc in January
            calls.append(f'ArtifactData action "get" on url {artifact}, collection "archive", doc_id "{d}", '
                         f'out_dir "{out}" (this year\'s digest of the project docs; it may not exist yet, then go on)')
    if spec.get("old_journal") and (today - DESK_START).days > spec["old_journal"]:
        before = _since(today, spec["old_journal"])
        call("query", "journal", {"where": [["date", "<", before]], "limit": PAGE["journal"]},
             f"only the journal documents older than {spec['old_journal']} days, the ones housekeeping archives, "
             f"{PAGING}; {HALVE}; if the tool does not take a where filter, skip this call")
        marker["windows"]["journal"] = {"field": "date", "before": before}
    if spec.get("old_alerts") and (today - DESK_START).days > spec["old_alerts"]:   # nothing is old enough before then
        before = _since(today, spec["old_alerts"])
        call("query", "alerts", {"where": [["created_at", "<", before]], "limit": PAGE["alerts"]},
             f"only the alerts older than {spec['old_alerts']} days, the ones housekeeping archives, {PAGING}; {HALVE}; "
             "if the tool does not take a where filter, skip this call")
        marker["windows"]["alerts"] = {"field": "created_at", "before": before}
    if spec.get("vault"):                        # Dec 1, 2026: archives are written into the vault; read back the newest
        from . import vault as VT
        since = _since(today, VT.RECENT_DAYS)
        for i, v in enumerate(VT.active(today)):    # the current vault, and last year's for the first days of a year
            vdir = f"{out}/vault" if i == 0 else f"{out}/vault_{VT.VAULTS.index(v) + 1}"
            what = "the VAULT" if i == 0 else f"last year's VAULT ({v['name']})"
            if i == 0:
                calls.append(f'ArtifactData action "get" on url {v["url"]}, collection "meta", doc_id "vault", out_dir "{vdir}" '
                             f'({what}, not the dashboard: its description; housekeeping archives nothing unless this was read)')
            calls.append(f'ArtifactData action "query" on url {v["url"]}, collection "archive", '
                         f'query {json.dumps({"where": [["written", ">=", since]], "limit": PAGE["archive"]}, separators=(", ", ": "))}, '
                         f'out_dir "{vdir}" ({what}, not the dashboard: the archive documents written there in the last '
                         f'{VT.RECENT_DAYS} days, so housekeeping deletes only what it finds saved, {PAGING}; {HALVE}; '
                         'if the vault has none yet, go on)')
    if spec.get("vault_all"):                    # Dec 8, 2026: the current vault whole, for the file copy
        from . import vault as VT
        v = VT.active(today)[0]
        for coll in ("meta", "archive"):
            calls.append(f'ArtifactData action "list" on url {v["url"]}, collection "{coll}", '
                         f'query {json.dumps({"limit": PAGE["archive"]}, separators=(", ", ": "))}, out_dir "{out}/vault" '
                         f'(the VAULT, not the dashboard: every document of its "{coll}" collection, {PAGING}; {HALVE})')
    return calls, marker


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


def engine_check(root=None) -> str | None:
    """Dec 3, 2026: a run loads the engine from the dashboard as a manifest and then its files. A file that failed
    to load, was not renamed back from .py.txt, or came from an older version while a new one was being published
    would run as a mix of two engines. The copy is compared with its manifest before anything else runs; a mismatch
    is read again once, and reported if it stays. None when the copy is whole (or is the repository itself)."""
    try:
        from . import version as V
        chk = V.verify(root) if root else V.verify()
        if not chk or chk.get("matches_published"):
            return None
        got = V.fingerprint(root) if root else V.fingerprint()
        left = chk.get("not_renamed") or []
        return ("ENGINE CHECK: the engine copy this run loaded is not the published one: a file is missing, older, or was "
                "not renamed back from .py.txt" + (f" (still named {', '.join(left[:6])})" if left else "") + ". Before "
                "anything else, load the engine again exactly as setup step 1a says (read engine/MANIFEST.json, then every "
                "file in its \"published\" list, then rename the .py.txt files) and run this command again. If this line is "
                "printed a second time, carry on with this copy and add this sentence to ISSUES: \"The engine copy this run "
                f"loaded ({got}) did not match the published one ({chk.get('published')}).\"")
    except Exception:                            # a check that cannot run never stops a run
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["plan"])
    ap.add_argument("task", choices=sorted(TASKS))
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--out", required=True, help="the out_dir every call writes into")
    a = ap.parse_args(argv)
    if a.task != "housekeeping":                 # the first engine command of every run: is this copy the published one?
        line = engine_check()
        if line:
            print(line)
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
