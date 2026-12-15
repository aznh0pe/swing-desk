"""The project docs the desk keeps for the owner, written by the engine so they stay small for years.

    python3 -m engine.docs daily  --state <dir> --entry <file.md> [--doc journal] --out <dir> --files <working folder>
    python3 -m engine.docs add    --state <dir> --entry <file.md> --doc journal|ops [--ops-entry <file.md>] --out <dir> --files <working folder>
    python3 -m engine.docs render --state <dir> --out <dir> --files <working folder>
    python3 -m engine.docs seed   --journal-text <file> --ops-text <file> --out <dir> --files <working folder>

Dec 1, 2026 (the owner: build for many years ahead with no end date): the daily review read the whole Learning
Journal (210 KB after four weeks, about 8 KB a day) and wrote it back whole every day, and the Operations doc grew
the same way. Within weeks a run could no longer rewrite them, and the project's knowledge store (2 million) would
have filled in about 15 months. Now:
  - the entries live in the dashboard database (docs/journal, docs/ops, compressed); a run only writes today's
    entry to a file and runs this module, which saves the database writes and renders each project doc into a file
    the run saves with project_write and local_path, so no run reads a doc or writes it out by hand;
  - a project doc shows the latest entries only (JOURNAL_DAYS, OPS_DAYS); the Operations doc starts with the runbook
    (engine/runbook.py), which describes how the desk works today;
  - an entry leaving the doc gets one line in that year's digest (archive/digest-<doc>-YYYY, rendered as the project
    doc "Swing Desk - <name> digest YYYY"; the project keeps the last DIGEST_YEARS of them, the database all), and
    is kept whole, compressed, in the vault (archive/doctext-<doc>-<date>-<key>, engine.vault), readable from the
    Swing Desk chat. Two steps, as housekeeping does: an entry is written to the vault first and leaves docs/<doc>
    only on a later run that finds it saved there (--vault: the vault documents the review read back). Nothing is
    lost and nothing grows without a bound.
Entries are markdown that starts with a "## <title>" line; the title carries the date (2026-12-01 or Dec 1, 2026).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re

from . import archive as AR
from . import calendar as cal
from . import portfolio as PF

JOURNAL_DAYS = 10            # days of entries the Learning Journal doc shows in full
OPS_DAYS = 30                # days of recent changes the Operations doc shows below the runbook
MOVE_BYTES = 120_000         # entries out of the doc are archived once this much has gathered ...
MOVE_DAYS = 45               # ... or once the oldest has been out of the doc this long
RESEND_DAYS = 5              # an entry sent to the vault and not seen saved after this long is sent again
DIGEST_YEARS = 5             # yearly digest docs kept in the project (all stay in the dashboard database)
DOCS = {
    "journal": {"days": JOURNAL_DAYS, "path": "claude/Swing Desk - Learning Journal.md", "file": "sd-journal.md",
                "name": "Learning Journal",
                "head": ("# Swing Desk - Learning Journal\n\nNewest entries first: the last {days} days in full. Each older "
                         "entry has one line in \"Swing Desk - Learning Journal digest <year>\" and is kept whole in the "
                         "Swing Desk Vault (archive/doctext-journal-*), which the Swing Desk chat can read. Written by "
                         "the daily learning review, the weekly recalibration and the Swing Desk chat through the engine "
                         "(engine/docs.py); never edited by hand.\n")},
    "ops": {"days": OPS_DAYS, "path": "claude/Swing Desk - Operations & Reliability.md", "file": "sd-ops.md",
            "name": "Operations digest",
            "head": "# Swing Desk - Operations & Reliability\n\n"},
}
REVIEW_LOG_DAYS = 45         # days kept day by day in learning/review_log (which reviews reached their last step); older days are counted into their year
REVIEW_TITLE = "daily learning review"
_DATE = re.compile(r"(20\d\d)-(\d\d)-(\d\d)")
_MDY = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}),? (20\d\d)")
_MON = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def entry_date(title: str) -> str | None:
    m = _DATE.search(title)
    if m:
        return m.group(0)
    m = _MDY.search(title)
    if m:
        return f"{m.group(3)}-{_MON[m.group(1)]:02d}-{int(m.group(2)):02d}"
    return None


def split_entries(text: str) -> tuple[str, list[dict]]:
    """(the text before the first "## " heading, the entries in document order)."""
    parts = re.split(r"(?m)^(?=## )", text)
    head, out = "", []
    for p in parts:
        if not p.startswith("## "):
            head += p
            continue
        title = p.splitlines()[0][3:].strip()
        out.append({"title": title, "date": entry_date(title), "text": p.rstrip() + "\n"})
    return head, out


def _key(e: dict) -> str:
    return hashlib.sha1((e.get("title", "") + "\n" + e.get("text", "")).encode()).hexdigest()[:12]


def digest_line(e: dict) -> str:
    """One line for the year's digest: the date, the title and, for a daily review, its headline numbers."""
    t = e.get("text", "")
    title = re.sub(r"^20\d\d-\d\d-\d\d\s*[·:-]?\s*", "", e.get("title", "")).strip()
    bits = []
    m = re.search(r"shadow (\d+/\d+) \(([\d.]+%)", t)
    if m:
        bits.append(f"shadow {m.group(1)} ({m.group(2)})")
    m = re.search(r"live (\d+/\d+) \(([\d.]+%)", t)
    if m:
        bits.append(f"live {m.group(1)} ({m.group(2)})")
    m = re.search(r"\*\*(calm bull market|pullback in a bull market|quiet bear market|bear-market selloff)\*\*", t)
    if m:
        bits.append(m.group(1))
    m = re.search(r"Research \((\d+)", t)
    if m:
        bits.append(f"{m.group(1)} research tests")
    m = re.search(r"\*\*(no candidate passed|one promoted[^*]*|two promoted[^*]*)\*\*", t)
    if m:
        bits.append(m.group(1))
    m = re.search(r"registry now (\d+)", t)
    if m:
        bits.append(f"lessons {m.group(1)}")
    return f"- {e.get('date') or '?'} · {title}" + (f": {'; '.join(bits)}" if bits else "")


