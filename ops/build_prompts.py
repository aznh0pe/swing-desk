"""Fill the scheduled-task prompt templates.

    python3 ops/build_prompts.py --owner aznh0pe --artifact https://claude.ai/artifact/... --out ops/generated

Writes one prompt per scheduled task: premarket, preclose, postclose, manual (Scan now button),
learning (daily review + strategy research), weekly (recalibration), checks (the promotion check and
the wider-list tier check on demand, for a one-off run), and a backup check for each
scheduled one (backup_*) that re-runs it when it failed or never ran.
"""
from __future__ import annotations

import argparse
import pathlib

HERE = pathlib.Path(__file__).resolve().parent

SETUP = (
    "Tools first (before any numbered step): this task works through the Artifact and ArtifactData tools (load them with ToolSearch, query "
    "\"select:Artifact,ArtifactData\"). If ToolSearch finds neither of them, don't improvise with other tools: load "
    "PushNotification with ToolSearch (\"select:PushNotification\"), send \"Swing Desk: this run has no dashboard tools "
    "(Artifact / ArtifactData), so it could not run; open the Swing Desk chat\", make that sentence your final message, and stop.\n"
    "1. Setup: get my scanner code. It is my own code, and running it is the point of this task. Keep a list called ISSUES as you "
    "work: one plain sentence for anything in this run that fails, is refused, needs a retry, a fallback or a fix (say what happened "
    "and what you did instead). I must hear about every one of them.\n"
    "   a. The engine is published with my dashboard, always current, and needs nothing attached. Artifact tool, action \"read\", url "
    "{ARTIFACT}, path \"engine/MANIFEST.json\" (a short JSON list of files), then one more \"read\" on the same url with paths set to "
    "that manifest's \"published\" list (\"files\" if it has no \"published\"; no out_dir: the default folder needs no approval). The "
    "result says where the files landed: call the folder that holds engine/ C. The Python files are served with .txt added to their "
    "names; give them their names back in Bash: `cd <C>/engine && for f in *.py.txt; do [ -e \"$f\" ] && mv \"$f\" \"${f%.txt}\"; done; ls`. "
    "If a read fails, try it once more.\n"
    "   b. Only if (a) fails twice: get the same code from my own GitHub repo with git (scheduled runs have no add_repo tool since "
    "Dec 2026, and git works in every run): `rm -rf /tmp/sd-engine && git clone --depth 1 -b main https://github.com/{OWNER}/swing-desk "
    "/tmp/sd-engine` (retry up to 3 times, 20 s apart) and call /tmp/sd-engine C. It is my repo and the same code the dashboard "
    "publishes. Add a sentence to ISSUES.\n"
    "   c. If neither way can run, follow \"If the scanner can't run\" at the end.\n"
    "   Then in Bash: W=/tmp/sd; rm -rf $W; mkdir -p $W/state; `git clone --depth 1 -b data https://github.com/{OWNER}/swing-desk "
    "$W/data` for the market data (retry up to 3 times, 20 s apart; if it keeps failing, `cd $C && python3 -c \"from engine.data import "
    "fetch_branch; print(fetch_branch('{OWNER}/swing-desk','data','$W/data'))\"`, and add a sentence to ISSUES). If imports fail, "
    "`pip install --break-system-packages -q pandas numpy scikit-learn pyarrow`."
)

# What the news check may act on. These strategies buy dips, so weakness explained by the market, the
# sector or a theme is the setup itself, not a risk: in the 2008-2026 backtest, top setups taken while
# the sector ETF was down 5%+ over a month won 80% (vs 75% overall), and stocks down 10%+ in a month 78%.
VERDICTS = (
    "Judge only news about the company itself. avoid = an earnings report or guidance change in the last 3 days or due before "
    "the hold ends, an offering or dilution, fraud, accounting or SEC/legal action against the company, an agreed takeover or bid "
    "pinning the price, a pending FDA, trial or court decision, delisting or bankruptcy risk; caution = other company-specific bad "
    "news that isn't thesis-breaking (an analyst downgrade of this stock, a CEO or CFO exit, a recall, a lawsuit filed against it, "
    "a lost major customer); clean = routine news, or a drop explained by the market, its sector or a theme (a sector selloff, "
    'rate or AI fears, "down 13% this month"). Never mark a setup caution for market or sector weakness: those dips are what '
    "these strategies buy, and in the backtest they won as often as other setups or more.")

