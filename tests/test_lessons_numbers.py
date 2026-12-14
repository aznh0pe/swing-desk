"""Dec 10, 2026: a lesson was saved saying names 5.7%+ under their 50-day when the tested rule was 8%+ under it.
A lesson's numbers must match the result it cites, and a wrong one is corrected in place, never left on file."""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import lessons as L  # noqa: E402


def test_numbers_not_in_the_evidence_are_caught():
    ev = "test R_DIP50: names 8%+ under their 50-day won 81.2% of 412 trades in 2008-2021"
    assert L.unbacked_numbers("Names 5.7%+ under their 50-day won 81.2% of trades", ev) == ["5.7%"]
    assert L.unbacked_numbers("Names 8%+ under their 50-day won 81.2% of 412 trades", ev) == []


def test_fix_replaces_the_wrong_lesson_and_keeps_what_it_said():
    doc = {"items": [{"date": "2026-12-10", "topic": "strategy design", "lesson": "Names 5.7%+ under their 50-day win often"}]}
    new, item = L.fix(doc, "5.7%+ under their 50-day", "Names 8%+ under their 50-day win often")
    assert item and len(new["items"]) == 1 and new["items"][0]["lesson"].startswith("Names 8%+")
    assert new["items"][0]["was"] == ["Names 5.7%+ under their 50-day win often"]


def test_cli_refuses_unbacked_numbers(tmp_path):
    r = subprocess.run([sys.executable, "-m", "engine.lessons", "add", "--out", str(tmp_path / "o"), "--state", str(tmp_path / "s"),
                        "--lesson", "Names 5.7%+ under their 50-day won 81% of trades in both periods",
                        "--evidence", "test: 8%+ under the 50-day, 81% of 412"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "LESSON NOT SAVED" in r.stdout and "5.7%" in r.stdout
    assert not (tmp_path / "o" / "writes.json").exists()


def test_a_sign_is_not_a_different_number():
    """Dec 14, 2026: the review's lesson said 0.14% and its evidence +0.14%; it was refused and had to be re-run."""
    from engine import lessons as LS
    assert LS.unbacked_numbers("The average trade rose 0.14% and the loss fell to -3.2%.", "avg +0.14%, losers 3.2% on average") == []
    assert LS.unbacked_numbers("It gained +0.14%.", "gain 0.14%") == []
    assert LS.unbacked_numbers("It gained 0.15%.", "gain +0.14%") == ["0.15%"]
