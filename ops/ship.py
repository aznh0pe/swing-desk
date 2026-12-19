"""The one way a change reaches the dashboard: GitHub first, the dashboard second.

Dec 15, 2026: the daily review told the owner "The dashboard's engine copy and GitHub differ". The chat had published
an engine fix to the dashboard and only then pushed it to GitHub; the push was refused (the new code named private
details, since scrubbed), so for hours the two copies differed. Three rules now make that impossible:

  1. Nothing private is committed: a privacy scan (kept outside this repo, because its word list is private)
     runs on every commit and push through git hooks, and again in the gate below.
  2. Push first, publish second: `python3 ops/ship.py gate` prints the files to publish ONLY when the work tree is
     clean, the manifest matches the code, the privacy scan passes and GitHub main already is this commit. If the push
     did not go through, nothing is published, so the two copies cannot differ: the fix waits, and the owner is told
     in the chat in the same minute.
  3. A watchdog: every chat relay check-in (ops/CHAT_RELAY.md) runs `python3 ops/ship.py verify --dashboard <fp>`
     with the fingerprint in the dashboard's engine/MANIFEST.json, hours before the 3:12 PM review compares them.

  python3 ops/ship.py gate [--since <ref>]     check, then print the publish list (as -> path)
  python3 ops/ship.py done <dashboard version> record what was published (refs/shipped/dashboard)
  python3 ops/ship.py verify --dashboard <fp>  compare the dashboard's fingerprint with GitHub main's manifest
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import version as V  # noqa: E402

SCAN = os.environ.get("SD_PRIVACY_SCAN", "/home/claude/work/privacy_scan.py")
REMOTE = os.environ.get("SD_REMOTE", "github")
SHIPPED = "refs/shipped/dashboard"


def _git(*a, cwd=ROOT) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, cwd=cwd).stdout.strip()


def served(rel: str) -> str | None:
    """Where a repo file is served on the dashboard, or None if it is not published there."""
    if rel == "dashboard/index.html":
        return "index.html"
    if rel == "ops/engine_manifest.json":
        return "engine/MANIFEST.json"
    if rel.startswith("ops/generated/") and rel.count("/") == 2 and rel.endswith(".md"):
        return "tasks/" + rel.rsplit("/", 1)[1]   # Dec 19, 2026: the task instructions the loaders read (build_prompts.LOADERS)
    if rel in V.files(ROOT):
        return rel + ".txt" if rel.endswith(".py") else rel
    return None


def publish_list(changed: list) -> list:
    out = [{"as": served(f), "path": str(ROOT / f)} for f in changed if served(f) and (ROOT / f).exists()]
    if any(x["as"].startswith("engine/") for x in out) and not any(x["as"] == "engine/MANIFEST.json" for x in out):
        out.append({"as": "engine/MANIFEST.json", "path": str(ROOT / "ops/engine_manifest.json")})
    return out


def removed_list(changed: list) -> list:
    """Published files that no longer exist in the repo (to pass as remove)."""
    out = []
    for f in changed:
        if not (ROOT / f).exists() and (f.startswith("engine/") or f.startswith("config/")):
            out.append(f + ".txt" if f.endswith(".py") else f)
    return out


def gate_problems(remote_head: str, head: str, dirty: str, manifest_fp: str, code_fp: str, scan_rc: int | None) -> list:
    p = []
    if dirty:
        p.append("uncommitted changes: commit them first (git status)")
    if manifest_fp != code_fp:
        p.append(f"ops/engine_manifest.json says {manifest_fp} but the code is {code_fp}: run python3 ops/publish_engine.py and commit")
    if scan_rc is None:
        p.append(f"the privacy scan is not installed at {SCAN}: rebuild it before shipping (it must run before every commit and push)")
    elif scan_rc != 0:
        p.append("the privacy scan failed: replace the private details with made-up values and amend")
    if remote_head != head:
        p.append(f"NOT PUSHED: GitHub main is {remote_head[:7] or 'unknown'} and this commit is {head[:7]}. Run `git push {REMOTE} HEAD:main` "
                 "first. Publish nothing until the push has gone through; if it is refused, tell the owner in the chat now.")
    return p


def gate(since: str | None) -> int:
    head = _git("rev-parse", "HEAD")
    remote_head = (_git("ls-remote", REMOTE, "main").split() or [""])[0]
    dirty = _git("status", "--porcelain")
    manifest_fp = json.loads((ROOT / "ops/engine_manifest.json").read_text()).get("fingerprint")
    scan_rc = None
    if pathlib.Path(SCAN).exists():
        base = _git("rev-parse", "--verify", "-q", SHIPPED) or f"{REMOTE}/main"
        scan_rc = subprocess.run([sys.executable, SCAN, "range", f"{since or base}..HEAD"], cwd=ROOT).returncode
    probs = gate_problems(remote_head, head, dirty, manifest_fp, V.fingerprint(ROOT), scan_rc)
    if probs:
        print("SHIP GATE CLOSED. Publish nothing.")
        for x in probs:
            print(" -", x)
        return 2
    base = since or _git("rev-parse", "--verify", "-q", SHIPPED)
    changed = _git("diff", "--name-only", f"{base}..HEAD").splitlines() if base else list(V.files(ROOT)) + ["dashboard/index.html"]
    files, gone = publish_list(changed), removed_list(changed)
    print(f"SHIP GATE OPEN: GitHub main is this commit ({head[:7]}), engine {manifest_fp}.")
    if not files and not gone:
        print("Nothing to publish: no published file changed since the last ship.")
    else:
        print("publish_files files:", json.dumps(files))
        if gone:
            print("publish_files remove:", json.dumps(gone))
        print("Then: python3 ops/ship.py done <the version publish_files returned>")
    return 0


def verify(dashboard_fp: str) -> int:
    subprocess.run(["git", "fetch", "-q", REMOTE, "main"], cwd=ROOT)
    try:
        gh = json.loads(_git("show", f"{REMOTE}/main:ops/engine_manifest.json")).get("fingerprint")
    except Exception:
        gh = None
    if gh and gh == dashboard_fp:
        print(f"IN SYNC: the dashboard and GitHub main both run engine {gh}.")
        return 0
    print(f"OUT OF SYNC: the dashboard runs {dashboard_fp}, GitHub main's manifest says {gh}. Fix it now, before the next "
          "review: push the missing commits (or publish the missing files), then run this again.")
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gate")
    g.add_argument("--since")
    d = sub.add_parser("done")
    d.add_argument("version")
    v = sub.add_parser("verify")
    v.add_argument("--dashboard", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        return gate(a.since)
    if a.cmd == "verify":
        return verify(a.dashboard)
    _git("update-ref", SHIPPED, "HEAD")
    print(f"recorded: dashboard version {a.version} = commit {_git('rev-parse', '--short', 'HEAD')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
