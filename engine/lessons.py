"""The desk's permanent lessons: what testing and live trading have taught it, one dated line each.

    python -m engine.lessons list --state S
    python -m engine.lessons add  --state S --out O --topic T --lesson "..." [--evidence "..."] [--by "daily review"]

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

TOPICS = ("strategy design", "grading", "portfolio", "universe", "market conditions", "execution", "operations", "research method")


ROLL_AT = 150_000     # bytes: when learning/lessons passes this, its older lessons move to an archive document
HEAD_KEEP = 60_000    # bytes of the newest lessons that stay in learning/lessons after that
SHARD = re.compile(r"^lessons_(\d{3})$")


def load(state_dir) -> dict:
    """Every lesson on file, oldest first: the archive documents (learning/lessons_001, _002, ...) and then
    learning/lessons. One document holds 256 KB at most and the registry is never trimmed, so it is spread over
    several documents as it grows (Nov 28, 2026: it was 115 KB after three weeks)."""
    col = load_collection(state_dir, "learning") if state_dir else {}
    doc = dict((col.get("lessons") or {}).get("doc") or {})
    head = list(doc.get("items") or [])
    shards = sorted(k for k in col if SHARD.match(k))
    doc["items"] = [it for k in shards for it in (col[k]["doc"].get("items") or [])] + head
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
        aid = f"lessons_{len(shards) + 1:03d}"
        archive = {"id": aid, "items": moved, "archived_at": now.isoformat(timespec="seconds"),
                   "about": "Older lessons of the desk's permanent registry (continued in learning/lessons). Never trimmed."}
        head["items"], shards = keep, shards + [aid]
    head["archives"], head["count"] = shards, len(new["items"])
    return head, archive


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def _same(a: str, b: str) -> bool:
    wa, wb = set(_norm(a).split()), set(_norm(b).split())
    return bool(wa and wb) and len(wa & wb) / max(1, min(len(wa), len(wb))) >= 0.85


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "add"])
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
    if not a.out:
        ap.error("add needs --out")
    new, added = add(doc, a.topic, a.lesson, a.evidence, a.by)
    out = pathlib.Path(a.out)
    res = {"added": added, "count": len(new["items"])}
    if added:
        head, archive = documents(new, doc)
        d = out / "docs" / "learning"
        d.mkdir(parents=True, exist_ok=True)
        chunk = []
        targets = [d] + ([pathlib.Path(a.state) / "learning"] if a.state and pathlib.Path(a.state).exists() else [])
        for one in ([archive] if archive else []) + [head]:
            for t in targets:   # the state copy too, so the next add in the same run starts from this one
                t.mkdir(parents=True, exist_ok=True)
                (t / f"{one['id']}.json").write_text(json.dumps(one, default=str))
            w = {"op": "set", "collection": "learning", "doc_id": one["id"], "file_path": str((d / f"{one['id']}.json").resolve())}
            if one["id"] == "lessons" and (doc.get("_head") or doc.get("_shards") or doc.get("updated_at")):
                w["if_version"] = "VERSION_OF_learning/lessons"
            chunk.append(w)
        (out / "writes.json").write_text(json.dumps([chunk], indent=1))
        if archive:
            res["archived"] = f"{len(archive['items'])} older lessons moved to learning/{archive['id']}"
    else:
        res["note"] = "not added: empty, too short, or the same as a lesson already on file"
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
