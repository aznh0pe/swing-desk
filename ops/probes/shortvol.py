"""Probe (Dec 15, 2026): FINRA's daily short-sale volume for the desk's tickers, as far back as FINRA's public files
go (about 2009). Run in GitHub Actions: python3 shortvol.py <out dir>

Why: the owner's order (Dec 15) is to look beyond what has been done. Every strategy so far reads price and volume
bars; none reads who is selling. FINRA publishes, for every stock and every day, how much of the off-exchange volume
was sold short. A dip pressed by short sellers and a dip sold by holders may bounce differently, and that is
information the bars do not carry. Public market data only; nothing of the account is read or written.

Output: shortvol_<years>.parquet (date, ticker, short, total: shares, summed over FINRA's reporting facilities),
shortvol_meta.json (days found per year, which file kinds answered, failures)."""
import concurrent.futures as cf
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.request

import pandas as pd

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
T0 = time.time()
BUDGET = 36 * 60


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


uni = json.loads(get("https://raw.githubusercontent.com/aznh0pe/swing-desk-data/data/universe.json"))
# Dec 15: the first run read the wrong key of universe.json, matched no ticker and saved nothing
rows_u = uni if isinstance(uni, list) else (uni.get("items") or uni.get("tickers") or uni.get("universe") or [])
want = set()
for r in rows_u:
    t = r.get("ticker") if isinstance(r, dict) else r
    if t and not str(t).startswith("^"):
        want.add(str(t).upper())
        want.add(str(t).upper().replace("-", "."))
        want.add(str(t).upper().replace("-", "/"))
print("tickers wanted", len(want), flush=True)
if len(want) < 500:
    raise SystemExit(f"only {len(want)} tickers read from universe.json: stopping before any download")

start, end = dt.date(2009, 8, 3), dt.date.today()
days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
days = [d for d in days if d.weekday() < 5]
KINDS = ("CNMS", "FNSQ", "FNYX", "FNQC", "FNRA")


def parse(raw):
    res = {}
    for ln in raw.decode("latin-1", "replace").splitlines()[1:]:
        f = ln.split("|")
        if len(f) < 5 or f[1] not in want:
            continue
        try:
            s, t = float(f[2]), float(f[4])
        except ValueError:
            continue
        k = f[1].replace(".", "-").replace("/", "-")
        a = res.get(k)
        res[k] = (s + a[0], t + a[1]) if a else (s, t)
    return res


def one(d):
    if time.time() - T0 > BUDGET:
        return d, None, "budget"
    ymd = d.strftime("%Y%m%d")
    got, kinds = {}, []
    order = KINDS if d >= dt.date(2018, 8, 1) else KINDS[1:] + KINDS[:1]
    for kind in order:
        if kind != "CNMS" and "CNMS" in kinds:
            break
        for attempt in range(2):
            try:
                res = parse(get(f"https://cdn.finra.org/equity/regsho/daily/{kind}shvol{ymd}.txt"))
                if res:
                    kinds.append(kind)
                    if kind == "CNMS":
                        got = res
                    else:
                        for k, (s, t) in res.items():
                            a = got.get(k)
                            got[k] = (s + a[0], t + a[1]) if a else (s, t)
                break
            except Exception as e:  # noqa: BLE001
                code = getattr(e, "code", None)
                if code in (403, 404):
                    break
                time.sleep(1.5)
    return d, got, "+".join(kinds)


first = one(dt.date(2024, 12, 2))     # one known day first, so a refusal shows in the log at once
print("known day 2024-12-02:", len(first[1] or {}), "tickers,", first[2] or "no file answered", flush=True)
recs, meta_days, fails = [], {}, 0
with cf.ThreadPoolExecutor(12) as ex:
    for n, (d, got, kinds) in enumerate(ex.map(one, days)):
        if not got:
            fails += kinds != "" or d.weekday() < 5
            continue
        y = str(d.year)
        m = meta_days.setdefault(y, {"days": 0, "kinds": {}})
        m["days"] += 1
        m["kinds"][kinds] = m["kinds"].get(kinds, 0) + 1
        iso = d.isoformat()
        recs.extend((iso, k, int(s), int(t)) for k, (s, t) in got.items() if t > 0)
        if n % 250 == 0:
            print(d, len(recs), round(time.time() - T0), "s", flush=True)

df = pd.DataFrame(recs, columns=["date", "ticker", "short", "total"])
df["date"] = pd.to_datetime(df["date"])
df["ticker"] = df["ticker"].astype("category")
df["short"] = df["short"].astype("int64")
df["total"] = df["total"].astype("int64")
files = []
if len(df):
    for lo, hi in ((2009, 2013), (2014, 2017), (2018, 2021), (2022, 2024), (2025, 2100)):
        part = df[(df.date.dt.year >= lo) & (df.date.dt.year <= hi)]
        if len(part):
            name = f"shortvol_{lo}_{min(hi, end.year)}.parquet"
            part.to_parquet(out / name, compression="zstd", index=False)
            files.append({"file": name, "rows": int(len(part))})
(out / "shortvol_meta.json").write_text(json.dumps({"built": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z", "rows": int(len(df)),
                                                    "days_tried": len(days), "days_without_data": int(fails), "by_year": meta_days,
                                                    "files": files, "seconds": round(time.time() - T0)}, indent=1))
print("rows", len(df), "files", files, "seconds", round(time.time() - T0))
