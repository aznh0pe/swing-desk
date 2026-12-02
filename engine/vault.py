"""Where the desk's permanent history lives: vault artifacts, each with its own database.

Dec 1, 2026 (the owner: build for many years ahead, no end date): the capacity model (engine/capacity.py) showed that
even lossless, compressed archives would fill the dashboard's database (100 MB) in about three years. So archives
go to a vault: a separate artifact whose database holds only archive documents, written once and never edited
(archive/<kind>-<YYYY-MM-DD>-<NN>). The dashboard keeps what runs read (recent records, the research index, the
digests); the vault keeps everything else, whole. When the capacity model has the current vault passing
VAULT_SHARE of its size within VAULT_LEAD_DAYS, the storage line warns, and the Swing Desk chat starts the next
vault and adds it here; archives already written stay where they are.
"""
VAULTS = [
    {"name": "Swing Desk Vault 1", "url": "https://claude.ai/artifact/Bov9W7hfXo9uWstcczMqKt",
     "slug": "57885a4e-f4c7-49ec-9b7f-2d69019d09d7", "started": "2026-12-01"},
]
VAULT_SHARE = 0.6
VAULT_LEAD_DAYS = 120
RECENT_DAYS = 7          # housekeeping reads back the vault documents written this recently before deleting


def current() -> dict:
    return VAULTS[-1]
