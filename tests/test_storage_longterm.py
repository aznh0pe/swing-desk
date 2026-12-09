"""The desk's records only grow; none of the database's limits may ever be met by a run failing.

Limits (Nov 28, 2026): one reply a few MB (engine.export pages every export, tests/test_export_pages.py); one
document 256 KB; the database 100 MB and 25,000 documents. This file covers the long-term side:
  - the storage meter in the daily review (sizes, growth, projections, warnings weeks ahead);
  - the lessons registry spread over several documents, never trimmed;
  - old alerts folded into compact monthly archive documents and deleted only once the archive is seen saved;
  - a document that could not be saved is named before the save is tried.
"""
import datetime as dt
import json
import pathlib
import re

from engine import calendar as cal
from engine import export as EX
from engine import archive as AR
from engine import housekeep as HK
from engine import lessons as LS
from engine import portfolio as PF
from engine import storage as ST
from engine import vault as VT
from engine import writes as W

ROOT = pathlib.Path(__file__).resolve().parent.parent
URL = "https://claude.ai/artifact/Kren5ttP4TJUL4EerX17oA"
NOW = dt.datetime(2026, 12, 15, 15, 20, tzinfo=cal.PT)


def _doc(d, coll, did, version=1, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": version}))


def _state(tmp, backtest_kb=100, alerts=120):
    _doc(tmp, "strategy", "backtest", pad="x" * (backtest_kb * 1000))
    _doc(tmp, "strategy", "params", pad="x" * 80_000)
    _doc(tmp, "learning", "stats", pad="x" * 20_000)
    for i in range(alerts):
        _doc(tmp, "alerts", f"a{i:04d}", created_at="2026-12-01T12:00:00-08:00", pad="x" * 3400)
    for i in range(10):
        _doc(tmp, "scans", f"s{i}", started_at="2026-12-10T14:05:00-08:00", pad="x" * 230_000)   # trimmed by the scanner itself
    (pathlib.Path(tmp) / EX.MARKER).write_text(json.dumps({"windows": {"alerts": {"field": "created_at", "since": "2026-10-16"},
                                                                         "scans": {"field": "started_at", "since": "2026-12-01"}}}))
    return tmp


# ----------------------------------------------------------------------------- the storage meter

def test_the_meter_says_what_is_held_and_names_the_largest_documents(tmp_path):
    doc, line, warn = ST.report(_state(tmp_path), None, NOW)
    assert warn == [] and line.endswith("Nothing near a limit.")
    assert line.startswith("Storage: about ") and "of 100 MB and" in line and "of 25,000 documents" in line
    assert "strategy/backtest 100 KB (39% of a document's limit)" in line
    assert not any(p.startswith("scans/") for p in doc["largest"])            # scan documents are fitted by the scanner
    assert doc["history"] == [{"d": "2026-12-15", "b": doc["estimate"]["bytes"], "n": doc["estimate"]["docs"], "big": doc["largest"]}]
    assert doc["estimate"]["bytes"] > doc["collections"]["scans"]["bytes"]    # the scans window is scaled up to 60 days kept


def test_a_document_at_70_percent_of_its_limit_is_reported_with_what_to_do(tmp_path):
    doc, line, warn = ST.report(_state(tmp_path, backtest_kb=185), None, NOW)
    assert len(warn) == 1 and warn[0].startswith("Storage: strategy/backtest is 185 KB of the 256 KB one document may hold (72%)")
    assert warn[0].endswith("Tell Claude in the Swing Desk chat so it is split before then.") and line.endswith("1 to act on.")


def test_a_document_growing_toward_its_limit_is_reported_weeks_ahead(tmp_path):
    hist = [{"d": "2026-12-01", "b": 5_000_000, "n": 900, "big": {"strategy/backtest": 110_000}}]
    doc, line, warn = ST.report(_state(tmp_path, backtest_kb=160), {"history": hist}, NOW)     # +50 KB in 14 days
    assert len(warn) == 1 and "strategy/backtest is 160 KB" in warn[0]
    assert "at its recent growth it reaches the limit in about 22 days" in warn[0]
    slow = [{"d": "2026-12-01", "b": 5_000_000, "n": 900, "big": {"strategy/backtest": 158_000}}]
    assert ST.report(_state(tmp_path, backtest_kb=160), {"history": slow}, NOW)[2] == []       # 2 KB in 14 days: years away


def test_the_database_filling_up_is_reported_months_ahead(tmp_path):
    st = _state(tmp_path)
    est = ST.report(st, None, NOW)[0]["estimate"]["bytes"]
    hist = [{"d": "2026-12-01", "b": est - 14 * 1_000_000, "n": 900, "big": {}}]             # growing 1 MB a day
    doc, line, warn = ST.report(st, {"history": hist}, NOW)
    assert any(w.startswith("Storage: the dashboard database holds about") and "full in about" in w for w in warn)
    assert "growing about 30.0 MB a month" in line
    for i in range(700):
        _doc(st, "research_results", f"r{i:04d}", pad="x" * 100_000)                          # 70 MB: past 60%
    assert any("so older records are archived" in w for w in ST.report(st, None, NOW)[2])


def test_history_is_one_entry_a_day_and_capped(tmp_path):
    hist = [{"d": (dt.date(2026, 8, 1) + dt.timedelta(days=i)).isoformat(), "b": 1, "n": 1, "big": {}} for i in range(130)]
    hist.append({"d": "2026-12-15", "b": 2, "n": 2, "big": {}})
    doc = ST.report(_state(tmp_path), {"history": hist}, NOW)[0]
    assert len(doc["history"]) == ST.HISTORY_KEEP and [h["d"] for h in doc["history"]].count("2026-12-15") == 1
    assert ST.doc_bytes(doc) < 60_000


def test_the_daily_review_writes_the_meter_and_routes_its_warning_to_the_owner():
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "storage_doc, st_line, st_warn = ST.report(state_dir, prev_st, now)" in src
    assert 'journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning")] + st_warn if x)' in src
    assert '(("storage", storage_doc),) if storage_doc else ()' in src
    learn = (ROOT / "ops" / "generated" / "learning.md").read_text()
    assert 'if journal.json has a "universe_warning", add it to ISSUES word for word' in learn   # how it reaches the owner


def test_a_document_too_large_to_save_is_named_before_the_save(tmp_path, capsys):
    big, ok = tmp_path / "backtest.json", tmp_path / "params.json"
    big.write_text(json.dumps({"id": "backtest", "pad": "x" * 260_000}))
    ok.write_text(json.dumps({"id": "params", "pad": "x" * 200_000}))
    wf = tmp_path / "writes.json"
    wf.write_text(json.dumps([[{"op": "set", "collection": "strategy", "doc_id": "backtest", "file_path": str(big)},
                               {"op": "set", "collection": "strategy", "doc_id": "params", "file_path": str(ok)}]]))
    assert W.main(["check", str(wf)]) == 1
    out = capsys.readouterr().out
    assert "WRITES NOT READY" in out and "strategy/backtest is 260 KB, over the 256 KB one document may hold" in out
    assert "strategy/params" not in out


# ----------------------------------------------------------------------------- lessons over several documents

def _add(state, out, text, monkeypatch):
    import sys
    monkeypatch.setattr(sys, "argv", ["lessons", "add", "--state", str(state), "--out", str(out), "--topic", "operations",
                                      "--lesson", text, "--evidence", "test"])
    LS.main()
    return json.loads((out / "writes.json").read_text())


def _lesson(i):
    import hashlib
    words = " ".join(hashlib.md5(f"{i}-{k}".encode()).hexdigest() for k in range(28))     # ~900 bytes, all different
    return {"date": f"2026-11-{1 + i % 28:02d}", "topic": "operations", "lesson": f"Lesson {i}: {words}", "evidence": "e", "by": "t"}


def test_the_registry_rolls_older_lessons_into_an_archive_document_and_loses_nothing(tmp_path, monkeypatch, capsys):
    st = tmp_path / "st"
    items = [_lesson(i) for i in range(145)]                                              # just under the roll size
    _doc(st, "learning", "lessons", version=64, items=items, updated_at="2026-11-28T15:00:00-08:00")
    assert 140_000 < ST.doc_bytes({"items": items}) < LS.ROLL_AT
    w1 = _add(st, tmp_path / "o1", "First new lesson, long enough to count as a lesson and unlike any other one.", monkeypatch)
    assert [(x["doc_id"], x.get("if_version")) for x in w1[0]] == [("lessons", "VERSION_OF_learning/lessons")]   # no roll yet
    for k in range(12):
        w = _add(st, tmp_path / f"o{k + 2}", _lesson(1000 + k)["lesson"], monkeypatch)
    rolled = [w for w in [json.loads((tmp_path / f"o{k + 2}" / "writes.json").read_text()) for k in range(12)] if len(w[0]) == 2]
    assert len(rolled) == 1
    arch, head = rolled[0][0]
    aid = arch["doc_id"]                       # Dec 1, 2026: its own collection, named by the minute it was made
    assert re.fullmatch(r"lessons_\d{8}-\d{4}", aid) and arch["collection"] == "lessons" and "if_version" not in arch
    assert head["collection"] == "learning" and head["if_version"] == "VERSION_OF_learning/lessons"
    assert W.problems(rolled[0]) == []
    all_now = LS.load(st)
    assert len(all_now["items"]) == 145 + 13 and all_now["_shards"] == [aid]
    assert [it["lesson"] for it in all_now["items"][:145]] == [it["lesson"] for it in items]      # order kept, nothing lost
    head_doc = json.loads((st / "learning" / "lessons.json").read_text())
    arch_doc = json.loads((st / "lessons" / f"{aid}.json").read_text())
    assert head_doc["archives"] == [aid] and head_doc["count"] == 158
    assert ST.doc_bytes(head_doc) < 80_000 and ST.doc_bytes(arch_doc) < ST.DOC_SAFE
    assert len(arch_doc["items"]) + len(head_doc["items"]) == 158
    assert f"older lessons moved to lessons/{aid}" in capsys.readouterr().out


def test_a_lesson_already_in_an_archive_document_is_not_added_twice(tmp_path, monkeypatch, capsys):
    st = tmp_path / "st"
    _doc(st, "learning", "lessons_001", items=[_lesson(1)])
    _doc(st, "learning", "lessons", items=[_lesson(2)], updated_at="x", archives=["lessons_001"])
    import sys
    monkeypatch.setattr(sys, "argv", ["lessons", "add", "--state", str(st), "--out", str(tmp_path / "o"), "--lesson", _lesson(1)["lesson"]])
    LS.main()
    assert '"added": false' in capsys.readouterr().out and not (tmp_path / "o" / "writes.json").exists()
    assert len(LS.brief(LS.load(st), 500)) == 2


def test_the_dashboard_shows_lessons_from_every_lessons_document():
    html = (ROOT / "dashboard" / "index.html").read_text()
    assert "Object.keys(S.learning || {}).filter((k) => /^lessons(_\\d{3})?$/.test(k)).map((k) => S.learning[k]), ...(S.lessonShards || [])" in html
    assert 'db.collection("lessons").orderBy("archived_at", "desc").limit(20).onSnapshot' in html   # Dec 1, 2026: their own collection
    assert 'db.collection("learning").limit(60)' in html


# ----------------------------------------------------------------------------- old alerts: archive, then delete

def _alert(d, i, day, version=3, **extra):
    _doc(d, "alerts", f"e_{day}_T{i:03d}_R_A_VERY_LONG_STRATEGY_NAME_THAT_GOES_ON_AND_ON_FOR_EVER", version=version,
         created_at=f"{day}T14:06:00-08:00", ticker=f"T{i:03d}", entry=27.91, stop=26.2, target=28.59, grade="A+", status="expired",
         valid_for=day, features={"rsi2": 42.3, "vix": 24.1}, order="Buy LIMIT $27.91, day order ... " * 6, why=["a long reason"] * 6, **extra)


def _hk(tmp, now=None, read=True):
    """The housekeeping export folder; with read, the vault's description too (the vault was read back)."""
    tmp.mkdir(parents=True, exist_ok=True)
    if read:
        _doc(tmp / "vault", "meta", "vault", version=2, name="Swing Desk Vault 1")
    return tmp


def _saved(hk, docs):
    """The vault documents as the next run's read-back writes them into <hk>/vault/archive."""
    for d in docs:
        _doc(hk / "vault", "archive", d["id"], version=1, **{k: v for k, v in d.items() if k != "id"})


def test_the_plan_asks_for_old_alerts_only_once_any_exist():
    early = [c for c in EX.plan("housekeeping", URL, "/tmp/x", dt.date(2026, 12, 15))[0]]
    assert not any('"alerts"' in c for c in early)
    late, marker = EX.plan("housekeeping", URL, "/tmp/x", dt.date(2027, 4, 10))
    old = [c for c in late if 'collection "alerts"' in c]
    assert len(old) == 1 and '[["created_at", "<", "2026-12-11"]]' in old[0] and f'"limit": {EX.PAGE["alerts"]}' in old[0]
    vault = [c for c in late if VT.current()["url"] in c]                 # Dec 1, 2026: the vault is read back every day
    assert len(vault) == 2 and 'collection "meta", doc_id "vault"' in vault[0] and '[["written", ">=", "2027-04-03"]]' in vault[1]
    assert all('out_dir "/tmp/x/vault"' in c for c in vault) and not any('["month", "=="' in c for c in late)
    learn = EX.plan("learning", URL, "/tmp/x", dt.date(2026, 12, 15))[0]
    assert any('collection "journal"' in c and '["date", ">=", "2026-12-01"]' in c for c in learn)


def test_an_old_alert_is_archived_first_and_deleted_only_once_its_row_is_read_back(tmp_path):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)                # cut-off 2026-12-11
    hk = _hk(tmp_path / "hk", now)
    for i in range(3):
        _alert(hk, i, "2026-12-01")
    _alert(hk, 9, "2026-12-20")                                          # younger than the cut-off: untouched
    docs, dels, rep = HK.archive_alerts(hk, None, now)
    assert dels == [] and rep["archived"] == 3 and len(docs) == 1        # run 1: archive only
    part = docs[0]
    assert part["id"] == "alerts-2027-04-10-01" and part["written"] == "2027-04-10" and part["count"] == 3
    assert part["first"] == part["last"] == "2026-12-01"
    row = AR.rows(part)[0]                                              # Dec 1, 2026: whole documents, compressed
    assert row["id"].startswith("e_2026-12-01_T000_R_A_VERY_LONG") and row["entry"] == 27.91 and row["features"] == {"rsi2": 42.3, "vix": 24.1}
    assert row["order"].startswith("Buy LIMIT") and row["why"] == ["a long reason"] * 6          # nothing dropped
    assert "_date" not in row and "rows" not in part
    assert ST.doc_bytes(part) < 0.6 * sum(ST.doc_bytes(r) for r in AR.rows(part))
    docs_again, _, _ = HK.archive_alerts(hk, None, now)                  # not read back yet: written again, same id
    assert [d["id"] for d in docs_again] == ["alerts-2027-04-10-01"]     # (a write without a version never overwrites)
    _saved(hk, docs)                                                     # run 2: the vault read back holds it
    _alert(hk, 5, "2026-12-02")                                          # a newly old alert on run 2
    later = now + dt.timedelta(days=1)
    docs2, dels2, rep2 = HK.archive_alerts(hk, None, later)
    assert sorted(d["doc_id"][13:17] for d in dels2) == ["T000", "T001", "T002"] and all(d["if_version"] == 3 for d in dels2)
    assert rep2["archived"] == 1 and [d["id"] for d in docs2] == ["alerts-2027-04-11-01"] and docs2[0]["count"] == 1
    _saved(hk, docs2)
    docs3, dels3, rep3 = HK.archive_alerts(hk, None, later)              # a second run the same day: the next number
    assert docs3 == [] and [d["doc_id"][13:17] for d in dels3] == ["T000", "T001", "T002", "T005"]


