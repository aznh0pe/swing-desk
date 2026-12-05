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
from . import archive as AR
from . import storage as ST
from . import vault as VT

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
MAX_DELETES = {"alerts": 400, "results": 25, "journal": 60, "research": 30, "scans": 40}   # a run (versions are looked up one by one)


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


def _whole(doc: dict, doc_id=None) -> dict:
    """The archive row of a document: the whole document (Dec 1, 2026: archives are lossless and compressed)."""
    return dict(doc, id=doc_id or doc.get("id"))


def _parts(hk_dir, kind: str, pattern: str) -> tuple[dict, set]:
    """Archive documents of a kind in the dashboard (the research index): {key: [[id, doc, version, changed, rows]]}
    and the ids of every row they hold."""
    part_id = re.compile(pattern)
    parts, saved = {}, set()
    for aid, (doc, ver) in sorted(AR.of_kind(hk_dir, kind).items()):
        m = part_id.match(aid)
        if not m:
            continue
        rws = AR.rows(doc)
        parts.setdefault(m.group(1), []).append([aid, dict(doc), _ver({"version": ver}, "archive", aid), False, rws])
        saved.update(r.get("id") for r in rws if isinstance(r, dict))
    return parts, saved


def _add_row(parts: dict, key: str, kind: str, row: dict, now, prefix: str | None = None):
    """Append a row to the newest part of `key`, starting a new part when the stored size would pass ARCHIVE_PART."""
    plist = parts.setdefault(key, [])
    if not plist or AR.packed_bytes(plist[-1][4] + [row]) > ARCHIVE_PART:
        n = max([int(p[0].rsplit("-", 1)[1]) for p in plist] or [0]) + 1
        pid = f"{prefix or kind + '-' + key}-{n:02d}"
        plist.append([pid, {"id": pid, "kind": kind, "month": key, "part": n}, None, True, []])
    cur = plist[-1]
    cur[4].append(row)
    cur[1]["updated_at"], cur[3] = now.isoformat(timespec="seconds"), True


def _changed(parts: dict) -> list:
    return [(AR.with_rows(p[1], p[4]), p[2]) for plist in parts.values() for p in plist if p[3]]


def vault_read(hk_dir) -> bool:
    """Was the vault read back today? Only then is anything archived: the export gets the vault's own description
    (meta/vault) into <hk>/vault, a file only a reply from the vault can write. Without it nothing is known to be
    saved there, so archiving would write the same documents again every day."""
    return (pathlib.Path(hk_dir) / "vault" / "meta" / "vault.json").exists()


def vault_dirs(hk_dir) -> list:
    """The read-back folders: <hk>/vault (the current vault) and <hk>/vault_<n> (last year's, in early January)."""
    base = pathlib.Path(hk_dir)
    return [d for d in [base / "vault"] + sorted(base.glob("vault_*")) if d.is_dir()]


def vault_saved(hk_dir, kind: str) -> tuple[set, set]:
    """(row ids in the vault documents of this kind written in the last RECENT_DAYS, in any vault read back; ids of
    the current vault's documents of this kind, which new documents of the day are numbered after)."""
    rows, taken = set(), set()
    for i, vd in enumerate(vault_dirs(hk_dir)):
        docs = AR.of_kind(vd, kind)
        rows |= {r.get("id") for d, _ in docs.values() for r in AR.rows(d) if isinstance(r, dict)}
        if vd.name == "vault":
            taken |= set(docs)
    return rows, taken


def vault_batch(kind: str, rows_: list, now, taken: set) -> list:
    """New vault documents for today's rows of a kind: archive/<kind>-<date>-<NN>, written once, never edited."""
    day = now.date().isoformat()
    out, cur = [], []
    n = max([int(t.rsplit("-", 1)[1]) for t in taken if t.startswith(f"{kind}-{day}-")] or [0])

    def close():
        nonlocal n
        n += 1
        did = f"{kind}-{day}-{n:02d}"
        dates = [str(r.get("_date") or "") for r in cur]
        out.append(AR.with_rows({"id": did, "kind": kind, "written": day, "first": min(dates), "last": max(dates)},
                                [{k: v for k, v in r.items() if k != "_date"} for r in cur]))
    for r in rows_:
        if cur and AR.packed_bytes(cur + [r]) > ARCHIVE_PART:
            close()
            cur = []
        cur.append(r)
    if cur:
        close()
    return out


