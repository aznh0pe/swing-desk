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

Dec 3, 2026 (the owner: all the testing and performance results "properly and permanently stored ... nothing is
memory/storage capped"): two things were still overwritten every Saturday with no copy kept. The weekly backtest
report (strategy/backtest: every strategy's tested record, the adoption check, what changed) was left out because
it can be rebuilt; now every backup carries a digest of it (history/backtest-<date>: the decisions and each
strategy's headline record) and the first backup of each month the report whole. And a backup was due only by the
calendar, so a holiday week could put ten days between two backups and skip one Saturday's parameters and
evidence; now one is also due as soon as a weekly recalibration has run since the last backup, so every week's
parameters (with that week's test evidence in grading) are in the vault before the next Saturday replaces them.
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
HISTORY = "history"        # rows kept for the record only (the weekly report digests): restore saves them as files, never as writes
DIGEST_PART = 6_000        # a part of the weekly report larger than this is left to the monthly whole copy
DIGEST_SMALL = 2_500       # the same for the members of its grading and market-condition blocks
DIGEST_STATS = ("trades", "win_rate", "avg_ret", "profit_factor")


def _skip_strategy(did: str) -> bool:
    return did in SKIP_STRATEGY or did.startswith("backtest_detail")


def _b(x) -> int:
    return len(json.dumps(x, default=str, separators=(",", ":")).encode())


def report_digest(doc: dict) -> dict:
    """The weekly backtest report (merged) without its heavy tables: every small part whole (the adoption check, the
    changes, the research gate, the model's validation, the account results), each strategy's headline record
    (enabled, why, and trades / win rate / average trade / profit factor for 2008-2021, 2022-now and all), and the
    small members of the grading and market-condition blocks. "left_out" names what only the monthly copy holds."""
    out, left = {"digest_of": "strategy/backtest"}, []
    for k, v in (doc or {}).items():
        if k == "strategies" and isinstance(v, dict):
            out[k] = {n: {**{a: sv.get(a) for a in ("enabled", "path", "family") if isinstance(sv, dict) and sv.get(a) is not None},
                          **({"status_reason": str(sv["status_reason"])[:200]} if isinstance(sv, dict) and sv.get("status_reason") else {}),
                          **{a: {b: sv[a].get(b) for b in DIGEST_STATS} for a in ("train", "test_oos", "all")
                             if isinstance(sv, dict) and isinstance(sv.get(a), dict)}}
                      for n, sv in v.items()}
        elif k in ("grading", "conditions") and isinstance(v, dict):
            out[k] = {a: b for a, b in v.items() if _b(b) <= DIGEST_SMALL}
            left += [f"{k}.{a}" for a in v if a not in out[k]]
        elif _b(v) <= DIGEST_PART:
            out[k] = v
        else:
            left.append(k)
    out["left_out"] = sorted(left)
    return out


def _stamp(s):
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t.astimezone(dt.timezone.utc).date().isoformat() if t.tzinfo else t.date().isoformat()
    except Exception:
        return None


def evidence_day(state_dir) -> str | None:
    """The day (UTC) of the newest weekly recalibration, from the stamp it leaves in the parameters' grading block."""
    if not state_dir:
        return None
    try:
        from . import bigdoc as BD
        strat = PF.load_collection(state_dir, "strategy")
        doc = BD.load(strat, "params")[0] or {}
        g = (doc.get("params") or doc).get("grading") or {}
        return _stamp(g.get("evidence_at") or (g.get("growth_check") or {}).get("updated"))
    except Exception:
        return None


def due(hk_dir, today: dt.date, state_dir=None) -> bool:
    """No backup written in the last EVERY_DAYS days is in the vault read-back, or (with state_dir) a weekly
    recalibration has run since the newest one: its parameters and evidence are kept before the next one replaces
    them, whatever a holiday does to the calendar."""
    from .housekeep import vault_dirs
    cut = (today - dt.timedelta(days=EVERY_DAYS)).isoformat()
    newest = max((str(d.get("written") or "") for vd in vault_dirs(hk_dir) for d, _ in AR.of_kind(vd, "backup").values()), default="")
    if newest <= cut:
        return True
    ev = evidence_day(state_dir)
    return bool(ev and newest[:10] <= ev < today.isoformat())


def rows(state_dir, today: dt.date) -> list:
    """One row per document: {"id": "<collection>/<doc id>", "collection", "doc_id", "doc"} (the document whole)."""
    out = []

    def add(coll, did, doc):
        out.append({"id": f"{coll}/{did}", "collection": coll, "doc_id": did, "doc": doc})
    for coll in WEEKLY:
        for did, v in sorted(PF.load_collection(state_dir, coll).items()):
            add(coll, did, v["doc"])
    strat = PF.load_collection(state_dir, "strategy")
    for did, v in sorted(strat.items()):
        if not _skip_strategy(did):
            add("strategy", did, v["doc"])
    monthly = today.day <= MONTHLY_DAYS
    try:  # the weekly backtest report: its digest in every backup, the report whole once a month (see the module text)
        from . import bigdoc as BD
        full, head, _ = BD.load(strat, "backtest")
        if full:
            day = _stamp(full.get("generated")) or today.isoformat()
            add(HISTORY, f"backtest-{day}", {**report_digest(full), "report_day": day})
            if monthly:
                for did in ["backtest"] + [d for d in ((head or {}).get("detail_docs") or []) if d in strat]:
                    add("strategy", did, strat[did]["doc"])
    except Exception:  # noqa: BLE001  (a report that cannot be read never stops the backup of everything else)
        pass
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
    if not state_dir or not vault_read(hk_dir) or not due(hk_dir, today, state_dir):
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
        if r["collection"] == HISTORY:      # the record of past weeks: files to read, not documents the dashboard uses
            continue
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
