"""Housekeeping for the daily review: which old scan and runs documents to delete, as writes for engine.writes.

    python3 -m engine.housekeep --hk <dir> [--state <dir>] --out <dir>

<dir> for --hk is the out_dir of `engine.export plan housekeeping` (the scans older than KEEP_SCAN_DAYS and every
runs document); --state is the review's own export (its scans are the newest, and are never deleted).

Nov 27, 2026: housekeeping listed every scan in one sorted query to count them, and the reply was refused as too
large. Now the export asks only for the scans that are old enough to go, and the choice of what to delete, with
each document's version, is made here, never typed by hand. Deletes are pinned to the version that was read, so a
document that changed in between is left alone and goes the next day.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib

from . import calendar as cal
from . import export as EX
from . import portfolio as PF

RUNS_KEEP_DAYS = 3        # progress and receipt documents in collection runs
KEEP_MIN_SCANS = 60       # whatever their age, the newest 60 scans the export saw are never deleted
CHUNK = 25


def _ts(s):
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=cal.PT)
    except Exception:
        return None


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
        if v.get("version") is None:
            report["kept_no_version"].append(f"scans/{sid}")
            continue
        ops.append({"op": "delete", "collection": "scans", "doc_id": sid, "if_version": int(v["version"])})
        report["scans_deleted"] += 1
    runs = PF.load_collection(hk_dir, "runs")
    report["runs_found"] = len(runs)
    cut = now - dt.timedelta(days=RUNS_KEEP_DAYS)
    for rid, v in sorted(runs.items()):
        t = _ts(v["doc"].get("at"))
        if t is None or t >= cut:
            continue
        if v.get("version") is None:
            report["kept_no_version"].append(f"runs/{rid}")
            continue
        ops.append({"op": "delete", "collection": "runs", "doc_id": rid, "if_version": int(v["version"])})
        report["runs_deleted"] += 1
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
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    print(f"HOUSEKEEPING: scans older than {rep['scans_before']}: {rep['scans_found']} found, {rep['scans_deleted']} to delete; "
          f"runs older than {RUNS_KEEP_DAYS} days: {rep['runs_deleted']} of {rep['runs_found']} to delete"
          + (f"; kept, no version in the export: {', '.join(rep['kept_no_version'][:10])}" if rep["kept_no_version"] else "")
          + (f". Writes: {out / 'writes.json'}" if chunks else ". Nothing to delete."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
