"""Dec 3, 2026: a daily review counts as done only when it reached its last step. The backup check used to accept the
journal document, which is written at step 5 of 8: a review that stopped after it lost the day's research, promotion
check, lessons and weak-spot work, and nothing noticed. And a run now records whether the engine copy it loaded
matches the published one."""
import datetime as dt
import json
import pathlib
import shutil

from engine import docs as DC
from engine import version as V

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENTRY = ("## 2026-12-03 · Daily learning review\n\nshadow 178/192 (93%)\n\n**Weak spots and opportunities**: none today\n\n"
         "**Research (4 tests)**: ...\n\nPromotion check: nothing promoted.\n\nNew lessons: 2 (registry now 126).\n")


def test_the_last_step_marks_the_day_finished(tmp_path):
    doc, ver, exists = DC.review_mark(None, [ENTRY], dt.date(2026, 12, 3), dt.datetime(2026, 12, 3, 15, 58))
    assert (ver, exists) == (None, False) and doc["id"] == "review_log" and doc["since"] == "2026-12-03"
    assert doc["days"]["2026-12-03"] == {"finished_at": "2026-12-03T15:58:00", "research": True, "research_tests": 4,
                                         "weak_spots": True, "lessons": True, "promotion": True}
    # the next day: the same document, pinned to its version, and only the last REVIEW_LOG_DAYS days are kept
    st = tmp_path / "state" / "learning"
    st.mkdir(parents=True)
    old = dict(doc, days={**{(dt.date(2026, 9, 1) + dt.timedelta(days=i)).isoformat(): {"finished_at": "x"} for i in range(60)}, **doc["days"]})
    (st / "review_log.json").write_text(json.dumps({"data": old, "version": 7}))
    doc2, ver2, exists2 = DC.review_mark(tmp_path / "state", [ENTRY.replace("12-03", "12-04")], dt.date(2026, 12, 4))
    assert (ver2, exists2) == (7, True) and doc2["since"] == "2026-12-03"
    assert len(doc2["days"]) == DC.REVIEW_LOG_DAYS and {"2026-12-03", "2026-12-04"} <= set(doc2["days"])
    # an entry that is not a daily review's (the weekly recalibration, a chat note) marks nothing
    assert DC.review_mark(None, ["## 2026-12-05 · Weekly recalibration\n\nkept"], dt.date(2026, 12, 5)) is None


def test_the_docs_step_saves_the_mark_with_its_other_writes(tmp_path, capsys):
    entry = tmp_path / "entry.md"
    entry.write_text(ENTRY)
    DC.main(["daily", "--entry", str(entry), "--out", str(tmp_path / "o"), "--files", str(tmp_path / "f"), "--today", "2026-12-03"])
    writes = [w for chunk in json.loads((tmp_path / "o" / "writes.json").read_text()) for w in chunk]
    mark = [w for w in writes if w["collection"] == "learning" and w["doc_id"] == "review_log"]
    assert len(mark) == 1 and "if_version" not in mark[0]                     # new document: a plain set
    assert "2026-12-03" in json.loads(pathlib.Path(mark[0]["file_path"]).read_text())["days"]
    assert "DATABASE WRITES" in capsys.readouterr().out


def test_the_next_review_reports_a_review_that_did_not_finish():
    days = ["2026-12-02", "2026-12-03", "2026-12-04"]
    ok = {"finished_at": "x", "research": True, "weak_spots": True, "lessons": True, "promotion": True}
    assert DC.unfinished_review(None, days, "2026-12-04") is None            # before the log exists: nothing to say
    log = {"since": "2026-12-03", "days": {"2026-12-03": ok}}
    assert DC.unfinished_review(log, days, "2026-12-04") is None
    assert DC.unfinished_review(log, days, "2026-12-03") is None             # Dec 2 was before the log began
    miss = DC.unfinished_review({"since": "2026-12-03", "days": {}}, days, "2026-12-04")
    assert miss.startswith("Review check: the daily review of 2026-12-03 did not run or did not reach its last step")
    assert "Today's review covers it" in miss and "Nothing for you to do." in miss
    part = DC.unfinished_review({"since": "2026-12-03", "days": {"2026-12-03": dict(ok, research=False, weak_spots=False)}}, days, "2026-12-04")
    assert "finished, but its journal entry has no word of the research results, the weak spots" in part
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "DOCS_.unfinished_review(" in src and 'journal["universe_warning"] = " ".join(x for x in [journal.get("universe_warning"), miss] if x)' in src