def _load(state_dir) -> tuple[dict, dict]:
    """({doc: {"entries": [...], "version"}}, {doc-year: (digest doc, version)}) from an export folder."""
    docs = {}
    for did, v in (PF.load_collection(state_dir, "docs") if state_dir else {}).items():
        d = v["doc"]
        docs[did] = {"entries": AR.rows(d), "version": v.get("version"), "doc": d}
    digests = {}
    for did, v in (PF.load_collection(state_dir, "archive") if state_dir else {}).items():
        if did.startswith("digest-"):
            digests[did] = (v["doc"], v.get("version"))
    return docs, digests


def vault_saved(vault_dir) -> set:
    """Keys of the entries found in the doctext documents read back from the vault (<hk>/vault, and last year's
    vault in <hk>/vault_<n> in early January)."""
    if not vault_dir:
        return set()
    vd = pathlib.Path(vault_dir)
    out = set()
    for d in [vd] + sorted(vd.parent.glob(vd.name + "_*")):
        if d.is_dir():
            out |= {r.get("id") for doc, _ in AR.of_kind(d, "doctext").values() for r in AR.rows(doc) if isinstance(r, dict)}
    return out


# ----------------------------------------------------------------------------- did the review reach its last step?
# Dec 3, 2026: the backup check called a daily review "ran" as soon as its journal document existed, and that is
# written at step 5 of 8. A review that stopped after it lost the day's research, promotion check, lessons,
# weak-spot work, housekeeping and project docs, and nothing noticed. This step is the review's last one, so it
# marks the day finished in learning/review_log; the backup check re-runs a review that has a journal and no mark,
# and the next day's review reports a missing mark as a run problem (calibrate.run_learning).
def review_mark(state_dir, entries: list, today: dt.date, now=None):
    """(learning/review_log with today marked finished, its version, whether it exists), or None when no entry
    is a daily review's."""
    text = "\n".join(e for e in entries if REVIEW_TITLE in e.split("\n", 1)[0].lower())
    if not text:
        return None
    cur = (PF.load_collection(state_dir, "learning") if state_dir else {}).get("review_log") or {}
    doc = dict(cur.get("doc") or {"id": "review_log", "since": today.isoformat()})
    low = text.lower()
    m = re.search(r"research\s*\((\d+)", low)
    days = dict(doc.get("days") or {})
    stamp = now or cal.now_pt()
    days[today.isoformat()] = {"finished_at": stamp.isoformat(timespec="seconds"),
                               "research": "research" in low, "research_tests": int(m.group(1)) if m else None,
                               "weak_spots": "weak spot" in low, "lessons": "lesson" in low, "promotion": "promot" in low}
    if stamp.date() != today:                    # a catch-up: the review of that session was run on a later day
        days[today.isoformat()]["caught_up_on"] = stamp.date().isoformat()
    # Dec 14, 2026 (the owner: no extra task for this): a session whose review never ran is covered by the next
    # review that does, because every review works on the whole record (trades, grades, weak spots, promotion
    # check); only that day's research tests are lost. The review that covers it says so once (unfinished_review)
    # and marks it here, so no later review reports it again.
    since = str(doc.get("since") or today.isoformat())
    d = cal.prev_trading_day(today)
    for _ in range(10):
        k = d.isoformat()
        if k < since or k in days:
            break
        days[k] = {"covered_by": today.isoformat(), "finished_at": stamp.isoformat(timespec="seconds"), "missed": True}
        d = cal.prev_trading_day(d)
    # Dec 3, 2026 (the owner: nothing memory or storage capped): a day that leaves the 45-day window is counted into
    # its year (how many reviews finished, how many research tests, and the dates of any that finished without one of
    # their parts), so the document keeps the whole history in a line a year; the day-by-day rows of every week are in
    # the vault's weekly backups (engine/backup.py).
    keep = sorted(days)[-REVIEW_LOG_DAYS:]
    years = {k: dict(v) for k, v in (doc.get("years") or {}).items()}
    for k in sorted(days):
        if k in keep:
            continue
        y = years.setdefault(k[:4], {"finished": 0, "research_tests": 0, "first": k, "last": k, "incomplete": []})
        y["finished"] = int(y.get("finished") or 0) + 1
        y["research_tests"] = int(y.get("research_tests") or 0) + int(days[k].get("research_tests") or 0)
        y["first"], y["last"] = min(y.get("first") or k, k), max(y.get("last") or k, k)
        if not all(days[k].get(x) for x in ("research", "weak_spots", "lessons", "promotion")):
            y["incomplete"] = sorted(set(y.get("incomplete") or []) | {k})
    doc.update(id="review_log", days={k: days[k] for k in keep})
    if years:
        doc["years"] = years
    doc.setdefault("since", today.isoformat())
    return doc, cur.get("version"), bool(cur)


