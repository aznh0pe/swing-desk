"""No export may outgrow a reply.

Nov 27, 2026: the daily review's housekeeping asked for every scan in one sorted query (limit 1000); the reply was
refused as too large (resource_exhausted: 81 scans, about 3.5 MB). A sorted query is a single page however large it
gets, and the alerts export (sorted, limit 1000, about 3.5 KB an alert) had grown to the same size. Every task now
exports through `engine.export plan`, which pages every collection, windows the ones that grow every day, and keeps
sorted queries to a handful of documents; housekeeping fetches only what it deletes and decides in the engine.
"""
import datetime as dt
import json
import pathlib
import re

from engine import calendar as cal
from engine import export as EX
from engine import archive as AR
from engine import housekeep as HK
from engine import scan as SC
from engine import vault as VT

ROOT = pathlib.Path(__file__).resolve().parent.parent
URL = "https://claude.ai/artifact/Kren5ttP4TJUL4EerX17oA"
TODAY = dt.date(2026, 11, 28)
WORST = {"alerts": 4_000, "scans": SC.DOC_LIMIT, "strategy": 170_000, "learning": 170_000, "research_results": 20_000,
         "trades": 2_000, "ledger": 1_000, "archive": 160_000, "docs": 160_000, "research": 4_000,
         "lessons": 160_000}
REPLY_BUDGET = 1_500_000        # well under the ~3.5 MB that was refused


def _calls(task):
    calls, marker = EX.plan(task, URL, "/tmp/x", TODAY)
    out = []
    for c in calls:
        if 'action "get"' in c:            # Dec 1, 2026: named documents (the digests, the vault's description), no paging
            assert re.match(r'ArtifactData action "get" on url \S+, collection "archive", doc_id "digest-(journal|ops)-\d{4}", out_dir "/tmp/x"', c) \
                or re.match(rf'ArtifactData action "get" on url {VT.current(TODAY)["url"]}, collection "meta", doc_id "vault", out_dir "/tmp/x/vault"', c) \
                or re.match(r'ArtifactData action "get" on url \S+, collection "learning", doc_id "(account|weakspots|questions|review_log)", out_dir "/tmp/x" \(one small document', c), c
            continue
        m = re.match(r'ArtifactData action "(\w+)" on url (\S+), collection "(\w+)", query (\{.*\}), out_dir "(/tmp/x|/tmp/x/vault(?:_\d+)?)" \((.*)\)$', c)
        assert m, c
        assert (m.group(2) in {v["url"] for v in VT.VAULTS}) == m.group(5).startswith("/tmp/x/vault"), c   # the vault's documents go apart
        assert (m.group(2) == VT.current(TODAY)["url"]) == (m.group(5) == "/tmp/x/vault"), c
        out.append((m.group(1), m.group(3), json.loads(m.group(4)), m.group(6)))
    return out, marker


def test_every_page_of_every_task_stays_far_under_the_size_that_was_refused():
    for task in EX.TASKS:
        for action, coll, q, note in _calls(task)[0]:
            worst = q["limit"] * WORST.get(coll, 10_000)
            assert worst <= REPLY_BUDGET, (task, coll, q["limit"], worst)
            if "order_by" in q:                                   # a sorted query is one page: only a handful
                assert q["limit"] <= EX.NEWEST_SCANS and "one page" in note, (task, coll)
            else:
                assert "cursor" in note and "half the limit" in note, (task, coll)


def test_the_collections_that_grow_every_day_are_never_exported_whole():
    for task in EX.TASKS:
        if task == "snapshot":          # Dec 8, 2026: the file copy is the one export that is whole on purpose (in pages)
            continue
        calls, marker = _calls(task)
        for action, coll, q, note in calls:
            if coll in ("alerts", "scans"):
                assert action == "query" and ("where" in q or "order_by" in q), (task, coll)
                assert coll in marker["windows"]
                if "where" in q:
                    assert 'action "list"' in note                 # the fallback still pages


