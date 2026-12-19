"""Dec 19, 2026 (owner): the code repo goes private, the price feed moves to the public aznh0pe/swing-desk-data, and
every record is backed up daily to the private aznh0pe/swing-desk-records. Every task reads market data from the data
repo; each task's own text is a short loader of its instructions; the evening snapshot pushes the records."""
import importlib.util
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ops"))


def _build(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "ops" / "build_prompts.py"), "--artifact", "https://claude.ai/artifact/X",
                    "--out", str(tmp_path)], check=True, capture_output=True)
    return tmp_path


def test_every_task_reads_market_data_from_the_data_repo(tmp_path):
    out = _build(tmp_path)
    for f in out.glob("*.md"):
        t = f.read_text()
        assert not re.search(r"-b data https://github\.com/aznh0pe/swing-desk[ `/]", t), f.name
        assert "fetch_branch('aznh0pe/swing-desk','data'" not in t, f.name
        if "-b data" in t:
            assert "-b data https://github.com/aznh0pe/swing-desk-data" in t, f.name
        assert "public GitHub repo aznh0pe/swing-desk " not in t and "my public GitHub repo aznh0pe/swing-desk (" not in t, f.name


def test_each_task_has_a_short_loader_for_a_file_that_exists(tmp_path):
    import build_prompts as B
    out = _build(tmp_path)
    for name, (_, file, short) in B.LOADERS.items():
        t = (out / "loaders" / f"{name}.txt").read_text()
        assert (out / file).exists(), file
        assert f'path "tasks/{file}"' in t and f"/tmp/sd-prompt/ops/generated/{file}" in t
        assert "https://github.com/aznh0pe/swing-desk /tmp/sd-prompt" in t and "{" not in t
        assert len(t) < 2500 and short in t


def test_the_ship_gate_publishes_the_task_files_with_the_engine():
    spec = importlib.util.spec_from_file_location("ship", ROOT / "ops" / "ship.py")
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    assert S.served("ops/generated/premarket.md") == "tasks/premarket.md"
    assert S.served("ops/generated/loaders/premarket.txt") is None
    assert S.served("ops/learning_prompt.md") is None
    files = S.publish_list(["ops/generated/learning.md"])
    assert files == [{"as": "tasks/learning.md", "path": str(ROOT / "ops/generated/learning.md")}]


def test_the_evening_snapshot_backs_up_records_only_to_the_records_repo():
    t = (ROOT / "ops" / "snapshot_prompt.md").read_text()
    assert "5b. Records backup (evening run only" in t
    assert "git clone --depth 1 https://github.com/aznh0pe/swing-desk-records" in t
    assert "never to aznh0pe/swing-desk or aznh0pe/swing-desk-data" in t
    assert t.index("5b. Records backup") < t.index("6. Receipt")