def unfinished_review(log: dict | None, sessions: list, today: str) -> str | None:
    """A sentence when the daily review of the session before `today` has no finished mark, or finished without
    one of its parts. `sessions`: finished sessions, oldest first (ISO dates). None before the log exists."""
    if not log or not log.get("since"):
        return None
    prev = [s for s in sessions if s < today]
    if not prev or prev[-1] < str(log["since"]):
        return None
    last = prev[-1]
    days = log.get("days") or {}
    d = days.get(last)
    if d is None:
        # Dec 14, 2026: Friday Dec 11's review was run as a catch-up on Saturday and marked under Saturday's date, so
        # Monday's review still reported Friday as never reviewed. A review finished on a later day, before the next
        # session's own, covers the session (it runs on that session's closing data).
        later = [k for k in sorted(days) if last < k < today]
        d = days[later[-1]] if later else None
    if d is None:
        return (f"Review check: the daily review of {last} did not run or did not reach its last step, and its backup "
                "check did not finish it either. Today's review covers it: the trades, grades, weak spots and the "
                "promotion check are worked out from the whole record, so nothing from that day is lost except its "
                "research tests. Nothing for you to do.")
    if d.get("covered_by"):                      # reported once by the review that covered it
        return None
    gaps = [name for key, name in (("research", "the research results"), ("weak_spots", "the weak spots"),
                                   ("lessons", "the lessons"), ("promotion", "the promotion check")) if not d.get(key)]
    if gaps:
        return (f"Review check: the daily review of {last} finished, but its journal entry has no word of "
                f"{', '.join(gaps)}. Tell Claude in the Swing Desk chat.")
    return None


def _ver(version, coll, did):
    return int(version) if isinstance(version, (int, float)) or str(version or "").isdigit() else f"VERSION_OF_{coll}/{did}"


