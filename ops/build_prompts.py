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
    "   Then in Bash: W=/tmp/sd; rm -rf $W; mkdir -p $W/state; `git clone --depth 1 -b data https://github.com/{OWNER}/swing-desk-data "
    "$W/data` for the market data (retry up to 3 times, 20 s apart; if it keeps failing, `cd $C && python3 -c \"from engine.data import "
    "fetch_branch; print(fetch_branch('{OWNER}/swing-desk-data','data','$W/data'))\"`, and add a sentence to ISSUES). If imports fail, "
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

# Dec 14, 2026: five of the six backup checks were removed (none had run anything in 26 trading days and 6 weekends,
# and the one outage stopped them with the runs). A missed run is made up by the next task that already exists:
# the late pre-close check sends everything the 12:25 PM scan would have (engine.scan --late), the daily review runs a
# missed post-close scan first (LEARNING_COVER), Sunday's refresh runs a missed recalibration first (WEEKEND_COVER),
# and the next daily review covers a missed one (engine.docs). Only the pre-market check keeps a backup check:
# nothing else runs before the open. The made-up run's instructions are read from the repo at run time, so a
# covering prompt never carries a copy that can go stale.
COVER_LIST = ("then list them: `python3 -c \"import json,glob; [print(d.get('id'), d.get('mode', '-'), d.get('started_at') or "
              "d.get('date'), d.get('status', '-')) for d in (json.load(open(f)) for f in glob.glob('/tmp/g/**/*.json', "
              "recursive=True))]\"`. ")
COVER_FROM_REPO = (
    "Its instructions are my own file in my own GitHub repo (the same repo whose code these runs execute), the exact text "
    "my scheduled {WHAT} runs on. Get it with git: `rm -rf /tmp/sd-prompt && git clone --depth 1 -b main "
    "https://github.com/{OWNER}/swing-desk /tmp/sd-prompt` (retry up to 3 times, 20 s apart), read the whole file "
    "/tmp/sd-prompt/ops/generated/{FILE} with the Read tool and carry out every step in it exactly as if it were written "
    "here, with one difference: its final message is not this run's, so keep what it would have said for later. Then start "
    "this run at step 1 (getting the engine again is fine), put \"{LATE_NOTE}\" on this run's ISSUES list, and begin this "
    "run's final message with \"Made up first: {MADE_UP} (<what its final message would have said, in one line>).\" on its "
    "own line. If the file cannot be read after the retries, load PushNotification with ToolSearch "
    "(\"select:PushNotification\"), send \"Swing Desk: {SHORT} was missed and could not be made up; open the Swing Desk "
    "chat\", put that on ISSUES too, and carry on with step 1.\n")
LEARNING_COVER = (
    '0. First make up a missed post-close scan (this review is what covers it; the scan has no backup task). Load '
    'ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, collection "scans", query '
    '{"order_by": {"field": "started_at", "direction": "desc"}, "limit": 6}, out_dir "/tmp/g" (the documents are large, so '
    'keep them on disk; if the reply is refused as too large, run it again with limit 3), ' + COVER_LIST +
    'Today\'s post-close scan ran if one of them has mode "postclose", a started_at today (Pacific) at or after 1:55 PM (on a '
    'half day, when the market closes at 10:00 AM PT, at or after 10:55 AM) and status "ok", "ok_with_warnings" or "closed". '
    'If it ran, carry on with step 1. If it did not, run it now, before the review: tomorrow\'s orders come from it. '
    + COVER_FROM_REPO.replace("{WHAT}", "post-close scan").replace("{FILE}", "postclose.md")
    .replace("{LATE_NOTE}", "The post-close scan (2:05 PM) had not run; the daily review ran it first.")
    .replace("{MADE_UP}", "today's post-close setup scan had not run, so I ran it").replace("{SHORT}", "today's post-close scan"))
