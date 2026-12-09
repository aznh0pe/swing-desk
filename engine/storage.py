"""How much the dashboard database holds, what is growing, and when a limit would be reached.

The desk learns every day, so its records only grow. Three limits apply (Nov 28, 2026):
  - one reply: a few MB at most (the Nov 27 failure; handled by engine.export, which pages every export);
  - one document: 256 KB (a larger one is refused on save);
  - the whole database: 100 MB and 25,000 documents.
Nothing here may ever be discovered by a run failing. The daily review measures the export it already has, keeps
a small history (learning/storage), works out how fast each large document and the database grow, and says so in
the journal every day. It raises a warning weeks ahead (a document at 70% of its limit or due to reach it within
45 days; the database at 60% or due to fill within 120 days), so the fix is made in the chat before anything
breaks. What keeps the growth bounded: scans kept 60 days and old alerts folded into compact monthly archive
documents (engine.housekeep), lessons spread over several documents (engine.lessons), exports by date window.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import pathlib

from . import calendar as cal
from . import export as EX
from . import portfolio as PF

DOC_LIMIT = 256_000           # bytes one document may hold
DOC_SAFE = 240_000            # what the engine lets a document reach
DB_MAX_BYTES = 100_000_000
DB_MAX_DOCS = 25_000
WARN_DOC = 0.70               # a document at this share of DOC_LIMIT is reported
WARN_DOC_DAYS = 45            # ...or one due to reach DOC_SAFE within this many days
WARN_DB = 0.60
WARN_DB_DAYS = 120
WARN_CALLS = 80               # export calls one daily review makes
DESK_START = dt.date(2026, 11, 5)
HISTORY_KEEP = 120
ALERT_KEEP_DAYS = 121         # full alert documents live this long (housekeep.ARCHIVE_ALERTS_DAYS + a day)
ARCHIVE_SHARE = 0.25          # an archived alert keeps about a quarter of its size
SELF_FITTING = ("scans",)     # collections whose documents the engine already trims to fit
FITTED_DOCS = ("strategy/backtest_detail_", "strategy/params_detail_", "archive/")   # documents the engine sizes itself
#                                                       (engine.bigdoc, engine.housekeep)
# Dec 7, 2026: a document that moves its own overflow out at a set size never reaches the limit by growing, so its
# growth is not projected (the Dec 7 review said learning/lessons would reach the limit in 13 days, but at 150 KB its
# older lessons move to learning/lessons_NNN, engine/lessons.py). Dec 8: the same for strategy/params, which the daily
# review re-bases into a main document and detail documents past 200 KB (engine/bigdoc.py PARAMS_SPLIT_AT); the
# review said it was 182 KB (71%) and would reach the limit in 22 days. Such a document is reported only when it is
# CAPPED_SLACK above the size it keeps itself under, which means its own move did not run.
CAPPED_DOCS = {"learning/lessons": (150_000, "older lessons move to learning/lessons_NNN"),
               "strategy/params": (200_000, "the daily review splits it into a main document and detail documents")}
CAPPED_SLACK = 1.10


def doc_bytes(doc) -> int:
    return len(json.dumps(doc, default=str, separators=(",", ":")).encode())


def census(state_dir) -> dict:
    """Documents and bytes per exported collection, and every document's size."""
    cols, docs = {}, {}
    sd = pathlib.Path(state_dir)
    for p in sorted(d for d in sd.iterdir() if d.is_dir()) if sd.exists() else []:
        n = b = 0
        for f in p.glob("*.json"):
            try:
                doc, _ = PF._unwrap(json.loads(f.read_text()))
            except Exception:
                continue
            sz = doc_bytes(doc)
            n, b = n + 1, b + sz
            docs[f"{p.name}/{doc.get('id') or f.stem}"] = sz
        if n:
            cols[p.name] = {"docs": n, "bytes": b}
    return {"collections": cols, "docs": docs}


def _estimate(cen: dict, windows: dict, today: dt.date) -> dict:
    """The whole database from one export: collections exported whole are exact; the ones exported for a date
    window are scaled to how long their documents are kept."""
    age = max(1, (today - DESK_START).days)
    keep = {"alerts": ALERT_KEEP_DAYS, "scans": EX.KEEP_SCAN_DAYS, "journal": 10 ** 6}
    tot_b = tot_n = 0
    for name, c in cen["collections"].items():
        b, n = c["bytes"], c["docs"]
        w = windows.get(name) or {}
        if w.get("since"):
            span = max(1, (today - dt.date.fromisoformat(w["since"][:10])).days)
            if age > span:
                held = min(age, keep.get(name, age))
                scale = held / span
                extra = (ARCHIVE_SHARE * max(0, age - held) / span) if name == "alerts" else 0.0
                b, n = b * (scale + extra), n * scale
        tot_b, tot_n = tot_b + b, tot_n + n
    return {"bytes": int(tot_b), "docs": int(tot_n)}


def _rate(history: list, today: dt.date, pick) -> float | None:
    """Growth a day from the oldest snapshot of the last 30 days that is at least 5 days old."""
    best = None
    for h in history:
        try:
            d = dt.date.fromisoformat(h["d"])
        except Exception:
            continue
        v = pick(h)
        if v is None or not (5 <= (today - d).days <= 30):
            continue
        if best is None or d < best[0]:
            best = (d, v)
    return best