def test_each_task_exports_what_it_exported_before():
    want = {"scan": {"config", "ledger", "trades", "strategy", "alerts", "scans"},
            "learning": {"trades", "ledger", "strategy", "config", "learning", "research", "research_results", "alerts", "scans",
                         "journal", "docs", "archive"},                  # Dec 1, 2026: + the docs and the research index
            "checks": {"strategy", "config", "learning", "research", "research_results", "trades", "ledger", "alerts", "archive"},
            "weekly": {"strategy", "config", "learning", "research", "research_results", "archive", "lessons"},
            "housekeeping": {"scans", "runs", "archive"},
            "docs": {"docs"}}
    for task, colls in want.items():
        assert {c for _, c, _, _ in _calls(task)[0]} == colls, task


def test_windows_are_dated_from_today():
    calls, marker = _calls("learning")
    al = next(q for _, c, q, _ in calls if c == "alerts")
    sc = next(q for _, c, q, _ in calls if c == "scans")
    assert al["where"] == [["created_at", ">=", "2026-09-29"]]        # a triple: the form the run's tool takes
    assert sc["where"] == [["started_at", ">=", "2026-11-14"]]
    hk = next(q for _, c, q, _ in _calls("housekeeping")[0] if c == "scans")
    assert hk["where"] == [["started_at", "<", "2026-10-29"]]            # Dec 1, 2026: 30 days, then the vault
    for task in EX.TASKS:                                             # Nov 28: the object form was refused in a real run
        assert '"op"' not in "".join(EX.plan(task, URL, "/tmp/x", dt.date(2027, 6, 1))[0]), task


def test_the_review_knows_a_windowed_export_is_not_every_alert(tmp_path):
    assert EX.alerts_complete(tmp_path, 900) is True and EX.alerts_complete(tmp_path, 1000) is False   # old exports
    EX.main(["plan", "learning", "--artifact", URL, "--out", str(tmp_path)])
    assert EX.alerts_complete(tmp_path, 10) is False                 # windowed: older months keep what was learned
    EX.main(["plan", "weekly", "--artifact", URL, "--out", str(tmp_path / "w")])
    assert EX.alerts_complete(tmp_path / "w", 10) is True
    assert "EX.alerts_complete(state_dir, len(state[\"alerts\"]))" in (ROOT / "engine" / "calibrate.py").read_text()


def test_no_generated_prompt_asks_for_a_whole_collection_in_one_reply():
    gen = sorted((ROOT / "ops" / "generated").glob("*.md"))
    assert len(gen) >= 15
    for f in gen:
        t = f.read_text()
        assert "limit 1000" not in t and '"limit": 1000' not in t, f.name
        for m in re.finditer(r'"limit": (\d+)', t):
            assert int(m.group(1)) <= EX.NEWEST_SCANS, (f.name, m.group(0))
    for name, task in (("premarket", "scan"), ("preclose", "scan"), ("postclose", "scan"), ("weekend", "scan"),
                       ("manual", "scan"), ("preclose_halfday", "scan"), ("learning", "learning"), ("checks", "checks"),
                       ("weekly", "weekly")):
        t = (ROOT / "ops" / "generated" / f"{name}.md").read_text()
        assert f"python3 -m engine.export plan {task} --artifact {URL}" in t, name
    learn = (ROOT / "ops" / "generated" / "learning.md").read_text()
    assert "engine.export plan housekeeping" in learn and "python3 -m engine.housekeep --hk $W/hk --state $W/state" in learn


# ----------------------------------------------------------------------------- housekeeping

def _doc(d, coll, did, version, **fields):
    p = pathlib.Path(d) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": version}))


def _vault_read(hk, docs=(), version=1):
    """What the plan's two vault calls leave in <hk>/vault: its description and the archive documents read back."""
    _doc(hk / "vault", "meta", "vault", 4, name="Swing Desk Vault 1")
    for d in docs:
        p = hk / "vault" / "archive"
        p.mkdir(parents=True, exist_ok=True)
        (p / f"{d['id']}.json").write_text(json.dumps({"id": d["id"], "data": d, "version": version}))