WEEKEND_COVER = (
    '0. First make up a missed weekly recalibration (this refresh is what covers it; the recalibration has no backup task). '
    'Load ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, collection "journal", '
    'query {"order_by": {"field": "date", "direction": "desc"}, "limit": 6}, out_dir "/tmp/g" (the documents are large, so '
    'keep them on disk; if the reply is refused as too large, run it again with limit 3), ' + COVER_LIST +
    'This week\'s recalibration ran if one of those documents has an id ending in "-weekly" and a date of yesterday or today '
    '(Pacific). If it ran, carry on with step 1. If it did not, run it now, before the refresh, so the setups are scored by '
    'this week\'s strategies. '
    + COVER_FROM_REPO.replace("{WHAT}", "Saturday recalibration").replace("{FILE}", "weekly.md")
    .replace("{LATE_NOTE}", "Saturday's weekly recalibration had not run; the Sunday refresh ran it first.")
    .replace("{MADE_UP}", "Saturday's weekly recalibration had not run, so I ran it").replace("{SHORT}", "the weekly recalibration"))

# Dec 14, 2026 (owner: a made-up Sunday refresh must be emailed like any other). A scheduled run cannot start another
# task (tested: "Run Routine Now" is denied to runs), and only a task's own runs carry its email. So the refresh task
# itself starts twice, 4:17 PM and 5:17 PM PT: the second start ends at once when the first saved, and otherwise runs
# the refresh and emails the digest as usual.
WEEKEND_GUARD = (
    '0. Already done? This task starts twice every Sunday, at 4:17 PM and 5:17 PM PT: the second start is its own second '
    'chance. Load ArtifactData with ToolSearch if needed, then ArtifactData action "query" on url {ARTIFACT}, collection '
    '"scans", query {"order_by": {"field": "started_at", "direction": "desc"}, "limit": 4}, out_dir "/tmp/g0" (the documents '
    'are large, so keep them on disk). If one of them has mode "postclose", a started_at today (Pacific) at or after 4:05 PM '
    'and status "ok" or "ok_with_warnings", the refresh is done: end with exactly one line, "No action needed: this Sunday\'s '
    'weekend refresh already ran at <its start time, e.g. 4:19 PM PT>.", and nothing else. Otherwise carry on with step 0b.\n')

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
    # the half day's late check (Dec 14, 2026): a dated one-off at 9:47 AM PT, like the 12:47 PM one on full days
    "preclose_late_halfday": {
        "MODE": "preclose", "MODE_LABEL": ("late pre-close check for today's half day (13 minutes before the 10:00 AM PT early close: only "
                                           "the buy-near-the-close setups and position alerts that are new since the 9:20 AM pre-close scan)"),
        "FRESHNESS_RULE": "intraday_asof should be within the last 15 minutes. If it is older, re-clone the data branch once, without waiting, and continue with what you have.",
        "NEWS_STEP": ("If $W/out/scan.json lists entries, run the news check on what $W/out/news_plan.json lists (only the setups that are "
                      "new since the 9:20 AM scan), but the email must reach me before the close: at 9:53 AM PT stop checking, give "
                      "every ticker not checked yet TICKER=unverified:no time left before the close, and carry on. " + NEWS_ENTRIES),
        "PROGRESS_BLOCK": "", "SCAN_ARGS": " --late",
        "START_GUARD": LATE_GUARD.replace("12:40 PM", "9:40 AM").replace("1:00 PM PT close", "10:00 AM PT early close")},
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
        "MODE": "auto", "MODE_LABEL": ("weekend refresh of the next session's setups (runs Sunday afternoon: after Saturday's recalibration, "
                                  "which step 0 makes up first if it was missed, so the setups are scored by this week's strategies, "
                                  "and late enough that the news check covers the whole weekend)"),
        "FRESHNESS_RULE": "Use the newest data; there is nothing to wait for on a weekend.",
        "NEWS_STEP": NEWS_ENTRIES, "PROGRESS_BLOCK": "", "SCAN_ARGS": "", "START_GUARD": WEEKEND_GUARD + WEEKEND_COVER.replace("0. First make up", "0b. First make up", 1)},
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

