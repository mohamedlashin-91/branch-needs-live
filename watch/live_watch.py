"""Branch Needs - half-hourly watch of the "Live branch stock" job (run by a Claude scheduled task).

Runs about 10 minutes after each :07 / :37 slot (6:07 AM - 2:07 AM Riyadh). It only reads GitHub, except one action:
if no run of the job is running or queued (the self-starting chain has stopped), it starts the job again.

For each slot it looks at the job's publish log and calls the result:
  web      stock downloaded from the store website and published
  laptop   website blocked, the laptop backup's newer stock was published
  morning  no newer stock yet, the new morning build's stock was published
  blocked  website blocked and no newer laptop stock: nothing published
  same     the website gave exactly the same branch stock as the one already published (its own stock did not
           update): nothing published, pages keep the earlier stock time (since 7 Dec 2026)
  failed   the publish step failed for another reason
  missed   no run at all for that slot
The first three are good; the rest are bad. "streak" = bad slots in a row, newest first.

Prints one JSON object. "action" tells the scheduled task what to do:
  quiet       all fine, or a single bad slot - no message
  alert       2 bad slots in a row (about an hour without new stock); at 7:18 also any longer streak from the night
  reminder    6 bad slots in a row (about 3 hours)
  back        stock published again after a streak that was alerted
alert / reminder are given only from 7 AM to midnight (back until 1 AM); the restart works at any hour.
  restarted   the chain had stopped and was started again (or "restart_failed")
  build_old   at the 12:18 check the site still shows yesterday's morning build
Several can apply; "actions" lists them all, "action" is the most important one.

Usage: python3 watch/live_watch.py [--no-restart]   (test: --now "YYYY-MM-DD HH:MM")
"""
import json, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone

REPO = 'mohamedlashin-91/branch-needs-live'
WF = 'live-stock.yml'
RIYADH = timezone(timedelta(hours=3))
GOOD = ('web', 'laptop', 'morning')


def gh(*args, tries=3):
    for k in range(tries):
        r = subprocess.run(['gh', *args], capture_output=True, text=True, timeout=180)
        if r.returncode == 0:
            return r.stdout
        time.sleep(5 * (k + 1))
    raise RuntimeError(f'gh {" ".join(args[:3])} failed: {r.stderr.strip()[:300]}')


def ts(s):
    return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).astimezone(RIYADH)


def slots_back(now, n):
    """The last n day-window slots (:07 / :37, 6:07 AM - 2:07 AM Riyadh) that should have finished by now."""
    t = (now - timedelta(minutes=9)).replace(second=0, microsecond=0)
    out = []
    while len(out) < n:
        if t.minute in (7, 37) and (6 <= t.hour <= 23 or t.hour in (0, 1) or (t.hour == 2 and t.minute == 7)):
            out.append(t)
        t -= timedelta(minutes=1)
    return out


def classify(log, pub):
    """Result of one run from its publish-job log."""
    m = re.search(r'published stock of (\d{4}-\d\d-\d\d \d\d:\d\d)', log)
    pages = re.search(r'(?:branch pages now|pages keep the stock of) (\d{4}-\d\d-\d\d \d\d:\d\d)', log)
    lap = re.search(r'laptop backup: stock of (\d{4}-\d\d-\d\d \d\d:\d\d)', log)
    b = re.search(r'build of (\S+) morning stock (\S+) (\d\d:\d\d)', log)
    info = {'stock': m.group(1) if m else None,
            'pages': pages.group(1) if pages else None,
            'laptop_stock': lap.group(1) if lap else ('none' if 'laptop backup: no stock file' in log else None),
            'build': b.group(1) if b else None,
            'blocked_by_website': 'bot-check page' in log}
    if 'the website gave no stock' in log:
        res = 'blocked'
    elif m and 'no newer stock yet: publishing the morning stock' in log:
        res = 'morning'
    elif m and info['blocked_by_website']:
        res = 'laptop'
    elif m:
        res = 'web'
    elif 'website stock unchanged' in log:
        res = 'same'                         # the website gave the same branch stock again (its stock did not update)
    elif 'nothing published' in log or info['blocked_by_website']:
        res = 'blocked'
    else:
        res = 'failed'
    if res in GOOD and pub.get('conclusion') == 'failure':
        res = 'failed'                       # files built but the Pages publish itself failed
    return res, info


