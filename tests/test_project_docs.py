"""Dec 1, 2026 (the owner: build for many years ahead, no end date): the Learning Journal was read and written back whole
every day (210 KB after four weeks) and the Operations doc grew the same way. The entries now live in the dashboard
database (docs/journal, docs/ops), each project doc shows the latest days only, an entry leaving a doc gets one line
in that year's digest and goes whole to the vault, and leaves the database only once the vault is read back holding
it (engine/docs.py)."""
import datetime as dt
import json
import pathlib

from engine import archive as AR
from engine import docs as DC
from engine import storage as ST
from engine import vault as VT
from engine import writes as W


def _entry(day: dt.date, kb=8, title="Daily learning review"):
    body = f"- shadow 120/170 ({70 + day.day % 5}.0% win)\n- live 3/4 (75.0%)\n- Research (5 tests)\n" + ("x" * 90 + "\n") * (kb * 10)
    return f"## {day.isoformat()} · {title}\n\n{body}"


class Desk:
    """The dashboard and the vault as folders, written the way the run's ArtifactData batch would."""

    def __init__(self, root):
        self.st, self.vault = pathlib.Path(root) / "st", pathlib.Path(root) / "vault_db"
        self.n = 0

    def apply(self, out, drop_vault=False):
        for chunk in json.loads((pathlib.Path(out) / "writes.json").read_text()):
            assert len({w.get("url") for w in chunk}) == 1
            for w in chunk:
                to_vault = w.get("url") == VT.current()["url"]
                if to_vault and drop_vault:
                    continue
                base = self.vault if to_vault else self.st
                p = base / w["collection"] / f"{w['doc_id']}.json"
                old = json.loads(p.read_text()) if p.exists() else None
                if old is None:
                    assert "if_version" not in w, w                        # a new document: no version
                else:
                    assert w.get("if_version") in (old["version"], f"VERSION_OF_{w['collection']}/{w['doc_id']}"), w
                data = json.loads(pathlib.Path(w["file_path"]).read_text())
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({"id": w["doc_id"], "data": data, "version": (old or {"version": 0})["version"] + 1}))

    def read_back(self, dest, today):
        """The housekeeping read-back: vault documents written in the last RECENT_DAYS."""
        since = (today - dt.timedelta(days=VT.RECENT_DAYS)).isoformat()
        for f in (self.vault / "archive").glob("*.json") if (self.vault / "archive").exists() else []:
            d = json.loads(f.read_text())
            if d["data"].get("written", "") >= since:
                p = pathlib.Path(dest) / "archive" / f.name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(f.read_text())

    def run(self, tmp, today, entries=(), doc="journal", drop_vault=False, read=True):
        self.n += 1
        out, files, vb = pathlib.Path(tmp) / f"o{self.n}", pathlib.Path(tmp) / "files", pathlib.Path(tmp) / f"vb{self.n}"
        vb.mkdir(parents=True)
        if read:
            self.read_back(vb, today)
        args = ["daily", "--state", str(self.st), "--out", str(out), "--files", str(files), "--today", today.isoformat(),
                "--doc", doc] + (["--vault", str(vb)] if read else [])
        for i, e in enumerate(entries):
            f = pathlib.Path(tmp) / f"e{self.n}-{i}.md"
            f.write_text(e)
            args += ["--entry", str(f)]
        DC.main(args)
        assert W.main(["check", str(out / "writes.json")]) == 0
        self.apply(out, drop_vault)
        return out, files

    def stored(self, name):
        p = self.st / "docs" / f"{name}.json"
        return json.loads(p.read_text())["data"] if p.exists() else None

    def vault_entries(self):
        return {r["id"]: r for f in (self.vault / "archive").glob("doctext-*.json") for r in AR.rows(json.loads(f.read_text())["data"])} \
            if (self.vault / "archive").exists() else {}


