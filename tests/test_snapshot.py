"""Dec 8, 2026: the file copy of the database (engine/snapshot.py), the insurance against losing the database tools."""
import datetime as dt
import json
import pathlib
import shutil

from engine import export as EX, snapshot as SN, portfolio as PF

NOW = dt.datetime(2026, 12, 8, 17, 37, tzinfo=dt.timezone(dt.timedelta(hours=-8)))


def _put(root, coll, did, data, version=1, wrapped=True):
    p = pathlib.Path(root) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": data, "version": version} if wrapped else data))


def _state(tmp_path):
    st = tmp_path / "state"
    _put(st, "config", "settings", {"id": "settings", "max_open": 7}, 3)
    for i in range(40):
        _put(st, "alerts", f"a{i:03d}", {"id": f"a{i:03d}", "ticker": f"T{i}", "pad": "x" * 2000}, i + 1)
    _put(st, "trades", "t1", {"id": "t1", "status": "open", "shares": 1.5}, 2)
    _put(st, "learning", "timing_2026-12", {"id": "timing_2026-12", "packed_z": "eJyrVkrLz1eyUkpKLFKqBQAdegQ0", "count": 1}, 1)
    _put(st / "vault", "meta", "vault", {"id": "vault", "name": "Swing Desk Vault 1"}, 4)
    _put(st / "vault", "archive", "backup-2026-12-07-01", {"id": "backup-2026-12-07-01", "kind": "backup", "rows_z": "abc"}, 1)
    (st / "_export.json").write_text("{}")
    return st


def test_a_snapshot_packs_every_document_into_plain_files_and_unpacks_to_the_same_export(tmp_path):
    st = _state(tmp_path)
    man = SN.pack(st, tmp_path / "pack", NOW, part_bytes=30_000)
    assert man["docs"] == 45 and set(man["spaces"]) == {"dashboard", "vault1"}
    assert man["spaces"]["dashboard"]["alerts"]["docs"] == 40 and len(man["spaces"]["dashboard"]["alerts"]["parts"]) >= 3
    assert "vault" not in man["spaces"]["dashboard"] and man["spaces"]["vault1"]["archive"]["docs"] == 1
    assert all(f["bytes"] <= 30_000 + 2_500 for f in man["files"].values())
    pub = json.loads((tmp_path / "pack" / "publish.json").read_text())
    assert pub[-1]["as"] == "manifest.json" and all(pathlib.Path(x["path"]).is_file() for x in pub)
    assert all(x["as"].endswith(".json") for x in pub)                       # plain JSON: no tool refuses it
    out = tmp_path / "back"
    site = tmp_path / "pack" / "site"
    assert (site / "index.html").read_text().startswith("<!DOCTYPE html>") and (site / "manifest.json").is_file()
    assert not (site / "publish.json").exists() and all(str(site) in x["path"] for x in pub)   # only the snapshot is published
    res = SN.unpack(site, out)
    assert res["docs"] == 45
    for coll in ("config", "alerts", "trades", "learning"):
        assert PF.load_collection(out, coll) == PF.load_collection(st, coll)
    assert PF.load_collection(out / "vault", "archive") == PF.load_collection(st / "vault", "archive")
    assert json.loads((out / "config" / "settings.json").read_text())["version"] == 3   # versions survive
    # the same export packs to the same bytes (so a re-run publishes nothing new by accident)
    man2 = SN.pack(st, tmp_path / "pack2", NOW, part_bytes=30_000)
    assert man2["files"] == man["files"]


def test_the_read_back_is_checked_file_by_file_even_when_the_tool_renames_the_files(tmp_path):
    st = _state(tmp_path)
    man = SN.pack(st, tmp_path / "pack", NOW)
    rd = tmp_path / "read"
    rd.mkdir()
    for i, name in enumerate(list(man["files"]) + ["manifest.json"]):          # saved under names of the tool's own
        shutil.copy(tmp_path / "pack" / "site" / name, rd / f"blob-{i}.json")
    assert SN.verify(tmp_path / "pack", rd) == []
    assert SN.unpack(rd, tmp_path / "back")["docs"] == 45                      # and such a folder unpacks too
    victim = next(rd.glob("blob-0.json"))
    victim.write_text(victim.read_text() + " ")
    bad = SN.verify(tmp_path / "pack", rd)
    assert bad and "not among the files read back" in bad[0]


def test_the_receipt_is_small_carries_issues_and_a_stale_snapshot_reaches_the_evening_summary(tmp_path):
    st = _state(tmp_path)
    SN.pack(st, tmp_path / "pack", NOW)
    ok = SN.receipt(tmp_path / "pack", tmp_path / "r1", "evening", [], NOW)
    assert ok["id"] == "snapshot-2026-12-08-evening" and ok["ok"] and ok["docs"] == 45 and ok["issues"] == []
    w = json.loads((tmp_path / "r1" / "writes.json").read_text())
    assert w[0][0]["doc_id"] == ok["id"] and pathlib.Path(w[0][0]["file_path"]).stem == ok["id"]
    assert len(json.dumps(ok)) < 3_000
    bad = SN.receipt(tmp_path / "pack", tmp_path / "r2", "morning", ["The files could not be published: refused."], NOW)
    assert not bad["ok"] and bad["issues"] == ["The files could not be published: refused."]
    assert SN.stale_problem([ok], NOW + dt.timedelta(hours=12)) is None
    late = SN.stale_problem([ok, bad], NOW + dt.timedelta(hours=40))
    assert late and "40 hours old" in late and "Tell Claude in the Swing Desk chat" in late
    assert SN.stale_problem([], NOW) is None


def test_the_snapshot_export_asks_for_every_collection_whole_and_the_vault():
    calls, _ = EX.plan("snapshot", "https://claude.ai/artifact/X", "/tmp/s", NOW.date())
    text = "\n".join(calls)
    for coll in ("config", "trades", "ledger", "strategy", "learning", "lessons", "research", "research_results", "journal",
                 "docs", "archive", "alerts", "scans", "runs"):
        assert f'on url https://claude.ai/artifact/X, collection "{coll}"' in text, coll
    assert '"where"' not in text                                              # whole collections, no date windows
    assert text.count('out_dir "/tmp/s/vault"') == 2 and 'collection "meta"' in text
    src = (pathlib.Path(EX.__file__).parent / "attention.py").read_text()
    assert "SN.stale_problem(receipts, now)" in src
