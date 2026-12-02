"""Dec 1, 2026 (the owner: many years ahead, no end date, never a limit hit): the capacity model adds up every kind of
record year by year against every limit, from rates set above what the live desk measured. These tests hold the
design to it, and a few dated tripwires make sure the work the model dates is built before it is needed."""
import datetime as dt
import pathlib
import re

from engine import capacity as CP
from engine import vault as VT

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _without(p, keys=("trades", "ledger", "archive_index", "lessons")):
    return (p["db_bytes"] - sum(p["bytes"].get(k, 0) for k in keys), p["db_docs"] - sum(p["docs"].get(k, 0) for k in keys))


def test_the_dashboard_stays_under_half_of_every_limit_for_twenty_years():
    for y in (1, 5, 10, 20):
        p = CP.project(y)
        b, d = _without(p)
        assert b < 0.5 * CP.LIMITS["db_bytes"] and d < 0.5 * CP.LIMITS["db_docs"], (y, b, d)
        assert p["knowledge"] < 0.5 * CP.LIMITS["knowledge"], (y, p["knowledge"])
        assert p["biggest_doc"] < 0.7 * CP.LIMITS["doc_bytes"], (y, p["biggest_doc"])


def test_everything_including_the_dated_work_fits_until_that_work_is_due():
    years_to_rollup = (dt.date.fromisoformat(CP.ROLLUP_BY) - dt.date(2026, 11, 5)).days / 365 + 1
    p = CP.project(years_to_rollup)
    assert p["db_bytes"] < 0.6 * CP.LIMITS["db_bytes"] and p["db_docs"] < 0.6 * CP.LIMITS["db_docs"]
    assert p["export_calls"] < CP.LIMITS["export_calls"], p["export_calls"]
    years_to_tiering = (dt.date.fromisoformat(CP.TIERING_BY) - dt.date(2026, 11, 5)).days / 365 + 1
    b, d = _without(CP.project(years_to_tiering), ("trades", "ledger"))
    assert b < 0.6 * CP.LIMITS["db_bytes"] and d < 0.6 * CP.LIMITS["db_docs"]


def test_each_year_of_history_fits_in_its_own_vault_and_the_next_takes_over_by_itself():
    assert CP.years_per_vault() >= 1.0                         # the busiest year stays under VAULT_SHARE of one vault
    assert VT.VAULT_LEAD_DAYS >= 90 and VT.VAULT_SHARE <= 0.6
    for a, b in zip(VT.VAULTS, VT.VAULTS[1:]):                 # contiguous yearly windows, no gap, no overlap
        assert (dt.date.fromisoformat(b["started"]) - dt.date.fromisoformat(a["until"])).days == 1, (a["name"], b["name"])
    assert len({v["url"] for v in VT.VAULTS}) == len(VT.VAULTS) and all(v["url"].startswith("https://claude.ai/artifact/") for v in VT.VAULTS)
    assert VT.current(dt.date(2026, 12, 2))["name"] == "Swing Desk Vault 1" and VT.current(dt.date(2027, 12, 31))["name"] == "Swing Desk Vault 1"
    assert VT.current(dt.date(2028, 1, 1))["name"] == "Swing Desk Vault 2" and VT.current(dt.date(2029, 6, 1))["name"] == "Swing Desk Vault 3"
    assert VT.current(dt.date(2030, 6, 1))["name"] == "Swing Desk Vault 3"     # none made in time: the last keeps taking history
    assert len(VT.VAULTS) == 3                                                   # Dec 1, 2026: three years kept ready, no more
    assert [v["name"] for v in VT.active(dt.date(2028, 1, 5))] == ["Swing Desk Vault 2", "Swing Desk Vault 1"]   # read both
    assert [v["name"] for v in VT.active(dt.date(2028, 1, 9))] == ["Swing Desk Vault 2"]
    assert VT.days_left(dt.date.today()) > VT.VAULT_LEAD_DAYS, "make more vaults (engine/vault.py)"


def test_running_out_of_vaults_is_asked_for_months_ahead():
    assert any("more vault artifacts" in w for w, _ in CP.dated_due(dt.date(2029, 8, 1)))
    assert not any("more vault artifacts" in w for w, _ in CP.dated_due(dt.date(2027, 1, 1)))


def test_trades_and_ledger_roll_up_is_built_before_it_is_due():
    """Tripwire: the dashboard reads trades and the ledger whole (about 1,400 documents a year)."""
    if dt.date.today() > dt.date.fromisoformat(CP.ROLLUP_BY):
        assert CP.ROLLUP_BUILT, "build the yearly roll-up of trades and the ledger into the vault (engine/capacity.py ROLLUP_BY)"


def test_index_and_lesson_tiering_is_built_before_it_is_due():
    if dt.date.today() > dt.date.fromisoformat(CP.TIERING_BY):
        raise AssertionError("move research index rows older than 5 years and lesson shards older than 3 to the vault")


def test_every_collection_the_desk_writes_has_a_retention_rule():
    """A new kind of record ships with its growth rate and its retention rule (Nov 28, 2026)."""
    src = "\n".join(p.read_text() for p in (ROOT / "engine").glob("*.py")) + (ROOT / "dashboard" / "index.html").read_text()
    names = set(re.findall(r'"collection":\s*"([a-z_]+)"', src)) | set(re.findall(r'collection\("([a-z_]+)"\)', src))
    names |= set(re.findall(r'SHARD_COLLECTION = "([a-z_]+)"', src))
    missing = sorted(n for n in names if n not in CP.RULES)
    assert not missing, missing


def test_the_daily_outlook_warns_when_growth_outruns_the_model():
    line, warn = CP.outlook_line(60, 50_000, 900_000_000)
    assert "20-year outlook" in line and any("growing faster than the capacity model" in w for w in warn)
    line, warn = CP.outlook_line(26, 1_259, 8_382_283)                # the live database on Dec 1, 2026
    assert not any("growing faster" in w for w in warn)
