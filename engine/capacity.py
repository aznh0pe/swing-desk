"""How the desk's records grow over the years, against every limit they live under.

    python3 -m engine.capacity [--years 20]

Dec 1, 2026 (the owner: build for many years ahead, no end date, never hit a limit): every kind of record has a
growth rate and a retention rule, and this model adds them up year by year: the dashboard database (100 MB, 25,000
documents, 256 KB a document), the daily review's export (calls per run) and the project's knowledge store (2
million). tests/test_capacity_longterm.py fails if anything passes half a limit within 20 years, so a change that
adds a record without a retention rule cannot ship. The daily storage meter compares the live database with the
model and warns when the desk grows faster than the model assumes.

Rates were measured on the live desk on Dec 1, 2026 (26 days, 18 trading days, one of them a selloff with 414 A+
setups) and set above what was measured, so the model errs on the side of more.
"""
from __future__ import annotations

import argparse
import json
import math

from . import archive as AR
from . import docs as DC
from . import export as EX

LIMITS = {"db_bytes": 100_000_000, "db_docs": 25_000, "doc_bytes": 256_000, "knowledge": 2_000_000, "export_calls": 80}
TD = 252                                   # trading days a year
CAL = 365
# per trading day: (new documents, bytes per document). Measured Dec 1, 2026 -> used here:
#   alerts 37/day x 2.6 KB -> 60 x 2.8 KB; scans 4.5/day x 62 KB -> 6 x 80 KB; journal 1.2/day x 27 KB -> 1.5 x 30 KB;
#   research ideas 5/day x 2.0 KB -> 6 x 2.2 KB; results 5.5/day x 7.5 KB -> 7 x 8 KB; lessons 3/day x 0.9 KB -> 4 x 1 KB;
#   trades 1.7/day x 0.6 KB -> 2.5 x 0.7 KB; ledger 2.2/day x 0.2 KB -> 3 x 0.3 KB.
RATES = {"alerts": (60, 2_800), "scans": (6, 80_000), "journal": (1.5, 30_000), "research": (6, 2_200),
         "research_results": (7, 8_000), "lessons": (4, 1_000), "trades": (2.5, 700), "ledger": (3, 300)}
COMPRESS = 3.0                             # archive compression assumed (measured: research specs 3.6x, text 4-6x)
INDEX_ROW = 1_800                          # bytes of one research index row before compression (rules ~1 KB + latest result)
FIXED = {"strategy": (4, 600_000), "config": (1, 2_000), "docs": (2, 250_000), "learning_head": (4, 300_000),
         "runs": (15, 1_000)}