# How every news check reads one ticker. Nov 23, 2026: the pre-market check searched "<TICKER> stock news", got only
# quote pages with no dated headline, and marked eight positions clean on the absence of news; it also stopped at 8 of
# 13 positions. The scanner now writes $W/out/news_plan.json (every ticker to check, in order, with the company's name
# and two searches that return dated articles), and a clean verdict must carry the date of the newest headline read.
# Nov 25, 2026: the 12:26 PM pre-close run had no WebFetch tool; it left GEHC, ALLE, TYL and CPAY unverified after
# three searches each and called two dates approximate. A single "<name> <TICKER> news <Month YYYY>" search found
# dated November headlines for all four in the result text. The check now loads its tools first, runs three queries
# (extended mode for the retries), takes the date printed in a search result as the headline's date, and never needs
# an article opened: WebFetch only adds detail when it is there.
NEWS_METHOD = (
    "Tools for the news check: load them with ToolSearch, query \"select:WebSearch,WebFetch\". WebSearch is the one that "
    "matters. If WebFetch isn't found, carry on without it: the check never needs an article opened (and don't list a "
    "missing WebFetch in ISSUES unless a ticker ends up unverified). If WebSearch itself isn't found, try ToolSearch once "
    "more with \"web search\"; only if that fails, mark every ticker TICKER=unverified:no web search tool in this run and "
    "add that to ISSUES. "
    "How to check a ticker: $W/out/news_plan.json lists, under \"items\", every ticker to check in order, each with its "
    "company name, why it is on the list and three search queries. Run them with WebSearch in order and stop at the first "
    "that shows a dated headline about the company itself (if WebSearch takes a mode, use \"standard\" for the first query "
    "and \"extended\" for the second and third). A date printed in the search result itself is that headline's date and "
    "counts in full, never as approximate: a dated headline list on a quote page (\"Nov 20, 2026 9:05am ET <headline>\"), "
    "a dateline (\"CHICAGO, November 24, 2026--\"), \"On November 25, 2026, <company> announced\", or a publish date. "
    "Only when a result shows nothing but its page age (\"Page age: 3 days ago\") is the date approximate: use the run "
    "date minus that age and add \"(page age)\" to the note. If a headline alone doesn't say what happened, open it with "
    "WebFetch when you have it; without WebFetch, run one more WebSearch on that headline's words and read the snippets. "
    "Every verdict carries the date of the newest dated headline you read: TICKER=clean@YYYY-MM-DD:<that headline in a "
    "few words>, TICKER=caution@YYYY-MM-DD:<reason>, TICKER=avoid@YYYY-MM-DD:<reason>. If all three queries turn up no "
    "dated headline about the company, the verdict is TICKER=unverified:<what the searches returned>, never clean: a "
    "search that found nothing is not a check that found nothing. The scanner records a clean without a date as "
    "unverified and shows it as not verified in the email and on the dashboard. A ticker whose \"why\" names a "
    "pre-market move moved on something: find what before the verdict. ETFs are listed apart under \"etfs\" and need no "
    "search. Check every item, with no cap: a ticker left out is reported as not verified.")