def test_an_alert_an_open_trade_points_to_stays_whole(tmp_path):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    hk, st = _hk(tmp_path / "hk", now), tmp_path / "st"
    _alert(hk, 1, "2026-12-01")
    _alert(hk, 2, "2026-07-01")
    _doc(st, "trades", "t1", status="open", alert_id="e_2026-12-01_T001_R_A_VERY_LONG_STRATEGY_NAME_THAT_GOES_ON_AND_ON_FOR_EVER")
    docs, dels, rep = HK.archive_alerts(hk, st, now)
    assert [r["ticker"] for d in docs for r in AR.rows(d)] == ["T002"] and dels == [] and rep["archived"] == 1


def test_a_large_day_continues_in_a_new_part_and_the_writes_pass_the_check(tmp_path, capsys, monkeypatch):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    monkeypatch.setattr(cal, "now_pt", lambda: now)
    hk = _hk(tmp_path / "hk", now)
    _saved(hk, [{"id": "alerts-2027-04-10-01", "kind": "alerts", "written": "2027-04-10", "rows": [{"id": "old0"}]}])   # format 1 read
    _doc(hk, "alerts", "old0", version=2, created_at="2026-12-01T10:00:00-08:00")              # archived earlier: delete
    for i in range(4):
        _alert(hk, i, "2026-12-03")
    new = [dict(HK._whole(v["doc"], k), _date="2026-12-03") for k, v in sorted(PF.load_collection(hk, "alerts").items()) if k != "old0"]
    a, b = AR.packed_bytes(new[:2]), AR.packed_bytes(new[:3])
    monkeypatch.setattr(HK, "ARCHIVE_PART", (a + b) // 2)                # two alerts a part
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "alerts older than 120 days: 5 found, 4 to archive in the vault, 1 already in the vault to delete" in out
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    sets = [c[0] for c in chunks if c[0]["op"] == "set" and c[0]["collection"] == "archive"]
    assert [(s["doc_id"], s.get("if_version"), s["url"]) for s in sets] == [
        ("alerts-2027-04-10-02", None, VT.current()["url"]), ("alerts-2027-04-10-03", None, VT.current()["url"])]
    stored = [json.loads(pathlib.Path(s["file_path"]).read_text()) for s in sets]
    assert sum(len(AR.rows(d)) for d in stored) == 4
    assert all(len(c) == 1 for c in chunks if c[0]["op"] == "set")                             # one document a chunk
    assert [c for c in chunks if c[0]["op"] == "delete"] == [[{"op": "delete", "collection": "alerts", "doc_id": "old0", "if_version": 2}]]
    assert W.main(["check", str(tmp_path / "o" / "writes.json")]) == 0
    for d in stored:
        assert ST.doc_bytes(d) < ST.DOC_SAFE


# ----------------------------------------------------------------------------- a report larger than one document

def _report(n=40):
    return {"id": "backtest", "generated": "2026-11-28", "split": "2022-01-01",
            "strategies": {f"R_S{i:02d}": {"train": {"win_rate": 0.7 + i / 1000}, "yearly": "y" * 4000} for i in range(n)},
            "equity_curve": [{"d": i, "v": 1.0} for i in range(900)], "grading": {"a": "g" * 6000}, "conditions": {"rule": "c" * 9000}}


def test_a_report_over_the_budget_continues_in_detail_documents_and_reads_back_whole():
    from engine import bigdoc as BD
    rep = _report()
    assert ST.doc_bytes(rep) > 190_000
    head, details = BD.split(rep, "backtest_detail_20261205-1020")
    assert ST.doc_bytes(head) <= BD.HEAD_BUDGET and head["detail_docs"] == [d["id"] for d in details] == ["backtest_detail_20261205-1020"]
    assert all(ST.doc_bytes(d) < ST.DOC_SAFE for d in details) and head["generated"] == "2026-11-28"
    assert BD.merge(head, {d["id"]: d for d in details}) == rep                      # nothing lost, nothing changed
    small = _report(5)
    assert BD.split(small, "x") == (small, []) and BD.merge(small, {}) == small      # a small report is left alone
    huge = _report(120)                                                              # 500 KB: several detail documents
    h2, d2 = BD.split(huge, "backtest_detail_x")
    assert len(d2) >= 2 and all(ST.doc_bytes(d) < ST.DOC_SAFE for d in d2) and BD.merge(h2, {d["id"]: d for d in d2}) == huge


def test_the_promotion_check_saves_only_what_differs_from_the_saved_detail_documents():
    from engine import bigdoc as BD
    rep = _report()
    head, details = BD.split(rep, "backtest_detail_1")
    docs = {d["id"]: d for d in details}
    full = BD.merge(head, docs)
    full["strategies"]["R_NEW"] = {"train": {"win_rate": 0.81}, "yearly": "n" * 4000}  # a promoted strategy's card
    moved = next(iter(details[0]["parts"]["strategies"]))
    full["strategies"][moved] = {"train": {"win_rate": 0.5}}                          # and a card that changed
    new_head = BD.resplit(full, head, docs)
    assert new_head["detail_docs"] == head["detail_docs"] and "R_NEW" in new_head["strategies"] and moved in new_head["strategies"]
    assert ST.doc_bytes(new_head) < ST.doc_bytes(head) + 6_000                        # grew by the new card only
    assert BD.merge(new_head, docs) == full
    assert BD.resplit(full, None, {}) == full                                         # no detail documents saved: unchanged


def test_readers_and_writers_of_the_report_go_through_the_split():
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert 'bt_doc, bt_details = BD.split(bt_doc, "backtest_detail_" + cal.now_pt().strftime("%Y%m%d-%H%M"))' in src
    assert 'pre.append({"op": "set", "collection": "strategy", "doc_id": d["id"], "file_path": str(fp.resolve())})' in src
    assert '(out / "pre_writes.json").write_text(' in src                     # Dec 6, 2026: saved before the main documents
    assert 'BD.load(load_collection(state_dir, "strategy"), "backtest")' in src and "BD.resplit(bt_, bt_head, bt_det)" in src
    assert 'BD.load(state.get("strategy") or {}, "backtest")[0]' in src
    weekly = (ROOT / "ops" / "generated" / "weekly.md").read_text()
    assert "if $W/bt/research_writes.json lists any writes, send them (new documents, no if_version)" in weekly   # research results
    pre = weekly.index("first, if $W/bt/pre_writes.json lists any writes, send them before anything else")
    assert pre < weekly.index('Then one ArtifactData "batch" with two "set" entries: collection strategy doc_id params')  # details first


def test_housekeeping_deletes_detail_documents_no_report_points_to(tmp_path):
    st = tmp_path / "st"
    now = dt.datetime(2026, 12, 15, 15, 30, tzinfo=cal.PT)
    _doc(st, "strategy", "backtest", version=9, detail_docs=["backtest_detail_20261212-1020"])
    _doc(st, "strategy", "backtest_detail_20261212-1020", version=1, parts={})
    _doc(st, "strategy", "backtest_detail_20261205-1020", version=1, parts={})           # last week's: unused, old
    _doc(st, "strategy", "backtest_detail_20261214-1600", version=1, parts={})           # unused but recent: kept
    _doc(st, "strategy", "params", version=5)
    chunks, rep = HK.deletes(tmp_path / "hk", st, now)
    assert [o for c in chunks for o in c] == [{"op": "delete", "collection": "strategy", "doc_id": "backtest_detail_20261205-1020", "if_version": 1}]
    doc, line, warn = ST.report(st, None, now)
    assert not any("backtest_detail" in p for p in doc["largest"])


def test_housekeeping_deletes_params_detail_documents_the_params_no_longer_list(tmp_path):
    """Dec 5, 2026: strategy/params can continue in detail documents (bigdoc.split_params); a re-based params
    document lists new ones, and the earlier ones go after DETAIL_KEEP_DAYS like the report's."""
    st = tmp_path / "st"
    now = dt.datetime(2026, 12, 15, 15, 30, tzinfo=cal.PT)
    _doc(st, "strategy", "params", version=7, params={"detail_docs": ["params_detail_20261214-1515"], "strategies": {}})
    _doc(st, "strategy", "params_detail_20261214-1515", version=1, parts={})         # listed: kept
    _doc(st, "strategy", "params_detail_20261207-1515", version=1, parts={})         # re-based since, old: deleted
    _doc(st, "strategy", "params_detail_20261213-1515", version=1, parts={})         # unused but recent: kept
    chunks, rep = HK.deletes(tmp_path / "hk", st, now)
    assert [o for c in chunks for o in c] == [{"op": "delete", "collection": "strategy", "doc_id": "params_detail_20261207-1515", "if_version": 1}]
    doc, line, warn = ST.report(st, None, now)
    assert not any("params_detail" in p for p in doc["largest"])


def test_the_dashboard_merges_the_report_the_same_way(tmp_path):
    import re, shutil, subprocess
    from engine import bigdoc as BD
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    html = (ROOT / "dashboard" / "index.html").read_text()
    m = re.search(r"const mergeBacktest = \(\) => \{.*?\n  \};", html, re.S)
    mp = re.search(r"const mergeParts = \(head, det\) => \{.*?\n  \};", html, re.S)   # Dec 5, 2026: shared with the params
    assert m and mp and 'db.doc("strategy/" + id).onSnapshot' in html
    rep = _report()
    head, details = BD.split(rep, "backtest_detail_1")
    js = ("const S = {}; let btHead = %s; const btDetail = %s;\n%s\n%s\nmergeBacktest(); const out = {...S.backtest}; delete out.detail_docs; console.log(JSON.stringify(out));"
          % (json.dumps(head), json.dumps({d["id"]: d for d in details}), mp.group(0), m.group(0)))
    f = tmp_path / "m.js"
    f.write_text(js)
    out = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:300]
    assert json.loads(out.stdout) == rep


