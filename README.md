# branch-needs-live

Half-hourly branch stock for the Branch Needs site. A scheduled GitHub Action downloads the store stock export,
keeps branch stock only (no warehouse stock), and publishes small files on GitHub Pages under a hidden folder.
The website address is kept in the repository secret `STOCK_URL`. Nothing is stored in this repository.

Timing: every 30 minutes (:07 and :37) from 6:07 AM to 2:07 AM Riyadh time. The job keeps itself running day
and night: each run starts the next one, waits through the night and starts the 6:07 AM run itself, and retries if
GitHub refuses to start it. GitHub's own schedule is only a backup. Manual restart: Actions > Live branch stock >
Run workflow. To pause the live stock (pages then show the morning numbers), add an empty file `live/OFF`; delete it
to resume.

## Laptop backup (since 26 Nov 2026)

Since about 5:37 PM on 26 Nov 2026 the store website answers the server with a bot-check page ("One moment, please...")
instead of the Excel file. The job does not try to get past that page: it tries the website once per run (no retries on
that page) and otherwise uses the laptop backup. On the laptop, the Windows task "Branch Needs Live Stock"
(every 30 minutes, 5:50 AM - 1:50 AM, set by `L-install-live-stock-backup.bat` in Downloads\firebase-deploy) downloads
the export and runs `branch-needs-pc-live\pc-live.js`, which keeps only branch stock and uploads one packed file to a
small Firebase site (`pc.json.gz` under the same hidden folder name). The job uses that file only when it is newer than
both the morning stock and the live stock already published. When the laptop is off and the website still shows the
check page, branch pages keep the last good stock with "Not updated since". Optional secrets for later, if the website
team allows the job in: `STOCK_EXPORT_URL`, `STOCK_HEADER`.

## Morning stock after a new build (since 29 Nov 2026)
When a new morning build is live but neither the website nor the laptop has newer stock, the job publishes the morning stock itself under the new build (meta src = "morning"), once per build. Branch pages then show the stock as of the morning instead of "Live stock not available" until the next newer stock arrives.

## Unchanged website stock (since 7 Dec 2026)
A check on 7 Dec 2026 (two full website downloads 30 minutes apart, a minute-by-minute watch, and a line-by-line
comparison with the published stock: 584,196 of 584,196 lines equal) showed the job copies the website exactly, but the
website's own stock does not always update: sales reach it in batches roughly every 10 minutes, and it sometimes stops
for 30-60 minutes (e.g. 12:24-13:14 that day, and around 7 AM, 10 AM and 9 PM on other days) while giving the same file.
Each run now fingerprints the branch stock (`fp` in meta.json). When it is exactly the same as the stock already on the
branch pages (same morning build), the run publishes nothing (log: "website stock unchanged"), so pages keep the time of
that stock and show "Not updated since" after 75 minutes, instead of showing old numbers under a new time. Warehouse-only
changes count as unchanged (branches do not see warehouse stock). The stale alert issue and the Claude watch (result
`same`) treat such runs as "no new stock".

## Half-hourly watch in Claude (since 30 Nov 2026)
A Claude scheduled task ("Branch Needs Live Stock Watch") runs about 11 minutes after each slot (6:18 AM - 2:18 AM Riyadh)
and runs `python3 watch/live_watch.py`. It only reads this job's runs and logs, with one exception: if no run is
running or queued (the self-starting chain has stopped), it starts the job again. It messages Mohamed only when the
stock has not updated for 2 slots in a row (about an hour), again after 6 slots, and once when it updates again
(messages 7 AM - midnight only). The file is outside `live/`, so changing it does not start the stock job.

## Served-stock check and stale-stock guard (since 11 Dec 2026)
On 11 Dec 2026 the 8:36 PM publish was reported as a success by GitHub, but Pages kept serving the 7:37 PM files for an
hour. Each publishing run now reads the served `meta.json` after the deploy (`live/verify.py`, up to 3 minutes); when the
published time is not served it deploys the same files again and checks once more (the run fails, and emails the owner, if
it is still not served). The job also no longer publishes a website file whose branch stock is identical to the morning
build's stock (the website's own stock stalled): the first run after a new build carries the morning stock over as before,
later runs publish nothing and the pages keep the stock they have.
