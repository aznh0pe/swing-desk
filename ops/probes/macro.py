"""Probe (Dec 15, 2026): market-wide readings the daily price bars do not carry, since 2007, for the A+ research:
volatility term structure and its own volatility (Cboe), credit spreads, rates and financial conditions (FRED),
cross-asset indexes and futures (Yahoo), and the Fed's meeting dates. Run in GitHub Actions:
python3 macro.py <out dir>

Why: the Dec 14 and Dec 15 sprints found that on ordinary calm bull days the desk's own daily bars hold no A+ trade
(ops/studies/dec14_sprint, dec15_earnings). The owner's order (Dec 15): expand the scope and find A+ states that have
not been used before. These are public market series only; nothing of the account is read or written.

Output: macro.csv.gz (date, series, value), fomc.json (meeting end dates found), raw_fomc_<year>.html.gz (so a parse
can be redone without the network), macro_meta.json (what each source returned)."""
import csv
import datetime as dt
import gzip
import io
import json
import pathlib
import re
import sys
import time
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
meta, rows = {}, []


T0 = time.time()
BUDGET = 14 * 60     # Dec 15: the first run hung on a slow source past the workflow's limit and saved nothing


def left():
    return BUDGET - (time.time() - T0)


def get(url, timeout=15, tries=2):
    last = None
    for k in range(tries):
        if left() < 5:
            raise TimeoutError("probe time budget used up")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1)
    raise last


def note(name, n=0, err=None, first=None, last=None):
    meta[name] = {"rows": n, "first": first, "last": last, **({"error": str(err)[:200]} if err else {})}
    print(name, meta[name], flush=True)