# ----------------------------------------------------------------------------- what the first live split taught (Nov 28)

def _raw(d, coll, did, **fields):
    """A document as a run's export really writes it: the document itself, no wrapper and no version."""
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, **fields}))


def test_a_split_report_reads_back_whole_through_the_real_file_loader(tmp_path):
    """Nov 28, 2026: detail documents kept their content under "data"; the loader took that for an export wrapper,
    the merged report came back incomplete, the run's own read-back check caught it and put the report back."""
    from engine import bigdoc as BD, portfolio as PF
    rep = _report()
    head, details = BD.split(rep, "backtest_detail_20261129-0619")
    for d in [head] + details:
        assert not {"data", "fields", "doc", "document", "value"} & set(d)          # nothing the loader could unwrap
        _raw(tmp_path, "strategy", d["id"], **{k: v for k, v in d.items() if k != "id"})
    full, saved_head, docs = BD.load(PF.load_collection(tmp_path, "strategy"), "backtest")
    assert full == rep and set(docs) == {"backtest_detail_20261129-0619"}
    html = (ROOT / "dashboard" / "index.html").read_text()
    assert "Object.entries(d.parts)" in html and "Object.entries(d.data)" not in html and "!d.data" not in html


def test_housekeeping_pins_deletes_even_though_exported_files_carry_no_version(tmp_path, capsys, monkeypatch):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    monkeypatch.setattr(cal, "now_pt", lambda: now)
    hk = _hk(tmp_path / "hk", now)
    _raw(hk, "scans", "20270101-1405-postclose", started_at="2027-01-01T14:05:00-08:00")
    _raw(hk, "runs", "rt_old", at="2027-04-01T10:00:00-08:00")
    _raw(hk / "vault", "archive", "alerts-2027-04-09-01", kind="alerts", written="2027-04-09", rows=[{"id": "olda"}])
    _raw(hk, "alerts", "olda", created_at="2026-12-01T10:00:00-08:00")                 # archived earlier: delete
    _raw(hk, "alerts", "newb", created_at="2026-12-02T10:00:00-08:00", entry=10.5)     # to archive now
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "kept, no version" not in out and HK.VERSION_HOW in out
    ops = [w for c in json.loads((tmp_path / "o" / "writes.json").read_text()) for w in c]
    got = {(w["op"], w["collection"], w["doc_id"]): w.get("if_version") for w in ops}
    assert got == {("delete", "runs", "rt_old"): "VERSION_OF_runs/rt_old",        # the lone scan is among the newest 60: kept
                   ("set", "archive", "alerts-2027-04-10-01"): None,              # a new vault document: no version
                   ("set", "meta", "vault"): 2,                                   # the vault's tally
                   ("delete", "alerts", "olda"): "VERSION_OF_alerts/olda"}
    assert W.main(["show", str(tmp_path / "o" / "writes.json")]) == 0
    assert 'where an if_version reads "VERSION_OF_<collection>/<doc>", put in that document\'s version' in capsys.readouterr().out