JOURNAL_TEXT_PER_DAY = 8_000               # project-doc text a trading day (Learning Journal), Operations 2,000
OPS_TEXT_PER_DAY = 2_000
PLAYBOOK = 160_000                         # rewritten whole each week; bounded by the number of strategies
RUNBOOK_BYTES = 14_000                     # engine/runbook.py
DIGEST_BYTES = 60_000                      # a year's digest of one doc (a line of about 160 bytes per entry)
RETESTS_A_DAY = 3                          # settled ideas re-tested in rotation (research.retest_specs), back in the log
ROLLUP_BUILT = False                       # trades and ledger are kept whole (see test_capacity_longterm.py)
# Every collection the desk writes, with its retention rule. A new kind of record ships with an entry here (a test
# reads the engine and the dashboard for collection names and fails on one that is missing).
RULES = {
    "alerts": f"whole {EX.ARCHIVE_ALERTS_DAYS} days (an open trade's alert stays), then the vault",
    "scans": f"whole {EX.KEEP_SCAN_DAYS} days (never the newest 60), then the vault",
    "journal": f"whole {EX.JOURNAL_KEEP_DAYS} days, then the vault",
    "research": f"while active (last test within {EX.RESEARCH_HOT_DAYS} days, a candidate or live), then the vault + the index",
    "research_results": f"the latest per idea while active; replaced ones {EX.RESULTS_KEEP_DAYS} days; then the vault",
    "archive": "dashboard: the research index and the yearly digests only; all other archives are in the vault",
    "learning": ("lessons head, principles, the learning record (last 12 months monthly, 5 folded years, compressed: "
                 "bounded by the number of strategies, never by time), portfolio, storage, one calibration log a year, and the "
                 "weak-spot tracker (open ones plus the last 100 closed, 12 notes each), the account day by day (this year and "
                 "last, older years one line each), the review log (45 days day by day, older days counted into "
                 "their year), the owner's questions asked in the chat with his answers (learning/questions, kept) and the "
                 "23/5 timing study (learning/timing: every sent setup's timings for 180 days, in one compressed document per "
                 "month (learning/timing_<month>, about 50 KB), then monthly tallies kept for good, and one line a day of "
                 "the market's sessions). "
                 "What these documents trim is not lost: every week's copy of each, whole, is in the vault "
                 "(engine/backup.py)"),
    "lessons": "older lessons, kept; to the vault after 3 years (tripwire: TIERING_BY)",
    "docs": "the Journal and Operations entries not yet archived (engine/docs.py)",
    "runs": ("3 days: receipts of chat runs and the twice-daily attention digests (runs/attention-*, a view of what the "
             "runs left; what it reports is kept by the runs themselves and posted in the Swing Desk chat)"),
    "strategy": ("parameters and backtest report, split under 150 KB (engine/bigdoc.py); both are rewritten every Saturday, and "
                 "the vault keeps each week's parameters (with that week's test evidence) and a digest of each week's "
                 "report, and the report whole once a month (engine/backup.py)"),
    "config": "settings, one document",
    "trades": "kept whole; yearly roll-up to the vault due by ROLLUP_BY",
    "ledger": "kept whole; yearly roll-up to the vault due by ROLLUP_BY",
    "meta": "vault description and tally, one document in each vault",
}
ROLLUP_BY = "2028-06-30"                   # trades and ledger: about 1,400 documents a year; the dashboard reads them whole
TIERING_BY = "2031-06-30"                  # research index rows and lesson shards older than 5 / 3 years go to the vault
TIERING_BUILT = False
DATED = {"trades": ROLLUP_BY, "ledger": ROLLUP_BY, "archive_index": TIERING_BY, "lessons": TIERING_BY}
DATED_LEAD_DAYS = 180                      # the daily review starts asking for dated work this long before it is due
START = "2026-11-05"
# the share of each limit the desk may reach within 20 years (tests/test_capacity_longterm.py): half of the database's
# limits and of the knowledge store; parts and documents are fitted under 150 KB by design (59% of one document);
# the review's export calls are a working budget, not a hard limit
SHARE = {"db_bytes": 0.5, "db_docs": 0.5, "knowledge": 0.5, "doc_bytes": 0.7, "export_calls": 0.9}


COMPRESS_BY = {"scans": 5.0, "alerts": 4.0, "journal": 4.0, "research": 3.0, "doctext": 3.0, "backup": 4.0}
# assumed; the vault's own tally (meta/vault, kept by housekeeping) measures what is really stored
BACKUP_WEEKLY = 560_000                    # raw bytes a week: learning documents, settings, parameters, recent trades, and
#                                            (Dec 3, 2026) the digest of that week's backtest report
BACKUP_MONTHLY_RESEARCH = 1_550_000        # raw bytes a month on top: the research ideas still in the log, the index, and
#                                            (Dec 3, 2026) the backtest report whole


def _frozen() -> dict:
    """{collection: years after which it stops growing in the dashboard}: the dated work moves it out by then."""
    import datetime as _dt
    start = _dt.date.fromisoformat(START)
    return {k: (_dt.date.fromisoformat(d) - start).days / CAL for k, d in DATED.items()}


