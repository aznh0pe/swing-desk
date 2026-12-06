"""strategy/params writers, step B (Dec 6, 2026): the daily review re-bases the parameters past PARAMS_SPLIT_AT (new
detail documents and the main document in one chunk); the promotion check, the tier check, the weekly recalibration
and the top-up refit save the whole document while it fits under PARAMS_WHOLE_MAX, else a main document against the
saved detail documents, else nothing (a run problem). Every split reads back to the same parameters."""
import datetime as dt
import json
import pathlib

import pytest

from engine import bigdoc as BD
from engine import calendar as cal
from engine import calibrate as CB
from engine import portfolio as PF

NOW = dt.datetime(2026, 12, 7, 15, 14, tzinfo=cal.PT)


def _params(n_custom=60, size=3000):
    custom = {f"R_{i:03d}": {"spec": {"id": f"R_{i:03d}", "about": "x" * size}, "label": f"Idea {i}"} for i in range(n_custom)}
    models = {f"m{i}": {"coef": [0.1] * 400} for i in range(10)}
    return {"strategies": {"S": {"enabled": True}, "R_001": {"enabled": True}}, "tiers": {"ext": {"status": "on"}},
            "custom": custom, "models": models, "grading": {"aplus_score": 70}, "version": 1}


def _doc(**kw):
    return {"params": _params(**kw), "updated_at": "2026-12-05T15:14:00-08:00", "changelog_entry": ["x"]}


def _state(tmp_path, head, details=()):
    st = tmp_path / "state"
    (st / "strategy").mkdir(parents=True, exist_ok=True)
    (st / "strategy" / "params.json").write_text(json.dumps({"id": "params", "data": head, "version": 7}))
    for d in details:
        (st / "strategy" / f"{d['id']}.json").write_text(json.dumps(d))
    return st


def test_a_rebase_splits_past_the_line_keeps_strategies_and_tiers_in_place_and_reads_back_whole():
    doc = _doc()
    whole, none = BD.rebase_params(doc, "params_detail_20261207-1514", at=250_000)   # under the line: saved whole
    assert none == [] and whole == doc
    head, details = BD.rebase_params(doc, BD.params_detail_id(NOW), at=50_000)
    assert details and details[0]["id"] == "params_detail_20261207-1514" and all(d["of"] == "params" for d in details)
    assert head["params"]["detail_docs"] == [d["id"] for d in details]
    assert head["params"]["strategies"] == doc["params"]["strategies"] and head["params"]["tiers"] == doc["params"]["tiers"]
    assert BD._b(head) < BD._b(doc) and BD.merge(head["params"], {d["id"]: d for d in details}) == doc["params"]
    assert head["updated_at"] == doc["updated_at"] and head["changelog_entry"] == ["x"]


def test_main_document_writers_save_whole_then_against_saved_details_then_nothing(monkeypatch):
    doc = _doc()
    to_save, how = BD.params_to_save(doc, None, {})
    assert how == "whole" and to_save == doc                                      # fits: whole (undoes a split)
    head, details = BD.rebase_params(doc, "params_detail_a", at=50_000)
    saved = {d["id"]: d for d in details}
    monkeypatch.setattr(BD, "PARAMS_WHOLE_MAX", 160_000)
    new = json.loads(json.dumps(doc))
    new["params"]["strategies"]["R_NEW"] = {"enabled": True}                       # a promotion: a pinned table changes
    new["params"]["custom"]["R_NEW"] = {"spec": {"id": "R_NEW"}, "label": "New"}   # and a member is added
    to_save, how = BD.params_to_save(new, head, saved)
    assert how == "head" and BD._b(to_save) <= 160_000 and to_save["params"]["detail_docs"] == head["params"]["detail_docs"]
    assert BD.merge(to_save["params"], saved) == new["params"]
    gone = json.loads(json.dumps(doc))
    victim = next(k for k in gone["params"]["custom"] if any(k in (d["parts"].get("custom") or {}) for d in details))
    del gone["params"]["custom"][victim]                                           # a removal the saved details still hold
    to_save, why = BD.params_to_save(gone, head, saved)
    assert to_save is None and "nothing was saved" in why and "tell Claude in the Swing Desk chat" in why
    to_save, why = BD.params_to_save(new, None, {})                                # too big and never split
    assert to_save is None and "no saved detail documents" in why


def test_a_saved_against_details_file_is_read_whole_and_never_in_part():
    doc = _doc()
    head, details = BD.rebase_params(doc, "params_detail_b", at=50_000)
    assert BD.read_params_file(head, {d["id"]: d for d in details}) == doc
    assert BD.read_params_file(doc, {}) == doc
    with pytest.raises(RuntimeError, match="params_detail_b"):
        BD.read_params_file(head, {})


