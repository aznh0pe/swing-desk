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

from engine import calendar as cal
from engine import export as EX
from engine import housekeep as HK
from engine import lessons as LS
from engine import storage as ST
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
    assert arch["doc_id"] == "lessons_001" and "if_version" not in arch and head["if_version"] == "VERSION_OF_learning/lessons"
    assert W.problems(rolled[0]) == []
    all_now = LS.load(st)
    assert len(all_now["items"]) == 145 + 13 and all_now["_shards"] == ["lessons_001"]
    assert [it["lesson"] for it in all_now["items"][:145]] == [it["lesson"] for it in items]      # order kept, nothing lost
    head_doc = json.loads((st / "learning" / "lessons.json").read_text())
    arch_doc = json.loads((st / "learning" / "lessons_001.json").read_text())
    assert head_doc["archives"] == ["lessons_001"] and head_doc["count"] == 158
    assert ST.doc_bytes(head_doc) < 80_000 and ST.doc_bytes(arch_doc) < ST.DOC_SAFE
    assert len(arch_doc["items"]) + len(head_doc["items"]) == 158
    assert "older lessons moved to learning/lessons_001" in capsys.readouterr().out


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
    assert "Object.keys(S.learning || {}).filter((k) => /^lessons(_\\d{3})?$/.test(k)).flatMap((k) => S.learning[k].items || [])" in html
    assert 'db.collection("learning").limit(60)' in html


# ----------------------------------------------------------------------------- old alerts: archive, then delete

def _alert(d, i, day, version=3, **extra):
    _doc(d, "alerts", f"e_{day}_T{i:03d}_R_A_VERY_LONG_STRATEGY_NAME_THAT_GOES_ON_AND_ON_FOR_EVER", version=version,
         created_at=f"{day}T14:06:00-08:00", ticker=f"T{i:03d}", entry=27.91, stop=26.2, target=28.59, grade="A+", status="expired",
         valid_for=day, features={"rsi2": 42.3, "vix": 24.1}, order="Buy LIMIT $27.91, day order ... " * 6, why=["a long reason"] * 6, **extra)


def _hk(tmp, now):
    (tmp / EX.MARKER).parent.mkdir(parents=True, exist_ok=True)
    (tmp / EX.MARKER).write_text(json.dumps({"archive_months": EX.archive_months(now.date())}))
    return tmp


def test_the_plan_asks_for_old_alerts_only_once_any_exist():
    early = [c for c in EX.plan("housekeeping", URL, "/tmp/x", dt.date(2026, 12, 15))[0]]
    assert not any('"alerts"' in c or '"archive"' in c for c in early)
    late, marker = EX.plan("housekeeping", URL, "/tmp/x", dt.date(2027, 4, 10))
    old = [c for c in late if 'collection "alerts"' in c]
    assert len(old) == 1 and '{"field": "created_at", "op": "<", "value": "2026-12-11"}' in old[0] and '"limit": 100' in old[0]
    assert [m for m in ("2026-12", "2026-11", "2026-10") if any(f'"value": "{m}"' in c and 'collection "archive"' in c for c in late)] \
        == ["2026-12", "2026-11", "2026-10"] == marker["archive_months"]
    learn = EX.plan("learning", URL, "/tmp/x", dt.date(2026, 12, 15))[0]
    assert any('collection "journal"' in c and '"value": "2026-12-01"' in c for c in learn)


def test_an_old_alert_is_archived_first_and_deleted_only_once_its_row_is_read_back(tmp_path):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)                # cut-off 2026-12-11
    hk = _hk(tmp_path / "hk", now)
    for i in range(3):
        _alert(hk, i, "2026-12-01")
    _alert(hk, 9, "2026-12-20")                                          # younger than the cut-off: untouched
    docs, dels, rep = HK.archive_alerts(hk, None, now)
    assert dels == [] and rep["archived"] == 3 and len(docs) == 1        # run 1: archive only
    part, ver = docs[0]
    assert part["id"] == "alerts-2026-12-01" and ver is None and part["month"] == "2026-12" and part["count"] == 3
    row = part["rows"][0]
    assert row["id"].startswith("e_2026-12-01_T000_R_A_VERY_LONG") and row["entry"] == 27.91 and row["features"] == {"rsi2": 42.3, "vix": 24.1}
    assert "order" not in row and "why" not in row and ST.doc_bytes(row) < 0.45 * 2000
    _doc(hk, "archive", part["id"], version=1, **{k: v for k, v in part.items() if k != "id"})   # it is now in the database
    _alert(hk, 5, "2026-12-02")                                          # a newly old alert on run 2
    docs2, dels2, rep2 = HK.archive_alerts(hk, None, now)
    assert sorted(d["doc_id"][13:17] for d in dels2) == ["T000", "T001", "T002"] and all(d["if_version"] == 3 for d in dels2)
    assert rep2["archived"] == 1 and docs2[0][1] == 1 and docs2[0][0]["count"] == 4             # same part, pinned to its version


def test_an_alert_an_open_trade_points_to_and_one_without_its_archive_stay_whole(tmp_path):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    hk, st = _hk(tmp_path / "hk", now), tmp_path / "st"
    _alert(hk, 1, "2026-12-01")
    _alert(hk, 2, "2026-09-01")                                          # its month's archive was not exported today
    _doc(st, "trades", "t1", status="open", alert_id="e_2026-12-01_T001_R_A_VERY_LONG_STRATEGY_NAME_THAT_GOES_ON_AND_ON_FOR_EVER")
    docs, dels, rep = HK.archive_alerts(hk, st, now)
    assert docs == [] and dels == [] and rep["waiting"] == 1 and rep["archived"] == 0


def test_a_month_continues_in_a_new_part_and_the_writes_pass_the_check(tmp_path, capsys, monkeypatch):
    now = dt.datetime(2027, 4, 10, 15, 30, tzinfo=cal.PT)
    monkeypatch.setattr(cal, "now_pt", lambda: now)
    hk = _hk(tmp_path / "hk", now)
    rows = [{"id": f"old{i}", "pad": "x" * 1000} for i in range(140)]
    base = {"id": "alerts-2026-12-01", "kind": "alerts", "month": "2026-12", "part": 1}
    rows.append({"id": "fill", "pad": "x" * (HK.ARCHIVE_PART - 500 - ST.doc_bytes({**base, "rows": rows}))})   # room for one more row
    _doc(hk, "archive", "alerts-2026-12-01", version=7, kind="alerts", month="2026-12", part=1, rows=rows)
    _doc(hk, "alerts", "old0", version=2, created_at="2026-12-01T10:00:00-08:00")              # archived earlier: delete
    for i in range(4):
        _alert(hk, i, "2026-12-03")
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "alerts older than 120 days: 5 found, 4 to archive, 1 already archived to delete" in out
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    sets = [c[0] for c in chunks if c[0]["op"] == "set"]
    assert [(s["doc_id"], s.get("if_version")) for s in sets] == [("alerts-2026-12-01", 7), ("alerts-2026-12-02", None)]
    assert all(len(c) == 1 for c in chunks if c[0]["op"] == "set")                             # one archive document a chunk
    assert [c for c in chunks if c[0]["op"] == "delete"] == [[{"op": "delete", "collection": "alerts", "doc_id": "old0", "if_version": 2}]]
    assert W.main(["check", str(tmp_path / "o" / "writes.json")]) == 0
    for s in sets:
        assert ST.doc_bytes(json.loads(pathlib.Path(s["file_path"]).read_text())) < ST.DOC_SAFE