def update(state_dir, new: dict | None = None, today: dt.date | None = None, runbook: str | None = None,
           vault_dir=None) -> dict:
    """Add entries ({doc: [entry text, ...]}), then decide what each doc shows, what goes to the digest and what is
    archived. Returns {"docs": {doc: (stored doc, version or None, changed)}, "digests": {...}, "archives": [...],
    "render": {doc: markdown}, "digest_md": {doc-year: markdown}}."""
    today = today or cal.now_pt().date()
    state, digests = _load(state_dir)
    saved = vault_saved(vault_dir)
    out = {"docs": {}, "digests": {}, "archives": [], "render": {}, "digest_md": {}, "left": 0}
    for name, cfg in DOCS.items():
        cur = state.get(name) or {"entries": [], "version": None, "doc": {"id": name}, "new": True}
        entries, changed = [dict(e) for e in cur["entries"]], False
        have = {e.get("key") for e in entries}
        for text in (new or {}).get(name, []):
            _, es = split_entries(text)
            for e in es:
                e["date"] = e["date"] or today.isoformat()
                e["key"], e["added"] = _key(e), today.isoformat()
                if e["key"] not in have:
                    entries.append(e)
                    have.add(e["key"])
                    changed = True
        cut = (today - dt.timedelta(days=cfg["days"])).isoformat()
        shown = sorted([e for e in entries if (e.get("date") or "") >= cut], key=lambda e: (e.get("date") or "", e.get("added") or ""),
                       reverse=True)
        out_of_doc = [e for e in entries if (e.get("date") or "") < cut]
        # one digest line per entry leaving the doc, in that entry's year
        for e in out_of_doc:
            if e.get("digested"):
                continue
            year = (e.get("date") or today.isoformat())[:4]
            did = f"digest-{name}-{year}"
            if did not in out["digests"]:
                d, v = digests.get(did, ({"id": did, "kind": "digest", "doc": name, "year": year, "lines": []}, None))
                out["digests"][did] = [dict(d, lines=list(d.get("lines") or [])), v, False, did in digests]
            dd = out["digests"][did]
            dd[0]["lines"].append(digest_line(e))
            dd[0]["lines"].sort()
            dd[2], e["digested"], changed = True, today.isoformat(), True
        # entries sent to the vault and seen saved there leave the database doc
        gone = [e for e in entries if e.get("archived_to") and e.get("key") in saved]
        if gone:
            entries = [e for e in entries if not (e.get("archived_to") and e.get("key") in saved)]
            out_of_doc = [e for e in out_of_doc if e in entries]
            out["left"] += len(gone)
            changed = True
        # out-of-doc entries go to the vault in batches; a batch not seen saved within RESEND_DAYS is sent again
        pending = [e for e in out_of_doc if not e.get("archived_to")]
        resend = (today - dt.timedelta(days=RESEND_DAYS)).isoformat()
        stale = [e for e in out_of_doc if e.get("archived_to") and (e.get("archived_on") or "") <= resend]
        due = sum(len(e.get("text", "")) for e in pending)
        oldest = min([e.get("date") or "" for e in pending] or [""])
        batch = list(stale)
        if pending and (due >= MOVE_BYTES or oldest < (today - dt.timedelta(days=cfg["days"] + MOVE_DAYS)).isoformat()
                        or AR.packed_bytes(entries) > AR.PART_BYTES):
            batch += pending
        part = []

        def close(part):
            keys = [e["key"] for e in part]
            aid = f"doctext-{name}-{today.isoformat()}-{hashlib.sha1('|'.join(keys).encode()).hexdigest()[:6]}"
            out["archives"].append(AR.with_rows({"id": aid, "kind": "doctext", "doc": name, "written": today.isoformat(),
                                                 "first": min(e.get("date") or "" for e in part),
                                                 "last": max(e.get("date") or "" for e in part)},
                                                [dict({k: v for k, v in e.items() if k not in ("archived_to", "archived_on")},
                                                      id=e["key"]) for e in part]))
            for e in part:
                e["archived_to"], e["archived_on"] = aid, today.isoformat()
        for e in sorted(batch, key=lambda e: e.get("date") or ""):
            if part and AR.packed_bytes(part + [e]) > AR.PART_BYTES:
                close(part)
                part = []
            part.append(e)
        if part:
            close(part)
            changed = True
        if name == "ops":                        # a new runbook re-renders the doc even on a day with no new entry
            from .runbook import RUNBOOK
            rb = hashlib.sha1((runbook or RUNBOOK).encode()).hexdigest()[:12]
            if not cur.get("new") and cur["doc"].get("runbook") != rb:   # never creates an unseeded doc
                changed = True
            cur["doc"] = dict(cur["doc"], runbook=rb)
        stored = AR.with_rows({**cur["doc"], "id": name, "updated_at": today.isoformat()}, entries)
        out["docs"][name] = (stored, cur["version"], changed, not cur.get("new"))
        body = "\n".join(e["text"].rstrip() + "\n" for e in shown)
        if name == "journal":
            md = cfg["head"].format(days=cfg["days"]) + "\n" + body
        else:
            from .runbook import RUNBOOK
            md = (cfg["head"] + (runbook or RUNBOOK).strip() + "\n\n# Recent changes\n\nThe last "
                  f"{cfg['days']} days of fixes and changes, newest first. Older ones: one line each in \"Swing Desk - "
                  "Operations digest <year>\", whole in the Swing Desk Vault (archive/doctext-ops-*).\n\n" + body)
        out["render"][name] = md
    out["retire"] = []
    if today.month == 1:                         # January: the digest that has passed DIGEST_YEARS leaves the project
        y = today.year - DIGEST_YEARS - 1
        if y >= 2026:
            out["retire"] = [f"claude/Swing Desk - {t} digest {y}.md" for t in ("Learning Journal", "Operations")]
    for did, (d, v, ch, ex) in out["digests"].items():
        name, year = d["doc"], d["year"]
        title = "Learning Journal" if name == "journal" else "Operations"
        out["digest_md"][did] = (f"# Swing Desk - {title} digest {year}\n\nOne line per entry that has left the "
                                 f"{title} doc, oldest first. The whole entries are in the dashboard database "
                                 f"(archive/doctext-{name}-*).\n\n" + "\n".join(d["lines"]) + "\n")
    return out