def test_the_review_writes_details_and_the_main_document_in_one_chunk_and_the_promotion_check_finds_them(tmp_path, monkeypatch):
    doc = _doc()
    st = _state(tmp_path, doc)
    state = PF.load_state(st)
    out = tmp_path / "out"
    (out / "docs" / "journal").mkdir(parents=True)
    journal, writes = {"id": "2026-12-07-1514"}, []
    monkeypatch.setattr(BD, "PARAMS_SPLIT_AT", 50_000)
    P = json.loads(json.dumps(state["params_doc"]["params"]))
    CB._review_params_writes(out, writes, st, state, P, ["The A+ bar moved from 70 to 71."], NOW, journal, "2026-12-07-1514")
    ids = [w["doc_id"] for w in writes]
    assert ids[-1] == "params" and ids[:-1] and all(i.startswith("params_detail_20261207-1514") for i in ids[:-1])
    assert all("if_version" not in w for w in writes[:-1]) and writes[-1]["if_version"].startswith("VERSION_OF_strategy/params")
    assert "re-based" in journal["notes_engine"][0]
    saved_entry = json.loads((out / "docs" / "journal" / "2026-12-07-1514.json").read_text())
    assert "re-based" in saved_entry["notes_engine"][0]
    # the database after the chunk: the main document as written; the details are already in the state folder
    head = json.loads(pathlib.Path(writes[-1]["file_path"]).read_text())
    (st / "strategy" / "params.json").write_text(json.dumps({"id": "params", "data": head, "version": 8}))
    back = PF.load_state(st)["params_doc"]
    assert back["params"] == P and back["changelog_entry"] == ["The A+ bar moved from 70 to 71."]


def test_the_review_rebases_a_grown_document_even_without_changes_and_leaves_a_small_one_alone(tmp_path, monkeypatch):
    doc = _doc()
    st = _state(tmp_path, doc)
    state = PF.load_state(st)
    out = tmp_path / "out"
    (out / "docs" / "journal").mkdir(parents=True)
    writes = []
    monkeypatch.setattr(BD, "PARAMS_SPLIT_AT", 250_000)
    CB._review_params_writes(out, writes, st, state, {}, [], NOW, {}, "j")
    assert writes == []                                                            # nothing changed, under the line
    monkeypatch.setattr(BD, "PARAMS_SPLIT_AT", 50_000)
    CB._review_params_writes(out, writes, st, state, {}, [], NOW, {}, "j")
    head = json.loads(pathlib.Path(writes[-1]["file_path"]).read_text())
    assert head["params"]["detail_docs"] and head["updated_at"] == doc["updated_at"]  # same content, re-based
    details = {w["doc_id"]: json.loads(pathlib.Path(w["file_path"]).read_text()) for w in writes[:-1]}
    assert BD.merge(head["params"], details) == doc["params"]


def test_the_save_helper_writes_what_fits_and_stops_with_a_clear_problem(tmp_path, monkeypatch):
    doc = _doc()
    head, details = BD.rebase_params(doc, "params_detail_c", at=50_000)
    st = _state(tmp_path, head, details)
    out = tmp_path / "out"
    out.mkdir()
    assert CB._save_params_doc(out, doc, st) == "whole"
    assert json.loads((out / "doc_params.json").read_text()) == doc
    monkeypatch.setattr(BD, "PARAMS_WHOLE_MAX", 160_000)
    assert CB._save_params_doc(out, doc, st) == "head"
    saved = json.loads((out / "doc_params.json").read_text())
    assert BD.read_params_file(saved, {d["id"]: d for d in details}) == doc
    monkeypatch.setattr(BD, "PARAMS_WHOLE_MAX", 20_000)
    (out / "doc_params.json").unlink()
    with pytest.raises(RuntimeError, match="nothing was saved"):
        CB._save_params_doc(out, doc, st)
    assert not (out / "doc_params.json").exists()                                  # never a partial or refused save


def test_every_main_document_writer_goes_through_the_save_helper():
    src = (pathlib.Path(__file__).resolve().parents[1] / "engine" / "calibrate.py").read_text()
    assert 'write_text(json.dumps({"params"' not in src                            # no writer saves params by hand
    assert src.count("_save_params_doc(") == 6                                     # the definition and five writers
    assert "BD.read_params_file(json.loads(pathlib.Path(params_path).read_text())," in src
    assert "_review_params_writes(out, writes, state_dir, state, P, changes, now, journal, jid)" in src
    assert BD.PARAMS_SPLIT_AT == 200_000 and BD.PARAMS_SPLIT_AT <= BD.PARAMS_WHOLE_MAX - 30_000   # live since the Dec 6 rehearsal
    assert BD.HEAD_BUDGET < BD.PARAMS_SPLIT_AT                                     # a split always leaves room to grow
