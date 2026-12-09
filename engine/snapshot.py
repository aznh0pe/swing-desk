"""The desk's whole database as plain files, twice a day: the insurance against losing the database tools.

Dec 8, 2026: a platform update took the Artifact and ArtifactData tools away from the Swing Desk chat and replaced
them with tools that read and write database documents only inside the conversation: a document can no longer be
saved to disk or written from a file, so nothing large can move. The scheduled runs still had the old tools that
night (checked with a probe run), but if they lose them the same way, everything the desk has learned would sit in a
database no run can read. Artifact FILES still move to and from disk with both sets of tools, so this module keeps
a copy of every database document as files in a private artifact of its own ("Swing Desk Snapshots"):

    python3 -m engine.export plan snapshot --artifact <dashboard url> --out $W/state     every collection, whole
    python3 -m engine.snapshot pack --state $W/state --out $W/pack                        -> $W/pack/site + publish.json
    (the run publishes $W/pack/site, the page with its files, to the snapshots artifact and reads the files back)
    python3 -m engine.snapshot verify --pack $W/pack --read <folder the read-back landed in>
    python3 -m engine.snapshot receipt --pack $W/pack --out $W/receipt --slot evening [--issue "..."]
    python3 -m engine.snapshot unpack --from <folder with the files> --out <state dir>   rebuild the export folder

The same run is the tools check: it loads the engine from the dashboard, exports documents to disk, publishes files,
reads them back and writes a document from a file, the four things every task needs. If one fails, the run sends a
phone alert hours before the next market run.

Format: <space>/<collection>-<NN>.json, each {"space", "collection", "part", "docs": [{"id", "version", "data"}]},
documents sorted by id, parts of at most PART_BYTES (so any tool can read one in a single call), and manifest.json
with every part's sha256. Plain JSON on purpose: no tool refuses it and a page can read it. "dashboard" is the
dashboard's database; "vault1" the current vault's.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

from . import calendar as cal
from .portfolio import _unwrap

PART_BYTES = 3_000_000          # a part stays under the 4 MiB one read call may return
SPACES = {"dashboard": "", "vault1": "vault"}     # space -> sub-folder of the export (the vault's calls use out_dir/vault)
SKIP = {"vault", "vault_1", "vault_2", "vault_3"}  # folders of the export that are not dashboard collections
MANIFEST = "manifest.json"
SITE = "site"                   # the folder of a pack that is published whole: the page, the manifest and the parts
STALE_HOURS = 30                # the evening summary says so when the newest snapshot is older than this
SNAPSHOTS_URL = "https://claude.ai/artifact/YLaGbi2WvbKkMmkURS95JM"   # "Swing Desk Snapshots", private, slug fdc6eecc-0e9d-4e6e-9965-5bd3b66e338e


PAGE = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Swing Desk Snapshots</title>
<style>
  body { font: 15px/1.5 system-ui, sans-serif; margin: 0; padding: 20px; background: #f6f7f9; color: #1b1f24; }
  @media (prefers-color-scheme: dark) { body { background: #14171a; color: #e6e8eb; } .card { background: #1d2126; border-color: #2c3239; } }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .sub { opacity: .75; margin: 0 0 16px; }
  .card { background: #fff; border: 1px solid #dde1e6; border-radius: 10px; padding: 14px 16px; margin: 0 0 12px; max-width: 760px; }
  table { border-collapse: collapse; width: 100%; }
  td, th { text-align: left; padding: 4px 8px 4px 0; font-variant-numeric: tabular-nums; }
  th { font-weight: 600; opacity: .7; font-size: 13px; }
  td.n { text-align: right; }
</style>
</head>
<body>
<h1>Swing Desk Snapshots</h1>
<p class="sub">A file copy of every record in the Swing Desk database, refreshed twice a day by a scheduled task. It exists so the desk's history can always be read back, whatever tools are available. Nothing here is edited by hand.</p>
<div class="card" id="status">Loading the latest snapshot&hellip;</div>
<div class="card" id="detail" hidden></div>
<script>
(async () => {
  const status = document.getElementById("status"), detail = document.getElementById("detail");
  try {
    const r = await fetch("manifest.json", { cache: "no-store" });
    if (!r.ok) throw new Error("no manifest yet");
    const m = await r.json();
    const made = new Date(m.made);
    status.textContent = "Latest snapshot: " + made.toLocaleString() + ". " + (m.docs || 0).toLocaleString() + " records in " +
      Object.keys(m.files || {}).length + " files (" + ((m.bytes || 0) / 1e6).toFixed(1) + " MB). Engine " + (m.engine || "unknown") + ".";
    const table = document.createElement("table");
    const head = table.insertRow();
    for (const h of ["Where", "Collection", "Records", "Files"]) { const th = document.createElement("th"); th.textContent = h; head.appendChild(th); }
    for (const [space, cols] of Object.entries(m.spaces || {})) {
      for (const [name, c] of Object.entries(cols)) {
        const row = table.insertRow();
        const cells = [space === "vault1" ? "Vault 1" : "Dashboard", name, (c.docs || 0).toLocaleString(), String((c.parts || []).length)];
        cells.forEach((t, i) => { const td = row.insertCell(); td.textContent = t; if (i > 1) td.className = "n"; });
      }
    }
    detail.appendChild(table);
    detail.hidden = false;
  } catch (e) {
    status.textContent = "No snapshot has been published yet.";
  }
})();
</script>
</body>
</html>
'''


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _collections(root: pathlib.Path, skip=()) -> list:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name not in skip and not p.name.startswith(("_", ".")))


def read_docs(folder: pathlib.Path) -> tuple[list, list]:
    """Every document of an exported collection folder as {"id", "version", "data"}, sorted by id; and the files
    that could not be read."""
    docs, bad = [], []
    for f in sorted(folder.glob("*.json")):
        try:
            doc, ver = _unwrap(json.loads(f.read_text()))
        except Exception as e:      # noqa: BLE001
            bad.append(f"{folder.name}/{f.name}: {e!r}"[:160])
            continue
        if not isinstance(doc, dict):
            bad.append(f"{folder.name}/{f.name}: not a document")
            continue
        docs.append({"id": str(doc.get("id") or f.stem), "version": ver, "data": doc})
    docs.sort(key=lambda d: d["id"])
    return docs, bad


def _parts(docs: list, limit: int) -> list:
    out, cur, size = [], [], 0
    for d in docs:
        n = len(json.dumps(d, separators=(",", ":"), default=str).encode())
        if cur and size + n > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(d)
        size += n
    if cur or not out:
        out.append(cur)
    return out


def pack(state_dir, out_dir, now=None, part_bytes: int = PART_BYTES) -> dict:
    """Write the files of a snapshot of the export in state_dir into out_dir; returns the manifest."""
    now = now or cal.now_pt()
    state, top = pathlib.Path(state_dir), pathlib.Path(out_dir)
    out = top / SITE
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(PAGE)       # the built-in publish action sends the page with its files
    try:
        from . import version as V
        engine = V.fingerprint()
    except Exception:   # noqa: BLE001
        engine = None
    man = {"made": now.isoformat(timespec="seconds"), "engine": engine, "format": 1, "spaces": {}, "files": {},
           "problems": []}
    publish = []
    for space, sub in SPACES.items():
        root = state / sub if sub else state
        if not root.is_dir():
            continue
        cols = {}
        for folder in _collections(root, SKIP if not sub else ()):
            docs, bad = read_docs(folder)
            man["problems"] += bad
            names = []
            for i, part in enumerate(_parts(docs, part_bytes), 1):
                name = f"{space}/{folder.name}-{i:02d}.json"
                body = json.dumps({"space": space, "collection": folder.name, "part": i, "docs": part},
                                  separators=(",", ":"), default=str, sort_keys=True).encode()
                p = out / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(body)
                man["files"][name] = {"sha256": _sha(body), "bytes": len(body), "docs": len(part)}
                names.append(name)
                publish.append({"as": name, "path": str(p)})
            cols[folder.name] = {"docs": len(docs), "parts": names}
        man["spaces"][space] = cols
    man["docs"] = sum(c["docs"] for s in man["spaces"].values() for c in s.values())
    man["bytes"] = sum(f["bytes"] for f in man["files"].values())
    mp = out / MANIFEST
    mp.write_text(json.dumps(man, indent=1, sort_keys=True))
    publish.append({"as": MANIFEST, "path": str(mp)})
    (top / "publish.json").write_text(json.dumps(publish, indent=1))
    return man


def _find(read_dir: pathlib.Path, name: str, sha: str | None):
    """The read-back copy of a published file: at its path under read_dir, or any file there with its sha256 (a tool
    may save files under names of its own)."""
    p = read_dir / name
    if p.is_file():
        return p
    if sha:
        for f in read_dir.rglob("*"):
            if f.is_file() and f.stat().st_size and _sha(f.read_bytes()) == sha:
                return f
    return None


def _manifest_in(folder: pathlib.Path) -> dict | None:
    """The newest snapshot manifest among the files of a folder, whatever the file is called."""
    found = []
    for f in [folder / MANIFEST] + sorted(folder.rglob("*")):
        if not f.is_file() or f.stat().st_size > 2_000_000:
            continue
        try:
            m = json.loads(f.read_text())
        except Exception:   # noqa: BLE001
            continue
        if isinstance(m, dict) and isinstance(m.get("files"), dict) and isinstance(m.get("spaces"), dict) and "made" in m:
            found.append(m)
    return max(found, key=lambda m: str(m.get("made"))) if found else None


def verify(pack_dir, read_dir) -> list:
    """Problems found comparing the files read back from the snapshots artifact with the ones packed ([] = identical)."""
    pack_dir, read_dir = pathlib.Path(pack_dir) / SITE, pathlib.Path(read_dir)
    man = json.loads((pack_dir / MANIFEST).read_text())
    bad = []
    for name, meta in sorted(man["files"].items()):
        f = _find(read_dir, name, meta["sha256"])
        if f is None:
            bad.append(f"{name}: not among the files read back")
        elif _sha(f.read_bytes()) != meta["sha256"]:
            bad.append(f"{name}: the copy read back differs from the one published")
    mf = _find(read_dir, MANIFEST, _sha((pack_dir / MANIFEST).read_bytes()))
    if mf is None or mf.read_bytes() != (pack_dir / MANIFEST).read_bytes():
        bad.append(f"{MANIFEST}: the copy read back is missing or differs")
    return bad


def unpack(from_dir, out_dir) -> dict:
    """Rebuild the export folder (<out>/<collection>/<id>.json, the vault under <out>/vault) from snapshot files.
    Every part is checked against the manifest first; a missing or changed part raises."""
    src, out = pathlib.Path(from_dir), pathlib.Path(out_dir)
    man = _manifest_in(src)
    if man is None:
        raise SystemExit(f"no {MANIFEST} under {src}")
    counts = {}
    for name, meta in sorted(man["files"].items()):
        f = _find(src, name, meta["sha256"])
        if f is None or _sha(f.read_bytes()) != meta["sha256"]:
            raise SystemExit(f"snapshot part {name} is missing or does not match the manifest")
        part = json.loads(f.read_text())
        sub = SPACES.get(part["space"], part["space"])
        folder = (out / sub if sub else out) / part["collection"]
        folder.mkdir(parents=True, exist_ok=True)
        for d in part["docs"]:
            (folder / f"{d['id']}.json").write_text(json.dumps({"id": d["id"], "data": d["data"], "version": d["version"]},
                                                               default=str))
        counts[f"{part['space']}/{part['collection']}"] = counts.get(f"{part['space']}/{part['collection']}", 0) + len(part["docs"])
    return {"made": man.get("made"), "docs": sum(counts.values()), "collections": counts}


def receipt(pack_dir, out_dir, slot: str, issues: list, now=None) -> dict:
    """The run's small record (runs/snapshot-<date>-<slot>) and its writes file."""
    now = now or cal.now_pt()
    pack_dir, out = pathlib.Path(pack_dir) / SITE, pathlib.Path(out_dir)
    man = json.loads((pack_dir / MANIFEST).read_text()) if (pack_dir / MANIFEST).is_file() else {}
    did = f"snapshot-{now.date().isoformat()}-{slot}"
    issues = [str(x) for x in issues if str(x).strip()] + [f"Snapshot: {p}" for p in (man.get("problems") or [])[:5]]
    doc = {"id": did, "kind": "snapshot", "at": now.isoformat(timespec="seconds"), "slot": slot, "ok": not issues,
           "made": man.get("made"), "engine": man.get("engine"), "docs": man.get("docs"), "bytes": man.get("bytes"),
           "files": len(man.get("files") or {}),
           "collections": {s: {c: v["docs"] for c, v in cols.items()} for s, cols in (man.get("spaces") or {}).items()},
           "manifest_sha256": _sha((pack_dir / MANIFEST).read_bytes()) if man else None, "issues": issues}
    p = out / "docs" / "runs" / f"{did}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, default=str))
    (out / "writes.json").write_text(json.dumps([[{"op": "set", "collection": "runs", "doc_id": did, "file_path": str(p)}]]))
    return doc