def test_housekeeping_deletes_old_runs_pinned_to_their_versions_and_leaves_scans_to_the_vault(tmp_path):
    hk = tmp_path / "hk"
    now = dt.datetime(2026, 11, 28, 15, 30, tzinfo=cal.PT)
    _doc(hk, "scans", "20260901-1405-postclose", 1, started_at="2026-09-01T14:05:00-07:00")
    _doc(hk, "runs", "rt_old", 3, at="2026-11-24T10:00:00-08:00")
    _doc(hk, "runs", "rt_new", 1, at="2026-11-27T10:00:00-08:00")
    _doc(hk, "runs", "no_at", 1)
    _doc(hk, "runs", "rt_nover", None, at="2026-11-20T10:00:00-08:00")
    chunks, rep = HK.deletes(hk, None, now)
    assert [o for c in chunks for o in c] == [{"op": "delete", "collection": "runs", "doc_id": "rt_nover",
                                               "if_version": "VERSION_OF_runs/rt_nover"},
                                              {"op": "delete", "collection": "runs", "doc_id": "rt_old", "if_version": 3}]


def test_old_scans_go_whole_to_the_vault_and_are_deleted_once_read_back(tmp_path):
    hk, st = tmp_path / "hk", tmp_path / "st"
    now = dt.datetime(2026, 11, 28, 15, 30, tzinfo=cal.PT)
    _doc(hk, "scans", "20260901-1405-postclose", 1, started_at="2026-09-01T14:05:00-07:00", close_drift={"SPY": 0.1})
    _doc(hk, "scans", "20260915-1405-postclose", 2, started_at="2026-09-15T14:05:00-07:00")
    _doc(hk, "scans", "20261101-1405-postclose", 1, started_at="2026-11-01T14:05:00-07:00")   # inside 30 days: kept
    _doc(hk, "scans", "20260902-0517-premarket", None, started_at="2026-09-02T05:17:00-07:00")  # no version in the file
    for i in range(60):
        _doc(st, "scans", f"recent{i:02d}", 1, started_at=f"2026-11-{14 + i // 5:02d}T0{i % 5}:00:00-08:00")
    docs, dels, rep = HK.archive_scans(hk, st, now)
    assert docs == [] and dels == [] and rep["vault_unread"] and rep["waiting"] == 3      # the vault was not read: nothing
    _vault_read(hk)
    docs, dels, rep = HK.archive_scans(hk, st, now)
    assert dels == [] and [d["id"] for d in docs] == ["scans-2026-11-28-01"] and rep["archived"] == 3
    rows = {r["id"]: r for r in AR.rows(docs[0])}
    assert sorted(rows) == ["20260901-1405-postclose", "20260902-0517-premarket", "20260915-1405-postclose"]
    assert rows["20260901-1405-postclose"]["close_drift"] == {"SPY": 0.1}                       # whole, lossless
    assert docs[0]["written"] == "2026-11-28" and docs[0]["first"] == "2026-09-01" and docs[0]["last"] == "2026-09-15"
    _vault_read(hk, docs)                                                                      # the next day: read back
    docs2, dels2, rep2 = HK.archive_scans(hk, st, now + dt.timedelta(days=1))
    assert docs2 == [] and dels2 == [{"op": "delete", "collection": "scans", "doc_id": "20260901-1405-postclose", "if_version": 1},
                                     {"op": "delete", "collection": "scans", "doc_id": "20260902-0517-premarket",
                                      "if_version": "VERSION_OF_scans/20260902-0517-premarket"},
                                     {"op": "delete", "collection": "scans", "doc_id": "20260915-1405-postclose", "if_version": 2}]