# ---- Cboe volatility indexes (daily OHLC history files)
for sym in ("VIX", "VIX9D", "VIX3M", "VIX6M", "VIX1Y", "VVIX", "SKEW", "VXN", "RVX", "OVX", "GVZ"):
    try:
        txt = get(f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{sym}_History.csv").decode("utf-8", "replace")
        rd = list(csv.reader(io.StringIO(txt)))
        hdr = [h.strip().upper() for h in rd[0]]
        ci = hdr.index("CLOSE") if "CLOSE" in hdr else len(hdr) - 1
        oi = hdr.index("OPEN") if "OPEN" in hdr else None
        n = 0
        for r in rd[1:]:
            try:
                d = dt.datetime.strptime(r[0].strip(), "%m/%d/%Y").date().isoformat()
                rows.append((d, f"cboe_{sym.lower()}", float(r[ci])))
                if oi is not None and sym in ("VIX", "VIX3M", "VVIX"):
                    rows.append((d, f"cboe_{sym.lower()}_open", float(r[oi])))
                n += 1
            except Exception:  # noqa: BLE001
                continue
        note(f"cboe_{sym}", n, first=rd[1][0] if len(rd) > 1 else None, last=rd[-1][0] if len(rd) > 1 else None)
    except Exception as e:  # noqa: BLE001
        note(f"cboe_{sym}", err=e)

# ---- Cboe put/call ratio archives (to 2019) for the first period
for name in ("totalpc", "equitypc", "indexpc"):
    try:
        txt = get(f"https://cdn.cboe.com/resources/options/volume_and_call_put_ratios/{name}.csv").decode("utf-8", "replace")
        n = 0
        for r in csv.reader(io.StringIO(txt)):
            try:
                d = dt.datetime.strptime(r[0].strip(), "%m/%d/%Y").date().isoformat()
                rows.append((d, f"cboe_{name}", float(r[-1])))
                n += 1
            except Exception:  # noqa: BLE001
                continue
        note(f"cboe_{name}", n)
    except Exception as e:  # noqa: BLE001
        note(f"cboe_{name}", err=e)

# ---- Yahoo daily closes: indexes and futures the desk's universe does not hold
YH = {"^MOVE": "move", "^TNX": "tnx", "^IRX": "irx", "^TYX": "tyx", "DX-Y.NYB": "dxy", "CL=F": "wti", "GC=F": "gold", "HG=F": "copper",
      "^GSPC": "spx", "^NDX": "ndx", "^RUT": "rut", "^SPXEW": "spxew", "^NYA": "nya", "BTC-USD": "btc", "^VIX": "yvix", "^VIX3M": "yvix3m",
      "^VVIX": "yvvix", "^SKEW": "yskew", "SHY": "shy"}   # ETFs come from the desk's own data branch, not from here
p1, p2 = int(dt.datetime(2006, 1, 1).timestamp()), int(time.time())
for sym, name in YH.items():
    ok = False
    for host in ("query1", "query2"):
        try:
            u = f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?period1={p1}&period2={p2}&interval=1d&events=div%2Csplit"
            j = json.loads(get(u))["chart"]["result"][0]
            ts = j["timestamp"]
            q = j["indicators"]["quote"][0]
            adj = (j["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q["close"]
            n = 0
            for t, c, a, o, v in zip(ts, q["close"], adj, q["open"], q.get("volume") or [None] * len(ts)):
                if c is None:
                    continue
                d = dt.datetime.utcfromtimestamp(t + 6 * 3600).date().isoformat()
                rows.append((d, f"y_{name}", round(float(a if a is not None else c), 6)))
                if o is not None and c:
                    rows.append((d, f"y_{name}_oc", round(float(c) / float(o) - 1, 6)))
                n += 1
            note(f"y_{name}", n, first=rows[-2 * n][0] if n else None, last=rows[-1][0] if n else None)
            ok = True
            break
        except Exception as e:  # noqa: BLE001
            err = e
    if not ok:
        note(f"y_{name}", err=err)
    time.sleep(0.3)

# ---- Fed meeting dates: the calendar page (recent years) and the yearly history pages
MON = {m: i + 1 for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                       "October", "November", "December"])}
MON.update({k[:3]: v for k, v in list(MON.items())})
fomc = set()
try:
    html = get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm").decode("utf-8", "replace")
    (out / "raw_fomc_calendar.html.gz").write_bytes(gzip.compress(html.encode()))
    for ym in re.finditer(r'(\d{4}) FOMC Meetings(.*?)(?=\d{4} FOMC Meetings|$)', html, re.S):
        year, block = int(ym.group(1)), ym.group(2)
        for mm in re.finditer(r'fomc-meeting__month[^>]*>\s*(?:<strong>)?([A-Za-z/]+).*?fomc-meeting__date[^>]*>\s*([0-9\-\*]+)', block, re.S):
            mon, days = mm.group(1).split("/")[-1], mm.group(2).replace("*", "")
            last = int(days.split("-")[-1])
            if mon in MON:
                try:
                    fomc.add(dt.date(year, MON[mon], last).isoformat())
                except ValueError:
                    pass
    note("fomc_calendar", len(fomc))
except Exception as e:  # noqa: BLE001
    note("fomc_calendar", err=e)
for year in range(2007, 2022):
    try:
        html = get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm").decode("utf-8", "replace")
        (out / f"raw_fomc_{year}.html.gz").write_bytes(gzip.compress(html.encode()))
        n0 = len(fomc)
        for mm in re.finditer(r'(January|February|March|April|May|June|July|August|September|October|November|December)'
                              r'(?:/(January|February|March|April|May|June|July|August|September|October|November|December))?'
                              r'\s+(\d{1,2})(?:\s*-\s*(\d{1,2}))?\s*(?:,)?\s*Meeting\s*-\s*' + str(year), html):
            mon = mm.group(2) or mm.group(1)
            day = int(mm.group(4) or mm.group(3))
            try:
                fomc.add(dt.date(year, MON[mon], day).isoformat())
            except ValueError:
                pass
        note(f"fomc_{year}", len(fomc) - n0)
    except Exception as e:  # noqa: BLE001
        note(f"fomc_{year}", err=e)
    time.sleep(0.3)
(out / "fomc.json").write_text(json.dumps(sorted(fomc)))

# ---- FRED (no key needed for the graph csv)
FRED = ["DGS2", "DGS10", "DGS3MO", "T10Y2Y", "T10Y3M", "BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLH0A3HYC", "NFCI", "ANFCI", "STLFSI4",
        "DTWEXBGS", "DFF", "SOFR", "WALCL", "RRPONTSYD", "WTREGEN", "DCOILWTICO", "T5YIE", "T10YIE", "VIXCLS", "ICSA", "USEPUINDXD"]
for sid in FRED:
    if left() < 30:
        note(f"fred_{sid}", err="skipped: time budget")
        continue
    try:
        txt = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=2006-01-01").decode("utf-8", "replace")
        n, first, last = 0, None, None
        for r in list(csv.reader(io.StringIO(txt)))[1:]:
            try:
                v = float(r[1])
            except Exception:  # noqa: BLE001
                continue
            rows.append((r[0], f"fred_{sid.lower()}", v))
            first = first or r[0]
            last = r[0]
            n += 1
        note(f"fred_{sid}", n, first=first, last=last)
    except Exception as e:  # noqa: BLE001
        note(f"fred_{sid}", err=e)
    time.sleep(0.4)


with gzip.open(out / "macro.csv.gz", "wt", newline="") as f:
    w = csv.writer(f)
    w.writerow(["date", "series", "value"])
    w.writerows(sorted(set(rows)))
(out / "macro_meta.json").write_text(json.dumps({"built": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z", "rows": len(rows),
                                                 "sources": meta}, indent=1))
print("rows", len(rows), "fomc", len(fomc))