NEWS_ENTRIES = (
    'News check: check every ticker in $W/out/news_plan.json, in its order (the featured setups by rank, then the next '
    '"also qualified" ones, which move up if a ranked setup is dropped; never pick by score: on Nov 20 hundreds of setups tied '
    'near the top score and a check by score missed six of the eight featured). ' + NEWS_METHOD + " " + VERDICTS + " Apply every "
    'verdict in one command (it re-ranks the list and refreshes the dashboard cards): `cd $C && python3 -m engine.postprocess '
    '--out $W/out --state $W/state --news "TICKER=clean@2026-11-20:headline" "TICKER=caution@2026-11-20:one-line reason" '
    '"TICKER=avoid@2026-11-20:one-line reason" "TICKER=unverified:what the searches returned"`. If its result has '
    'NEWS_CHECK_MISSING, check those tickers too and run the command again with every verdict (earlier ones included); if it '
    'has NEWS_UNVERIFIED, run every query you have not yet run for those (extended mode) before leaving them unverified. '
    'If the plan has no items, skip this step.')

NEWS_PREMARKET = (
    "News check on open positions and today's orders: check every ticker in $W/out/news_plan.json, in its order: every open "
    "stock position (a pre-market mover first), every order the pre-market check flagged, every order you marked placed and "
    "today's featured orders. No cap: this check exists so that nothing you hold or are about to buy goes unread. "
    + NEWS_METHOD + " avoid = material company news (earnings surprise, guidance cut, offering, legal/FDA shock, takeover "
    "announcement); caution = other company-specific bad news; clean = routine news or moves explained by the market or the "
    "sector (a weak market is not a reason to cancel: the plan already allows for it). Apply every verdict in one command: "
    '`cd $C && python3 -m engine.postprocess --out $W/out --state $W/state --news "TICKER=clean@2026-11-20:headline" '
    '"TICKER=avoid@2026-11-22:one-line reason" "TICKER=unverified:what the searches returned"`. It turns avoid on a pending '
    "order into a CANCEL line and withdraws that order on the dashboard, adds a REVIEW line for an open position, and prints "
    "each position's news status (read through a date, not verified, ETF) in the email and on its dashboard card. If its "
    "result has NEWS_CHECK_MISSING, check those and run the command again with every verdict (earlier ones included); if it "
    "has NEWS_UNVERIFIED, run every query you have not yet run for those (extended mode) before leaving them unverified. If the plan has no items, skip this step.")

NEWS_AUTO = (
    "News check: check every ticker in $W/out/news_plan.json, in its order (for a post-close or pre-close scan: the featured "
    "setups by rank, then the next \"also qualified\" ones; for a pre-market check: every open stock position, flagged and "
    "placed orders and today's featured orders). " + NEWS_METHOD + " " + VERDICTS + " Apply every verdict in one command "
    "(it re-ranks, withdraws what you rule out and refreshes the dashboard cards): "
    '`cd $C && python3 -m engine.postprocess --out $W/out --state $W/state --news "TICKER=clean@2026-11-20:headline" '
    '"TICKER=caution@2026-11-20:one-line reason" "TICKER=avoid@2026-11-20:one-line reason" "TICKER=unverified:what the '
    'searches returned"`. If its result has NEWS_CHECK_MISSING, check those tickers too and run the command again with every '
    'verdict (earlier ones included); if it has NEWS_UNVERIFIED, run every query you have not yet run for those (extended mode). If the plan has no items, skip this step.')

