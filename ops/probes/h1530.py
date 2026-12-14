"""Probe (Dec 14, 2026): what a buy-near-the-close setup's price did between the 12:27 PM PT alert (3:27 PM ET)
and the close, for two years. Run in GitHub Actions (Yahoo is not reachable from the chat): python3 h1530.py <out dir>

The live order for these setups is a limit at the alert price, never chased; the backtest buys at the close whatever
it is. Nine days of the desk's own records say the limit keeps the setups that sag into the close and misses the ones
that firm up. Yahoo keeps 60-minute bars for 730 days: the 3:30 PM ET bar opens three minutes after the alert and
closes at the close. Output: h1530.csv.gz, one row per ticker and session (open, high, low, close of that bar and
the close of the bar before it)."""
import pathlib
import sys
import time

import pandas as pd
import yfinance as yf

out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
tickers = [t.strip() for t in (pathlib.Path(__file__).parent / "h1530_tickers.txt").read_text().split() if t.strip()]
rows, failed = [], []
for i in range(0, len(tickers), 60):
    batch = tickers[i:i + 60]
    df = None
    for attempt in range(3):
        try:
            df = yf.download(batch, period="730d", interval="60m", prepost=False, group_by="ticker", threads=True,
                             progress=False, auto_adjust=False, timeout=60)
            if df is not None and len(df):
                break
        except Exception as e:  # noqa: BLE001
            print("retry", i, repr(e)[:200], flush=True)
        time.sleep(5 + 10 * attempt)
    if df is None or not len(df):
        failed += batch
        continue
    idx = df.index.tz_convert("America/New_York") if df.index.tz is not None else df.index.tz_localize("UTC").tz_convert("America/New_York")
    for t in batch:
        try:
            g = df[t].copy()
        except KeyError:
            failed.append(t)
            continue
        g.index = idx
        g = g.dropna(subset=["Close"])
        if g.empty:
            failed.append(t)
            continue
        mins = g.index.hour * 60 + g.index.minute
        last = g[mins == 15 * 60 + 30]
        prev = g[mins == 14 * 60 + 30]
        d = pd.DataFrame({"date": last.index.date, "ticker": t, "o1530": last["Open"].to_numpy(), "h1530": last["High"].to_numpy(),
                          "l1530": last["Low"].to_numpy(), "c1530": last["Close"].to_numpy(), "v1530": last["Volume"].to_numpy()})
        p = pd.DataFrame({"date": prev.index.date, "c1430": prev["Close"].to_numpy()})
        rows.append(d.merge(p, on="date", how="left"))
    print(f"{min(i + 60, len(tickers))}/{len(tickers)} tickers, {sum(len(r) for r in rows)} rows, {len(failed)} failed", flush=True)
res = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
res.to_csv(out / "h1530.csv.gz", index=False, float_format="%.4f")
(out / "h1530_meta.txt").write_text(f"rows {len(res)}\ntickers {res['ticker'].nunique() if len(res) else 0}\nfailed {len(failed)}: {' '.join(failed[:80])}\n"
                                    f"dates {res['date'].min() if len(res) else ''} .. {res['date'].max() if len(res) else ''}\n")
print((out / "h1530_meta.txt").read_text())