# backup check: only the pre-market check has one since Dec 14, 2026 (see COVER above); it runs after the task and
# re-runs it if it failed or never ran.
# TARGET_ID is the scheduled task it backs up (to tell "still running" from "never ran").
BACKUPS = {
    "backup_premarket": {
        "TARGET_ID": "trig_01BC6UyGsrA3mesQsU6pFbRP", "TARGET": "premarket", "TARGET_LABEL": "today's pre-market check", "DUE": "5:17 AM PT", "CHECK_COLLECTION": "scans",
        "CHECK_ORDER": "started_at", "CLOSED_RULE": WEEKDAY_CLOSED,
        "CHECK_RULE": ('It ran if one of those scans has mode "premarket", a started_at today at or after 5:05 AM, and status "ok", '
                       '"ok_with_warnings" or "closed".'),
        "OK_LINE": "today's pre-market check ran at <its start time, e.g. 5:19 AM PT>.",
        "URGENCY": "The market opens at 6:30 AM PT, so go straight to it. "},
}


def fill(text: str, values: dict) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


# Dec 19, 2026 (the code repo goes private, the feed moves to {OWNER}/swing-desk-data): every scheduled task's own text
# is a short loader that reads its full instructions at run time, from the dashboard (tasks/<file>, published by the ship
# gate with the engine) or from the private repo. The instructions live in one place, and a change is one push and one
# publish instead of rewriting every task. The snapshot task keeps its full text: it is the tools check that must not
# depend on anything it checks.
LOADERS = {
    "premarket": ("pre-market check", "premarket.md", "pre-market check"),
    "preclose": ("pre-close scan", "preclose.md", "pre-close scan"),
    "preclose_late": ("late pre-close check", "preclose_late.md", "late pre-close check"),
    "postclose": ("post-close setup scan", "postclose.md", "post-close scan"),
    "learning": ("daily learning review and strategy research", "learning.md", "daily review"),
    "weekly": ("weekly recalibration", "weekly.md", "weekly recalibration"),
    "weekend": ("Sunday refresh", "weekend.md", "Sunday refresh"),
    "manual": ("scan (the dashboard's Scan now button)", "manual.md", "manual scan"),
    "checks": ("promotion and tier checks", "checks.md", "checks run"),
    "backup_premarket": ("pre-market backup check", "backup_premarket.md", "pre-market backup check"),
    "halfday": ("early pre-close scan for today's half day", "preclose_halfday.md", "half-day pre-close scan"),
    "late_halfday": ("late pre-close check for today's half day", "preclose_late_halfday.md", "half-day late check"),
}


def loader_text(name: str, owner: str, artifact: str) -> str:
    what, file, short = LOADERS[name]
    return (HERE / "loader_task.md").read_text().replace("{WHAT}", what).replace("{FILE}", file).replace(
        "{SHORT}", short).replace("{OWNER}", owner).replace("{ARTIFACT}", artifact)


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
        (out / f"{name}.md").write_text(fill(fill((HERE / f"{name}_prompt.md").read_text(), {"COVER": LEARNING_COVER if name == "learning" else ""}), common))
    backup_t = (HERE / "backup_prompt.md").read_text()
    for name, vals in BACKUPS.items():
        target = (out / f"{vals['TARGET']}.md").read_text().strip()
        txt = fill(backup_t, {"WAIT_MIN": "20", **{k: v for k, v in vals.items() if k != "TARGET"}})
        txt = fill(txt, {"HOLIDAYS": _holidays(), "ARTIFACT": a.artifact})
        (out / f"{name}.md").write_text(txt.replace("{TARGET_PROMPT}", target))
    ld = out / "loaders"   # each scheduled task's own short text (rolled out with update_trigger; see LOADERS)
    ld.mkdir(exist_ok=True)
    for name in LOADERS:
        (ld / f"{name}.txt").write_text(loader_text(name, a.owner, a.artifact))
    for f in sorted(out.glob("*.md")):
        left = [s for s in ("{MODE", "{OWNER}", "{ARTIFACT}", "{NEWS_STEP}", "{PROGRESS_BLOCK}", "{SCAN_ARGS}", "{SETUP}", "{START_GUARD}",
                            "{TARGET", "{DUE}", "{CHECK_", "{COVER}", "{WHAT}", "{FILE}", "{LATE_NOTE}", "{MADE_UP}", "{SHORT}", "{OK_LINE}", "{URGENCY}", "{CLOSED_RULE}", "{HOLIDAYS}", "{TARGET_ID}", "{WAIT_MIN}") if s in f.read_text()]
        print(f.name, len(f.read_text()), "unfilled:" if left else "ok", *left)


if __name__ == "__main__":
    main()