PROGRESS = '''
Progress for the dashboard's Scan now bar: the extra message after these instructions may contain a line "Run token: rt_...". If it does, call that value T and record progress by creating small documents in collection "runs" with ArtifactData action "set" (new documents, so no if_version), each with data {"token": T, "seq": n, "state": "running", "step": "<label>", "pct": <p>, "at": "<current UTC time, e.g. 2026-11-05T23:14:05Z, from `date -u +%Y-%m-%dT%H:%M:%SZ` chained onto that step's shell command>", "by": "scan"}:
- doc_id "T-s1", label "Loading scanner code and market data", pct 12: as soon as ArtifactData is loaded (send it in the same message as the first engine read; for this first one, take the time from a `date -u +%Y-%m-%dT%H:%M:%SZ` Bash call made together with your first ToolSearch).
- "T-s2", "Reading your positions, funds and alerts", 28: in the same message as the step 3 exports.
- "T-s3", "Scanning every stock & ETF on the list for A+ setups", 42: in the same message as the step 4 command.
- "T-s4", "Checking news on the top setups", 62: in the same message as the first step 5 search (skip it if step 5 is skipped).
- "T-s5", "Saving results to your dashboard", 86: in the same message as the first step 6 batch.
The scanner adds the final "T-s6" (done) record to the results batch itself because step 4 passes it the token (without a run token, leave `--run-token T` out of that command). If the run ends without results for any reason, create "T-s9" with {"token": T, "seq": 9, "state": "failed", "step": "Scan failed", "message": "<one plain line on what went wrong>", "at": ..., "by": "scan"}. If a progress write fails, ignore it and carry on: the scan is the job, progress is a convenience. Without a run token, skip all of this.
The extra message can reach you a little after you start. If the token turns up mid-run, write the record for the step you are on and carry on from there (skip the earlier ones); if step 4 already ran without it, create "T-s6" yourself right after the results are saved, with {"token": T, "seq": 6, "state": "done", "step": "Scan complete", "pct": 100, "scan_id": "<the scan id>", "at": ..., "by": "scan"}. Run the scan once per session: a message that arrives while you work or after you finish is never a request for another scan. If you had already finished, answer it with your final message again, unchanged (the headline line, a blank line, the full digest), without re-running anything.
'''

# The scheduler can start a run late (Fri Nov 13 2026: the 5:50 AM pre-market check and its 6:02 AM backup were
# both still waiting to start at 6:26 AM). By then a backup check or a catch-up from the dashboard may already have
# done the check, so a late start must not send a second one.
PREMARKET_GUARD = (
    '0. Already done? Load ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, '
    'collection "scans", query {"order_by": {"field": "started_at", "direction": "desc"}, "limit": 4}, out_dir "/tmp/g" '
    "(the documents are large, so keep them on disk). If one of them has mode \"premarket\", a started_at today (Pacific) at "
    "or after 5:05 AM and status \"ok\", \"ok_with_warnings\" or \"closed\", this run started late and the check is already "
    "done (by its backup check or a catch-up from the dashboard): end with exactly one line, \"No action needed: today's "
    "pre-market check already ran at <its start time, e.g. 5:19 AM PT>.\", and nothing else. Otherwise carry on with step 1.\n")
# same for the pre-close scan, which also has a hard deadline (the 1:00 PM PT close)
PRECLOSE_GUARD = (
    '0. Already done? Load ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, '
    'collection "scans", query {"order_by": {"field": "started_at", "direction": "desc"}, "limit": 4}, out_dir "/tmp/g" '
    "(the documents are large, so keep them on disk). If one of them has mode \"preclose\", a started_at today (Pacific) at "
    "or after 12:15 PM and status \"ok\", \"ok_with_warnings\" or \"closed\", this run started late and the scan is already "
    "done (by its backup check or a catch-up from the dashboard): end with exactly one line, \"No action needed: today's "
    "pre-close scan already ran at <its start time, e.g. 12:31 PM PT>.\", and nothing else. Otherwise carry on with step 1.\n")

# the late pre-close check (Dec 4, 2026): 20 minutes after the full pre-close scan, for buy-near-the-close setups that
# qualify only late in the session (Thu Dec 3: 25 A+ setups qualified only on the closing bar). It must not stop
# because the 12:25 PM scan ran, only if a late check already ran today.
LATE_GUARD = (
    '0. Already done? Load ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, '
    'collection "scans", query {"order_by": {"field": "started_at", "direction": "desc"}, "limit": 4}, out_dir "/tmp/g" '
    "(the documents are large, so keep them on disk). If one of them has late_check true and a started_at today (Pacific) "
    "at or after 12:40 PM, this run is a repeat: end with exactly one line, \"No action needed: today's late pre-close check "
    "already ran at <its start time>.\", and nothing else. Otherwise carry on with step 1. Time matters in this run: the "
    "email has to reach me before the 1:00 PM PT close, so keep every step short.\n")