def write_out(res: dict, out_dir, files_dir, render_all=False) -> list[str]:
    """Write the database writes (writes.json) and the project doc files; return the lines to print."""
    out, files = pathlib.Path(out_dir), pathlib.Path(files_dir)
    out.mkdir(parents=True, exist_ok=True)
    files.mkdir(parents=True, exist_ok=True)
    chunks, lines = [], []

    def put(coll, doc, version, exists, url=None):
        p = out / ("vault" if url else "docs") / coll / f"{doc['id']}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, default=str))
        w = {"op": "set", "collection": coll, "doc_id": doc["id"], "file_path": str(p.resolve())}
        if url:
            w["url"] = url
        if exists:                               # a document that exists is written pinned to its version
            w["if_version"] = _ver(version, coll, doc["id"])
        chunks.append([w])

    from . import vault as VT
    for a in res["archives"]:                    # whole entries leaving the docs: written once into the vault
        put("archive", a, None, False, VT.current(a.get("written"))["url"])
    for did, (d, v, ch, ex) in res["digests"].items():
        if ch:
            put("archive", d, v, ex)
            f = files / f"sd-{did}.md"
            f.write_text(res["digest_md"][did])
            name, year = d["doc"], d["year"]
            path = f"claude/Swing Desk - {'Learning Journal' if name == 'journal' else 'Operations'} digest {year}.md"
            lines.append(f"SAVE PROJECT DOC: project_write path \"{path}\" with local_path \"{f.resolve()}\"")
    for name, (d, v, ch, ex) in res["docs"].items():
        if ch:
            put("docs", d, v, ex)
        if not ex and not render_all:            # docs/<name> was not in the export: never replace the project doc
            if ch:                               # with today's entries alone (Dec 1, 2026: seeded once, from the chat)
                lines.append(f"NOT SEEDED: docs/{name} was not in the export, so the project doc \"{DOCS[name]['path']}\" "
                             "was left as it is (today's entry is kept in the database). Add to ISSUES: \"The "
                             f"{DOCS[name]['name']} doc is not seeded; tell Claude in the Swing Desk chat.\"")
            continue
        if ch or render_all:
            f = files / DOCS[name]["file"]
            f.write_text(res["render"][name])
            lines.append(f"SAVE PROJECT DOC: project_write path \"{DOCS[name]['path']}\" with local_path \"{f.resolve()}\"")
    if res.get("review_log"):                    # the daily review's last write: today is marked finished
        d, v, ex = res["review_log"]
        put("learning", d, v, ex)
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    if chunks:
        lines.insert(0, f"DATABASE WRITES: run `python3 -m engine.writes show {out / 'writes.json'}` and pass each chunk to "
                        "ArtifactData \"batch\" exactly as printed, on the url its line names (the vault) or else the dashboard "
                        "(where an if_version reads \"VERSION_OF_<collection>/<id>\", ArtifactData \"get\" that document first "
                        "and put its version there). Save these before the project docs.")
    for path in res.get("retire") or []:
        lines.append(f"REMOVE PROJECT DOC: project_delete path \"{path}\" if the project has it (its lines stay in the "
                     "dashboard database, archive/digest-*; nothing else is needed if it is already gone)")
    if any(l.startswith("SAVE PROJECT DOC") for l in lines):   # Dec 1, 2026: seen on the first run that saved without reading
        lines.append("A first refusal of a SAVE that says the doc's current text was not read in this session is expected "
                     "(these docs are never read, only replaced): send the same project_write once more; it is accepted, "
                     "and it is not a run problem. Any other refusal, or a second one, is.")
    lines.append("Then delete the files above from the working folder. Never project_read these docs to edit them: "
                 "everything they show comes from the database.")
    return lines


