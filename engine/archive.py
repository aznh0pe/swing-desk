"""Archive documents: whole documents, compressed, so nothing is ever lost and years of records fit in a few documents.

Dec 1, 2026 (built to run for many years with no end date): the first archive format kept a compact row per alert
(long texts dropped) and stored rows as plain JSON. Rows are now the whole original documents, compressed together
with zlib and stored base64 in one field, "rows_z" (format 2). Text records compress 4-6 times in bulk, so an
archive document of at most ARCHIVE_PART bytes holds a few hundred records, and nothing is dropped.

Kinds (archive/<kind>-<month>-<NN>, or research_index-<NN>):
  alerts         alerts older than export.ARCHIVE_ALERTS_DAYS (whole documents)
  results        research results a newer result of the same idea replaced, after export.RESULTS_KEEP_DAYS
  journal        journal documents older than export.JOURNAL_KEEP_DAYS
  research       settled research ideas (latest test older than export.RESEARCH_HOT_DAYS): the idea and its results
  research_index one small row per settled idea (its rules, verdict, test date and the fields the engine reads), so
                 duplicate checks, re-tests and the research queue see every idea ever tested without the whole log
  doctext        project-doc entries rotated out of the Learning Journal and the Operations doc (engine.docs)
Readers call rows(doc); plain "rows" (format 1) is still read.
"""
from __future__ import annotations

import base64
import json
import zlib

FORMAT = 2
PART_BYTES = 150_000          # an archive document stays under this (one document may hold 256 KB)


def _dump(rows) -> bytes:
    return json.dumps(rows, separators=(",", ":"), sort_keys=True, default=str).encode()


def pack(rows: list) -> dict:
    """The stored fields for these rows."""
    raw = _dump(rows)
    return {"format": FORMAT, "count": len(rows), "raw_bytes": len(raw),
            "rows_z": base64.b64encode(zlib.compress(raw, 9)).decode()}


def rows(doc: dict | None) -> list:
    if not doc:
        return []
    if doc.get("rows_z"):
        try:
            return json.loads(zlib.decompress(base64.b64decode(doc["rows_z"])))
        except Exception:
            return []
    return list(doc.get("rows") or [])


def ids(doc: dict | None) -> set:
    return {r.get("id") for r in rows(doc) if isinstance(r, dict)}


def packed_bytes(rows_: list) -> int:
    """Bytes the stored document will take (base64 of the compressed rows plus a little for the other fields)."""
    return len(base64.b64encode(zlib.compress(_dump(rows_), 6))) + 400


def with_rows(doc: dict, rows_: list) -> dict:
    out = {k: v for k, v in doc.items() if k not in ("rows", "rows_z", "count", "raw_bytes", "format")}
    out.update(pack(rows_))
    return out


def of_kind(state_dir, kind: str) -> dict:
    """{archive doc id: (doc, version)} of one kind in an export folder."""
    from . import portfolio as PF
    out = {}
    for did, v in (PF.load_collection(state_dir, "archive") if state_dir else {}).items():
        if (v["doc"].get("kind") == kind) or did.startswith(kind + "-"):
            out[did] = (v["doc"], v.get("version"))
    return out


def all_rows(state_dir, kind: str) -> list:
    return [r for d, _ in of_kind(state_dir, kind).values() for r in rows(d)]