def test_a_catch_up_review_covers_the_session_it_made_up_for(tmp_path, monkeypatch):
    """Dec 14, 2026: Friday Dec 11's review did not run (nothing saved that afternoon); it was run on Saturday Dec 12
    and marked under Saturday's date, so Monday's review reported Friday as never reviewed and the owner got the
    alarm for a problem that had been fixed two days earlier."""
    ok = {"finished_at": "x", "research": True, "weak_spots": True, "lessons": True, "promotion": True}
    days = ["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14"]
    log = {"since": "2026-12-03", "days": {"2026-12-10": ok, "2026-12-12": ok}}      # the live log on Dec 14
    assert DC.unfinished_review(log, days, "2026-12-14") is None                      # Saturday's catch-up covers Friday
    assert DC.unfinished_review({"since": "2026-12-03", "days": {"2026-12-10": ok}}, days, "2026-12-14").startswith(
        "Review check: the daily review of 2026-12-11 did not run")                   # a real gap is still reported
    part = DC.unfinished_review({"since": "2026-12-03", "days": {"2026-12-12": dict(ok, lessons=False)}}, days, "2026-12-14")
    assert "the lessons" in part                                                      # and a catch-up missing a part too
    # from now on the mark goes on the session the review covers, with the day it was made up
    sat = dt.datetime(2026, 12, 12, 12, 12, tzinfo=DC.cal.PT)
    doc, _, _ = DC.review_mark(None, [ENTRY], DC.cal.last_completed_session(sat), now=sat)
    assert doc["days"]["2026-12-11"]["caught_up_on"] == "2026-12-12" and "2026-12-12" not in doc["days"]
    mon = dt.datetime(2026, 12, 14, 15, 27, tzinfo=DC.cal.PT)
    doc, _, _ = DC.review_mark(None, [ENTRY], DC.cal.last_completed_session(mon), now=mon)
    assert "caught_up_on" not in doc["days"]["2026-12-14"]                            # an ordinary review: today
    assert "today or cal.last_completed_session()" in (ROOT / "engine" / "docs.py").read_text()