def stale_problem(receipts: list, now) -> str | None:
    """For the evening summary: the newest snapshot is too old (or there is none yet after the first week)."""
    snaps = sorted((r for r in receipts if str(r.get("id", "")).startswith("snapshot-") and r.get("ok")),
                   key=lambda r: str(r.get("at")))
    if not snaps:
        return None                 # the runs export covers two days: no receipt at all is said by the phone alert
    import datetime as dt
    try:
        last = dt.datetime.fromisoformat(str(snaps[-1]["at"]))
    except Exception:   # noqa: BLE001
        return None
    age = (now - last).total_seconds() / 3600
    if age > STALE_HOURS:
        return (f"The last good file copy of the database (state snapshot) is {age:.0f} hours old (made "
                f"{last.strftime('%b %-d, %-I:%M %p')}); it runs twice a day. Tell Claude in the Swing Desk chat.")
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack"); p.add_argument("--state", required=True); p.add_argument("--out", required=True)
    v = sub.add_parser("verify"); v.add_argument("--pack", required=True); v.add_argument("--read", required=True)
    u = sub.add_parser("unpack"); u.add_argument("--from", dest="src", required=True); u.add_argument("--out", required=True)
    r = sub.add_parser("receipt"); r.add_argument("--pack", required=True); r.add_argument("--out", required=True)
    r.add_argument("--slot", default="evening"); r.add_argument("--issue", action="append", default=[])
    a = ap.parse_args(argv)
    if a.cmd == "pack":
        man = pack(a.state, a.out)
        if not man["docs"]:
            print("SNAPSHOT EMPTY: the export folder holds no documents; publish nothing and report it.")
            return 1
        pub = json.loads((pathlib.Path(a.out) / "publish.json").read_text())
        print(f"SNAPSHOT PACKED: {man['docs']} documents, {man['bytes']:,} bytes in {len(man['files'])} files "
              f"(+ {MANIFEST}); problems: {len(man['problems'])}.")
        for s, cols in man["spaces"].items():
            print(f"  {s}: " + ", ".join(f"{c} {v['docs']}" for c, v in cols.items()))
        print(f"PUBLISH to the snapshots artifact {SNAPSHOTS_URL}: the page {a.out}/{SITE}/index.html with its {len(pub)} "
              f"supporting files, which are everything else under {a.out}/{SITE} (each at its path relative to that folder; "
              f"they are also listed with their \"as\" paths in {a.out}/publish.json).")
        return 0
    if a.cmd == "verify":
        bad = verify(a.pack, a.read)
        print("SNAPSHOT VERIFIED: every file read back is identical to the one published." if not bad
              else "SNAPSHOT NOT VERIFIED: " + " | ".join(bad[:8]))
        return 0 if not bad else 1
    if a.cmd == "unpack":
        print(json.dumps(unpack(a.src, a.out)))
        return 0
    doc = receipt(a.pack, a.out, a.slot, a.issue)
    print(f"RECEIPT {doc['id']}: ok {doc['ok']}, {doc['docs']} documents, {doc['files']} files; issues: {len(doc['issues'])}. "
          f"Its write is in {a.out}/writes.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
