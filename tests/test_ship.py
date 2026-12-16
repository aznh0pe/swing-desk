"""Dec 15, 2026: the dashboard's engine copy and GitHub differed for hours (published first, push refused). ops/ship.py
opens its gate only when GitHub main already is the commit being published, so the two copies cannot differ."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))
import ship as S  # noqa: E402


def test_the_gate_stays_closed_until_github_has_the_commit():
    ok = S.gate_problems("abc1234", "abc1234", "", "fp1", "fp1", 0)
    assert ok == []
    p = S.gate_problems("old0000", "abc1234", "", "fp1", "fp1", 0)
    assert len(p) == 1 and p[0].startswith("NOT PUSHED") and "Publish nothing" in p[0]


def test_the_gate_needs_a_clean_tree_a_fresh_manifest_and_a_privacy_scan():
    p = S.gate_problems("abc1234", "abc1234", " M engine/scan.py", "fp1", "fp2", None)
    assert any("uncommitted" in x for x in p) and any("publish_engine.py" in x for x in p)
    assert any("privacy scan is not installed" in x for x in p)
    assert any("privacy scan failed" in x for x in S.gate_problems("a", "a", "", "f", "f", 1))


def test_publish_list_maps_repo_files_to_served_names_and_always_carries_the_manifest():
    files = S.publish_list(["engine/attention.py", "dashboard/index.html", "tests/test_ship.py", "ops/ship.py"])
    served = {x["as"] for x in files}
    assert served == {"engine/attention.py.txt", "index.html", "engine/MANIFEST.json"}
    assert S.publish_list(["README.md"]) == []
    assert S.served("ops/engine_manifest.json") == "engine/MANIFEST.json"


def test_the_runbook_and_relay_name_the_gate():
    assert "ops/ship.py gate" in (ROOT / "ops" / "CHAT_RELAY.md").read_text()
    assert "ship.py verify" in (ROOT / "ops" / "CHAT_RELAY.md").read_text()
