"""Where the desk's permanent history lives: vault artifacts, each with its own database, one per year.

Dec 1, 2026 (the owner: build for many years ahead, no end date): the capacity model (engine/capacity.py) showed that
even lossless, compressed archives would fill the dashboard's database (100 MB) in about three years. So archives
go to a vault: a separate artifact whose database holds only documents written once and never edited
(archive/<kind>-<YYYY-MM-DD>-<NN>, plus meta/vault with its description and tally). The dashboard keeps what runs
read (recent records, the research index, the digests); the vault keeps everything else, whole.

Each vault holds one calendar year (Vault 1: Dec 2026 through 2027), well under half of its size at the capacity
model's deliberately high rates, and the next one takes over on Jan 1 by itself: current() picks the vault whose
window holds today, and active() adds the previous one for the first RECENT_DAYS of a year, so housekeeping still
reads back (and then deletes the originals of) what it wrote there in the last days of December. Ten vaults were
made in advance on Dec 1, 2026 (through 2036); the daily storage line asks for more from VAULT_LEAD_DAYS before the
last window ends (engine/capacity.py dated_due). Nothing already written ever moves.
"""
import datetime as _dt

VAULTS = [
    {"name": "Swing Desk Vault 1", "url": "https://claude.ai/artifact/Bov9W7hfXo9uWstcczMqKt",
     "slug": "57885a4e-f4c7-49ec-9b7f-2d69019d09d7", "started": "2026-12-01", "until": "2027-12-31"},
    {"name": "Swing Desk Vault 2", "url": "https://claude.ai/artifact/4ybeQuX3cnDr8F9S5d1dMt",
     "slug": "20326af9-0e79-4b64-8425-37907e16b2cb", "started": "2028-01-01", "until": "2028-12-31"},
    {"name": "Swing Desk Vault 3", "url": "https://claude.ai/artifact/S6AyEg2vLgWTAp7vTfuMNf",
     "slug": "cb2d544e-7f62-483f-b6ec-eb4b3b5e01b8", "started": "2029-01-01", "until": "2029-12-31"},
    {"name": "Swing Desk Vault 4", "url": "https://claude.ai/artifact/3rWbgnMXq3BJbGRDHxcEGF",
     "slug": "171bf665-76a1-4f0f-be2d-72f40e8ce830", "started": "2030-01-01", "until": "2030-12-31"},
    {"name": "Swing Desk Vault 5", "url": "https://claude.ai/artifact/GZ2VfhaHXtgbk1bGRZNfoN",
     "slug": "7df1cd29-54b2-4807-8841-75f7fc90dce1", "started": "2031-01-01", "until": "2031-12-31"},
    {"name": "Swing Desk Vault 6", "url": "https://claude.ai/artifact/CU7u8tX7ZQ7so7RHo1sy3s",
     "slug": "5cdddbd0-392e-4a45-a824-1bc3d99c5916", "started": "2032-01-01", "until": "2032-12-31"},
    {"name": "Swing Desk Vault 7", "url": "https://claude.ai/artifact/RUHgayR6tsokXAfUQRpvAu",
     "slug": "c62ab0ca-bbce-4f04-8c8b-e5cc7accfbaa", "started": "2033-01-01", "until": "2033-12-31"},
    {"name": "Swing Desk Vault 8", "url": "https://claude.ai/artifact/TCYL5G4tUi3U8eRCKy1rho",
     "slug": "d42a17fe-1a70-4309-844d-cd856d79b5a2", "started": "2034-01-01", "until": "2034-12-31"},
    {"name": "Swing Desk Vault 9", "url": "https://claude.ai/artifact/BJ4pvjyDDniAcX8Q2eExjU",
     "slug": "535d6384-b0a7-4107-b4fd-ee1e57e1ea93", "started": "2035-01-01", "until": "2035-12-31"},
    {"name": "Swing Desk Vault 10", "url": "https://claude.ai/artifact/KdBEmeuwrTJUgC8vbpfFaB",
     "slug": "96d194a4-1b0c-4b19-85de-6f6f10ec905c", "started": "2036-01-01", "until": "2036-12-31"},
]
VAULT_SHARE = 0.6        # a vault is never planned past this share of its size (one year is well under half)
VAULT_LEAD_DAYS = 180    # the storage line asks for more vaults this long before the last window ends
RECENT_DAYS = 7          # housekeeping reads back the vault documents written this recently before deleting


def _today(today=None) -> _dt.date:
    if today is not None:
        return today if isinstance(today, _dt.date) else _dt.date.fromisoformat(str(today)[:10])
    try:
        from . import calendar as cal
        return cal.now_pt().date()
    except Exception:
        return _dt.date.today()


def current(today=None) -> dict:
    """The vault archives are written to today: the one whose window holds today (past the last window, the last)."""
    d = _today(today).isoformat()
    for v in VAULTS:
        if v["started"] <= d <= v["until"]:
            return v
    return VAULTS[-1] if d > VAULTS[-1]["until"] else VAULTS[0]


def active(today=None) -> list:
    """The vaults housekeeping reads back today, current first: the current one, and the one before it while
    documents written there in the last RECENT_DAYS can still be waiting for their originals to be deleted."""
    t = _today(today)
    cur = current(t)
    since = (t - _dt.timedelta(days=RECENT_DAYS)).isoformat()
    out = [cur]
    for v in VAULTS:
        if v is not cur and v["until"] >= since and v["started"] <= t.isoformat():
            out.append(v)
    return out


def days_left(today=None) -> int:
    """Days until the last vault's window ends."""
    return (_dt.date.fromisoformat(VAULTS[-1]["until"]) - _today(today)).days
