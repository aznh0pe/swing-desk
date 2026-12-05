"""One document holds 256 KB at most; a report that outgrows it continues in detail documents.

Nov 28, 2026: strategy/backtest (the weekly report behind the strategy cards) had reached 208 KB, 81% of the
limit, and grows with every strategy the desk tests. `split` keeps the document under HEAD_BUDGET by moving its
largest parts (whole top-level keys, or members of a large table such as "strategies") into detail documents
with a fresh id each time, so they are always new documents and need no version. `merge` puts them back; every
reader (engine and dashboard) reads through it, so nothing downstream changes. `resplit` is for a run that
changes the report but can only save the main document (the promotion check): the saved detail documents stay
as they are and the main document carries only what differs from them.
"""
from __future__ import annotations

import json

# A detail document keeps its content under "parts". Never "data", "fields", "doc", "document" or "value": the
# loader of exported files (portfolio._unwrap) takes a small document with one of those keys for a wrapper and
# returns only what is inside (Nov 28, 2026: the first live split read back incomplete for that reason, was caught
# by its own read-back check and undone).

HEAD_BUDGET = 150_000     # bytes the main document is kept under when it is split
DETAIL_MAX = 225_000      # bytes one detail document may reach
TABLE_MIN = 20_000        # a dict-valued key this large is moved member by member
PIECE_MIN = 1_500         # smaller parts stay in the main document


def _b(x) -> int:
    return len(json.dumps(x, default=str, separators=(",", ":")).encode())


def split(doc: dict, detail_id: str, budget: int = HEAD_BUDGET) -> tuple[dict, list]:
    """(main document, detail documents). A document under the budget is returned as it is."""
    doc = {k: v for k, v in doc.items() if k != "detail_docs"}
    if _b(doc) <= budget:
        return doc, []
    pieces = []
    for k, v in doc.items():
        if isinstance(v, dict) and len(v) >= 4 and _b(v) >= TABLE_MIN:
            pieces += [(_b(x), k, sub) for sub, x in v.items()]
        elif _b(v) >= PIECE_MIN:
            pieces.append((_b(v), k, None))
    head = {k: (dict(v) if isinstance(v, dict) else v) for k, v in doc.items()}
    size, moved = _b(head), []
    for n, k, sub in sorted(pieces, key=lambda p: -p[0]):
        if size <= budget:
            break
        moved.append((n, k, sub, head.pop(k) if sub is None else head[k].pop(sub)))
        size -= n
    details = []
    for n, k, sub, val in moved:
        d = next((x for x in details if _b(x) + n <= DETAIL_MAX), None)
        if d is None:
            d = {"id": detail_id if not details else f"{detail_id}-{len(details) + 1}", "of": doc.get("id"), "parts": {}, "whole": []}
            details.append(d)
        if sub is None:
            d["parts"][k] = val
            d["whole"].append(k)
        else:
            d["parts"].setdefault(k, {})[sub] = val
    head["detail_docs"] = [d["id"] for d in details]
    return head, details


def merge(head: dict | None, docs: dict) -> dict | None:
    """The whole document: `docs` maps detail ids to detail documents. The main document wins where both have a part."""
    if not head or not head.get("detail_docs"):
        return head
    full = {k: v for k, v in head.items() if k != "detail_docs"}
    for did in head["detail_docs"]:
        d = docs.get(did) or {}
        for k, v in (d.get("parts") or {}).items():
            if k in (d.get("whole") or []):
                full.setdefault(k, v)
            elif isinstance(v, dict):
                full[k] = {**v, **(full.get(k) if isinstance(full.get(k), dict) else {})}
    return full


def resplit(full: dict, prev_head: dict | None, docs: dict) -> dict:
    """The main document to save when the detail documents cannot be rewritten: everything in `full` except the
    parts that the saved detail documents already hold unchanged."""
    ids = [i for i in ((prev_head or {}).get("detail_docs") or []) if docs.get(i)]
    if not ids:
        return {k: v for k, v in full.items() if k != "detail_docs"}
    head = {k: (dict(v) if isinstance(v, dict) else v) for k, v in full.items() if k != "detail_docs"}
    for did in ids:
        d = docs[did]
        for k, v in (d.get("parts") or {}).items():
            if k in (d.get("whole") or []):
                if k in head and head[k] == v:
                    del head[k]
            elif isinstance(v, dict) and isinstance(head.get(k), dict):
                for sub, x in v.items():
                    if sub in head[k] and head[k][sub] == x:
                        del head[k][sub]
    head["detail_docs"] = ids
    return head


def load(collection: dict, doc_id: str) -> tuple[dict | None, dict | None, dict]:
    """(whole document, its main document as saved, detail documents by id) from a loaded collection
    ({id: {"doc": ...}})."""
    head = (collection.get(doc_id) or {}).get("doc")
    docs = {i: (collection.get(i) or {}).get("doc") for i in ((head or {}).get("detail_docs") or [])}
    docs = {i: d for i, d in docs.items() if d}
    return merge(head, docs), head, docs


# ----------------------------------------------------------------------------- the parameters (strategy/params)
# Dec 5, 2026: strategy/params is {"params": P, "updated_at", "changelog_entry"} and P is what every scan scores with
# (models, research specs, conditions, strategies, tiers, grading). It reached 178 KB of 256 that day. It splits the
# way the report does, one level down: P's large tables (models, custom, ...) continue member by member in detail
# documents listed in P["detail_docs"]; "strategies" and "tiers" always stay in the main document (the weekly sanity
# step and the checks read them there). Readers merge through load_params, which also names any listed detail
# document that is missing, so that no scan ever scores with part of the parameters.
PARAMS_PIN = ("strategies", "tiers")


def split_params(doc: dict, detail_id: str, budget: int = HEAD_BUDGET) -> tuple[dict, list]:
    """(main params document, detail documents): the inner params split like a report, PARAMS_PIN kept in place."""
    inner = doc.get("params") if isinstance(doc.get("params"), dict) else None
    if inner is None:
        return doc, []
    pinned = {k: inner[k] for k in PARAMS_PIN if k in inner}
    rest = {k: v for k, v in inner.items() if k not in pinned and k != "detail_docs"}
    outer = _b({k: v for k, v in doc.items() if k != "params"}) + _b(pinned) + 64
    head, details = split(rest, detail_id, budget=max(1, budget - outer))
    for d in details:
        d["of"] = "params"
    head = {**pinned, **head}
    if not details:
        head.pop("detail_docs", None)
    return {**doc, "params": head}, details


def load_params(collection: dict) -> tuple[dict | None, list]:
    """(the params document with its inner params whole, ids of listed detail documents that are missing) from a
    loaded strategy collection ({id: {"doc": ...}}). A document that lists no detail documents is returned as is."""
    head = (collection.get("params") or {}).get("doc")
    inner = head.get("params") if isinstance(head, dict) and isinstance(head.get("params"), dict) else None
    ids = list((inner or {}).get("detail_docs") or [])
    if not ids:
        return head, []
    docs = {i: (collection.get(i) or {}).get("doc") for i in ids}
    missing = [i for i, d in docs.items() if not d]
    return {**head, "params": merge(inner, {i: d for i, d in docs.items() if d})}, missing
