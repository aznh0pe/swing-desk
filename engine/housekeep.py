"""Housekeeping for the daily review: what to delete and what to archive, as writes for engine.writes.

    python3 -m engine.housekeep --hk <dir> [--state <dir>] --out <dir>

<dir> for --hk is the out_dir of `engine.export plan housekeeping` (the scans older than KEEP_SCAN_DAYS, every
runs document and, once any exist, the alerts older than ARCHIVE_ALERTS_DAYS with their months' archive
documents); --state is the review's own export (its scans are the newest, and are never deleted).

Nov 27, 2026: housekeeping listed every scan in one sorted query to count them, and the reply was refused as too
large. Now the export asks only for the documents that are old enough to go, and the choice, with each document's
version, is made here, never typed by hand. Deletes are pinned to the version that was read, so a document that
changed in between is left alone and goes the next day.

Research results (Nov 29, 2026): every re-test of an idea adds a result of about 7.5 KB, and only an idea's latest
result is ever read. A result that a newer one has replaced is archived the same way after 90 days
(archive/results-YYYY-MM-NN).

Old alerts (Nov 28, 2026): about 150 alerts a week at 3.5 KB each would fill the database in under two years.
An alert older than 120 days is folded into a compact row (every number, date, id, status and its model
features; the long texts are dropped) in a monthly archive document, archive/alerts-YYYY-MM-NN, and its full
document is deleted only on a later run, once that row has been read back from the database. Nothing is deleted
on the strength of a write that has not been seen saved.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re

from . import calendar as cal
from . import export as EX
from . import portfolio as PF
from . import storage as ST

RUNS_KEEP_DAYS = 3        # progress and receipt documents in collection runs
VERSION_HOW = ("Each of these writes names a document that exists, and exported files carry no version: where an if_version "
               "reads \"VERSION_OF_<collection>/<doc>\", put in the version the export call's result listed for that document "
               "(or ArtifactData \"get\" it with an out_dir first). If a version cannot be found, leave that one write out.")


def _ver(v: dict, coll: str, did: str):
    """The version to pin a write to: the exported one if the file has it, else the placeholder the run fills in."""
    return int(v["version"]) if v.get("version") is not None else f"VERSION_OF_{coll}/{did}"
KEEP_MIN_SCANS = 60       # whatever their age, the newest 60 scans the export saw are never deleted
CHUNK = 25
DETAIL_KEEP_DAYS = 3      # an unused detail document of the backtest report is kept this long, then deleted
ARCHIVE_PART = 150_000    # bytes one archive document may reach before the month continues in the next part
MAX_DELETES = {"alerts": 400, "results": 25}   # a run (a result's version is looked up one by one)


def _ts(s):
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=cal.PT)
    except Exception:
        return None


def alert_row(doc: dict, alert_id=None) -> dict:
    """What an archived alert keeps: every short value (ids, dates, prices, grades, status, results) and the
    model features; long texts (the order wording, notes, reasons) are dropped."""
    row = {k: v for k, v in doc.items()
           if (isinstance(v, (int, float, bool)) and v is not None) or (isinstance(v, str) and 0 < len(v) <= 64)}
    row["id"] = alert_id or doc.get("id")         # whatever its length: the id is what a later run deletes by
    if isinstance(doc.get("features"), dict):
        row["features"] = doc["features"]
    return row


def result_row(doc: dict, result_id=None) -> dict:
    """What an archived research result keeps: its short values (idea, date, verdict, flags) and the two summary
    blocks of numbers; the long tables are dropped (the idea's latest result keeps them in full)."""
    row = alert_row({k: v for k, v in doc.items() if k != "features"}, result_id)
    for k in ("train", "oos"):
        if isinstance(doc.get(k), dict) and ST.doc_bytes(doc[k]) <= 700:
            row[k] = doc[k]
    return row


def superseded_results(state_dir, now=None) -> dict:
    """Research results that are not the latest of their idea and are older than RESULTS_KEEP_DAYS. The engine and
    the dashboard only ever read an idea's latest result."""
    now = now or cal.now_pt()
    res = PF.load_collection(state_dir, "research_results") if state_dir else {}
    latest = {}
    for rid, v in res.items():
        k, t = v["doc"].get("idea_id"), str(v["doc"].get("tested_at") or "")
        if k and (k not in latest or t > latest[k][0]):
            latest[k] = (t, rid)
    keep = {rid for _, rid in latest.values()}
    cutoff = (now.date() - dt.timedelta(days=EX.RESULTS_KEEP_DAYS)).isoformat()
    return {rid: v for rid, v in res.items()
            if rid not in keep and v["doc"].get("idea_id") and len(str(v["doc"].get("tested_at") or "")) >= 10
            and str(v["doc"]["tested_at"])[:10] < cutoff}


def archive_old(kind: str, coll: str, old: dict, date_field: str, cutoff: str, hk_dir, row_fn, held=(), now=None):
    """Two steps, a run apart: a document old enough gets a compact row in archive/<kind>-YYYY-MM-NN; its full
    document is deleted only when that row is found in an archive document read from the database.
    Returns (archive documents to save as (doc, version), delete ops, report)."""
    now = now or cal.now_pt()
    months = set(EX.read_marker(hk_dir).get("archive_months") or EX.archive_months(now.date()))
    part_id = re.compile(rf"^{kind}-(\d{{4}}-\d{{2}})-(\d{{2}})$")
    parts = {}                                    # month -> [[id, doc, version, changed]]
    saved = set()                                 # ids already in an archive document read from the database
    for aid, v in sorted(PF.load_collection(hk_dir, "archive").items()):
        m = part_id.match(aid)
        if not m:
            continue
        parts.setdefault(m.group(1), []).append([aid, dict(v["doc"]), _ver(v, "archive", aid), False])
        saved.update(r.get("id") for r in v["doc"].get("rows") or [])
    dels, rep = [], {"found": 0, "archived": 0, "deleted": 0, "waiting": 0}
    for did, v in sorted(old.items(), key=lambda kv: str(kv[1]["doc"].get(date_field) or "")):
        d = v["doc"]
        day = str(d.get(date_field) or "")[:10]
        if len(day) != 10 or day >= cutoff or did in held:
            continue
        rep["found"] += 1
        month = day[:7]
        if did in saved:
            if len(dels) < MAX_DELETES[kind]:
                dels.append({"op": "delete", "collection": coll, "doc_id": did, "if_version": _ver(v, coll, did)})
            continue
        if month not in months:                   # its archive was not exported today: leave it for a run that has it
            rep["waiting"] += 1
            continue
        row = row_fn(d, did)
        plist = parts.setdefault(month, [])
        if not plist or ST.doc_bytes(plist[-1][1]) + ST.doc_bytes(row) > ARCHIVE_PART:
            n = max([int(part_id.match(p[0]).group(2)) for p in plist] or [0]) + 1
            pid = f"{kind}-{month}-{n:02d}"
            plist.append([pid, {"id": pid, "kind": kind, "month": month, "part": n, "rows": []}, None, True])
        cur = plist[-1]
        cur[1]["rows"] = list(cur[1].get("rows") or []) + [row]
        cur[1]["count"], cur[1]["updated_at"], cur[3] = len(cur[1]["rows"]), now.isoformat(timespec="seconds"), True
        rep["archived"] += 1
    rep["deleted"] = len(dels)
    return [(p[1], p[2]) for plist in parts.values() for p in plist if p[3]], dels, rep


def archive_alerts(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """(archive documents to save as (doc, version), delete ops, report) for alerts older than ARCHIVE_ALERTS_DAYS."""
    now = now or cal.now_pt()
    cutoff = (now.date() - dt.timedelta(days=EX.ARCHIVE_ALERTS_DAYS)).isoformat()
    held = set()
    if state_dir:                                 # an alert an open trade still points to stays whole
        for t in PF.load_collection(state_dir, "trades").values():
            if t["doc"].get("status") == "open":
                held.update(x for x in t["doc"].values() if isinstance(x, str))
    old = PF.load_collection(hk_dir, "alerts")
    docs, dels, rep = archive_old("alerts", "alerts", old, "created_at", cutoff, hk_dir, alert_row, held, now)
    rep.update(alerts_found=len(old), kept_no_version=[])
    return docs, dels, rep


def archive_results(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """The same for research results that a newer result of the same idea has replaced (RESULTS_KEEP_DAYS)."""
    now = now or cal.now_pt()
    cutoff = (now.date() - dt.timedelta(days=EX.RESULTS_KEEP_DAYS)).isoformat()
    return archive_old("results", "research_results", superseded_results(state_dir, now), "tested_at", cutoff, hk_dir,
                       result_row, (), now)


def deletes(hk_dir, state_dir=None, now=None) -> tuple[list, dict]:
    now = now or cal.now_pt()
    before = (now.date() - dt.timedelta(days=EX.KEEP_SCAN_DAYS)).isoformat()
    old = PF.load_collection(hk_dir, "scans")
    recent = PF.load_collection(state_dir, "scans") if state_dir else {}
    seen = {**old, **recent}
    newest = {i for i, _ in sorted(seen.items(), key=lambda kv: str(kv[1]["doc"].get("started_at") or ""),
                                   reverse=True)[:KEEP_MIN_SCANS]}
    ops, report = [], {"scans_before": before, "scans_found": len(old), "scans_deleted": 0, "runs_found": 0,
                       "runs_deleted": 0, "kept_no_version": []}
    for sid, v in sorted(old.items()):
        st = str(v["doc"].get("started_at") or "")
        if not st or st[:10] >= before or sid in newest or sid in recent:
            continue
        ops.append({"op": "delete", "collection": "scans", "doc_id": sid, "if_version": _ver(v, "scans", sid)})
        report["scans_deleted"] += 1
    runs = PF.load_collection(hk_dir, "runs")
    report["runs_found"] = len(runs)
    cut = now - dt.timedelta(days=RUNS_KEEP_DAYS)
    for rid, v in sorted(runs.items()):
        t = _ts(v["doc"].get("at"))
        if t is None or t >= cut:
            continue
        ops.append({"op": "delete", "collection": "runs", "doc_id": rid, "if_version": _ver(v, "runs", rid)})
        report["runs_deleted"] += 1
    strat = PF.load_collection(state_dir, "strategy") if state_dir else {}
    used = set(((strat.get("backtest") or {}).get("doc") or {}).get("detail_docs") or [])
    day = (now.date() - dt.timedelta(days=DETAIL_KEEP_DAYS)).strftime("%Y%m%d")
    report["details_deleted"] = 0
    for did, v in sorted(strat.items()):   # last weeks' detail documents of the backtest report (engine.bigdoc)
        m = re.match(r"^backtest_detail_(\d{8})-", did)
        if m and strat.get("backtest") and did not in used and m.group(1) < day:
            ops.append({"op": "delete", "collection": "strategy", "doc_id": did, "if_version": _ver(v, "strategy", did)})
            report["details_deleted"] += 1
    return [ops[i:i + CHUNK] for i in range(0, len(ops), CHUNK)], report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--hk", required=True)
    ap.add_argument("--state", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    chunks, rep = deletes(a.hk, a.state)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    arch_docs, alert_dels, arep = archive_alerts(a.hk, a.state)
    res_docs, res_dels, rrep = archive_results(a.hk, a.state) if EX.read_marker(a.hk).get("archive_months") else ([], [], None)
    alert_dels = alert_dels + res_dels
    for doc, ver in arch_docs + res_docs:        # each archive document is its own chunk: one refused save never blocks another
        p = out / "docs" / "archive" / f"{doc['id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, default=str))
        w = {"op": "set", "collection": "archive", "doc_id": doc["id"], "file_path": str(p.resolve())}
        if ver is not None:
            w["if_version"] = ver
        chunks.append([w])
    chunks += [alert_dels[i:i + CHUNK] for i in range(0, len(alert_dels), CHUNK)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    kept = rep["kept_no_version"] + arep["kept_no_version"]
    print(f"HOUSEKEEPING: scans older than {rep['scans_before']}: {rep['scans_found']} found, {rep['scans_deleted']} to delete; "
          f"runs older than {RUNS_KEEP_DAYS} days: {rep['runs_deleted']} of {rep['runs_found']} to delete; "
          f"alerts older than {EX.ARCHIVE_ALERTS_DAYS} days: {arep['alerts_found']} found, {arep['archived']} to archive, "
          f"{arep['deleted']} already archived to delete" + (f", {arep['waiting']} waiting for their month's archive" if arep["waiting"] else "")
          + (f"; replaced research results older than {EX.RESULTS_KEEP_DAYS} days: {rrep['found']} found, {rrep['archived']} to "
             f"archive, {rrep['deleted']} already archived to delete" if rrep else "")
          + (f"; kept, no version in the export: {', '.join(kept[:10])}" if kept else "")
          + (f". Writes: {out / 'writes.json'}" if chunks else ". Nothing to delete."))
    if any(isinstance(w.get("if_version"), str) for c in chunks for w in c):
        print(VERSION_HOW)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
