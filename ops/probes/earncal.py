"""Probe (Dec 15, 2026): earnings report dates for the desk's stocks since 2008, from Nasdaq's public earnings calendar
(the source the data feed already reads every evening for the days ahead). Run in GitHub Actions:
python3 earncal.py <out dir>

Why: on calm bull days without broadening breadth, daily price bars hold no A+ trade at the desk's exits (the Dec 14
sprint, ops/studies/dec14_sprint). Earnings are information the bars do not carry. The SEC's filing index would give
the dates too, but sec.gov refuses GitHub's runners (earn8k.py, Dec 15: every request 403).

Output: earncal.csv.gz, one row per report of a desk ticker: date, ticker, when (pre-market, after-hours or not
supplied), eps, forecast, surprise %; earncal_meta.json with the rows found per year. Public calendar data only."""
import concurrent.futures as cf
import csv
import datetime as dt
import gzip
import json
import pathlib
import sys
import time
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HDR = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Origin": "https://www.nasdaq.com",
       "Referer": "https://www.nasdaq.com/"}
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
want = {t.strip().upper() for t in (pathlib.Path(__file__).parent / "h1530_tickers.txt").read_text().split() if t.strip()}
start, end = dt.date(2008, 1, 1), dt.date.today()
days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
days = [d for d in days if d.weekday() < 5]
T0 = time.time()
BUDGET = 38 * 60                                   # the workflow stops at 45 minutes: keep what was read


def one(day):
    if time.time() - T0 > BUDGET:
        return day, None, "out of time"
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={day.isoformat()}"
    err = ""
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=25) as r:
                js = json.loads(r.read().decode())
            return day, ((js or {}).get("data") or {}).get("rows") or [], ""
        except Exception as e:
            err = f"{type(e).__name__} {str(e)[:60]}"
            time.sleep(1.5 * (k + 1))
    return day, None, err


rows, failed, all_rows, by_year = [], [], {}, {}
with cf.ThreadPoolExecutor(max_workers=5) as ex:
    for n, (day, res, err) in enumerate(ex.map(one, reversed(days)), 1):      # newest first: a cut-off run keeps recent years
        if res is None:
            failed.append(f"{day}: {err}")
        else:
            all_rows[day.year] = all_rows.get(day.year, 0) + len(res)
            for r in res:
                tk = str(r.get("symbol") or "").upper()
                if tk in want:
                    rows.append((day.isoformat(), tk, str(r.get("time") or "").replace("time-", ""), r.get("eps"),
                                 r.get("epsForecast"), r.get("surprise")))
                    by_year[day.year] = by_year.get(day.year, 0) + 1
        if n % 400 == 0:
            print(n, "days,", len(rows), "rows,", len(failed), "failed,", round(time.time() - T0), "s", flush=True)

rows.sort()
with gzip.open(out / "earncal.csv.gz", "wt", newline="") as f:
    w = csv.writer(f)
    w.writerow(["date", "ticker", "when", "eps", "forecast", "surprise_pct"])
    w.writerows(rows)
(out / "earncal_meta.json").write_text(json.dumps({
    "days_asked": len(days), "days_failed": len(failed), "first_failures": failed[:8], "rows": len(rows),
    "tickers": len({r[1] for r in rows}), "desk_rows_by_year": dict(sorted(by_year.items())),
    "calendar_rows_by_year": dict(sorted(all_rows.items()))}, indent=1))
print("done:", len(rows), "rows for", len({r[1] for r in rows}), "tickers;", len(failed), "days failed")