def test_a_missed_review_is_covered_by_the_next_one_and_reported_once():
    """Dec 14, 2026 (the owner: is another scheduled task really needed? no). The next review covers a session whose
    review never ran: it says so once, marks the session, and no later review reports it again."""
    ok = {"finished_at": "x", "research": True, "weak_spots": True, "lessons": True, "promotion": True}
    days = ["2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]
    log = {"since": "2026-12-03", "days": {"2026-12-10": ok}}
    msg = DC.unfinished_review(log, days, "2026-12-14")                               # Monday's review: Friday was missed
    assert "2026-12-11" in msg and "Today's review covers it" in msg and "Tell Claude" not in msg
    import tempfile, os
    with tempfile.TemporaryDirectory() as st:
        os.makedirs(os.path.join(st, "learning"))
        with open(os.path.join(st, "learning", "review_log.json"), "w") as f:
            json.dump({"id": "review_log", "data": dict(log, id="review_log"), "version": 3}, f)
        mon = dt.datetime(2026, 12, 14, 15, 27, tzinfo=DC.cal.PT)
        doc, ver, exists = DC.review_mark(st, [ENTRY], dt.date(2026, 12, 14), now=mon)
    assert exists and doc["days"]["2026-12-11"]["covered_by"] == "2026-12-14" and doc["days"]["2026-12-11"]["missed"]
    assert "covered_by" not in doc["days"]["2026-12-14"] and "covered_by" not in doc["days"]["2026-12-10"]
    assert DC.unfinished_review(doc, days, "2026-12-15") is None                      # Tuesday: Monday finished
    assert DC.unfinished_review(doc, ["2026-12-10", "2026-12-11"], "2026-12-12") is None   # and Friday is not reported twice
    assert not (ROOT / "ops" / "generated" / "catchup_learning.md").exists()          # no separate task for this


def test_the_backup_check_asks_for_the_finished_mark_and_runs_an_unfinished_review_again():
    gen = ROOT / "ops" / "generated"
    b = (gen / "backup_learning.md").read_text()
    assert 'collection "learning", doc_id "review_log"' in b and "AND it finished" in b
    assert "A review with a journal document and no finished mark is still running or stopped part-way" in b
    assert "until it shows up or 45 minutes have passed" in b
    assert "today's daily review ran and finished (journal <its id>)." in b
    for other in ("backup_premarket", "backup_preclose", "backup_postclose", "backup_weekly", "backup_weekend"):
        t = (gen / f"{other}.md").read_text()
        assert "until it shows up or 20 minutes have passed" in t and "review_log" not in t and "{WAIT_MIN}" not in t
    learn = (gen / "learning.md").read_text()
    assert '"account_room" says where a new strategy can add to the account' in learn
    assert "every weakness and every unused opportunity" in learn and '"Weak spots and opportunities"' in learn
    assert 'the "Performance:", "Week check:", "Account:" and "Free slots:" lines from insights' in learn
    assert "The number of positions, the position size and the risk per trade are my settings" in learn
    assert b.rstrip().endswith(learn.rstrip()[-400:])                          # the backup carries the review's own text


def test_a_run_records_whether_its_engine_copy_is_the_published_one(tmp_path):
    assert V.verify() is None                                                 # the repo has no manifest beside its files
    root = tmp_path / "copy"
    shutil.copytree(ROOT / "engine", root / "engine", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "engine" / "MANIFEST.json").write_text(json.dumps({"fingerprint": V.fingerprint(root)}))
    assert V.verify(root) == {"matches_published": True, "published": V.fingerprint(root)}
    (root / "engine" / "vault.py").write_text((root / "engine" / "vault.py").read_text() + "\n# an older copy\n")
    assert V.verify(root)["matches_published"] is False
    (root / "engine" / "vault.py").rename(root / "engine" / "vault.py.txt")    # a file that was never renamed back
    v = V.verify(root)
    assert v["matches_published"] is False and v["not_renamed"] == ["vault.py.txt"]
    (root / "engine" / "MANIFEST.json").write_text("not json")
    assert V.verify(root) is None                                             # never stops a run
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert 'journal["engine"] = _ver.info()' in src


def test_a_mixed_engine_copy_is_loaded_again_before_anything_runs(tmp_path, capsys):
    from engine import export as EX
    assert EX.engine_check() is None                                          # the repository itself: nothing to say
    root = tmp_path / "copy"
    shutil.copytree(ROOT / "engine", root / "engine", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "engine" / "MANIFEST.json").write_text(json.dumps({"fingerprint": V.fingerprint(root)}))
    assert EX.engine_check(root) is None                                      # a whole copy: nothing printed
    want = V.fingerprint(root)
    (root / "engine" / "vault.py").rename(root / "engine" / "vault.py.txt")
    line = EX.engine_check(root)
    assert line.startswith("ENGINE CHECK: the engine copy this run loaded is not the published one")
    assert "(still named vault.py.txt)" in line and "load the engine again exactly as setup step 1a says" in line
    assert f"did not match the published one ({want})" in line and "add this sentence to ISSUES" in line
    EX.main(["plan", "scan", "--artifact", "u", "--out", str(tmp_path / "o")])
    assert capsys.readouterr().out.startswith("EXPORT PLAN (scan)")           # from the repository the plan starts as before
