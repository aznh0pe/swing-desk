"""strategy/params can continue in detail documents, and every reader puts it back together (Dec 5, 2026).

The parameters every scan scores with reached 178 KB of a document's 256 that day (models of 28 strategies, research
specs, conditions, the weekly evidence). They split the way the backtest report does since Nov 28, one level down:
the inner params' large tables continue member by member in detail documents listed in params.detail_docs, while
"strategies" and "tiers" always stay in the main document. Readers merge: portfolio.load_state (every scan, the
review, the checks, research), the backup, housekeeping and the dashboard. A listed detail document that was not
exported stops the run: no scan ever scores with part of the parameters.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from engine import bigdoc as BD
from engine import housekeep as HK
from engine import portfolio as PF

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _params(n_models=50, n_custom=30):
    feats = [f"feature_{i}" for i in range(40)]
    model = lambda k: {"kind": "logit", "features": feats, "mean": {f: 0.1 * k for f in feats}, "std": {f: 1.0 for f in feats},
                       "coef": {f: 0.01 * k for f in feats}, "median": {f: 0.5 for f in feats}, "validation": {"auc": 0.6}}
    P = {"version": 3, "updated": "2026-12-05T18:18:46+00:00",
         "models": {f"S{k}": model(k) for k in range(n_models)},
         "custom": {f"R_{k}": {"spec": {"entry": {"rsi2_max": k}, "note": "x" * 900}} for k in range(n_custom)},
         "strategies": {f"S{k}": {"enabled": k % 3 > 0, "label": f"Strategy {k}"} for k in range(n_models)},
         "tiers": {"core": {"n": 596}, "ext": {"n": 1571, "note": "y" * 3000}},
         "grading": {"aplus_score": 50, "aplus_pwin": 0.76, "evidence_at": "2026-12-05T18:19:39+00:00"},
         "conditions": {"rule": "z" * 4000}}
    return {"params": P, "updated_at": P["updated"], "changelog_entry": ["Weekly recalibration: no material changes."]}


def _collection(head, details):
    return {"params": {"doc": head}, **{d["id"]: {"doc": d} for d in details}}


def test_the_params_split_below_the_budget_and_come_back_whole():
    doc = _params()
    assert BD._b(doc) > 180_000
    head, details = BD.split_params(doc, "params_detail_20261205-1230", budget=100_000)
    assert details and BD._b(head) <= 100_000 and all(BD._b(d) <= BD.DETAIL_MAX for d in details)
    inner = head["params"]
    assert inner["detail_docs"] == [d["id"] for d in details] and all(d["of"] == "params" for d in details)
    assert inner["strategies"] == doc["params"]["strategies"] and inner["tiers"] == doc["params"]["tiers"]   # pinned
    assert head["updated_at"] == doc["updated_at"] and head["changelog_entry"] == doc["changelog_entry"]
    whole, missing = BD.load_params(_collection(head, details))
    assert missing == [] and whole == doc
    # a small document is left as it is
    small = {"params": {"models": {}, "strategies": {}}, "updated_at": "x"}
    assert BD.split_params(small, "params_detail_x") == (small, [])
    assert BD.load_params({"params": {"doc": small}}) == (small, [])


def _export(tmp_path, head, details):
    """The strategy collection as the export tool saves it: one raw document per file, no version inside."""
    d = tmp_path / "strategy"
    d.mkdir(parents=True)
    for doc_id, doc in [("params", head)] + [(x["id"], x) for x in details]:
        (d / f"{doc_id}.json").write_text(json.dumps(doc))
    return d


def test_every_scan_reads_the_params_whole_and_stops_if_a_detail_document_is_missing(tmp_path):
    doc = _params()
    head, details = BD.split_params(doc, "params_detail_20261205-1230", budget=100_000)
    sd = _export(tmp_path, head, details)
    st = PF.load_state(tmp_path)
    assert st["params_doc"] == doc
    (sd / f"{details[-1]['id']}.json").unlink()
    with pytest.raises(RuntimeError, match="never scores with part of the parameters"):
        PF.load_state(tmp_path)


def test_housekeeping_still_sees_research_strategies_whose_specs_moved_out(tmp_path):
    doc = _params()
    head, details = BD.split_params(doc, "params_detail_20261205-1230", budget=20_000)
    assert not set(head["params"].get("custom") or {}) >= set(doc["params"]["custom"])   # some specs moved out
    _export(tmp_path, head, details)
    assert HK._live_ids(tmp_path) >= set(doc["params"]["custom"])


def test_the_dashboard_merges_the_params_like_the_engine():
    if not shutil.which("node"):
        pytest.skip("node not available")
    html = (ROOT / "dashboard" / "index.html").read_text()
    m = re.search(r"\n  const mergeParts = \(head, det\) => \{\n.*?\n  \};\n", html, re.S)
    assert m and "mergeParams" in html and "pHead.params.detail_docs" in html
    doc = _params()
    head, details = BD.split_params(doc, "params_detail_20261205-1230", budget=100_000)
    js = m.group(0) + (f"const head = {json.dumps(head['params'])};\nconst det = {json.dumps({d['id']: d for d in details})};\n"
                       "const full = mergeParts(head, det); delete full.detail_docs;\nprocess.stdout.write(JSON.stringify(full));")
    out = subprocess.run(["node"], input=js, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == doc["params"]
