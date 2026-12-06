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


# ----------------------------------------------------------------------------- the writers of strategy/params
# Dec 6, 2026 (step B): the daily review is the one writer that re-bases the parameters: when the whole document
# passes PARAMS_SPLIT_AT it saves new detail documents and the main document in one batch. The writers that can save
# only the main document (the promotion check, the tier check, the weekly recalibration) save the whole document while
# it fits under PARAMS_WHOLE_MAX (that undoes a split until the next review), else a main document against the saved
# detail documents, else nothing, with a clear run problem. Every split is checked to read back to the same parameters
# before it is offered for saving.
PARAMS_SPLIT_AT = 10 ** 12      # set to 200_000 once the live rehearsal has passed (see the Operations doc, Dec 6)
PARAMS_WHOLE_MAX = 245_000      # the most a main-document-only writer saves whole (the database's limit is 256 KB)


def _norm(x):
    return json.loads(json.dumps(x, default=str))


def _clean(doc: dict) -> dict:
    inner = doc.get("params") if isinstance(doc.get("params"), dict) else None
    if inner is None:
        return dict(doc)
    return {**doc, "params": {k: v for k, v in inner.items() if k != "detail_docs"}}


def params_detail_id(now) -> str:
    return f"params_detail_{now.strftime('%Y%m%d-%H%M')}"


def saved_params(collection: dict) -> tuple[dict | None, dict]:
    """(the params document as saved, its listed detail documents that exist, by id) from a loaded strategy collection."""
    head = (collection.get("params") or {}).get("doc")
    inner = head.get("params") if isinstance(head, dict) and isinstance(head.get("params"), dict) else {}
    docs = {i: (collection.get(i) or {}).get("doc") for i in (inner.get("detail_docs") or [])}
    return head, {i: d for i, d in docs.items() if d}


def rebase_params(doc: dict, detail_id: str, at: int | None = None) -> tuple[dict, list]:
    """The daily review's save: (main document, new detail documents). The whole document while it is no larger than
    `at` (PARAMS_SPLIT_AT), else split_params; a split that does not merge back to the same parameters is an error."""
    at = PARAMS_SPLIT_AT if at is None else at
    whole = _clean(doc)
    if not isinstance(whole.get("params"), dict) or _b(whole) <= at:
        return whole, []
    head, details = split_params(whole, detail_id)
    if not details:
        return whole, []
    back = merge(head["params"], {d["id"]: d for d in details})
    if _norm(back) != _norm(whole["params"]):
        raise RuntimeError("the parameters split did not read back whole; nothing was split")
    return head, details


def params_to_save(doc: dict, saved_head: dict | None, saved_docs: dict) -> tuple[dict | None, str]:
    """For a writer that saves only the main document: (document to save, "whole" | "head"), or (None, the problem).
    `doc` is the whole new document; `saved_head` and `saved_docs` are strategy/params and its detail documents as
    saved (saved_params)."""
    whole = _clean(doc)
    n = _b(whole)
    if n <= PARAMS_WHOLE_MAX:
        return whole, "whole"
    inner = (saved_head or {}).get("params") if isinstance((saved_head or {}).get("params"), dict) else {}
    ids = [i for i in (inner.get("detail_docs") or []) if saved_docs.get(i)]
    if ids:
        head_inner = resplit(whole["params"], inner, saved_docs)
        head = {**whole, "params": head_inner}
        if _norm(merge(head_inner, {i: saved_docs[i] for i in ids})) == _norm(whole["params"]) and _b(head) <= PARAMS_WHOLE_MAX:
            return head, "head"
    return None, (f"strategy/params would be {n:,} bytes, over the {PARAMS_WHOLE_MAX:,} a run can save whole, and "
                  + ("it does not fit beside its saved detail documents" if ids else "it has no saved detail documents to fit beside")
                  + ": nothing was saved. The daily review re-bases it (bigdoc.PARAMS_SPLIT_AT); tell Claude in the Swing Desk chat.")


def read_params_file(doc: dict, saved_docs: dict) -> dict:
    """A doc_params.json as a whole document: a main document saved against detail documents is merged with them;
    a detail document it lists that is not in `saved_docs` is an error (never score with part of the parameters)."""
    inner = doc.get("params") if isinstance(doc.get("params"), dict) else None
    ids = list((inner or {}).get("detail_docs") or [])
    if not ids:
        return doc
    missing = [i for i in ids if not saved_docs.get(i)]
    if missing:
        raise RuntimeError("the parameters file continues in detail documents that were not exported (" + ", ".join(missing) + ")")
    return {**doc, "params": merge(inner, {i: saved_docs[i] for i in ids})}