def test_dates_and_entries_are_read_from_the_titles():
    assert DC.entry_date("2026-12-01 · Daily review") == "2026-12-01" and DC.entry_date("Nov 23, 2026 — fixes") == "2026-11-23"
    head, es = DC.split_entries("# Title\n\nintro\n\n## 2026-12-01 · A\n\ntext a\n\n## Dec 2, 2026 B\n\ntext b\n")
    assert head.startswith("# Title") and [(e["title"], e["date"]) for e in es] == [("2026-12-01 · A", "2026-12-01"), ("Dec 2, 2026 B", "2026-12-02")]


def test_a_day_adds_one_entry_and_the_doc_is_rendered_from_the_database(tmp_path, capsys):
    desk, day = Desk(tmp_path), dt.date(2026, 12, 2)
    desk.run(tmp_path, day - dt.timedelta(days=1), [_entry(day - dt.timedelta(days=1))])   # seeded (docs/journal exists)
    capsys.readouterr()
    out, files = desk.run(tmp_path, day, [_entry(day)])
    printed = capsys.readouterr().out
    assert f'SAVE PROJECT DOC: project_write path "{DC.DOCS["journal"]["path"]}" with local_path "{(files / "sd-journal.md").resolve()}"' in printed
    assert "DATABASE WRITES" in printed and "Never project_read these docs" in printed
    assert "send the same project_write once more; it is accepted, and it is not a run problem" in printed
    md = (files / "sd-journal.md").read_text()
    assert md.startswith("# Swing Desk - Learning Journal") and "## 2026-12-02 · Daily learning review" in md
    desk.run(tmp_path, day, [_entry(day)])                                   # the same entry twice: kept once
    assert len(AR.rows(desk.stored("journal"))) == 2


def test_a_year_of_daily_entries_keeps_every_document_small_and_loses_nothing(tmp_path, capsys):
    desk = Desk(tmp_path)
    start = dt.date(2027, 1, 4)
    sizes, rendered, days = [], [], []
    for k in range(400):
        day = start + dt.timedelta(days=k)
        days.append(day.isoformat())
        out, files = desk.run(tmp_path, day, [_entry(day)])
        sizes.append(ST.doc_bytes(desk.stored("journal")))
        if k:                                                                # day 1 seeds docs/journal
            rendered.append(len((files / "sd-journal.md").read_text()))
    capsys.readouterr()
    assert max(sizes) < 150_000 and max(rendered) < 100_000                  # 10 days shown, about 8 KB each
    kept = {e["date"] for e in AR.rows(desk.stored("journal"))} | {e["date"] for e in desk.vault_entries().values()}
    assert kept == set(days)                                                 # every entry: in the database or the vault
    dig = {y: json.loads((desk.st / "archive" / f"digest-journal-{y}.json").read_text())["data"] for y in (2027, 2028)}
    lines = dig[2027]["lines"] + dig[2028]["lines"]
    assert len(lines) == len(set(lines)) and len(lines) >= 400 - DC.JOURNAL_DAYS - 1
    assert lines[0].startswith("- 2027-01-04 · Daily learning review: shadow 120/170")
    assert all(ST.doc_bytes(d) < 150_000 for d in dig.values())
    vault_docs = list((desk.vault / "archive").glob("doctext-journal-*.json"))
    assert 2 <= len(vault_docs) <= 60 and all(ST.doc_bytes(json.loads(f.read_text())["data"]) < AR.PART_BYTES + 1000 for f in vault_docs)


def test_an_entry_leaves_the_database_only_once_the_vault_holds_it(tmp_path, capsys):
    desk = Desk(tmp_path)
    start = dt.date(2027, 3, 1)
    for k in range(30):
        day = start + dt.timedelta(days=k)
        desk.run(tmp_path, day, [_entry(day, kb=12)], drop_vault=True)       # every vault write is lost
    capsys.readouterr()
    rows = AR.rows(desk.stored("journal"))
    assert len(rows) == 30 and desk.vault_entries() == {}                    # nothing left the database
    sent = [e for e in rows if e.get("archived_to")]
    assert sent and all(e["archived_on"] >= (start + dt.timedelta(days=29 - DC.RESEND_DAYS)).isoformat() for e in sent)   # sent again
    for k in range(30, 30 + DC.RESEND_DAYS + 3):                             # the vault works again
        day = start + dt.timedelta(days=k)
        desk.run(tmp_path, day, [_entry(day)])
    rows = AR.rows(desk.stored("journal"))
    assert {e["date"] for e in rows} | set(e["date"] for e in desk.vault_entries().values()) == \
        {(start + dt.timedelta(days=k)).isoformat() for k in range(30 + DC.RESEND_DAYS + 3)}
    assert not any(e.get("archived_to") for e in rows) and len(rows) < 30       # all that was sent is saved, and left