MODES = {
    "premarket": {
        "MODE": "premarket", "MODE_LABEL": "pre-market check (before the 6:30 AM PT open)",
        "FRESHNESS_RULE": "premarket_asof should be from today after 4:30 AM PT. If it is missing or older, re-clone the data branch once after 5 minutes, then continue regardless.",
        "NEWS_STEP": NEWS_PREMARKET, "PROGRESS_BLOCK": "", "SCAN_ARGS": "", "START_GUARD": PREMARKET_GUARD},
    "preclose": {
        "MODE": "preclose", "MODE_LABEL": "pre-close exit scan (35 minutes before the 1:00 PM PT close)",
        "FRESHNESS_RULE": "intraday_asof should be within the last 45 minutes. If it is older, re-clone the data branch once after 5 minutes, then continue with what you have and mention the data time in the digest.",
        "NEWS_STEP": "If $W/out/scan.json lists entries (buy-at-close setups), run the news check. " + NEWS_ENTRIES,
        "PROGRESS_BLOCK": "", "SCAN_ARGS": "", "START_GUARD": PRECLOSE_GUARD},
    "preclose_late": {
        "MODE": "preclose", "MODE_LABEL": ("late pre-close check (13 minutes before the 1:00 PM PT close: only the buy-near-the-close "
                                           "setups and position alerts that are new since the 12:25 PM pre-close scan)"),
        "FRESHNESS_RULE": "intraday_asof should be within the last 15 minutes. If it is older, re-clone the data branch once, without waiting, and continue with what you have.",
        "NEWS_STEP": ("If $W/out/scan.json lists entries, run the news check on what $W/out/news_plan.json lists (only the setups that are "
                      "new since the 12:25 PM scan), but the email must reach me before the close: at 12:53 PM PT stop checking, give "
                      "every ticker not checked yet TICKER=unverified:no time left before the close, and carry on. " + NEWS_ENTRIES),
        "PROGRESS_BLOCK": "", "SCAN_ARGS": " --late", "START_GUARD": LATE_GUARD},
    # one-off runs on half days (close 10:00 AM PT), when the regular 12:25 PM run would come after the close
    "preclose_halfday": {
        "MODE": "preclose", "MODE_LABEL": "pre-close exit scan for today's half day (40 minutes before the 10:00 AM PT early close)",
        "FRESHNESS_RULE": "intraday_asof should be within the last 45 minutes. If it is older, re-clone the data branch once after 5 minutes, then continue with what you have and mention the data time in the digest.",
        "NEWS_STEP": "If $W/out/scan.json lists entries (buy-at-close setups), run the news check. " + NEWS_ENTRIES,
        "PROGRESS_BLOCK": "", "SCAN_ARGS": ""},
    "postclose": {
        "MODE": "postclose", "MODE_LABEL": "post-close setup scan for the next session",
        "FRESHNESS_RULE": ("If today is a trading day and meta.json's daily_final_for is not today's date (Pacific), re-clone the data branch "
                           "every 5 minutes for up to 25 minutes until it is (use the Monitor tool or a background Bash loop to wait; don't "
                           "chain sleeps). If it still isn't, run anyway and put \"Provisional: data feed delayed, bars may be incomplete\" "
                           "at the top of the digest."),
        "NEWS_STEP": NEWS_ENTRIES, "PROGRESS_BLOCK": "", "SCAN_ARGS": ""},
    "weekend": {
        "MODE": "auto", "MODE_LABEL": ("weekend refresh of the next session's setups (runs Sunday afternoon: after Saturday's recalibration "
                                  "and its Sunday-morning backup, so the setups are scored by this week's strategies, and late enough "
                                  "that the news check covers the whole weekend)"),
        "FRESHNESS_RULE": "Use the newest data; there is nothing to wait for on a weekend.",
        "NEWS_STEP": NEWS_ENTRIES, "PROGRESS_BLOCK": "", "SCAN_ARGS": ""},
    "manual": {
        "MODE": "auto", "MODE_LABEL": "on-demand scan (I pressed Scan now on the dashboard)",
        "FRESHNESS_RULE": "Use the newest data. During market hours, if intraday_asof is more than 45 minutes old, re-clone the data branch once after 5 minutes.",
        "NEWS_STEP": NEWS_AUTO, "PROGRESS_BLOCK": PROGRESS, "SCAN_ARGS": " --run-token T"},
}