# ----------------------------------------------------------------------------- research results a newer one has replaced

def _result(d, idea, stamp, verdict="watch", **extra):
    day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
    _raw(d, "research_results", f"{idea}-{stamp}", idea_id=idea, tested_at=f"{day}T15:30:00-08:00", verdict=verdict,
         train={"win_rate": 0.71, "trades": 400}, oos={"win_rate": 0.66, "trades": 120},
         by_condition={"x": "y" * 1500}, yearly={"x": "y" * 1000}, checks=["c" * 80] * 10, **extra)


def test_only_results_replaced_by_a_newer_one_and_older_than_90_days_are_archived(tmp_path):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)                # cut-off 2027-01-10
    hk, st = _hk(tmp_path / "hk", now), tmp_path / "st"
    _result(st, "R_A", "20261201-1530", "candidate")                     # replaced, old: archive
    _result(st, "R_A", "20261220-1016")                                  # replaced, old: archive
    _result(st, "R_A", "20270301-1016", "rejected")                      # the idea's latest: stays
    _result(st, "R_B", "20261105-1556")                                  # old but the only (latest) result of R_B: stays
    _result(st, "R_C", "20270201-1016"); _result(st, "R_C", "20270320-1016")      # replaced but younger than 90 days: stays
    assert sorted(HK.superseded_results(st, now)) == ["R_A-20261201-1530", "R_A-20261220-1016"]
    docs, dels, rep = HK.archive_results(hk, st, now)
    assert dels == [] and rep["archived"] == 2 and [d["id"] for d in docs] == ["results-2027-04-10-01"]
    row = AR.rows(docs[0])[0]
    assert row["id"] == "R_A-20261201-1530" and row["idea_id"] == "R_A" and row["verdict"] == "candidate"
    assert row["train"] == {"win_rate": 0.71, "trades": 400} and row["by_condition"] == {"x": "y" * 1500}   # whole
    _saved(hk, docs)
    docs2, dels2, rep2 = HK.archive_results(hk, st, now)
    assert docs2 == [] and [(d["doc_id"], d["if_version"]) for d in dels2] == [
        ("R_A-20261201-1530", "VERSION_OF_research_results/R_A-20261201-1530"),
        ("R_A-20261220-1016", "VERSION_OF_research_results/R_A-20261220-1016")]
    alerts_docs, alerts_dels, _ = HK.archive_alerts(hk, st, now)         # the two kinds never share documents
    assert alerts_docs == [] and alerts_dels == []


