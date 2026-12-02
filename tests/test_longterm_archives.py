"""Dec 1, 2026 (the owner: build for many years ahead, no end date, never hit a limit): the journal and the research log
were kept whole forever, and the daily review exported the whole research log every day. Now every archive is
lossless and compressed and lives in the vault (a separate database, engine/vault.py), old journal documents and
settled research ideas leave the live collections only once the vault is read back holding them, and a small
research index in the dashboard keeps every idea ever tested visible to duplicate checks, re-tests and the queue."""
import datetime as dt
import json
import pathlib

from engine import archive as AR
from engine import calendar as cal
from engine import export as EX
from engine import housekeep as HK
from engine import research as RS


def _raw(d, coll, did, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, **fields}))


def _hk(tmp, now):
    """Housekeeping's export folder after the vault was read (its description is there)."""
    _raw(tmp / "vault", "meta", "vault", name="Swing Desk Vault 1")
    return tmp


def _saved(d, doc):
    """The archive document as the next run's export holds it (it is in the database now)."""
    _raw(d, "archive", doc["id"], **{k: v for k, v in doc.items() if k != "id"})


def _in_vault(hk, doc):
    """A vault document as the next run's read-back of the vault holds it."""
    _saved(pathlib.Path(hk) / "vault", doc)


def test_archives_are_lossless_and_compressed():
    rows = [{"id": f"e{i}", "ticker": "T", "order": "Buy LIMIT $27.91, day order " * 8, "features": {"rsi2": i}} for i in range(300)]
    doc = AR.with_rows({"id": "alerts-2027-01-01", "kind": "alerts"}, rows)
    assert AR.rows(doc) == rows and AR.ids(doc) == {f"e{i}" for i in range(300)}
    assert len(json.dumps(doc)) * 4 < len(json.dumps(rows))           # several times smaller, nothing dropped
    assert AR.rows({"rows": rows[:2]}) == rows[:2]                    # format 1 is still read


def test_old_journal_documents_are_archived_whole_then_deleted_once_read_back(tmp_path):
    now = dt.datetime(2027, 5, 1, 15, 30, tzinfo=cal.PT)                 # cut-off 2027-01-01
    hk = _hk(tmp_path / "hk", now)
    _raw(hk, "journal", "2026-12-01-1513", date="2026-12-01", notes="n" * 3000, insights=["i"] * 20)
    _raw(hk, "journal", "2026-12-02-1513", date="2026-12-02", notes="m")
    _raw(hk, "journal", "2027-02-01-1513", date="2027-02-01")          # young: stays
    docs, dels, rep = HK.archive_journal(hk, None, now)
    assert dels == [] and rep["archived"] == 2 and [d["id"] for d in docs] == ["journal-2027-05-01-01"]
    assert AR.rows(docs[0])[0]["notes"] == "n" * 3000                    # whole
    _in_vault(hk, docs[0])
    docs2, dels2, _ = HK.archive_journal(hk, None, now)
    assert docs2 == [] and sorted(d["doc_id"] for d in dels2) == ["2026-12-01-1513", "2026-12-02-1513"]
    assert all(d["if_version"].startswith("VERSION_OF_journal/") for d in dels2)


def _idea(st, iid, created="2026-06-01", **kw):
    _raw(st, "research", iid, label=f"Idea {iid}", family="mr", created_at=f"{created}T15:00:00-07:00",
         spec={"id": iid, "label": f"Idea {iid}", "conditions": ["rsi2 < 10"], "entry": {"kind": "close"}}, signature=f"sig-{iid}", **kw)


def _res(st, iid, day, verdict="rejected"):
    rid = f"{iid}-{day.replace('-', '')}-1530"
    _raw(st, "research_results", rid, idea_id=iid, tested_at=f"{day}T15:30:00-07:00", verdict=verdict, label=f"Idea {iid}",
         path={"status": "rule"}, oos={"win_rate": 0.6}, yearly={"x": "y" * 2000}, checks=["c" * 80] * 10)
    return rid