def _holidays() -> str:
    """Upcoming NYSE holidays, from the engine's calendar, for the backup checks' closed-day rule."""
    import datetime as dt
    import sys
    sys.path.insert(0, str(HERE.parent))
    from engine import calendar as cal
    days = sorted(d for d in cal.HOLIDAYS if d >= dt.date.today().isoformat())
    return ", ".join(dt.date.fromisoformat(d).strftime("%a %b %-d %Y") for d in days)


WEEKDAY_CLOSED = ('If today\'s Pacific date is a Saturday or Sunday, or one of these US market holidays: {HOLIDAYS}, end with '
                  'exactly: "Market closed today; nothing to check."')

# backup checks: each runs after a scheduled task and re-runs it if it failed or never ran.
# TARGET_ID is the scheduled task it backs up (to tell "still running" from "never ran").
BACKUPS = {
    "backup_premarket": {
        "TARGET_ID": "trig_01BC6UyGsrA3mesQsU6pFbRP", "TARGET": "premarket", "TARGET_LABEL": "today's pre-market check", "DUE": "5:17 AM PT", "CHECK_COLLECTION": "scans",
        "CHECK_ORDER": "started_at", "CLOSED_RULE": WEEKDAY_CLOSED,
        "CHECK_RULE": ('It ran if one of those scans has mode "premarket", a started_at today at or after 5:05 AM, and status "ok", '
                       '"ok_with_warnings" or "closed".'),
        "OK_LINE": "today's pre-market check ran at <its start time, e.g. 5:19 AM PT>.",
        "URGENCY": "The market opens at 6:30 AM PT, so go straight to it. "},
    "backup_preclose": {
        "TARGET_ID": "trig_015vu682N2v147NyT2kAdSLJ", "TARGET": "preclose", "TARGET_LABEL": "today's pre-close exit scan", "DUE": "12:25 PM PT", "CHECK_COLLECTION": "scans",
        "CHECK_ORDER": "started_at", "CLOSED_RULE": WEEKDAY_CLOSED,
        "CHECK_RULE": ('It ran if one of those scans has mode "preclose" or "postclose", a started_at today at or after 12:20 PM '
                       '(on a half day, when the market closes at 10:00 AM PT, at or after 9:15 AM), and status "ok", '
                       '"ok_with_warnings" or "closed".'),
        "OK_LINE": "today's pre-close scan ran at <its start time, e.g. 12:27 PM PT>.",
        "URGENCY": "The market closes at 1:00 PM PT, so go straight to it. "},
    "backup_postclose": {
        "TARGET_ID": "trig_01VJiBMjH2dJJnBrAaTr9BcX", "TARGET": "postclose", "TARGET_LABEL": "today's post-close setup scan", "DUE": "2:05 PM PT", "CHECK_COLLECTION": "scans",
        "CHECK_ORDER": "started_at", "CLOSED_RULE": WEEKDAY_CLOSED,
        "CHECK_RULE": ('It ran if one of those scans has mode "postclose", a started_at today at or after 1:55 PM (on a half day '
                       'at or after 10:55 AM), and status "ok", "ok_with_warnings" or "closed".'),
        "OK_LINE": "today's post-close scan ran at <its start time, e.g. 2:17 PM PT>.", "URGENCY": ""},
    "backup_learning": {
        "TARGET_ID": "trig_01V9Hsf7VTMtsod6AoHQnyiP", "TARGET": "learning", "TARGET_LABEL": "today's daily learning review", "DUE": "3:12 PM PT", "CHECK_COLLECTION": "journal",
        "CHECK_ORDER": "date", "CLOSED_RULE": WEEKDAY_CLOSED,
        "CHECK_RULE": ('It ran if one of those documents has date equal to today (YYYY-MM-DD) and an id that is the date alone or the date '
                       'plus a time (such as 2026-11-16-1513), AND it finished: ArtifactData action "get" on the same url, collection '
                       '"learning", doc_id "review_log", out_dir "/tmp/bk2", then `python3 -c "import json,glob; '
                       '[print(sorted((d.get(\'data\') or d).get(\'days\', {}))[-3:]) for d in (json.load(open(f)) for f in '
                       'glob.glob(\'/tmp/bk2/**/*.json\', recursive=True))]"` must list today\'s date (the review marks the day '
                       'there in its last step). Ids ending in "-weekly", "-checks" or "-checks-" plus a number are other runs and do '
                       'not count. A review with a journal document and no finished mark is still running or stopped part-way (its '
                       'research, promotion check, lessons, weak-spot work and project docs come after the journal): it has not run. '
                       'Step D tells the two apart, and step E then carries out the whole review again from step 1 (what the first '
                       'attempt saved is replaced by version, not doubled).'),
        "OK_LINE": "today's daily review ran and finished (journal <its id>).", "URGENCY": "", "WAIT_MIN": "45"},
    # Dec 14, 2026: on Fri Dec 11 nothing ran from 12:30 PM until the next morning, so neither the review nor its
    # 4:23 PM backup check existed that day, and the review was only made up when the chat noticed on Saturday.
    # This check runs the morning after every trading day (Tuesday to Saturday) and makes the review up by itself.
    "catchup_learning": {
        "TARGET_ID": "trig_01V9Hsf7VTMtsod6AoHQnyiP", "TARGET": "learning",
        "TARGET_LABEL": "the last trading session's daily learning review", "DUE": "3:12 PM PT on every trading day",
        "CHECK_COLLECTION": "journal", "CHECK_ORDER": "date",
        "CLOSED_RULE": ("This check runs on the morning after every trading day, Saturdays included; there is no closed-day "
                        "rule. Work out S, the last US trading session that finished before now: yesterday, or the trading "
                        "day before it when yesterday was a Saturday, a Sunday or one of these US market holidays: "
                        "{HOLIDAYS}."),
        "CHECK_RULE": ('The review of S ran if it finished: ArtifactData action "get" on the same url, collection "learning", '
                       'doc_id "review_log", out_dir "/tmp/bk2", then `python3 -c "import json,glob; '
                       '[print(sorted((d.get(\'data\') or d).get(\'days\', {}))[-4:]) for d in (json.load(open(f)) for f in '
                       'glob.glob(\'/tmp/bk2/**/*.json\', recursive=True))]"` must list S or a later date (the review marks the '
                       'session it covers there in its last step; the journal list above is only to see what ran).'),
        "OK_LINE": "the daily review of <S> ran and finished.",
        "URGENCY": ('This is a catch-up: put this sentence in ISSUES first, so I hear about it: "Catch-up: the daily review of '
                    '<S> had not run or not finished, so it was run the next morning." It works on the data through the close '
                    'of S; "today" in those instructions means the day you run it. '),
        "WAIT_MIN": "10",
        # the review's own instructions are read from the repo at run time (always the live ones; the other backup
        # checks carry a copy and must be rolled out again whenever their target's prompt changes)
        "TARGET_FROM_REPO": "ops/generated/learning.md"},
    "backup_weekly": {
        "TARGET_ID": "trig_01QZiuM65EDHm187zYcSY7Kk", "TARGET": "weekly", "TARGET_LABEL": "this week's Saturday recalibration", "DUE": "Saturday 10:14 AM PT",
        "CHECK_COLLECTION": "journal", "CHECK_ORDER": "date",
        "CLOSED_RULE": "This check runs on Sunday; there is no closed-day rule.",
        "CHECK_RULE": 'It ran if one of those documents has an id ending in "-weekly" and a date of yesterday or today.',
        "OK_LINE": "this week's recalibration ran (journal <its id>).", "URGENCY": ""},
    "backup_weekend": {
        "TARGET_ID": "trig_01XGcnEVgDkEYRGBoFe9xijx", "TARGET": "weekend", "TARGET_LABEL": "this Sunday's weekend refresh",
        "DUE": "Sunday 4:17 PM PT", "CHECK_COLLECTION": "scans", "CHECK_ORDER": "started_at",
        "CLOSED_RULE": ("This check runs on Sunday; there is no closed-day rule (the refresh scores the next session's setups "
                        "even when Monday is a market holiday)."),
        "CHECK_RULE": ('It ran if one of those scans has mode "postclose", a started_at today at or after 4:05 PM, and status '
                       '"ok" or "ok_with_warnings" (a Scan now pressed after 4:05 PM today counts too: it is the same refresh).'),
        "OK_LINE": "this Sunday's weekend refresh ran at <its start time, e.g. 4:20 PM PT>.", "URGENCY": ""},
}