def main():
    restart_ok = '--no-restart' not in sys.argv
    now = datetime.now(RIYADH)
    test = '--now' in sys.argv              # test only: --now "YYYY-MM-DD HH:MM" replays an earlier moment
    if test:
        now = datetime.strptime(sys.argv[sys.argv.index('--now') + 1], '%Y-%m-%d %H:%M').replace(tzinfo=RIYADH)
        restart_ok = False
    runs = json.loads(gh('run', 'list', '--repo', REPO, '--workflow', WF, '--limit', '100' if test else '25',
                         '--json', 'databaseId,event,status,conclusion,createdAt'))
    if test:
        runs = [r for r in runs if ts(r['createdAt']) <= now - timedelta(minutes=8)]
        for r in runs:
            r['status'] = 'completed'
        runs[0]['status'] = 'in_progress'
    active = [r for r in runs if r['status'] in ('in_progress', 'queued', 'waiting', 'pending', 'requested')]

    # read the publish job of recent runs (newest first); wait a little if the newest is still publishing
    checked = []
    for r in runs[:14]:
        created = ts(r['createdAt'])
        if created < now - timedelta(hours=26):
            break
        for wait in range(5):
            jobs = json.loads(gh('run', 'view', str(r['databaseId']), '--repo', REPO, '--json', 'jobs'))['jobs']
            pub = next((j for j in jobs if j['name'] == 'publish'), None)
            if not pub or pub['status'] == 'completed' or created < now - timedelta(minutes=40) or wait == 4:
                break
            time.sleep(90)                   # newest run still downloading / publishing
        if not pub or pub.get('conclusion') in ('skipped', 'cancelled'):
            continue                         # night run, or a backup run that only took the waiting place
        if pub['status'] != 'completed':
            checked.append({'run': r['databaseId'], 'created': created, 'result': 'pending', 'info': {}})
            continue
        log = gh('api', f'repos/{REPO}/actions/jobs/{pub["databaseId"]}/logs')
        res, info = classify(log, pub)
        checked.append({'run': r['databaseId'], 'created': created, 'result': res, 'info': info})
        if len([c for c in checked if c['result'] != 'pending']) >= 9:
            break

    # match runs to the expected slots (a run starts about 40 s before its slot; extra runs count for the next slot)
    exp = slots_back(now, 8)
    slot_res = []
    for s in exp:
        lo, hi = s - timedelta(minutes=20), s + timedelta(minutes=10)
        mine = [c for c in checked if lo <= c['created'] < hi and c['result'] != 'pending']
        if not mine and any(lo <= c['created'] < hi for c in checked):
            slot_res.append((s, 'pending', None))
            continue
        best = next((c for c in mine if c['result'] in GOOD), mine[0] if mine else None)
        slot_res.append((s, best['result'] if best else 'missed', best))

    done = [x for x in slot_res if x[1] != 'pending']
    streak = 0
    for _, res, _c in done:
        if res in GOOD:
            break
        streak += 1
    prev_streak = 0
    if done and done[0][1] in GOOD:
        for _, res, _c in done[1:]:
            if res in GOOD:
                break
            prev_streak += 1

    # 7 Dec 2026: "same" = the website gave exactly the same branch stock again. Explain it in the output itself, so the
    # message names the real cause; the laptop backup is beside the point then (it only helps when the website blocks).
    newest_bad = done[0][1] if done and streak else None
    cause_notes = {}
    if any(res == 'same' for _, res, _c in slot_res):
        cause_notes['same'] = ('the store website itself has not updated its stock: it keeps giving exactly the same '
                               'branch stock, so nothing new was published. The server job and the laptop are working; '
                               'opening the laptop will not help. Branch pages keep the last stock and show "Not updated since".')

    good = [c for c in checked if c['result'] in GOOD and c['info'].get('stock')]
    last_good = good[0]['info']['stock'] if good else next((c['info']['pages'] for c in checked if c['info'].get('pages')), None)
    laptop = next((c['info']['laptop_stock'] for c in checked if c['info'].get('laptop_stock')), None)
    if newest_bad == 'same':
        laptop = None
    build = next((c['info']['build'] for c in checked if c['info'].get('build')), None)

    actions = []
    restart = None
    newest_age = (now - max((ts(r['createdAt']) for r in runs), default=now - timedelta(days=1))).total_seconds() / 60
    if not active and newest_age > 40:
        if restart_ok:
            try:
                gh('workflow', 'run', WF, '--repo', REPO, '--ref', 'main')
                time.sleep(45)
                again = json.loads(gh('run', 'list', '--repo', REPO, '--workflow', WF, '--limit', '3',
                                      '--json', 'status,createdAt'))
                ok = any(x['status'] in ('in_progress', 'queued', 'waiting', 'pending', 'requested') for x in again)
                restart = 'started' if ok else 'not_seen'
                actions.append('restarted' if ok else 'restart_failed')
            except Exception as e:
                restart = f'error: {e}'
                actions.append('restart_failed')
        else:
            actions.append('restart_needed')
    day = 7 <= now.hour <= 23                # messages only 7 AM - midnight; at night only the restart runs
    bad_prev = [s for s, res, _c in done[1:1 + prev_streak]]
    if day and (streak == 2 or (streak > 2 and now.hour == 7 and now.minute < 30)):
        actions.append('alert')              # 7:18 catches up on a streak that started at night
    elif day and streak == 6:
        actions.append('reminder')
    if (day or now.hour == 0) and streak == 0 and prev_streak >= 2 and any(7 <= s.hour <= 23 for s in bad_prev[:-1]):
        actions.append('back')               # only after an alert was actually sent for that streak
    if now.hour == 12 and now.minute < 30 and build and build < now.strftime('%Y-%m-%d'):
        actions.append('build_old')
    order = ['restart_failed', 'restart_needed', 'restarted', 'alert', 'reminder', 'build_old', 'back']
    action = next((a for a in order if a in actions), 'quiet')

    print(json.dumps({
        'checked_at': now.strftime('%Y-%m-%d %H:%M'),
        'action': action, 'actions': actions,
        'latest_slot': exp[0].strftime('%H:%M'),
        'slots': [f"{s.strftime('%d %H:%M')} {res}" for s, res, _ in slot_res],
        'streak_bad': streak, 'previous_streak_bad': prev_streak,
        'last_good_stock': last_good, 'laptop_backup_last_stock': laptop,
        'morning_build': build, 'chain_running': bool(active), 'restart': restart,
        'newest_bad_slot': newest_bad, 'cause_notes': cause_notes,
    }, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