def test_settled_ideas_leave_the_log_and_the_engine_still_sees_them(tmp_path):
    now = dt.datetime(2027, 6, 1, 15, 30, tzinfo=cal.PT)                 # cut-off 2026-12-03
    hk, st = _hk(tmp_path / "hk", now), tmp_path / "st"
    _idea(st, "R_OLD"); _res(st, "R_OLD", "2026-11-20"); old_latest = _res(st, "R_OLD", "2026-11-25")
    _idea(st, "R_CAND"); _res(st, "R_CAND", "2026-11-20", "candidate")          # a candidate stays (promotion reads it)
    _idea(st, "R_LIVE"); _res(st, "R_LIVE", "2026-11-20")                       # trades: stays
    _raw(st, "strategy", "params", params={"custom": {"R_LIVE": {}}, "strategies": {}})
    _idea(st, "R_NEW"); _res(st, "R_NEW", "2027-05-20")                         # tested recently: stays
    _idea(st, "R_QUEUED")                                                       # never tested: stays in the queue
    vault, dash, dash_v, dels, rep = HK.archive_research(hk, st, now)
    assert dels == [] and rep["archived"] == 1
    assert [d["id"] for d in vault] == ["research-2027-06-01-01"] and [(d["id"], v) for d, v in dash_v] == [("research_index-01", None)]
    cold = AR.rows(vault[0])[0]                                                 # in the vault: everything, whole
    assert cold["id"] == f"R_OLD|{old_latest}" and cold["idea_id"] == "R_OLD" and len(cold["results"]) == 2
    assert cold["results"][0]["yearly"] == {"x": "y" * 2000} and cold["idea"]["label"] == "Idea R_OLD"
    idx = AR.rows(dash[0])[0]                                                   # in the dashboard: the index row
    assert idx["id"] == "R_OLD" and idx["latest"]["id"] == old_latest and "yearly" not in idx["latest"]
    assert idx["idea"]["spec"]["conditions"] == ["rsi2 < 10"] and idx["idea"]["signature"] == "sig-R_OLD"
    _in_vault(hk, vault[0])
    _saved(hk, dash[0]); _saved(st, dash[0])                                    # the review's export carries the index
    vault2, dash2, _, dels2, _ = HK.archive_research(hk, st, now)
    assert vault2 == [] and dash2 == [] and sorted((d["collection"], d["doc_id"]) for d in dels2) == [
        ("research", "R_OLD"), ("research_results", "R_OLD-20261120-1530"), ("research_results", old_latest)]
    # the log after the deletes: the engine still sees R_OLD through the index
    (st / "research" / "R_OLD.json").unlink()
    for f in (st / "research_results").glob("R_OLD-*"):
        f.unlink()
    ideas, results = RS.load_ideas(st), RS.load_results(st)
    assert ideas["R_OLD"]["archived"] and ideas["R_OLD"]["spec"]["conditions"] == ["rsi2 < 10"]
    assert RS.latest_results(results)["R_OLD"]["verdict"] == "rejected"
    assert any(sp.get("id") == "R_OLD" for sp in RS.retest_specs(st, now=now))   # and it is still re-tested in rotation


def test_a_retested_settled_idea_replaces_its_index_row(tmp_path):
    now = dt.datetime(2028, 1, 10, 15, 30, tzinfo=cal.PT)
    hk, st = _hk(tmp_path / "hk", now), tmp_path / "st"
    row = {"id": "R_OLD", "idea": {"id": "R_OLD", "spec": {"id": "R_OLD"}}, "latest": {"id": "R_OLD-20261125-1530",
           "idea_id": "R_OLD", "tested_at": "2026-11-25T15:30:00-07:00", "verdict": "rejected"}}
    idx = AR.with_rows({"id": "research_index-01", "kind": "research_index", "month": "", "part": 1}, [row, dict(row, id="R_X")])
    _saved(hk, idx); _saved(st, idx)
    new = _res(st, "R_OLD", "2027-06-20", "watch")                             # re-tested since, now settled again
    vault, dash, dash_v, dels, rep = HK.archive_research(hk, st, now)
    assert [AR.rows(d)[0]["id"] for d in vault] == [f"R_OLD|{new}"]            # the new result goes to the vault too
    by = {d["id"]: (d, v) for d, v in dash_v}
    rows = {r["id"]: r for r in AR.rows(by["research_index-01"][0])}
    assert set(rows) == {"R_OLD", "R_X"} and rows["R_OLD"]["latest"]["id"] == new and rows["R_OLD"]["latest"]["verdict"] == "watch"
    assert by["research_index-01"][1] == "VERSION_OF_archive/research_index-01"   # updated in place, pinned
    assert RS.latest_results(RS.load_results(st))["R_OLD"]["id"] == new


def test_the_review_reads_the_index_and_housekeeping_reads_the_vault_back():
    for task in ("learning", "checks", "weekly", "housekeeping"):
        assert any('"kind", "==", "research_index"' in c for c in EX.plan(task, "u", "/tmp/x", dt.date(2027, 8, 1))[0]), task
    hk = EX.plan("housekeeping", "u", "/tmp/x", dt.date(2027, 8, 1))[0]
    from engine import vault as VT
    assert sum(VT.current()["url"] in c for c in hk) == 2 and '[["written", ">=", "2027-07-25"]]' in hk[-1]


def test_a_settled_idea_waits_while_the_vault_is_unread(tmp_path):
    now = dt.datetime(2027, 6, 1, 15, 30, tzinfo=cal.PT)
    st = tmp_path / "st"
    _idea(st, "R_OLD"); _res(st, "R_OLD", "2026-11-20")
    vault, dash, dash_v, dels, rep = HK.archive_research(tmp_path / "hk", st, now)
    assert vault == dash == dels == [] and rep["waiting"] == 1 and rep["vault_unread"]