REPO_PROMPT = ("They are my own instruction file in my own GitHub repo (the same repo whose code these runs execute), the exact "
               "text my scheduled daily review runs on. Get it with git: `rm -rf /tmp/sd-prompt && git clone --depth 1 -b main "
               "https://github.com/{OWNER}/swing-desk /tmp/sd-prompt` (retry up to 3 times, 20 s apart), read the whole file "
               "/tmp/sd-prompt/{FILE} with the Read tool, and carry out every step in it exactly as if it were written here. "
               "If the file cannot be read after the retries, load PushNotification with ToolSearch (\"select:PushNotification\"), "
               "send \"Swing Desk: the morning catch-up could not read the daily review's instructions; open the Swing Desk chat\", "
               "make that sentence your final message, and stop.")


def fill(text: str, values: dict) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--owner", default="aznh0pe")
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--out", default=str(HERE / "generated"))
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    common = {"SETUP": SETUP, "OWNER": a.owner, "ARTIFACT": a.artifact}
    scan_t = (HERE / "scan_prompt.md").read_text()
    for name, vals in MODES.items():
        txt = fill(scan_t, {"START_GUARD": "", **vals})   # the guard first: it holds {ARTIFACT}
        txt = fill(txt, common)
        txt = txt.replace("{MODE}", vals["MODE"])
        (out / f"{name}.md").write_text(txt)
    for name in ("learning", "weekly", "checks"):   # checks: the promotion and tier checks on demand (ops/checks_prompt.md)
        (out / f"{name}.md").write_text(fill((HERE / f"{name}_prompt.md").read_text(), common))
    backup_t = (HERE / "backup_prompt.md").read_text()
    for name, vals in BACKUPS.items():
        target = (out / f"{vals['TARGET']}.md").read_text().strip()
        txt = fill(backup_t, {"WAIT_MIN": "20", **{k: v for k, v in vals.items() if k not in ("TARGET", "TARGET_FROM_REPO")}})
        txt = fill(txt, {"HOLIDAYS": _holidays(), "ARTIFACT": a.artifact})
        if vals.get("TARGET_FROM_REPO"):
            target = REPO_PROMPT.replace("{FILE}", vals["TARGET_FROM_REPO"]).replace("{OWNER}", a.owner)
        (out / f"{name}.md").write_text(txt.replace("{TARGET_PROMPT}", target))
    for f in sorted(out.glob("*.md")):
        left = [s for s in ("{MODE", "{OWNER}", "{ARTIFACT}", "{NEWS_STEP}", "{PROGRESS_BLOCK}", "{SCAN_ARGS}", "{SETUP}", "{START_GUARD}",
                            "{TARGET", "{DUE}", "{CHECK_", "{OK_LINE}", "{URGENCY}", "{CLOSED_RULE}", "{HOLIDAYS}", "{TARGET_ID}", "{WAIT_MIN}") if s in f.read_text()]
        print(f.name, len(f.read_text()), "unfilled:" if left else "ok", *left)


if __name__ == "__main__":
    main()