def project(years: float, rates: dict | None = None, freeze: dict | None = None) -> dict:
    """After `years`: the dashboard's documents and bytes, the vault's (all vaults together), the daily review's export
    calls and the knowledge store. Archives go to the vault (engine/vault.py); the dashboard keeps recent records,
    the research index, the digests, the lessons, trades, the ledger and the parameters."""
    r = dict(RATES, **(rates or {}))
    tdays = years * TD
    freeze = freeze or {}

    def tdays_of(k):
        return min(tdays, freeze[k] * TD) if k in freeze else tdays
    out = {"docs": {}, "bytes": {}, "vault_bytes": 0.0, "vault_docs": 0.0}

    def add(k, n, b):
        out["docs"][k] = out["docs"].get(k, 0) + n
        out["bytes"][k] = out["bytes"].get(k, 0) + b

    def vault(kind, raw):
        stored = raw / COMPRESS_BY[kind]
        out["vault_bytes"] += stored
        out["vault_docs"] += min(tdays, math.ceil(stored / (AR.PART_BYTES * 0.8))) + stored / AR.PART_BYTES

    def whole_then_vault(k, keep_days, keep_min=0):
        n, size = r[k]
        made = n * tdays
        hot = min(made, max(n * keep_days * TD / CAL, keep_min))
        add(k, hot, hot * size)
        vault(k if k in COMPRESS_BY else "journal", (made - hot) * size)

    whole_then_vault("scans", EX.KEEP_SCAN_DAYS, 60)
    whole_then_vault("alerts", EX.ARCHIVE_ALERTS_DAYS)
    whole_then_vault("journal", EX.JOURNAL_KEEP_DAYS)
    # research: ideas and their latest results stay while active, replaced results 90 days, then the vault + the index
    ni, si = r["research"]
    nr, sr = r["research_results"]
    ideas = ni * tdays
    hot_ideas = min(ideas, (ni + RETESTS_A_DAY) * EX.RESEARCH_HOT_DAYS * TD / CAL)
    add("research", hot_ideas, hot_ideas * si)
    hot_res = min(nr * tdays, hot_ideas + nr * EX.RESULTS_KEEP_DAYS * TD / CAL * 0.5)
    add("research_results", hot_res, hot_res * sr)
    vault("research", max(0.0, ideas - hot_ideas) * si + max(0.0, nr * tdays - hot_res) * sr)
    idx = max(0.0, min(ideas, ni * tdays_of("archive_index")) - hot_ideas) * INDEX_ROW / COMPRESS
    add("archive_index", math.ceil(idx / AR.PART_BYTES) if idx else 0, idx)
    nl, sl = r["lessons"]
    lb = nl * tdays_of("lessons") * sl
    add("lessons", math.ceil(lb / 150_000), lb)                 # their own collection, never in the review's export
    add("learning", 0, 0)
    add("calibration_log", math.ceil(yrs_ := tdays / TD), yrs_ * 40_000)     # learning/changes_<year>, compressed
    for k in ("trades", "ledger"):
        nk, sk = r[k]
        add(k, nk * tdays_of(k), nk * tdays_of(k) * sk)
    for k, (dn, db) in FIXED.items():
        add(k, dn, db)
    digests = 2 * math.ceil(years)
    add("digests", digests, digests * DIGEST_BYTES)
    vault("doctext", (JOURNAL_TEXT_PER_DAY + OPS_TEXT_PER_DAY) * tdays)
    # weekly backups (engine/backup.py), and every trade and ledger entry once a month
    yrs = tdays / TD
    per_year = sum(r[k][0] * TD * r[k][1] for k in ("trades", "ledger"))       # raw bytes of money records a year
    fz = min(freeze.get("trades", yrs), yrs)
    money_months = 12 * per_year * (fz * fz / 2 + (yrs - fz) * fz)               # every record, copied each month
    vault("backup", BACKUP_WEEKLY * 52 * yrs + BACKUP_MONTHLY_RESEARCH * 12 * yrs + money_months)
    out["db_docs"] = sum(out["docs"].values())
    out["db_bytes"] = sum(out["bytes"].values())
    pg = EX.PAGE

    def pages(n, size):
        return max(1, math.ceil(n / size))
    out["export_calls"] = (pages(out["docs"]["trades"], pg["trades"]) + pages(out["docs"]["ledger"], pg["ledger"]) + 2
                           + pages(4, pg["learning"]) + pages(out["docs"]["research"], pg["research"])
                           + pages(out["docs"]["research_results"], pg["research_results"]) + 1
                           + pages(r["alerts"][0] * EX.ALERTS_DAYS * TD / CAL, pg["alerts"])
                           + pages(r["scans"][0] * EX.LEARN_SCANS_DAYS * TD / CAL, pg["scans"])
                           + pages(r["journal"][0] * EX.JOURNAL_DAYS * TD / CAL, pg["journal"])
                           + pages(out["docs"]["archive_index"], pg["archive"]) + 2)
    shown = JOURNAL_TEXT_PER_DAY * DC.JOURNAL_DAYS + RUNBOOK_BYTES + OPS_TEXT_PER_DAY * DC.OPS_DAYS
    in_project = min(digests, 2 * (DC.DIGEST_YEARS + 1))              # older yearly digests leave the project
    out["knowledge"] = (shown + PLAYBOOK + in_project * DIGEST_BYTES) / 4       # tokens, about 4 bytes each
    # the largest document that grows with time (scans are held under their limit by scan.fit_scan_doc)
    out["biggest_doc"] = max(AR.PART_BYTES, 150_000, DIGEST_BYTES,
                             (JOURNAL_TEXT_PER_DAY * DC.JOURNAL_DAYS + DC.MOVE_BYTES) / COMPRESS)
    return out