def test_without_a_vault_read_back_nothing_leaves_the_database(tmp_path, capsys):
    desk = Desk(tmp_path)
    start = dt.date(2027, 3, 1)
    for k in range(40):
        day = start + dt.timedelta(days=k)
        desk.run(tmp_path, day, [_entry(day, kb=12)], read=False)
    assert len(AR.rows(desk.stored("journal"))) == 40 and desk.vault_entries()   # sent, never seen: all kept


def test_seed_turns_the_old_docs_into_entries_and_the_ops_doc_starts_with_the_runbook(tmp_path, capsys):
    journal = "# Swing Desk - Learning Journal\n\nintro\n\n" + "".join(_entry(dt.date(2026, 11, 5) + dt.timedelta(days=k), kb=10) for k in range(26, -1, -1))
    ops = ("# Swing Desk - Operations & Reliability\n\nOld intro.\n\n## How the desk runs\n\nundated text\n\n"
           "## Nov 23, 2026 — fixes\n\nfixed a thing\n\n## 2026-11-30 · A change\n\nchanged a thing\n")
    (tmp_path / "j.md").write_text(journal)
    (tmp_path / "o.md").write_text(ops)
    DC.main(["seed", "--journal-text", str(tmp_path / "j.md"), "--ops-text", str(tmp_path / "o.md"), "--out", str(tmp_path / "out"),
             "--files", str(tmp_path / "files"), "--today", "2026-12-01"])
    printed = capsys.readouterr().out
    assert printed.count("SAVE PROJECT DOC") == 4                           # both docs and both 2026 digests
    chunks = json.loads((tmp_path / "out" / "writes.json").read_text())
    assert W.main(["check", str(tmp_path / "out" / "writes.json")]) == 0
    vault = [w for c in chunks for w in c if w.get("url")]
    assert vault and all(w["doc_id"].startswith("doctext-") and "if_version" not in w for w in vault)
    ops_md = (tmp_path / "files" / "sd-ops.md").read_text()
    assert ops_md.startswith("# Swing Desk - Operations & Reliability") and "# Recent changes" in ops_md
    assert "## 2026-11-30 · A change" in ops_md and "## Nov 23, 2026 — fixes" in ops_md
    j_md = (tmp_path / "files" / "sd-journal.md").read_text()
    assert j_md.count("\n## ") == DC.JOURNAL_DAYS + 1 and len(j_md) < 120_000
    stored_ops = json.loads(next((tmp_path / "out" / "docs" / "docs").glob("ops.json")).read_text())
    undated = [e for e in AR.rows(stored_ops) if "undated sections" in e["title"]]
    assert len(undated) == 1 and "undated text" in undated[0]["text"] and "Old intro." in undated[0]["text"]
    assert undated[0]["date"] == "2026-10-31" and "undated text" not in ops_md                # kept, not shown


def test_last_years_digest_is_updated_in_place_in_january_and_old_digests_leave_the_project(tmp_path, capsys):
    desk = Desk(tmp_path)
    for k in range(5):
        day = dt.date(2032, 12, 27) + dt.timedelta(days=k)
        desk.run(tmp_path, day, [_entry(day)])
    day = dt.date(2033, 1, 12)
    out, files = desk.run(tmp_path, day, [_entry(day)])
    printed = capsys.readouterr().out
    lines = json.loads((desk.st / "archive" / "digest-journal-2032.json").read_text())["data"]["lines"]
    assert [ln[2:12] for ln in lines] == ["2032-12-27", "2032-12-28", "2032-12-29", "2032-12-30", "2032-12-31"]
    assert 'REMOVE PROJECT DOC: project_delete path "claude/Swing Desk - Learning Journal digest 2027.md"' in printed
    assert 'digest 2028.md' not in printed


