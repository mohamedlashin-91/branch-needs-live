"""After the Pages deploy: check that the stock time this run published is really served by GitHub Pages.
On 11 Dec 2026 a deploy was reported as a success but Pages kept serving the previous files for an hour; branch
pages then showed stock an hour old. Usage: python3 live/verify.py "<YYYY-MM-DD HH:MM>" [seconds]  (default 180).
Exit 0 when the served meta.json carries that time, 1 when it still does not after the wait. Env: LIVE_SALT."""
import hashlib, json, os, random, sys, time, urllib.request

PAGES = 'https://mohamedlashin-91.github.io/branch-needs-live/'


def served(key):
    req = urllib.request.Request(f'{PAGES}{key}/meta.json?v={random.random():.12f}', headers={'Cache-Control': 'no-cache', 'Pragma': 'no-cache'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get('t', '')


def main():
    want = sys.argv[1].strip() if len(sys.argv) > 1 else ''
    wait = int(sys.argv[2]) if len(sys.argv) > 2 else 180
    if not want:
        print('verify: no stock time given - nothing to check'); return 0
    key = hashlib.sha256((os.environ['LIVE_SALT'].strip() + '|bn-live-3').encode()).hexdigest()[:24]
    print(f'::add-mask::{key}')
    t0 = time.time(); last = None
    while time.time() - t0 < wait:
        try:
            last = served(key)
        except Exception as e:
            last = f'(not read: {e})'
        if last == want:
            print(f'served stock {last} = published {want}: OK after {int(time.time() - t0)} s'); return 0
        time.sleep(15)
    print(f'served stock is still {last}, published {want}: NOT served after {wait} s'); return 1


if __name__ == '__main__':
    sys.exit(main())