def years_per_vault(rates=None) -> float:
    """Years one vault would take to reach VAULT_SHARE of its size at the model's rates in the busiest year of the
    next 20 (each vault holds one calendar year, engine/vault.py)."""
    from . import vault as VT
    years = [vault_year(y, rates) for y in range(1, 21)]
    worst = {"bytes": max(v["bytes"] for v in years), "docs": max(v["docs"] for v in years)}
    return min(LIMITS["db_bytes"] * VT.VAULT_SHARE / max(worst["bytes"], 1),
               LIMITS["db_docs"] * VT.VAULT_SHARE / max(worst["docs"], 1))


def vault_year(year: int, rates=None) -> dict:
    """What the vault receives in one year of the desk's life: {"bytes", "docs"}."""
    a, b = project(year, rates, _frozen()), project(year - 1, rates, _frozen()) if year > 1 else None
    return {"bytes": a["vault_bytes"] - (b["vault_bytes"] if b else 0), "docs": a["vault_docs"] - (b["vault_docs"] if b else 0)}


def shares(p: dict) -> dict:
    return {"db_bytes": p["db_bytes"] / LIMITS["db_bytes"], "db_docs": p["db_docs"] / LIMITS["db_docs"],
            "export_calls": p["export_calls"] / LIMITS["export_calls"], "knowledge": p["knowledge"] / LIMITS["knowledge"],
            "doc_bytes": p["biggest_doc"] / LIMITS["doc_bytes"]}


def first_year_over(share: float | None = None, years: int = 40, rates=None, without=(), dated_built: bool = False) -> dict:
    """{limit: first whole year in which it passes its share (SHARE, or `share` for all)} (absent when it never does
    within `years`). dated_built: as if the dated work (DATED) were built on time."""
    out = {}
    fz = _frozen() if dated_built else None
    for y in range(1, years + 1):
        p = project(y, rates, fz)
        for k in without:
            p["db_docs"] -= p["docs"].get(k, 0)
            p["db_bytes"] -= p["bytes"].get(k, 0)
        for k, v in shares(p).items():
            if v > (share if share is not None else SHARE[k]) and k not in out:
                out[k] = y
    return out