def test_the_plan_gets_this_and_last_years_digests():
    from engine import export as EX
    calls = EX.plan("docs", "u", "/tmp/x", dt.date(2027, 1, 5))[0]
    for d in ("digest-journal-2027", "digest-ops-2027", "digest-journal-2026", "digest-ops-2026"):
        assert any(f'doc_id "{d}"' in c for c in calls), d


def test_an_unseeded_doc_is_never_replaced_by_one_days_entry(tmp_path, capsys):
    day = dt.date(2026, 12, 2)
    (tmp_path / "e.md").write_text(_entry(day))
    DC.main(["daily", "--state", str(tmp_path / "empty"), "--entry", str(tmp_path / "e.md"), "--out", str(tmp_path / "o"),
             "--files", str(tmp_path / "f"), "--today", day.isoformat()])
    printed = capsys.readouterr().out
    assert "SAVE PROJECT DOC" not in printed and "NOT SEEDED: docs/journal" in printed and "Add to ISSUES" in printed
    chunks = json.loads((tmp_path / "o" / "writes.json").read_text())
    assert [(w["collection"], w["doc_id"], w.get("if_version")) for c in chunks for w in c] == [
        ("docs", "journal", None), ("learning", "review_log", None)]   # Dec 3: the day's finished mark is the last write


def test_a_new_runbook_re_renders_the_operations_doc_on_the_next_run(tmp_path, capsys, monkeypatch):
    desk = Desk(tmp_path)
    day = dt.date(2027, 3, 1)
    desk.run(tmp_path, day, [_entry(day)], doc="ops")                        # seeds docs/ops
    out, files = desk.run(tmp_path, day + dt.timedelta(days=1), [])           # nothing new: nothing written
    assert json.loads((out / "writes.json").read_text()) == []
    from engine import runbook as RB
    monkeypatch.setattr(RB, "RUNBOOK", RB.RUNBOOK + "\n- A new procedure.\n")
    capsys.readouterr()
    out, files = desk.run(tmp_path, day + dt.timedelta(days=2), [])
    printed = capsys.readouterr().out
    assert f'project_write path "{DC.DOCS["ops"]["path"]}"' in printed and "- A new procedure." in (files / "sd-ops.md").read_text()


def test_entries_written_to_last_years_vault_are_seen_in_january(tmp_path):
    vb = tmp_path / "hk" / "vault"
    prev = tmp_path / "hk" / "vault_1"
    doc = AR.with_rows({"id": "doctext-journal-2027-12-30-abcdef", "kind": "doctext", "written": "2027-12-30"}, [{"id": "k1", "text": "x"}])
    (prev / "archive").mkdir(parents=True)
    (prev / "archive" / f"{doc['id']}.json").write_text(json.dumps({"id": doc["id"], "data": doc, "version": 1}))
    vb.mkdir(parents=True)
    assert DC.vault_saved(vb) == {"k1"}


def test_the_chat_adds_a_journal_and_an_operations_entry_in_one_run(tmp_path, capsys):
    desk = Desk(tmp_path)
    day = dt.date(2027, 3, 1)
    desk.run(tmp_path, day, [_entry(day)])
    desk.run(tmp_path, day, [_entry(day, title="Ops start")], doc="ops")
    capsys.readouterr()
    (tmp_path / "j.md").write_text(_entry(day, kb=1, title="Chat note"))
    (tmp_path / "o.md").write_text(_entry(day, kb=1, title="A change"))
    DC.main(["add", "--state", str(desk.st), "--entry", str(tmp_path / "j.md"), "--doc", "journal", "--ops-entry",
             str(tmp_path / "o.md"), "--out", str(tmp_path / "oo"), "--files", str(tmp_path / "ff"), "--today", day.isoformat()])
    printed = capsys.readouterr().out
    assert printed.count("SAVE PROJECT DOC") == 2
    desk.apply(tmp_path / "oo")
    assert any("Chat note" in e["title"] for e in AR.rows(desk.stored("journal")))
    assert any("A change" in e["title"] for e in AR.rows(desk.stored("ops")))