def archive_old(kind: str, coll: str, old: dict, date_field: str, cutoff: str, hk_dir, row_fn=None, held=(), now=None):
    """Two steps, a run apart: a document old enough is written whole into the vault (archive/<kind>-<date>-<NN>,
    compressed); its own document is deleted on a later run, once it is found in a vault document read back from the
    vault's database. Returns (vault documents to write, delete ops, report)."""
    now = now or cal.now_pt()
    saved, taken = vault_saved(hk_dir, kind)
    readable = vault_read(hk_dir)
    dels, rows_, rep = [], [], {"found": 0, "archived": 0, "deleted": 0, "waiting": 0, "vault_unread": not readable}
    for did, v in sorted(old.items(), key=lambda kv: str(kv[1]["doc"].get(date_field) or "")):
        d = v["doc"]
        day = str(d.get(date_field) or "")[:10]
        if len(day) != 10 or day >= cutoff or did in held or d.get("archived"):
            continue
        rep["found"] += 1
        if did in saved:
            if len(dels) < MAX_DELETES[kind]:
                dels.append({"op": "delete", "collection": coll, "doc_id": did, "if_version": _ver(v, coll, did)})
            continue
        if not readable or rep["archived"] >= MAX_DELETES[kind]:
            rep["waiting"] += 1       # no more a run than the next run can delete, so nothing waits past RECENT_DAYS
            continue
        rows_.append(dict((row_fn or _whole)(d, did), _date=day))
        rep["archived"] += 1
    rep["deleted"] = len(dels)
    return vault_batch(kind, rows_, now, taken), dels, rep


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
    docs, dels, rep = archive_old("alerts", "alerts", old, "created_at", cutoff, hk_dir, None, held, now)
    rep.update(alerts_found=len(old), kept_no_version=[])
    return docs, dels, rep


