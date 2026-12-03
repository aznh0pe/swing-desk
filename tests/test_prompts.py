"""The scheduled-task prompts: generated files are current, every backup embeds its task's prompt and
points at the right scheduled task, and no placeholder is left unfilled.

After changing a template, run ops/build_prompts.py and update each task AND its backup task
(ids in ops/schedule.json): a backup carries a full copy of its task's prompt.
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ARTIFACT = "https://claude.ai/artifact/Kren5ttP4TJUL4EerX17oA"


def _build(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "ops" / "build_prompts.py"), "--artifact", ARTIFACT, "--out", str(tmp_path)],
                   check=True, capture_output=True)
    return {p.stem: p.read_text() for p in tmp_path.glob("*.md")}


HOLIDAY_LIST = re.compile(r"(US market holidays: )(.*?)(, end with)", re.S)


def _upcoming_holidays():
    import datetime as dt
    sys.path.insert(0, str(ROOT))
    from engine import calendar as cal
    today = dt.date.today().isoformat()
    return [dt.date.fromisoformat(d).strftime("%a %b %-d %Y") for d in sorted(cal.HOLIDAYS) if d >= today]


def test_generated_prompts_are_current(tmp_path):
    """The saved prompts equal a fresh build. The backups' holiday list starts at the build day, so a holiday that
    has passed since the last build is not a difference (Nov 28, 2026: this test failed the day after
    Thanksgiving with nothing changed); the saved list must still name every holiday that is still ahead."""
    fresh = _build(tmp_path)
    for name, text in fresh.items():
        saved = (ROOT / "ops" / "generated" / f"{name}.md").read_text()
        assert HOLIDAY_LIST.sub(r"\1...\3", saved) == HOLIDAY_LIST.sub(r"\1...\3", text), f"ops/generated/{name}.md is out of date"
        for m in HOLIDAY_LIST.finditer(saved):
            missing = [h for h in _upcoming_holidays() if h not in m.group(2)]
            assert not missing, f"ops/generated/{name}.md does not list {missing}: rebuild and update the task"


def test_backups_embed_their_task_and_point_at_it(tmp_path):
    fresh = _build(tmp_path)
    sched = json.loads((ROOT / "ops" / "schedule.json").read_text())
    for key, b in sched["backups"].items():
        text = fresh[f"backup_{key}"]
        assert text.rstrip().endswith(fresh[key].rstrip()), f"backup_{key} must end with the full {key} prompt"
        assert sched["tasks"][key]["id"] in text, f"backup_{key} must check task {sched['tasks'][key]['id']}"
        assert "No action needed:" in text and "Backup run:" in text


def test_no_placeholders_left(tmp_path):
    for name, text in _build(tmp_path).items():
        assert not re.search(r"\{[A-Z_]{3,}\}", text), name


def test_backups_list_every_upcoming_holiday(tmp_path):
    import datetime as dt
    sys.path.insert(0, str(ROOT))
    from engine import calendar as cal
    fresh = _build(tmp_path)
    for d in sorted(cal.HOLIDAYS):
        if d < dt.date.today().isoformat():
            continue
        label = dt.date.fromisoformat(d).strftime("%a %b %-d %Y")
        for key in ("premarket", "preclose", "postclose", "learning"):
            assert label in fresh[f"backup_{key}"], (key, label)


def test_project_doc_saves_name_a_folder_the_save_accepts(tmp_path):
    """Nov 16: the daily review prepared the Learning Journal under /tmp/sd/pj and the project save refused it
    (it only takes a file inside the session's working folder). Every step that saves a project doc says so."""
    fresh = _build(tmp_path)
    for name in ("learning", "backup_learning", "weekly", "backup_weekly"):
        text = fresh[name]
        assert "project_write" in text
        assert "session's working folder" in text and "A file under /tmp or $W is refused" in text, name
        assert "$W/pj" not in text, name


def test_the_backup_review_check_ignores_other_journal_entries(tmp_path):
    """A promotion-check entry written earlier the same day must not pass for the daily review."""
    text = _build(tmp_path)["backup_learning"]
    assert '"-weekly", "-checks" or "-checks-" plus a number' in text


def test_the_review_moves_history_to_the_vault_and_writes_the_docs_through_the_engine(tmp_path):
    """Dec 1, 2026: history goes to the vault, the project docs are rendered by engine.docs, principles weekly."""
    fresh = _build(tmp_path)
    for name in ("learning", "backup_learning"):
        t = fresh[name]
        assert "python3 -m engine.docs daily --state $W/state --vault $W/hk/vault --entry $W/entry.md --out $W/docs --files $F" in t
        assert "a chunk marked ON URL <the vault> goes to the vault, never the dashboard" in t and "VAULT NOT READ" in t
        assert "never project_read or edit them" in t and "project_read it, add the entry at the top" not in t
        assert "send the same project_write once more and do not report it" in t     # Dec 1: a first refusal is expected
        assert '"principles" (the standing conclusions' in t
        # Dec 1, 2026 (the owner: "if you don't look at all this information and data, how can you get better?")
        assert '"track_record" (every strategy' in t and '"calibration_log" (every parameter change' in t
        assert "Read all four before designing anything" in t
    for name in ("weekly", "backup_weekly"):
        assert "python3 -m engine.lessons save-principles --state $W/state --file $W/principles.json --out $W/pr" in fresh[name]


def test_the_daily_review_studies_and_records_every_weak_spot_it_finds(tmp_path):
    """Dec 2, 2026 (the owner: would you have fixed the weak spot if I had not told you to? never let it happen again)."""
    fresh = _build(tmp_path)
    for name in ("learning", "backup_learning"):
        t = fresh[name]
        assert "g. Weak spots (every trading day" in t and "never a suggestion for me to look into" in t
        assert "python3 -m engine.weakspots act --doc $W/out/docs/learning/weakspots.json --key <key>" in t
        assert "one of the day's ideas is built to fix it (step g)" in t
        assert "never on the live sample alone" in t and "the weak spots and opportunities worked on today" in t
