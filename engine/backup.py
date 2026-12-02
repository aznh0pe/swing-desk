"""Weekly backups of the desk's memory and money, into the vault.

    python3 -m engine.backup restore --from <folder of vault archive documents> --out <dir> [--only learning,config]

Dec 1, 2026 (the owner: every lesson kept forever, all the learnings and data retained, no end date): the vault kept
the desk's history, but the live memory (the lessons registry, the principles, the learning record, the strategy
parameters, the settings) and the money (trades and the ledger) lived only in the dashboard's database. Losing that
one artifact would have lost them. So once a week the daily review's housekeeping writes a whole, compressed copy of
them into the vault (archive/backup-<date>-<NN>, engine.housekeep): every week the learning documents, the
settings, the parameters, the open trades and the trades and ledger entries of the last 45 days; in the first week of
each month every trade and ledger entry, the research log's ideas and the research index too. Like every vault document it is written once and never edited, so
every week's copy stays. `restore` rebuilds the documents from any set of backups (the newest copy of each wins)
as a writes file for the dashboard, or for a new one.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib

from . import archive as AR
from . import portfolio as PF

EVERY_DAYS = 6             # a backup is due when the vault read back holds none written in the last 6 days
WEEKLY = ("learning", "config")
SKIP_STRATEGY = ("backtest",)          # the backtest report is rebuilt every Saturday from the data and the params
MONTHLY_DAYS = 7           # backups made in the first 7 days of a month carry every trade and ledger entry, the
#                            research ideas and the research index; the others carry open trades and the trades and
#                            ledger entries of the last RECENT_MONEY_DAYS (so each overlaps the one before)
RECENT_MONEY_DAYS = 45


def _skip_strategy(did: str) -> bool:
    return did in SKIP_STRATEGY or did.startswith("backtest_detail")


def due(hk_dir, today: dt.date) -> bool:
    """No backup written in the last EVERY_DAYS days is in the vault read-back."""
    from .housekeep import vault_dirs
    cut = (today - dt.timedelta(days=EVERY_DAYS)).isoformat()
    for vd in vault_dirs(hk_dir):
        for d, _ in AR.of_kind(vd, "backup").values():
            if str(d.get("written") or "") > cut:
                return False
    return True


def rows(state_dir, today: dt.date) -> list:
    """One row per document: {"id": "<collection>/<doc id>", "collection", "doc_id", "doc"} (the document whole)."""
    out = []

    def add(coll, did, doc):
        out.append({"id": f"{coll}/{did}", "collection": coll, "doc_id": did, "doc": doc})
    for coll in WEEKLY:
        for did, v in sorted(PF.load_collection(state_dir, coll).items()):
            add(coll, did, v["doc"])
    for did, v in sorted(PF.load_collection(state_dir, "strategy").items()):
        if not _skip_strategy(did):
            add("strategy", did, v["doc"])
    monthly = today.day <= MONTHLY_DAYS
    cut = (today - dt.timedelta(days=RECENT_MONEY_DAYS)).isoformat()
    for did, v in sorted(PF.load_collection(state_dir, "trades").items()):
        d = v["doc"]
        last = max(str(d.get(k) or "")[:10] for k in ("opened_at", "closed_at", "entry_date", "exit_date", "updated_at"))
        if monthly or d.get("status") == "open" or last >= cut:
            add("trades", did, d)
    for did, v in sorted(PF.load_collection(state_dir, "ledger").items()):
        d = v["doc"]
        if monthly or str(d.get("date") or d.get("created_at") or "")[:10] >= cut:
            add("ledger", did, d)
    if monthly:
        for did, v in sorted(PF.load_collection(state_dir, "research").items()):
            add("research", did, v["doc"])
        for did, v in sorted(PF.load_collection(state_dir, "archive").items()):
            if v["doc"].get("kind") == "research_index" or did.startswith("research_index"):
                add("archive", did, v["doc"])
    return out


def make(hk_dir, state_dir, now, taken: set) -> tuple[list, dict]:
    """(vault documents to write, report). Nothing when one was written in the last EVERY_DAYS days."""
    from .housekeep import vault_batch, vault_read
    today = now.date()
    rep = {"due": False, "documents": 0, "parts": 0, "monthly": today.day <= MONTHLY_DAYS}
    if not state_dir or not vault_read(hk_dir) or not due(hk_dir, today):
        return [], rep
    rs = rows(state_dir, today)
    rep["due"] = True
    if not rs:
        return [], rep
    docs = vault_batch("backup", [dict(r, _date=today.isoformat()) for r in rs], now, taken)
    for d in docs:
        d["collections"] = sorted({r["collection"] for r in AR.rows(d)})
    rep.update(documents=len(rs), parts=len(docs))
    return docs, rep


def restore(src, out, only=None) -> dict:
    """Rebuild documents from backups in `src` (a folder of exported vault archive documents, searched recursively):
    the newest copy of each document wins. Writes <out>/docs/<collection>/<id>.json and <out>/writes.json (sets with
    no version: for an empty dashboard; for a live one, add each document's version first)."""
    src, out = pathlib.Path(src), pathlib.Path(out)
    best = {}
    for f in sorted(src.rglob("*.json")):
        try:
            raw = json.loads(f.read_text())
        except Exception:
            continue
        doc, _ = PF._unwrap(raw)
        if not isinstance(doc, dict) or not (doc.get("kind") == "backup" or str(doc.get("id", "")).startswith("backup-")):
            continue
        for r in AR.rows(doc):
            if not isinstance(r, dict) or (only and r.get("collection") not in only):
                continue
            key = r.get("id")
            if key not in best or str(doc.get("written") or "") >= best[key][0]:
                best[key] = (str(doc.get("written") or ""), r)
    writes = []
    for key, (written, r) in sorted(best.items()):
        p = out / "docs" / r["collection"] / f"{r['doc_id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(r["doc"], default=str))
        writes.append({"op": "set", "collection": r["collection"], "doc_id": r["doc_id"], "file_path": str(p.resolve())})
    out.mkdir(parents=True, exist_ok=True)
    chunks = [writes[i:i + 25] for i in range(0, len(writes), 25)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    return {"documents": len(writes), "as_of": max([w for w, _ in best.values()] or [None]),
            "collections": sorted({r["collection"] for _, r in best.values()})}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["restore"])
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default=None, help="comma-separated collections")
    a = ap.parse_args(argv)
    rep = restore(a.src, a.out, set(a.only.split(",")) if a.only else None)
    print(json.dumps(rep, indent=1))
    print(f"Writes: {pathlib.Path(a.out) / 'writes.json'} (check with `python3 -m engine.writes check`; a document that "
          "exists needs its version)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
