"""The desk's permanent lessons: what testing and live trading have taught it, one dated line each.

    python -m engine.lessons list --state S
    python -m engine.lessons add  --state S --out O --topic T --lesson "..." [--evidence "..."] [--by "daily review"]
    python -m engine.lessons principles      --state S
    python -m engine.lessons save-principles --state S --file principles.json --out O

The research log remembers every idea and its verdict; this registry remembers the conclusions that outlive any
one idea (a ceiling that was measured, a rule that was tried and did not help, a trap that cost a week), so the
next design starts from them instead of rediscovering them. It lives in the dashboard database as learning/lessons
and is never trimmed. `add` writes O/docs/learning/lessons.json (the whole document with the new line) and
O/writes.json for ArtifactData; a lesson that says the same thing as one already on file is not added twice.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re

from . import calendar as cal
from .portfolio import load_collection

PRINCIPLES_MAX_BYTES = 50_000   # learning/principles: the desk's standing conclusions, never more than this
PRINCIPLES_MAX = 80
# Dec 1, 2026 (the owner: keep learning for years, no end date): the registry grows by a few lessons a day and a run
# reads the newest 60, so a lesson learned a year ago would drop out of view while still true. Every week the
# recalibration distils the lessons added since into learning/principles: at most 80 standing conclusions, merged and
# rewritten as the evidence grows, each naming where it comes from. Every run reads the principles and the newest
# lessons; the full registry stays on file (learning/lessons, then the lessons collection) and on the dashboard.

TOPICS = ("strategy design", "grading", "portfolio", "universe", "market conditions", "execution", "operations", "research method")


ROLL_AT = 150_000     # bytes: when learning/lessons passes this, its older lessons move to an archive document
HEAD_KEEP = 60_000    # bytes of the newest lessons that stay in learning/lessons after that
SHARD = re.compile(r"^lessons_(\d{3}|\d{8}-\d{4})$")
SHARD_COLLECTION = "lessons"   # Dec 1, 2026: older lessons go to their own collection, so the daily review's export
#                                of "learning" stays the same size for years (it reads the newest 60 lessons) while
#                                every lesson is still kept and shown on the dashboard


def load(state_dir) -> dict:
    """Every lesson on file, oldest first: the archive documents (learning/lessons_001, _002, ...) and then
    learning/lessons. One document holds 256 KB at most and the registry is never trimmed, so it is spread over
    several documents as it grows (Nov 28, 2026: it was 115 KB after three weeks)."""
    col = load_collection(state_dir, "learning") if state_dir else {}
    doc = dict((col.get("lessons") or {}).get("doc") or {})
    head = list(doc.get("items") or [])
    more = {**{k: v for k, v in col.items() if SHARD.match(k)},
            **({k: v for k, v in load_collection(state_dir, SHARD_COLLECTION).items() if SHARD.match(k)} if state_dir else {})}
    shards = sorted(more)
    doc["items"] = [it for k in shards for it in (more[k]["doc"].get("items") or [])] + head
    doc["_head"], doc["_shards"] = len(head), shards
    return doc


def documents(new: dict, old: dict, now=None) -> tuple[dict, dict | None]:
    """(learning/lessons to save, a new archive document or None) after `add` appended one lesson to `old`."""
    from . import storage as ST
    now = now or cal.now_pt()
    shards = list(old.get("_shards") or [])
    n_head = int(old.get("_head", len(old.get("items") or []))) + (len(new["items"]) - len(old.get("items") or []))
    head = {k: v for k, v in new.items() if not k.startswith("_")}
    head["items"] = new["items"][len(new["items"]) - n_head:] if n_head else []
    archive = None
    if ST.doc_bytes(head) > ROLL_AT:
        keep = []
        for it in reversed(head["items"]):
            if keep and ST.doc_bytes(keep) + ST.doc_bytes(it) > HEAD_KEEP:
                break
            keep.insert(0, it)
        moved = head["items"][:len(head["items"]) - len(keep)]
        aid = f"lessons_{now.strftime('%Y%m%d-%H%M')}"
        archive = {"id": aid, "items": moved, "archived_at": now.isoformat(timespec="seconds"),
                   "about": "Older lessons of the desk's permanent registry (continued in learning/lessons). Never trimmed.",
                   "collection": SHARD_COLLECTION}
        head["items"], shards = keep, shards + [aid]
    head["archives"], head["count"] = shards, len(new["items"])
    return head, archive


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def _same(a: str, b: str) -> bool:
    wa, wb = set(_norm(a).split()), set(_norm(b).split())
    return bool(wa and wb) and len(wa & wb) / max(1, min(len(wa), len(wb))) >= 0.85


_NUM = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*%?")


def unbacked_numbers(lesson: str, evidence: str) -> list:
    """Numbers in a lesson that its evidence does not state. Dec 10, 2026: a lesson was saved saying names 5.7%+
    under their 50-day when the test had used 8%+; the registry is the desk's memory, so a lesson's numbers must
    match the result it cites before it is saved."""
    # Dec 14, 2026: a lesson was refused because its evidence wrote a gain as +0.14% and the lesson as 0.14%; the
    # sign is how a number is written, not the number, so it is dropped on both sides.
    ev = {n.rstrip("%").replace(",", "").lstrip("+-") for n in _NUM.findall(evidence or "")}
    out = []
    for n in _NUM.findall(lesson or ""):
        k = n.rstrip("%").replace(",", "").lstrip("+-")
        if ("%" in n or "." in k) and k not in ev and n not in out:
            out.append(n)
    return out


def fix(doc: dict, match: str, lesson: str, evidence: str = "", now=None) -> tuple[dict, dict | None]:
    """(document, the corrected item or None). Corrects the newest lesson that reads like `match`, keeping the
    wrong text under "was" so the record shows what changed."""
    now = now or cal.now_pt()
    lesson = " ".join(str(lesson).split())
    items = list(doc.get("items", []))
    for i in range(len(items) - 1, -1, -1):
        old = items[i]
        if _norm(match) in _norm(old.get("lesson", "")) or _same(match, old.get("lesson", "")):
            new = dict(old, lesson=lesson, corrected_at=now.isoformat(timespec="seconds"),
                       was=(old.get("was") or []) + [old.get("lesson", "")])
            if evidence:
                new["evidence"] = " ".join(str(evidence).split())
            items[i] = new
            return dict(doc, items=items, updated_at=now.isoformat(timespec="seconds")), new
    return doc, None


def add(doc: dict, topic: str, lesson: str, evidence: str = "", by: str = "daily review", now=None) -> tuple[dict, bool]:
    """(document, added). Refuses an empty lesson and one already on file."""
    now = now or cal.now_pt()
    lesson = " ".join(str(lesson).split())
    if len(lesson) < 20 or any(_same(lesson, it.get("lesson", "")) for it in doc.get("items", [])):
        return doc, False
    out = dict(doc)
    out["items"] = list(doc.get("items", [])) + [{"date": now.date().isoformat(), "topic": topic if topic in TOPICS else "strategy design",
                                                  "lesson": lesson, "evidence": " ".join(str(evidence or "").split()), "by": by}]
    out.update(id="lessons", updated_at=now.isoformat(timespec="seconds"),
               about=("What the desk has learned for good: measured ceilings, rules that were tried and did not help, traps. "
                      "Read before designing or changing anything; added to by the daily review, the weekly recalibration and the chat."))
    return out, True


def brief(doc: dict, limit: int = 60) -> list:
    """The lessons as short lines, newest first, for `research next` and the prompts."""
    items = sorted(doc.get("items", []), key=lambda it: str(it.get("date", "")), reverse=True)[:limit]
    return [f"[{it.get('date')}] {it.get('topic')}: {it.get('lesson')}" for it in items]


def load_principles(state_dir) -> dict:
    col = load_collection(state_dir, "learning") if state_dir else {}
    return dict((col.get("principles") or {}).get("doc") or {})


def principle_lines(doc: dict) -> list:
    return [f"{it.get('topic')}: {it.get('principle')}" for it in doc.get("items") or []]


def check_principles(items) -> list:
    """What is wrong with a new set of principles (empty when it can be saved)."""
    from . import storage as ST
    bad = []
    if not isinstance(items, list) or not items:
        return ["principles must be a non-empty list of {topic, principle, evidence}"]
    if len(items) > PRINCIPLES_MAX:
        bad.append(f"{len(items)} principles: at most {PRINCIPLES_MAX}; merge the ones that say related things")
    for i, it in enumerate(items):
        if not isinstance(it, dict) or not isinstance(it.get("principle"), str):
            bad.append(f"item {i}: needs a text field \"principle\"")
            continue
        n = len(" ".join(it["principle"].split()))
        if n < 20 or n > 600:
            bad.append(f"item {i}: a principle is one to three plain sentences (20-600 characters), this one is {n}")
        if it.get("topic") not in TOPICS:
            bad.append(f"item {i}: topic must be one of {', '.join(TOPICS)}")
    if ST.doc_bytes({"items": items}) > PRINCIPLES_MAX_BYTES:
        bad.append(f"{ST.doc_bytes({'items': items}):,} bytes: at most {PRINCIPLES_MAX_BYTES:,}; shorten or merge")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "add", "fix", "principles", "save-principles"])
    ap.add_argument("--match", default="", help="fix: words from the lesson to correct")
    ap.add_argument("--numbers-checked", action="store_true",
                    help="add/fix: every number in the lesson was checked against the result it comes from")
    ap.add_argument("--file", default=None)
    ap.add_argument("--state", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--topic", default="strategy design", help=" | ".join(TOPICS))
    ap.add_argument("--lesson", default="")
    ap.add_argument("--evidence", default="")
    ap.add_argument("--by", default="daily review")
    a = ap.parse_args()
    doc = load(a.state)
    if a.cmd == "list":
        print(json.dumps({"count": len(doc["items"]), "lessons": brief(doc, 500)}, indent=1))
        return
    if a.cmd == "principles":
        pr = load_principles(a.state)
        through = str(pr.get("through") or "")
        new = [it for it in doc["items"] if str(it.get("date") or "") >= through]   # the day itself again: a lesson added after the save
        head_from = min([str(it.get("date") or "") for it in doc["items"][len(doc["items"]) - doc.get("_head", 0):]] or [""])
        print(json.dumps({"principles": pr.get("items") or [], "through": through or None, "count": len(pr.get("items") or []),
                          "new_lessons": [{"date": it.get("date"), "topic": it.get("topic"), "lesson": it.get("lesson"),
                                           "evidence": it.get("evidence")} for it in new],
                          "complete": not through or head_from <= through or bool(doc.get("_shards")),
                          "how": (f"Merge the new lessons into the principles: keep every principle the evidence still supports, "
                                  "rewrite one when a lesson sharpens or contradicts it (say so in its evidence), add one for a "
                                  "conclusion that is new, merge ones that say related things. Each: topic, principle (one to three "
                                  f"plain sentences with the numbers), evidence (the lessons or tests it rests on). At most "
                                  f"{PRINCIPLES_MAX}, {PRINCIPLES_MAX_BYTES // 1000} KB in all.")}, indent=1))
        return
    if a.cmd == "save-principles":
        if not (a.out and a.file):
            ap.error("save-principles needs --file and --out")
        items = json.loads(pathlib.Path(a.file).read_text())
        items = items.get("items") if isinstance(items, dict) else items
        bad = check_principles(items)
        if bad:
            print("PRINCIPLES NOT SAVED: " + "; ".join(bad))
            raise SystemExit(1)
        old = load_principles(a.state)
        now = cal.now_pt()
        through = max([str(it.get("date") or "") for it in doc["items"]] or [now.date().isoformat()])
        new = {"id": "principles", "updated_at": now.isoformat(timespec="seconds"), "through": through,
               "items": [{"topic": it["topic"], "principle": " ".join(it["principle"].split()),
                          "evidence": " ".join(str(it.get("evidence") or "").split())[:400]} for it in items],
               "about": ("The desk's standing conclusions, distilled every week from every lesson on file (learning/lessons "
                         "and the lessons collection); every run reads them before designing or changing anything.")}
        out = pathlib.Path(a.out)
        d = out / "docs" / "learning"
        d.mkdir(parents=True, exist_ok=True)
        (d / "principles.json").write_text(json.dumps(new, default=str))
        if a.state and pathlib.Path(a.state).exists():
            (pathlib.Path(a.state) / "learning").mkdir(parents=True, exist_ok=True)
            (pathlib.Path(a.state) / "learning" / "principles.json").write_text(json.dumps(new, default=str))
        w = {"op": "set", "collection": "learning", "doc_id": "principles", "file_path": str((d / "principles.json").resolve())}
        if old:
            w["if_version"] = "VERSION_OF_learning/principles"
        (out / "writes.json").write_text(json.dumps([[w]], indent=1))
        print(json.dumps({"saved": len(new["items"]), "through": through, "writes": str(out / "writes.json")}))
        return
    if not a.out:
        ap.error(f"{a.cmd} needs --out")
    miss = unbacked_numbers(a.lesson, a.evidence)
    if miss and not a.numbers_checked:
        print(f"LESSON NOT SAVED: these numbers are not in --evidence: {' '.join(miss)}. Check each against the test "
              "result it comes from, then correct the lesson, or put that result in --evidence, or run again with "
              "--numbers-checked if they are right.")
        raise SystemExit(1)
    if a.cmd == "fix":
        new, item = fix(doc, a.match, a.lesson, a.evidence)
        if item is None:
            print("LESSON NOT FOUND: no lesson on file reads like --match; copy a few words of the wrong lesson.")
            raise SystemExit(1)
        added = True
    else:
        new, added = add(doc, a.topic, a.lesson, a.evidence, a.by)
    out = pathlib.Path(a.out)
    res = {"added": added, "count": len(new["items"])} if a.cmd == "add" else {"corrected": item["lesson"], "was": item["was"][-1]}
    if added:
        head, archive = documents(new, doc)
        d = out / "docs" / "learning"
        d.mkdir(parents=True, exist_ok=True)
        chunk = []
        for one in ([archive] if archive else []) + [head]:
            coll = one.get("collection") or "learning"
            dd = out / "docs" / coll
            targets = [dd] + ([pathlib.Path(a.state) / coll] if a.state and pathlib.Path(a.state).exists() else [])
            for t in targets:   # the state copy too, so the next add in the same run starts from this one
                t.mkdir(parents=True, exist_ok=True)
                (t / f"{one['id']}.json").write_text(json.dumps(one, default=str))
            w = {"op": "set", "collection": coll, "doc_id": one["id"], "file_path": str((dd / f"{one['id']}.json").resolve())}
            if one["id"] == "lessons" and (doc.get("_head") or doc.get("_shards") or doc.get("updated_at")):
                w["if_version"] = "VERSION_OF_learning/lessons"
            chunk.append(w)
        chunks = [chunk]
        if archive:                              # Dec 1, 2026: and a copy in the vault, written once, kept for good
            from . import archive as AR, vault as VT
            now = cal.now_pt()
            vdoc = AR.with_rows({"id": f"lessons-{archive['id']}", "kind": "lessons", "shard": archive["id"],
                                 "written": now.date().isoformat(), "archived_at": archive.get("archived_at")},
                                [dict(it, id=f"{archive['id']}#{i}") for i, it in enumerate(archive["items"])])
            vp = out / "vault" / "archive" / f"{vdoc['id']}.json"
            vp.parent.mkdir(parents=True, exist_ok=True)
            vp.write_text(json.dumps(vdoc, default=str))
            chunks.append([{"op": "set", "collection": "archive", "doc_id": vdoc["id"], "file_path": str(vp.resolve()),
                            "url": VT.current(now.date())["url"]}])
        (out / "writes.json").write_text(json.dumps(chunks, indent=1))
        if archive:
            res["archived"] = (f"{len(archive['items'])} older lessons moved to {SHARD_COLLECTION}/{archive['id']}, "
                               "with a copy in the vault")
    else:
        res["note"] = "not added: empty, too short, or the same as a lesson already on file"
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