def dated_due(today) -> list:
    """The dated work that is not built and due within DATED_LEAD_DAYS (or overdue): [(what, due date)]."""
    import datetime as _dt
    from . import vault as VT
    out = []
    if VT.days_left(today) <= VT.VAULT_LEAD_DAYS:
        out.append(("more vault artifacts (the last one made holds " + VT.VAULTS[-1]["until"][:4] + ")", VT.VAULTS[-1]["until"]))
    for what, due, built in (("the yearly roll-up of trades and the ledger into the vault", ROLLUP_BY, ROLLUP_BUILT),
                             ("moving research index rows older than 5 years and lesson documents older than 3 to the vault",
                              TIERING_BY, TIERING_BUILT)):
        if not built and (_dt.date.fromisoformat(due) - today).days <= DATED_LEAD_DAYS:
            out.append((what, due))
    return out


def outlook_line(age_days: float, db_docs: int, db_bytes: int, today=None) -> tuple[str, list]:
    """One line for the daily storage report and its warnings: the 20-year outlook, whether the live database is
    growing faster than the model assumes (then the model's rates must be measured again), dated work coming due, and
    the vault's remaining life."""
    import datetime as _dt
    from . import vault as VT
    today = today or _dt.date.today()
    warn = []
    yrs = first_year_over(None, 20, dated_built=True)
    p = project(max(age_days, 1) / CAL)
    if age_days >= 30 and (db_docs > 1.5 * p["db_docs"] or db_bytes > 1.5 * p["db_bytes"]):
        warn.append(f"Storage: the database is growing faster than the capacity model assumes ({db_docs:,} documents and "
                    f"{db_bytes / 1e6:.1f} MB after {age_days:.0f} days against {p['db_docs']:,.0f} and {p['db_bytes'] / 1e6:.1f} MB "
                    "modelled). Tell Claude in the Swing Desk chat so the rates are measured again.")
    for k, y in yrs.items():
        if y <= 2 + age_days / CAL:
            warn.append(f"Storage: the capacity model has {k} passing {SHARE[k]:.0%} of its limit in year {y}, within two "
                        "years. Tell Claude in the Swing Desk chat so its retention is built now.")
    for what, due in dated_due(today):
        warn.append(f"Storage: {what} is due by {due} (engine/capacity.py). Tell Claude in the Swing Desk chat so it is "
                    "built before then.")
    v = VT.current(today)
    share = 1 / max(years_per_vault(), 1e-9) * VT.VAULT_SHARE
    if share > VT.VAULT_SHARE:
        warn.append(f"Storage: a year of history would fill {share:.0%} of a vault by the capacity model (more than "
                    f"{VT.VAULT_SHARE:.0%}). Tell Claude in the Swing Desk chat so the vaults are split by half-year.")
    txt = "; ".join(f"{k} in year {y}" for k, y in sorted(yrs.items(), key=lambda kv: kv[1])) or "nothing near a limit within 20 years"
    return (f"20-year outlook: {txt}; a year of history fills about {share:.0%} of a vault ({v['name']} holds "
            f"{v['started'][:4] if v['started'][:4] == v['until'][:4] else v['started'][:7] + ' to ' + v['until'][:4]}; "
            f"vaults are ready through {VT.VAULTS[-1]['until'][:4]})."), warn


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--years", type=int, default=20)
    a = ap.parse_args(argv)
    rows = []
    for y in (1, 2, 3, 5, 10, 15, 20, 30):
        if y > a.years:
            break
        p = project(y)
        rows.append({"year": y, "db_mb": round(p["db_bytes"] / 1e6, 1), "db_docs": round(p["db_docs"]),
                     "export_calls": p["export_calls"], "knowledge_tokens": round(p["knowledge"]),
                     "biggest_doc_kb": round(p["biggest_doc"] / 1000), "vault_mb": round(p["vault_bytes"] / 1e6, 1),
                     "shares": {k: round(v, 2) for k, v in shares(p).items()},
                     "largest": sorted(((round(b / 1e6, 1), k) for k, b in p["bytes"].items()), reverse=True)[:4]})
    print(json.dumps({"first_year_over_half": first_year_over(0.5, 40),
                      "first_year_over_share_dated_built": first_year_over(None, 40, dated_built=True),
                      "years_per_vault": round(years_per_vault(), 2),
                      "years": rows}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