def test_nothing_is_archived_until_the_vault_is_read_back(tmp_path, capsys, monkeypatch):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    monkeypatch.setattr(cal, "now_pt", lambda: now)
    st = tmp_path / "st"
    _result(st, "R_A", "20260101-1530"); _result(st, "R_A", "20261201-1530")
    hk = _hk(tmp_path / "hk", now, read=False)
    HK.main(["--hk", str(hk), "--state", str(st), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "replaced research results older than 90 days: 1 found, 0 to archive in the vault, 0 already in the vault " \
           "to delete, 1 for the next runs" in out and "VAULT NOT READ" in out
    assert json.loads((tmp_path / "o" / "writes.json").read_text()) == []


def test_the_dashboard_reads_the_newest_research_first():
    html = (ROOT / "dashboard" / "index.html").read_text()
    assert 'db.collection("research").orderBy("created_at", "desc").limit(400)' in html
    assert 'db.collection("research_results").orderBy("tested_at", "desc").limit(600)' in html


# ----------------------------------------------------------------------------- the principles: every lesson, distilled

def test_the_weekly_run_distils_lessons_into_principles_that_every_run_reads(tmp_path, capsys, monkeypatch):
    import sys
    st = tmp_path / "st"
    _doc(st, "learning", "lessons", version=3, items=[_lesson(i) for i in range(5)], updated_at="x")
    monkeypatch.setattr(sys, "argv", ["lessons", "principles", "--state", str(st)])
    LS.main()
    shown = json.loads(capsys.readouterr().out)
    assert shown["principles"] == [] and len(shown["new_lessons"]) == 5 and shown["complete"]
    items = [{"topic": "operations", "principle": "Every archive is written to the vault before its record is deleted.",
              "evidence": "Dec 1, 2026 build"}]
    f = tmp_path / "p.json"
    f.write_text(json.dumps(items))
    monkeypatch.setattr(sys, "argv", ["lessons", "save-principles", "--state", str(st), "--file", str(f), "--out", str(tmp_path / "o")])
    LS.main()
    w = json.loads((tmp_path / "o" / "writes.json").read_text())
    assert [(x["collection"], x["doc_id"], x.get("if_version")) for x in w[0]] == [("learning", "principles", None)]
    assert W.problems(w) == []
    saved = LS.load_principles(st)
    assert saved["through"] == max(it["date"] for it in LS.load(st)["items"]) and len(saved["items"]) == 1
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["lessons", "principles", "--state", str(st)])
    LS.main()
    again = json.loads(capsys.readouterr().out)
    assert again["count"] == 1 and all(it["date"] >= saved["through"] for it in again["new_lessons"])   # only what is new
    src = (ROOT / "engine" / "research.py").read_text()
    assert 'res["principles"] = LS.principle_lines(LS.load_principles(state_dir))' in src


def test_principles_stay_bounded(tmp_path):
    ok = [{"topic": "grading", "principle": "x" * 500, "evidence": "e"}] * LS.PRINCIPLES_MAX
    assert LS.check_principles(ok) == [] and ST.doc_bytes({"items": ok}) <= LS.PRINCIPLES_MAX_BYTES
    assert any("at most 80" in b for b in LS.check_principles(ok + ok[:1]))
    assert any("20-600" in b for b in LS.check_principles([{"topic": "grading", "principle": "short"}]))
    assert any("topic must be" in b for b in LS.check_principles([{"topic": "misc", "principle": "a long enough principle here"}]))
    assert LS.check_principles([]) != []


def test_a_document_that_moves_its_own_overflow_out_is_not_projected_to_the_limit(tmp_path):
    """Dec 7, 2026: the review said learning/lessons (144 KB) would reach the limit in 13 days, but at
    lessons.ROLL_AT its older lessons move to learning/lessons_NNN. Reported only at 70%: the move failed."""
    assert ST.CAPPED_DOCS["learning/lessons"][0] == LS.ROLL_AT
    hist = [{"d": "2026-12-01", "b": 5_000_000, "n": 900, "big": {"learning/lessons": 90_000}}]
    st = _state(tmp_path)
    _doc(st, "learning", "lessons", pad="x" * 144_000)                                     # +54 KB in 14 days
    assert not [w for w in ST.report(st, {"history": hist}, NOW)[2] if "learning/lessons" in w]
    _doc(st, "learning", "lessons", pad="x" * 185_000)                                     # past 70%: the roll failed
    assert [w for w in ST.report(st, {"history": hist}, NOW)[2] if "learning/lessons is 185 KB" in w]



def test_the_parameters_document_is_kept_under_its_split_line_by_the_review_so_it_is_not_a_storage_alarm(tmp_path):
    """Dec 8, 2026: the review said strategy/params was 182 KB (71%) and would reach the limit in 22 days, but the
    daily review re-bases it past bigdoc.PARAMS_SPLIT_AT. Reported only when it is 10% past that line."""
    from engine import bigdoc as BD
    assert ST.CAPPED_DOCS["strategy/params"][0] == BD.PARAMS_SPLIT_AT
    hist = [{"d": "2026-12-01", "b": 5_000_000, "n": 900, "big": {"strategy/params": 145_000}}]
    st = _state(tmp_path)
    _doc(st, "strategy", "params", pad="x" * 182_000)
    assert not [w for w in ST.report(st, {"history": hist}, NOW)[2] if "strategy/params" in w]
    _doc(st, "strategy", "params", pad="x" * 225_000)                                     # the re-base did not run
    w = [w for w in ST.report(st, {"history": hist}, NOW)[2] if "strategy/params" in w]
    assert w and "above the 200 KB it keeps itself under" in w[0] and "that move did not run" in w[0]
