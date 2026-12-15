"""Probe (Dec 15, 2026): earnings release dates for the desk's stocks since 2008, from the SEC's own filing index.
Run in GitHub Actions (sec.gov is not reachable from the chat): python3 earn8k.py <out dir>

Why: on calm bull days without broadening breadth, daily price bars hold no A+ trade at the desk's exits (the Dec 14
sprint, ops/studies/dec14_sprint). Earnings are information the bars do not carry: a company reports its results in
a Form 8-K with item 2.02 ("Results of Operations and Financial Condition"), and the filing's acceptance time says
whether it came before the open or after the close. With the dates, post-earnings and pre-earnings setups can be
tested in both periods like any other idea.

Output: earn8k.csv.gz, one row per filing: ticker, cik, form (8-K or 8-K/A), filed (date), accepted (UTC time),
items. Public company filings only; nothing of the account is used or written."""
import csv
import gzip
import json
import pathlib
import sys
import time
import urllib.request

# sec.gov answers 403 to a client it cannot identify; it asks for a name and a contact address in the User-Agent.
UAS = ["Swing Desk Research aznh0pe@users.noreply.github.com", "swing-desk-research/1.0 (aznh0pe@users.noreply.github.com)",
       "SwingDesk aznh0pe@users.noreply.github.com"]
UA = {"User-Agent": UAS[0], "Accept-Encoding": "gzip, deflate"}
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
tickers = [t.strip().upper() for t in (pathlib.Path(__file__).parent / "h1530_tickers.txt").read_text().split() if t.strip()]


def get(url, tries=4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                raw = r.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            time.sleep(0.13)                       # under the SEC's 10 requests a second
            return json.loads(raw)
        except Exception as e:                     # 429 or a dropped connection: back off and retry
            err = e
            time.sleep(2 + 3 * k)
    raise err


def reachable():
    """Which User-Agent the SEC accepts from this runner, on both hosts (printed, so a refusal can be read in the log)."""
    for ua in UAS:
        ok = True
        for url in ("https://www.sec.gov/files/company_tickers.json", "https://data.sec.gov/submissions/CIK0000320193.json"):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={**UA, "User-Agent": ua}), timeout=30) as r:
                    print("OK ", r.status, url.split("/")[2], "|", ua, flush=True)
            except Exception as e:
                ok = False
                body = ""
                try:
                    body = e.read()[:300].decode("utf-8", "replace").replace("\n", " ")
                except Exception:
                    pass
                print("ERR", getattr(e, "code", type(e).__name__), url.split("/")[2], "|", ua, "|", body, flush=True)
            time.sleep(1)
        if ok:
            return ua
    return None


ua = reachable()
if not ua:
    (out / "earn8k_meta.json").write_text(json.dumps({"error": "sec.gov refused every request from this runner (see the run log)"}))
    print("SEC NOT REACHABLE from this runner")
    sys.exit(0)
UA["User-Agent"] = ua
cik_of = {str(v["ticker"]).upper(): int(v["cik_str"]) for v in get("https://www.sec.gov/files/company_tickers.json").values()}
rows, missing, failed = [], [], []
for n, tk in enumerate(tickers, 1):
    cik = cik_of.get(tk) or cik_of.get(tk.replace(".", "-"))
    if not cik:
        missing.append(tk)                         # ETFs and anything the SEC lists under another symbol
        continue
    try:
        sub = get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        blocks = [sub["filings"]["recent"]]
        for f in sub["filings"].get("files") or []:
            if str(f.get("filingTo") or "9999") >= "2008-01-01":
                blocks.append(get("https://data.sec.gov/submissions/" + f["name"]))
        for b in blocks:
            for form, filed, acc, items in zip(b["form"], b["filingDate"], b["acceptanceDateTime"], b["items"]):
                if form in ("8-K", "8-K/A") and filed >= "2008-01-01" and "2.02" in str(items).split(","):
                    rows.append((tk, cik, form, filed, acc, items))
    except Exception as e:
        failed.append(f"{tk}: {type(e).__name__} {str(e)[:80]}")
    if n % 50 == 0:
        print(n, "tickers,", len(rows), "filings", flush=True)

rows.sort()
with gzip.open(out / "earn8k.csv.gz", "wt", newline="") as f:
    w = csv.writer(f)
    w.writerow(["ticker", "cik", "form", "filed", "accepted", "items"])
    w.writerows(rows)
(out / "earn8k_meta.json").write_text(json.dumps({"tickers": len(tickers), "with_filings": len({r[0] for r in rows}),
                                                  "filings": len(rows), "no_cik": missing, "failed": failed}, indent=1))
print("done:", len(rows), "filings for", len({r[0] for r in rows}), "tickers; no CIK:", len(missing), "; failed:", len(failed))
