"""Dec 1, 2026 (the owner: every lesson kept forever, all the learnings, data and documentation retained, no end date):
the live memory and the money lived only in the dashboard's database. Now housekeeping copies them whole into the
vault every week (and everything, the research log included, in the first week of each month), every lesson document
that leaves learning/lessons gets a vault copy, and the vaults hand over to the next one every year by themselves."""
import datetime as dt
import json
import pathlib
import sys

from engine import archive as AR
from engine import backup as BK
from engine import calendar as cal
from engine import export as EX
from engine import housekeep as HK
from engine import lessons as LS
from engine import vault as VT
from engine import writes as W


def _doc(d, coll, did, version=1, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": version}))


def _state(st):
    _doc(st, "learning", "lessons", items=[{"date": "2026-11-20", "lesson": "a lesson kept forever"}])
    _doc(st, "learning", "principles", items=[{"topic": "grading", "principle": "win rate first"}])
    _doc(st, "learning", "stats", months={"2026-11": {"a": 1}})
    _doc(st, "config", "settings", capital=5000)
    _doc(st, "strategy", "params", params={"strategies": {"X": {}}})
    _doc(st, "strategy", "backtest", big="x" * 1000)
    _doc(st, "strategy", "backtest_detail_20261129-0641", parts={})
    _doc(st, "trades", "t_open", status="open", opened_at="2026-06-01T10:00:00-07:00")
    _doc(st, "trades", "t_recent", status="closed", opened_at="2026-11-02", closed_at="2026-11-20")
    _doc(st, "trades", "t_old", status="closed", opened_at="2026-06-01", closed_at="2026-06-10")
    _doc(st, "ledger", "l_recent", date="2026-11-20", amount=10)
    _doc(st, "ledger", "l_old", date="2026-06-10", amount=5)
    _doc(st, "research", "R_A", label="idea")
    _doc(st, "archive", "research_index-01", kind="research_index", rows=[])
    return st


def _read(hk, docs=(), vault="vault"):
    _doc(pathlib.Path(hk) / "vault", "meta", "vault", 3, name="Swing Desk Vault 1")
    for d in docs:
        _doc(pathlib.Path(hk) / vault, "archive", d["id"], 1, **{k: v for k, v in d.items() if k != "id"})


def test_a_weekly_backup_holds_the_memory_and_the_money_and_the_monthly_one_everything(tmp_path):
    st, hk = _state(tmp_path / "st"), tmp_path / "hk"
    _read(hk)
    week = dt.datetime(2026, 12, 15, 15, 30, tzinfo=cal.PT)
    docs, rep = BK.make(hk, st, week, set())
    ids = {r["id"] for d in docs for r in AR.rows(d)}
    assert rep["due"] and not rep["monthly"] and [d["id"] for d in docs] == ["backup-2026-12-15-01"]
    assert ids == {"learning/lessons", "learning/principles", "learning/stats", "config/settings", "strategy/params",
                   "trades/t_open", "trades/t_recent", "ledger/l_recent",
                   "history/backtest-2026-12-15"}        # the report's digest; no whole report, no old money, no research
    lessons = next(r for d in docs for r in AR.rows(d) if r["id"] == "learning/lessons")
    assert lessons["doc"]["items"][0]["lesson"] == "a lesson kept forever"        # whole
    month = dt.datetime(2027, 1, 4, 15, 30, tzinfo=cal.PT)
    docs, rep = BK.make(hk, st, month, set())
    ids = {r["id"] for d in docs for r in AR.rows(d)}
    assert rep["monthly"] and {"trades/t_old", "ledger/l_old", "research/R_A", "archive/research_index-01"} <= ids
    assert "strategy/backtest" in ids and "history/backtest-2027-01-04" in ids   # once a month the report whole
    assert all(d["collections"] for d in docs) and all("_date" not in r for d in docs for r in AR.rows(d))


def test_one_backup_a_week_and_none_when_the_vault_was_not_read(tmp_path):
    st, hk = _state(tmp_path / "st"), tmp_path / "hk"
    now = dt.datetime(2026, 12, 15, 15, 30, tzinfo=cal.PT)
    assert BK.make(hk, st, now, set())[0] == []                                   # vault not read: nothing
    _read(hk, [{"id": "backup-2026-12-10-01", "kind": "backup", "written": "2026-12-10", "rows": []}])
    assert BK.make(hk, st, now, set())[0] == []                                   # one 5 days ago: not due
    assert BK.make(hk, st, now + dt.timedelta(days=1), set())[0] != []            # 6 days ago: due again


def test_restore_rebuilds_every_document_from_the_newest_copy(tmp_path):
    st, hk = _state(tmp_path / "st"), tmp_path / "hk"
    _read(hk)
    first, _ = BK.make(hk, st, dt.datetime(2027, 1, 4, 15, 30, tzinfo=cal.PT), set())
    _doc(st, "learning", "lessons", items=[{"date": "2027-01-08", "lesson": "a newer lesson"}])
    later, _ = BK.make(hk, st, dt.datetime(2027, 1, 11, 15, 30, tzinfo=cal.PT), set())
    src = tmp_path / "vault_export"
    for d in first + later:
        _doc(src / "archive", "", d["id"], 1, **{k: v for k, v in d.items() if k != "id"})
    rep = BK.restore(src, tmp_path / "restored")
    out = tmp_path / "restored" / "docs"
    assert json.loads((out / "learning" / "lessons.json").read_text())["items"][0]["lesson"] == "a newer lesson"
    assert json.loads((out / "trades" / "t_old.json").read_text())["closed_at"] == "2026-06-10"   # from the monthly copy
    assert json.loads((out / "research" / "R_A.json").read_text())["label"] == "idea"
    assert rep["as_of"] == "2027-01-11" and "strategy" in rep["collections"]
    assert W.main(["check", str(tmp_path / "restored" / "writes.json")]) == 0


def test_housekeeping_sends_the_backup_to_the_current_vault_and_counts_it(tmp_path, capsys, monkeypatch):
    now = dt.datetime(2026, 12, 16, 15, 30, tzinfo=cal.PT)
    monkeypatch.setattr(cal, "now_pt", lambda: now)
    st, hk = _state(tmp_path / "st"), tmp_path / "hk"
    _read(hk)
    HK.main(["--hk", str(hk), "--state", str(st), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "weekly backup of the desk's memory and money: 9 documents in 1 vault document(s)" in out   # 8 documents and the report's digest
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    vault = [w for c in chunks for w in c if w.get("url")]
    assert [(w["collection"], w["doc_id"]) for w in vault] == [("archive", "backup-2026-12-16-01"), ("meta", "vault")]
    assert all(w["url"] == VT.current(now.date())["url"] for w in vault)
    meta = json.loads(pathlib.Path(vault[1]["file_path"]).read_text())
    assert meta["tally"]["by_kind"]["backup"] > 0
    assert W.main(["check", str(tmp_path / "o" / "writes.json")]) == 0


def test_every_lesson_document_that_leaves_the_registry_is_copied_to_the_vault(tmp_path, monkeypatch, capsys):
    st = tmp_path / "st"
    items = [{"date": "2026-11-01", "topic": "operations", "lesson": f"Lesson {i}: " + "w%03d " % i * 180, "evidence": "e"}
             for i in range(160)]
    _doc(st, "learning", "lessons", version=9, items=items, updated_at="x")
    monkeypatch.setattr(sys, "argv", ["lessons", "add", "--state", str(st), "--out", str(tmp_path / "o"), "--topic",
                                      "operations", "--lesson", "A brand new lesson about keeping every lesson forever.", "--evidence", "t"])
    LS.main()
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    assert len(chunks) == 2 and chunks[1][0]["url"] == VT.current()["url"] and chunks[1][0]["doc_id"].startswith("lessons-lessons_")
    copy = json.loads(pathlib.Path(chunks[1][0]["file_path"]).read_text())
    shard = json.loads(pathlib.Path(chunks[0][0]["file_path"]).read_text())
    assert [r["lesson"] for r in AR.rows(copy)] == [it["lesson"] for it in shard["items"]] and copy["kind"] == "lessons"
    assert W.problems(chunks) == []
    assert "with a copy in the vault" in capsys.readouterr().out


def test_in_january_housekeeping_reads_back_last_years_vault_too(tmp_path):
    calls = EX.plan("housekeeping", "U", "/tmp/x", dt.date(2028, 1, 3))[0]
    v1, v2 = VT.VAULTS[0]["url"], VT.VAULTS[1]["url"]
    assert any(v2 in c and 'out_dir "/tmp/x/vault"' in c and '"meta"' in c for c in calls)
    assert any(v1 in c and 'out_dir "/tmp/x/vault_1"' in c and '"archive"' in c for c in calls)
    hk = tmp_path / "hk"
    _read(hk)                                                                     # this year's vault: empty
    _doc(hk / "vault_1", "archive", "alerts-2027-12-30-01", 1, kind="alerts", written="2027-12-30", rows=[{"id": "old_alert"}])
    _doc(hk, "alerts", "old_alert", 4, created_at="2027-08-01T10:00:00-07:00")
    docs, dels, rep = HK.archive_alerts(hk, None, dt.datetime(2028, 1, 3, 15, 30, tzinfo=cal.PT))
    assert docs == [] and [(d["doc_id"], d["if_version"]) for d in dels] == [("old_alert", 4)]
