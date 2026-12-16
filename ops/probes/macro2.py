"""Probe (Dec 15, 2026, second try): the credit, rates and financial-conditions series the first macro probe could not
get (FRED timed out at 15 s from the runner). Longer waits, one series at a time, and the Treasury's own yield-curve
files as a second source. Public series only. Run in GitHub Actions: python3 macro2.py <out dir>
Output: macro2.csv.gz (date, series, value), macro2_meta.json (what each source returned)."""
import csv, datetime as dt, gzip, io, json, pathlib, sys, time, urllib.request
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
T0, BUDGET, rows, meta = time.time(), 12 * 60, [], {}


def get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


for sid in ("BAMLH0A0HYM2", "T10Y2Y", "DGS10", "DGS2", "NFCI", "BAMLC0A0CM", "T10Y3M", "DFF"):
    if time.time() - T0 > BUDGET - 200:
        meta["fred_" + sid] = {"rows": 0, "error": "skipped: time budget"}
        continue
    for url in (f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=2006-01-01", f"https://fred.stlouisfed.org/data/{sid}.txt"):
        try:
            txt, n = get(url, 75), 0
            for ln in txt.splitlines():
                f = ln.replace(",", " ").split()
                if len(f) >= 2 and len(f[0]) == 10 and f[0][4] == "-":
                    try:
                        rows.append((f[0], "fred_" + sid.lower(), float(f[1]))); n += 1
                    except ValueError:
                        pass
            meta["fred_" + sid] = {"rows": n, "url": url.split("?")[0]}
            if n:
                break
        except Exception as e:  # noqa: BLE001
            meta["fred_" + sid] = {"rows": 0, "error": repr(e)[:160]}
    print(sid, meta["fred_" + sid], flush=True)
for year in range(2007, dt.date.today().year + 1):
    if time.time() - T0 > BUDGET - 20:
        break
    try:
        txt = get("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                  f"{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv", 40)
        rd = list(csv.reader(io.StringIO(txt)))
        hdr = [h.strip() for h in rd[0]]
        n = 0
        for r in rd[1:]:
            try:
                d = dt.datetime.strptime(r[0], "%m/%d/%Y").date().isoformat()
            except Exception:  # noqa: BLE001
                continue
            for col in ("3 Mo", "2 Yr", "10 Yr", "30 Yr"):
                if col in hdr and r[hdr.index(col)].strip():
                    rows.append((d, "ust_" + col.lower().replace(" ", ""), float(r[hdr.index(col)]))); n += 1
        meta[f"treasury_{year}"] = {"rows": n}
    except Exception as e:  # noqa: BLE001
        meta[f"treasury_{year}"] = {"rows": 0, "error": repr(e)[:160]}
    print(year, meta[f"treasury_{year}"], flush=True)
with gzip.open(out / "macro2.csv.gz", "wt", newline="") as f:
    w = csv.writer(f); w.writerow(["date", "series", "value"]); w.writerows(sorted(set(rows)))
(out / "macro2_meta.json").write_text(json.dumps({"rows": len(rows), "sources": meta, "seconds": round(time.time() - T0)}, indent=1))
print("rows", len(rows))