def report(state_dir, prev: dict | None, now=None) -> tuple[dict, str, list]:
    """(learning/storage document, the journal's line, warnings)."""
    now = now or cal.now_pt()
    today = now.date()
    cen = census(state_dir)
    windows = (EX.read_marker(state_dir).get("windows") or {})
    est = _estimate(cen, windows, today)
    big = dict(sorted(((p, b) for p, b in cen["docs"].items()
                       if p.split("/")[0] not in SELF_FITTING and not p.startswith(FITTED_DOCS)),
                      key=lambda kv: -kv[1])[:8])
    calls = sum(math.ceil(c["docs"] / EX.PAGE.get(n, EX.DEFAULT_PAGE)) for n, c in cen["collections"].items())
    history = [h for h in ((prev or {}).get("history") or []) if isinstance(h, dict) and h.get("d") != today.isoformat()]
    warnings, notes = [], []

    for path, b in big.items():
        ref = _rate(history, today, lambda h, p=path: (h.get("big") or {}).get(p))
        per_day = (b - ref[1]) / max(1, (today - ref[0]).days) if ref else None
        if path in CAPPED_DOCS:
            cap, how = CAPPED_DOCS[path]
            if b > cap * CAPPED_SLACK:
                warnings.append(f"Storage: {path} is {b / 1000:.0f} KB of the 256 KB one document may hold "
                                f"({100 * b / DOC_LIMIT:.0f}%), above the {cap / 1000:.0f} KB it keeps itself under ({how}): "
                                "that move did not run. Tell Claude in the Swing Desk chat.")
            continue
        days = (DOC_SAFE - b) / per_day if per_day and per_day > 0 else None
        if b >= WARN_DOC * DOC_LIMIT or (days is not None and days <= WARN_DOC_DAYS):
            when = f"; at its recent growth it reaches the limit in about {max(0, int(days))} days" if days is not None else ""
            warnings.append(f"Storage: {path} is {b / 1000:.0f} KB of the 256 KB one document may hold "
                            f"({100 * b / DOC_LIMIT:.0f}%){when}. Tell Claude in the Swing Desk chat so it is split before then.")
    ref = _rate(history, today, lambda h: h.get("b"))
    per_day = (est["bytes"] - ref[1]) / max(1, (today - ref[0]).days) if ref else None
    full_days = (DB_MAX_BYTES - est["bytes"]) / per_day if per_day and per_day > 0 else None
    share = max(est["bytes"] / DB_MAX_BYTES, est["docs"] / DB_MAX_DOCS)
    if share >= WARN_DB or (full_days is not None and full_days <= WARN_DB_DAYS):
        warnings.append(f"Storage: the dashboard database holds about {est['bytes'] / 1e6:.1f} MB of 100 MB and "
                        f"{est['docs']:,} of 25,000 documents"
                        + (f", full in about {int(full_days)} days at its recent growth" if full_days is not None else "")
                        + ". Tell Claude in the Swing Desk chat so older records are archived.")
    if calls > WARN_CALLS:
        warnings.append(f"Storage: the daily review's export now takes about {calls} calls. Tell Claude in the Swing Desk "
                        "chat so the research log is exported by date window.")

    top = ", ".join(f"{p} {b / 1000:.0f} KB ({100 * b / DOC_LIMIT:.0f}% of a document's limit)" for p, b in list(big.items())[:3])
    grow = (f", growing about {per_day * 30 / 1e6:.1f} MB a month" + (f" (full in about {full_days / 30:.0f} months at that rate)"
            if full_days is not None else "")) if per_day is not None and per_day > 0 else ""
    try:                                         # Dec 1, 2026: the 20-year outlook and the vault (engine/capacity.py)
        from . import capacity as CP
        outlook, more = CP.outlook_line((today - EX.DESK_START).days, est["docs"], est["bytes"], today)
        warnings += more
    except Exception as e:                       # a failed outlook is said, never a lost review
        outlook = f"20-year outlook not computed ({type(e).__name__})."
    line = (f"Storage: about {est['bytes'] / 1e6:.1f} MB of 100 MB and {est['docs']:,} of 25,000 documents{grow}. "
            f"Largest documents: {top or 'none'}. {outlook} " + ("Nothing near a limit." if not warnings else f"{len(warnings)} to act on."))
    history.append({"d": today.isoformat(), "b": est["bytes"], "n": est["docs"], "big": big})
    doc = {"id": "storage", "updated_at": now.isoformat(timespec="seconds"), "estimate": est, "export_calls": calls,
           "collections": cen["collections"], "largest": big, "warnings": warnings, "line": line,
           "limits": {"doc": DOC_LIMIT, "db_bytes": DB_MAX_BYTES, "db_docs": DB_MAX_DOCS},
           "history": history[-HISTORY_KEEP:]}
    return doc, line, warnings


def oversize(doc, label: str) -> str | None:
    """A sentence if this document cannot be saved, for engine.writes."""
    b = doc_bytes(doc)
    if b > DOC_LIMIT - 4_000:
        return f"{label} is {b / 1000:.0f} KB, over the 256 KB one document may hold: it must be split before it can be saved"
    return None