def seed(journal_text: str, ops_text: str, today: dt.date | None = None) -> dict:
    """First run: every entry of the two docs as they were on Dec 1, 2026 goes into the database. The Operations
    doc's sections become dated entries (its undated sections are kept whole as one entry of that day, since the
    runbook replaces them)."""
    today = today or cal.now_pt().date()
    _, j = split_entries(journal_text)
    head, o = split_entries(ops_text)
    undated = [e for e in o if not e["date"]]
    dated = [e for e in o if e["date"]]
    if undated or head.strip():                  # kept whole, out of the doc from the start (the runbook replaces them)
        before = (today - dt.timedelta(days=OPS_DAYS + 1)).isoformat()
        title = f"{before} · Before the runbook: the Operations doc's undated sections as they were on {today.isoformat()}"
        inner = re.sub(r"(?m)^(#{1,2}) ", lambda m: "#" * (len(m.group(1)) + 2) + " ", head + "".join(e["text"] for e in undated))
        dated.append({"title": title, "date": before, "text": f"## {title}\n\n" + inner})   # its headings one level down
    return {"journal": ["".join(e["text"] for e in j)], "ops": ["".join(e["text"] if e["text"].startswith("## ") else
                                                                       "## " + e["title"] + "\n" + e["text"] for e in dated)]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["daily", "add", "render", "seed"])
    ap.add_argument("--state", default=None)
    ap.add_argument("--entry", action="append", default=[])
    ap.add_argument("--ops-entry", action="append", default=[], help="entries for the Operations doc in the same run")
    ap.add_argument("--doc", default="journal", choices=sorted(DOCS))
    ap.add_argument("--journal-text", default=None)
    ap.add_argument("--ops-text", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--files", required=True, help="the session's working folder: project_write takes local files from there only")
    ap.add_argument("--today", default=None)
    ap.add_argument("--vault", default=None, help="the vault documents read back (housekeeping's <hk>/vault)")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else None
    if a.cmd == "seed":
        new = seed(pathlib.Path(a.journal_text).read_text(), pathlib.Path(a.ops_text).read_text(), today)
        res = update(a.state, new, today, vault_dir=a.vault)
        lines = write_out(res, a.out, a.files, render_all=True)
    else:
        new = {a.doc: [pathlib.Path(f).read_text() for f in a.entry]} if a.entry else {}
        if a.ops_entry:                          # both docs from one export, so neither write is pinned to a stale version
            new.setdefault("ops", []).extend(pathlib.Path(f).read_text() for f in a.ops_entry)
        res = update(a.state, new, today, vault_dir=a.vault)
        if a.cmd == "daily":
            # the mark goes on the session the review covers: today after the close, else the last finished session
            # (a catch-up on a Saturday or the next morning marks the session it made up for; Dec 14, 2026)
            res["review_log"] = review_mark(a.state, new.get("journal") or [], today or cal.last_completed_session())
        lines = write_out(res, a.out, a.files, render_all=(a.cmd == "render"))
    n = {k: len(AR.rows(d)) for k, (d, v, ch, ex) in res["docs"].items()}
    print(f"DOCS: journal {n.get('journal', 0)} entries kept in the database ({DOCS['journal']['days']} days shown), "
          f"operations {n.get('ops', 0)} ({DOCS['ops']['days']} days shown); {len(res['archives'])} archive document(s) "
          f"for the vault, {res['left']} entries seen saved there left the database; "
          f"digest lines added: {sum(1 for d in res['digests'].values() if d[2])} digest doc(s) changed.")
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