def test_housekeeping_never_archives_the_newest_sixty_whatever_their_age(tmp_path):
    hk = tmp_path / "hk"
    now = dt.datetime(2027, 6, 1, 15, 30, tzinfo=cal.PT)          # e.g. after a long pause, every scan is old
    for i in range(70):
        _doc(hk, "scans", f"s{i:03d}", 1, started_at=f"2027-01-{1 + i // 5:02d}T0{i % 5}:00:00-08:00")
    _vault_read(hk)
    docs, dels, rep = HK.archive_scans(hk, None, now)
    assert sorted(r["id"] for d in docs for r in AR.rows(d)) == [f"s{i:03d}" for i in range(10)] and rep["archived"] == 10


def test_a_run_archives_no_more_than_the_next_run_can_delete(tmp_path):
    hk = tmp_path / "hk"
    now = dt.datetime(2027, 6, 1, 15, 30, tzinfo=cal.PT)
    for i in range(130):
        _doc(hk, "scans", f"s{i:03d}", 1, started_at=f"2027-01-{1 + i // 10:02d}T0{i % 10}:00:00-08:00")
    _vault_read(hk)
    docs, dels, rep = HK.archive_scans(hk, None, now)
    assert rep["archived"] == HK.MAX_DELETES["scans"] and rep["waiting"] == 70 - HK.MAX_DELETES["scans"]


def test_housekeeping_writes_pass_the_writes_check(tmp_path, capsys):
    from engine import writes as W
    hk = tmp_path / "hk"
    _doc(hk, "runs", "rt_old", 3, at="2026-01-01T10:00:00-08:00")
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    assert "runs older than 3 days: 1 of 1 to delete" in capsys.readouterr().out
    assert W.main(["check", str(tmp_path / "o" / "writes.json")]) == 0
    HK.main(["--hk", str(tmp_path / "empty"), "--out", str(tmp_path / "o2")])
    assert "Nothing to delete or archive." in capsys.readouterr().out


def test_vault_writes_go_to_the_vault_in_chunks_of_their_own_and_the_tally_is_kept(tmp_path, capsys):
    from engine import writes as W
    hk = tmp_path / "hk"
    for i in range(62):                                                    # the newest 60 always stay
        _doc(hk, "scans", f"s{i:02d}", 1, started_at=f"2020-01-{1 + i // 3:02d}T1{i % 3}:05:00-08:00", pad="x" * 5000)
    _vault_read(hk)
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    vault = [c for c in chunks if any(w.get("url") for w in c)]
    assert all(len({w.get("url") for w in c}) == 1 for c in chunks)
    assert [(w["collection"], w["doc_id"], w.get("if_version")) for c in vault for w in c] == \
        [("archive", "scans-" + cal.now_pt().date().isoformat() + "-01", None), ("meta", "vault", 4)]
    meta = json.loads(pathlib.Path(vault[1][0]["file_path"]).read_text())
    assert meta["name"] == "Swing Desk Vault 1" and meta["tally"]["docs"] == 1 and 0 < meta["tally"]["by_kind"]["scans"] < 2_000   # stored size, compressed
    assert "VAULT: Swing Desk Vault 1 holds about" in out and "ISSUES" not in out
    assert W.main(["check", str(tmp_path / "o" / "writes.json")]) == 0
    W.main(["show", str(tmp_path / "o" / "writes.json")])
    shown = capsys.readouterr().out
    assert shown.count(f"ON URL {VT.current()['url']}") == 2 and '"url"' not in shown


def test_an_unread_vault_archives_nothing_and_says_so(tmp_path, capsys):
    hk = tmp_path / "hk"
    for i in range(61):
        _doc(hk, "scans", f"s{i:02d}", 1, started_at=f"2020-01-{1 + i // 3:02d}T1{i % 3}:05:00-08:00")
    HK.main(["--hk", str(hk), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "VAULT NOT READ" in out and "Add to ISSUES" in out
    assert json.loads((tmp_path / "o" / "writes.json").read_text()) == []