def archive_results(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """The same for research results that a newer result of the same idea has replaced (RESULTS_KEEP_DAYS)."""
    now = now or cal.now_pt()
    cutoff = (now.date() - dt.timedelta(days=EX.RESULTS_KEEP_DAYS)).isoformat()
    return archive_old("results", "research_results", superseded_results(state_dir, now), "tested_at", cutoff, hk_dir,
                       None, (), now)


def archive_journal(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """Journal documents older than JOURNAL_KEEP_DAYS, whole, into archive/journal-YYYY-MM-NN (Dec 1, 2026: about
    27 KB a review, a review a day, kept whole forever would have filled the database in a few years). The review
    reads the last 14 days and the dashboard the newest 60; the Learning Journal doc keeps the text."""
    now = now or cal.now_pt()
    cutoff = (now.date() - dt.timedelta(days=EX.JOURNAL_KEEP_DAYS)).isoformat()
    old = PF.load_collection(hk_dir, "journal")
    docs, dels, rep = archive_old("journal", "journal", old, "date", cutoff, hk_dir, None, (), now)
    rep["journal_found"] = len(old)
    return docs, dels, rep


# what the research engine reads from a settled idea (research.load_ideas / load_results), kept in its index row
IDEA_KEEP = ("id", "label", "family", "spec", "signature", "created_at", "created_by", "variant_of", "aim")
LATEST_KEEP = ("id", "idea_id", "label", "verdict", "tested_at", "path", "all_weather", "specialist", "market_conditions",
               "priority", "graded_ok", "payoff", "oos", "today_oos_win", "family", "variant", "by")
# (by_condition and graded, two thirds of a result's size, stay in the vault's whole copy: the engine reads them only
# for ideas still in the log, when it looks for the ideas closest to today's market condition)


def _live_ids(state_dir) -> set:
    """Research ideas that trade (in strategy/params): never archived while live."""
    out = set()
    strat = PF.load_collection(state_dir, "strategy") if state_dir else {}
    from . import bigdoc as BD
    whole = BD.load_params(strat)[0] if strat else None       # the params whole, if they continue in detail documents
    docs = [v["doc"] for v in strat.values()] + ([whole] if whole else [])
    for doc in docs:
        pr = doc.get("params") if isinstance(doc.get("params"), dict) else doc
        for k in ("custom", "strategies"):
            if isinstance(pr.get(k), dict):
                out.update(pr[k].keys())
    return out


def archive_research(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """Settled research ideas leave the live log (Dec 1, 2026: about 5 ideas and 5 results a trading day, and the
    daily review exported the whole log, so its export and the database would only have grown).

    An idea whose latest test is older than RESEARCH_HOT_DAYS, that is not a candidate and does not trade, gets
      - its idea and every result still in the log, whole, in archive/research-YYYY-MM-NN (month of that test), and
      - one small row in archive/research_index-NN with its rules and the fields the engine reads,
    and its own documents are deleted a run later, once both rows are read back. research.load_ideas and
    load_results read the index too, so duplicate checks, re-tests (nothing is rejected for good) and the queue still
    see every idea ever tested. A re-test brings the idea back into the log with a new result."""
    now = now or cal.now_pt()
    cut = (now.date() - dt.timedelta(days=EX.RESEARCH_HOT_DAYS)).isoformat()
    ideas = PF.load_collection(state_dir, "research") if state_dir else {}
    results = PF.load_collection(state_dir, "research_results") if state_dir else {}
    live = _live_ids(state_dir)
    saved, taken = vault_saved(hk_dir, "research")
    readable = vault_read(hk_dir)
    cold = []
    src = hk_dir if AR.of_kind(hk_dir, "research_index") else state_dir
    index, _ = _parts(src, "research_index", r"^research_index-()(\d{2})$")
    where = {}                                   # idea id -> the index part holding its row
    for plist in index.values():
        for p in plist:
            for r in p[4]:
                where[r.get("id")] = p
    by_idea = {}
    for rid, v in results.items():
        if v["doc"].get("idea_id"):
            by_idea.setdefault(v["doc"]["idea_id"], {})[rid] = v
    dels, rep = [], {"found": 0, "archived": 0, "deleted": 0, "waiting": 0, "vault_unread": not readable}
    for iid in sorted(set(ideas) | set(by_idea)):
        rs = by_idea.get(iid, {})
        hot_latest = max(rs.items(), key=lambda kv: str(kv[1]["doc"].get("tested_at") or ""), default=None)
        idx_row = next((r for r in (where[iid][4] if iid in where else []) if r.get("id") == iid), None)
        cands = ([dict(hot_latest[1]["doc"], id=hot_latest[0])] if hot_latest else []) + \
                ([idx_row["latest"]] if idx_row and idx_row.get("latest") else [])
        if not cands:
            continue                             # never tested: still in the queue
        latest = max(cands, key=lambda d: str(d.get("tested_at") or ""))
        if latest.get("verdict") == "candidate" or iid in live or str(latest.get("tested_at") or "")[:10] >= cut:
            continue
        rep["found"] += 1
        row_id = f"{iid}|{latest.get('id')}"
        indexed = bool(idx_row and (idx_row.get("latest") or {}).get("id") == latest.get("id"))
        if row_id in saved and indexed:          # both rows are in the database: the log's own documents can go
            for coll, did, v in ([("research", iid, ideas[iid])] if iid in ideas else []) + \
                                [("research_results", rid, v) for rid, v in sorted(rs.items())]:
                if len(dels) < MAX_DELETES["research"]:
                    dels.append({"op": "delete", "collection": coll, "doc_id": did, "if_version": _ver(v, coll, did)})
            continue
        if not readable or rep["archived"] >= MAX_DELETES["research"] // 3:
            rep["waiting"] += 1
            continue
        idea = (ideas.get(iid) or {}).get("doc") or (idx_row or {}).get("idea") or {"id": iid}
        if row_id not in saved:
            cold.append({"id": row_id, "idea_id": iid, "idea": idea, "_date": str(latest.get("tested_at"))[:10],
                         "results": [dict(v["doc"], id=rid) for rid, v in sorted(rs.items())]})
        stub = {"id": iid, "idea": {k: idea.get(k) for k in IDEA_KEEP if idea.get(k) is not None},
                "latest": {k: latest.get(k) for k in LATEST_KEEP if latest.get(k) is not None}}
        if iid in where:                         # re-archived after a re-test: its row is replaced where it is
            p = where[iid]
            p[4] = [stub if r.get("id") == iid else r for r in p[4]]
            p[1]["updated_at"], p[3] = now.isoformat(timespec="seconds"), True
        else:
            _add_row(index, "", "research_index", stub, now, prefix="research_index")
            where[iid] = index[""][-1]
        rep["archived"] += 1
    rep["deleted"] = len(dels)
    return vault_batch("research", cold, now, taken), [d for d, _ in _changed(index)], _changed(index), dels, rep


def archive_scans(hk_dir, state_dir=None, now=None) -> tuple[list, list, dict]:
    """Scans older than KEEP_SCAN_DAYS, whole, into the vault (never one of the newest KEEP_MIN_SCANS, never one the
    review's own export holds); deleted once read back."""
    now = now or cal.now_pt()
    cutoff = (now.date() - dt.timedelta(days=EX.KEEP_SCAN_DAYS)).isoformat()
    old = PF.load_collection(hk_dir, "scans")
    recent = PF.load_collection(state_dir, "scans") if state_dir else {}
    seen = {**old, **recent}
    newest = {i for i, _ in sorted(seen.items(), key=lambda kv: str(kv[1]["doc"].get("started_at") or ""),
                                   reverse=True)[:KEEP_MIN_SCANS]}
    return archive_old("scans", "scans", old, "started_at", cutoff, hk_dir, None, newest | set(recent), now)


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
    # Dec 1, 2026: old scans are no longer deleted here: archive_scans writes them whole into the vault first (they
    # hold the close-drift and close-snapshot measurements), and deletes them once read back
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
    pin = ((strat.get("params") or {}).get("doc") or {}).get("params")
    used |= set((pin.get("detail_docs") or []) if isinstance(pin, dict) else [])     # Dec 5, 2026: the params' too
    day = (now.date() - dt.timedelta(days=DETAIL_KEEP_DAYS)).strftime("%Y%m%d")
    report["details_deleted"] = 0
    for did, v in sorted(strat.items()):   # earlier detail documents of the backtest report and the params (engine.bigdoc)
        m = re.match(r"^(backtest|params)_detail_(\d{8})-", did)
        if m and strat.get(m.group(1)) and did not in used and m.group(2) < day:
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
    vault = VT.current()["url"]
    reports, vault_docs, dash_docs, arch_dels = {}, [], [], []
    for name, fn in (("scans", archive_scans), ("alerts", archive_alerts), ("results", archive_results),
                     ("journal", archive_journal)):
        vd, dl, rp = fn(a.hk, a.state)
        vault_docs, arch_dels, reports[name] = vault_docs + vd, arch_dels + dl, rp
    if a.state:
        vd, dd, dv, dl, rp = archive_research(a.hk, a.state)
        vault_docs, dash_docs, arch_dels, reports["research"] = vault_docs + vd, dash_docs + dv, arch_dels + dl, rp
    from . import backup as BK                   # Dec 1, 2026: the desk's memory and money, copied whole every week
    bdocs, brep = BK.make(a.hk, a.state, cal.now_pt(), vault_saved(a.hk, "backup")[1])
    vault_docs += bdocs
    for doc in vault_docs:                       # each archive document is its own chunk: one refused save never blocks another
        p = out / "vault" / "archive" / f"{doc['id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, default=str))
        chunks.append([{"op": "set", "collection": "archive", "doc_id": doc["id"], "file_path": str(p.resolve()), "url": vault}])
    tally_line = ""
    meta_p = pathlib.Path(a.hk) / "vault" / "meta" / "vault.json"
    if vault_docs and meta_p.exists():          # the vault's own tally of what was written into it, kept in meta/vault
        raw = json.loads(meta_p.read_text())
        meta = dict(raw.get("data") if isinstance(raw.get("data"), dict) else raw.get("doc") if isinstance(raw.get("doc"), dict) else raw)
        t = dict(meta.get("tally") or {"bytes": 0, "docs": 0, "by_kind": {}})
        t["by_kind"] = dict(t.get("by_kind") or {})
        for doc in vault_docs:
            b = ST.doc_bytes(doc)
            t["bytes"], t["docs"] = int(t.get("bytes") or 0) + b, int(t.get("docs") or 0) + 1
            t["by_kind"][doc.get("kind", "?")] = int(t["by_kind"].get(doc.get("kind", "?")) or 0) + b
        t["updated"] = cal.now_pt().date().isoformat()
        meta = {k: v for k, v in meta.items() if k not in ("version",)}
        meta.update(id="vault", tally=t)
        mp = out / "vault" / "meta" / "vault.json"
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(meta, default=str))
        chunks.append([{"op": "set", "collection": "meta", "doc_id": "vault", "file_path": str(mp.resolve()), "url": vault,
                        "if_version": _ver(raw, "meta", "vault")}])
        share = max(t["bytes"] / ST.DB_MAX_BYTES, t["docs"] / ST.DB_MAX_DOCS)
        tally_line = (f"VAULT: {VT.current()['name']} holds about {t['bytes'] / 1e6:.1f} MB in {t['docs']:,} archive documents "
                      f"after today's ({share:.0%} of its size).")
        if share >= VT.VAULT_SHARE * 0.75:
            tally_line += (" Add to ISSUES: \"The vault is " + f"{share:.0%}" + " full: tell Claude in the Swing Desk chat so the "
                           "next vault is started.\"")
    for doc, ver in dash_docs:
        p = out / "docs" / "archive" / f"{doc['id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, default=str))
        w = {"op": "set", "collection": "archive", "doc_id": doc["id"], "file_path": str(p.resolve())}
        if ver is not None:
            w["if_version"] = ver
        chunks.append([w])
    chunks += [arch_dels[i:i + CHUNK] for i in range(0, len(arch_dels), CHUNK)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    kept = rep["kept_no_version"]
    words = {"scans": f"scans older than {EX.KEEP_SCAN_DAYS} days", "alerts": f"alerts older than {EX.ARCHIVE_ALERTS_DAYS} days",
             "results": f"replaced research results older than {EX.RESULTS_KEEP_DAYS} days",
             "journal": f"journal older than {EX.JOURNAL_KEEP_DAYS} days",
             "research": f"settled research ideas (last test over {EX.RESEARCH_HOT_DAYS} days ago)"}
    parts = [f"{words[k]}: {r['found']} found, {r['archived']} to archive in the vault, {r['deleted']} already in the vault to delete"
             + (f", {r['waiting']} for the next runs" if r["waiting"] else "")
             for k, r in reports.items() if r["found"]]
    unread = [k for k, r in reports.items() if r.get("vault_unread") and r["waiting"]]
    if a.state and not vault_read(a.hk):
        unread.append("weekly backup")
    print(f"HOUSEKEEPING: runs older than {RUNS_KEEP_DAYS} days: {rep['runs_deleted']} of {rep['runs_found']} to delete"
          + "".join("; " + x for x in parts)
          + (f"; weekly backup of the desk's memory and money: {brep['documents']} documents in {brep['parts']} vault "
             f"document(s){' (with the research log, first week of the month)' if brep['monthly'] else ''}" if bdocs else "")
          + (f"; kept, no version in the export: {', '.join(kept[:10])}" if kept else "")
          + (f". Writes: {out / 'writes.json'}" if chunks else ". Nothing to delete or archive.")
          + (f" Vault: {vault} (chunks marked for it go there, not to the dashboard)." if vault_docs else ""))
    if tally_line:
        print(tally_line)
    if unread:
        print(f"VAULT NOT READ: there is history to archive ({', '.join(unread)}) but {pathlib.Path(a.hk) / 'vault' / 'meta' / 'vault.json'} "
              "is missing, so nothing was archived today. Add to ISSUES: \"Housekeeping could not read the vault "
              f"({vault}); old records stay in the dashboard until it can.\"")
    if any(isinstance(w.get("if_version"), str) for c in chunks for w in c):
        print(VERSION_HOW)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
