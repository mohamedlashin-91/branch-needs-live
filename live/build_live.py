"""Branch Needs - half-hourly live branch stock (runs on GitHub Actions, published on GitHub Pages).

Each run:
  1. reads the day's link file from the Branch Needs site (which items / partners each branch shows, and the
     Find Item token of the morning build), plus the morning stock (Find Item files, cached once per build);
  2. downloads the store website's stock export (all branches, all items) - retried if the website is slow;
  3. publishes, under a hidden folder, only BRANCH stock (warehouse columns are dropped):
       meta.json         time of this stock, morning build token, fp (fingerprint of the branch stock: when the next
                         download gives exactly the same branch stock, nothing is published and pages keep this time)
       b/<store>.json    for each of your branches: o = its own items whose stock changed since the morning
                         (new quantity), d = {partner si: {item: change since the morning}} for its partners / items
       i/<00-99>.json    Find Item: {item: [[si, quantity], ...]} for every catalog branch that holds it now
       s.json            for the area / supervisor overviews: o = {store: its own changed items (new quantity)},
                         na = stores not in this stock file (kept on the morning stock)
If any step fails, nothing is published and the site keeps the last good live stock (or the morning stock).
Env: STOCK_URL (repository secret). Output folder: site/
"""
import gzip, hashlib, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
import numpy as np
from python_calamine import CalamineWorkbook
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from names import live_names

SITE = 'https://branch-needs.web.app/data/'
PAGES = 'https://mohamedlashin-91.github.io/branch-needs-live/'
PC_SITES = ['branch-needs-stock', 'branch-needs-stock-pc', 'innova-branch-needs-stock', 'branch-needs-live-stock']
RIYADH = timezone(timedelta(hours=3))
OUT = 'site'


def get_json(url, tries=3, keep=None):
    """21 Dec 2026 (Firebase free download limit, 10 GB a month): files are asked for compressed (Accept-Encoding: gzip;
    the 5.7 MB link file comes as 1.2 MB). keep = a folder: the file is kept there with its ETag and downloaded again
    only when it changed (the server answers 304 Not Modified, a few bytes). get_json.fresh says if it was downloaded."""
    if os.environ.get('LOCAL_SITE'):                      # local test: read the site files from a folder
        return json.load(open(os.path.join(os.environ['LOCAL_SITE'], url.rsplit('/', 1)[-1]), encoding='utf-8'))
    get_json.fresh = True
    kept = None
    if keep:
        try:
            kept = json.load(open(os.path.join(keep, 'meta.json')))
            if kept.get('url') != url or not kept.get('etag') or not os.path.exists(os.path.join(keep, 'body.gz')):
                kept = None
        except Exception:
            kept = None
    k = 0
    while True:
        try:
            h = {'Cache-Control': 'no-cache', 'Accept-Encoding': 'gzip'}
            if kept:
                h['If-None-Match'] = kept['etag']
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
                    raw, enc, etag = r.read(), (r.headers.get('Content-Encoding') or '').lower(), r.headers.get('ETag')
            except urllib.error.HTTPError as e:
                if e.code == 304 and kept:
                    try:
                        d = json.loads(gzip.decompress(open(os.path.join(keep, 'body.gz'), 'rb').read()).decode('utf-8'))
                        get_json.fresh = False
                        print('link file not changed since the last download (304) - kept copy used')
                        return d
                    except Exception:
                        print('kept copy not readable - downloading the file again')
                        kept = None
                        continue                  # ask again at once without the ETag (not counted as a try)
                raise
            body = gzip.decompress(raw) if enc == 'gzip' or raw[:2] == b'\x1f\x8b' else raw
            d = json.loads(body.decode('utf-8'))
            if keep and etag:
                os.makedirs(keep, exist_ok=True)
                open(os.path.join(keep, 'body.gz'), 'wb').write(gzip.compress(body, 6))
                json.dump({'url': url, 'etag': etag}, open(os.path.join(keep, 'meta.json'), 'w'))
            if keep:
                print(f'link file downloaded: {len(raw) / 1e6:.2f} MB ({enc or "not compressed"})')
            return d
        except Exception as e:
            k += 1
            if k >= tries:
                raise
            print('retry', type(e).__name__); time.sleep(10)


def code(v):
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v).strip()


def download(url, path, tries=4):
    """POST the export form. Optional repository secrets, for when the website team allows this job in:
    STOCK_EXPORT_URL (a different export address) and STOCK_HEADER (one extra request header, "Name: value").
    A bot-check page is not retried: waiting a few minutes does not get past it, and retries only add load."""
    if os.environ.get('LOCAL_NO_WEB'):                    # local test: the website gives nothing
        return None
    if os.environ.get('LOCAL_STOCK'):                     # local test: use a stock file already downloaded
        return datetime.strptime(os.environ['LOCAL_STOCK_TIME'], '%Y-%m-%d %H:%M').replace(tzinfo=RIYADH), os.environ['LOCAL_STOCK']
    url = os.environ.get('STOCK_EXPORT_URL', '').strip() or url
    extra = os.environ.get('STOCK_HEADER', '').strip()
    if extra:
        print('::add-mask::' + extra.split(':', 1)[-1].strip())
    for k in range(tries):
        t0 = datetime.now(RIYADH)
        cmd = ['curl', '-sS', '--fail', '--max-time', '900', '-o', path, '-w', '%{http_code} %{content_type}', '-X', 'POST']
        if extra:
            cmd += ['-H', extra]
        cmd += ['--data-urlencode', 'warehouse_option=all', '--data-urlencode', 'warehouse_codes=',
                '--data-urlencode', 'sku_option=all', '--data-urlencode', 'skus=',
                '--data-urlencode', 'download_excel=1', url]
        r = subprocess.run(cmd, capture_output=True, text=True)
        n = os.path.getsize(path) if os.path.exists(path) else 0
        ok = r.returncode == 0 and n > 1_000_000
        kind, check = '', False
        if n and not ok:                                  # say what came back: status, type and the page title only
            head = open(path, 'rb').read(20000).decode('utf-8', 'ignore')
            m = re.search(r'<title[^>]*>([^<]{0,200})', head, re.I)
            title = re.sub(r'[^A-Za-z0-9\u0600-\u06FF .,:()-]', '', m.group(1)).strip()[:70] if m else ''
            low = head.lower()
            by = ('SiteGround anti-bot' if 'sgcaptcha' in low else 'Cloudflare' if 'cloudflare' in low or 'cf-chl' in low
                  else 'Imunify360' if 'imunify' in low else '')
            check = bool(by) or 'one moment' in title.lower() or 'just a moment' in title.lower()
            kind = (f' (not the Excel file: HTTP {r.stdout.strip()[:60]}{", title: " + title if title else ""}'
                    f'{", bot check by " + by if by else ""})')
        print(f'download try {k + 1}: exit {r.returncode}, {n} bytes{kind}, {(datetime.now(RIYADH) - t0).seconds}s', flush=True)
        if ok:
            return t0, path
        if check:
            print('the website answers with a bot-check page: not retrying (the website team has to allow this job)')
            break
        if k < tries - 1:
            time.sleep(60 * (k + 1))                      # the website is sometimes busy: wait 1, 2, 3 minutes
    return None


def mark(published, why='', t=''):
    """Tell the workflow whether this run published (the Pages steps run only then) and the stock time it published
    (the workflow checks that time is really served after the deploy). A run that publishes nothing because the
    website refused the stock is not a failure: no "Run failed" email; the stale alert covers it."""
    with open(os.environ.get('GITHUB_OUTPUT', os.devnull), 'a') as f:
        f.write(f"published={'true' if published else 'false'}\n")
        if t:
            f.write(f"t={t}\n")
    if not published:
        print(why)
        sys.exit(0)


def carry_over(url, key, ref):
    """Once, after the live folder got a new name (26 Nov 2026): when the website gives no stock, publish the last good
    stock under the new name (copied from the old folder), so the old folder disappears from GitHub Pages."""
    pages = 'https://mohamedlashin-91.github.io/branch-needs-live/'
    try:
        get_json(f'{pages}{key}/meta.json', tries=1)
        return False                                      # the new folder is already live: nothing to carry over
    except Exception:
        pass
    old = hashlib.sha256((url + '|bn-live-2').encode()).hexdigest()[:24]   # the name used until LIVE_SALT (1 Dec 2026)
    print(f'::add-mask::{old}')
    try:
        m = get_json(f'{pages}{old}/meta.json')
        if m.get('sx') != ref['sx']:
            return False
        os.makedirs(f'{OUT}/{key}/b', exist_ok=True); os.makedirs(f'{OUT}/{key}/i', exist_ok=True)
        for c in ref['br']:
            json.dump(get_json(f'{pages}{old}/b/{c}.json'), open(f'{OUT}/{key}/b/{c}.json', 'w'), separators=(',', ':'))
        for k in range(100):
            json.dump(get_json(f'{pages}{old}/i/{k:02d}.json'), open(f'{OUT}/{key}/i/{k:02d}.json', 'w'), separators=(',', ':'))
        try:
            json.dump(get_json(f'{pages}{old}/s.json'), open(f'{OUT}/{key}/s.json', 'w'), separators=(',', ':'))
        except Exception:
            pass
        json.dump(m, open(f'{OUT}/{key}/meta.json', 'w'))
    except Exception as e:
        print('carry-over failed:', type(e).__name__)
        return False
    open(f'{OUT}/index.html', 'w').write('<!doctype html><title>.</title>')
    open(f'{OUT}/robots.txt', 'w').write('User-agent: *\nDisallow: /\n')
    open(f'{OUT}/.nojekyll', 'w').write('')
    open('carried.flag', 'w').write('1')
    print('the website gave no stock: published the last good stock of', m.get('t'), 'under the new folder name')
    mark(True)
    return True


def publish_off(why):
    """Kill switch: publish only a meta.json the site will not accept (sx 'off'), so pages show the morning numbers."""
    url = os.environ['STOCK_URL'].strip()
    key = live_names()[0]
    print(f'::add-mask::{key}'); print(f'::add-mask::{urllib.parse.urlparse(url).hostname}')
    os.makedirs(f'{OUT}/{key}', exist_ok=True)
    json.dump({'t': datetime.now(RIYADH).strftime('%Y-%m-%d %H:%M'), 'sx': 'off'}, open(f'{OUT}/{key}/meta.json', 'w'))
    open(f'{OUT}/index.html', 'w').write('<!doctype html><title>.</title>')
    open(f'{OUT}/robots.txt', 'w').write('User-agent: *\nDisallow: /\n')
    open(f'{OUT}/.nojekyll', 'w').write('')
    print('live stock switched off:', why)
    mark(True)



def laptop_stock(key, ref, si_of):
    """The laptop backup (pc-live.js, every 30 minutes while the laptop is on) uploads the branch stock it downloaded
    to a small Firebase site. Used when the website gives the server no stock, and only when it is newer than both
    the morning stock and the live stock already on the branch pages. Returns (time, items, branch si list, qn) or None."""
    if os.environ.get('LOCAL_PC'):                         # local test: a pc.json.gz file
        raw = open(os.environ['LOCAL_PC'], 'rb').read() if os.path.exists(os.environ['LOCAL_PC']) else None
        if raw is None:
            print('laptop backup: no stock file found')
            return None
    else:
        raw = None
        for s in PC_SITES:
            try:
                req = urllib.request.Request(f'https://{s}.web.app/{key}/pc.json.gz', headers={'Cache-Control': 'no-cache'})
                with urllib.request.urlopen(req, timeout=120) as r:
                    raw = r.read()
                break
            except Exception:
                continue
        if raw is None:
            print('laptop backup: no stock file found')
            return None
    try:
        d = json.loads(gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw)
    except Exception as e:
        print('laptop backup: file not readable', type(e).__name__)
        return None
    t = str(d.get('t', ''))
    floor = f"{ref.get('stock_date', '')} {ref.get('stock_time', '')}".strip()
    last = ''
    if not os.environ.get('LOCAL_SITE'):
        try:
            last = get_json(f'{PAGES}{key}/meta.json', tries=1).get('t', '')
        except Exception:
            pass
    print(f'laptop backup: stock of {t} (morning stock {floor}, branch pages now {last or "-"})')
    if not re.match(r'^\d{4}-\d\d-\d\d \d\d:\d\d$', t) or t <= floor or (last and t <= last):
        print('laptop backup: not newer - not used')
        return None
    items = [str(x) for x in d['it']]
    sis, qn = [], {}
    for c in d['c']:
        si = si_of.get(c)
        if si is None:
            continue
        sis.append(si)
        L = d['q'].get(c, [])
        for i in range(0, len(L) - 1, 2):
            qn[(si, items[L[i]])] = int(L[i + 1])
    return t, items, sis, qn


def morning_as_live(key, ref, qm):
    """A new morning build is live but neither the website nor the laptop has newer stock: publish the morning stock
    itself under the new build, so branch pages show "stock as of <morning time>" instead of "Live stock not available".
    Only once per build (when the branch pages still carry another build). Returns (time, items, branch si list, qn) or None."""
    try:
        on_pages = get_json(f'{PAGES}{key}/meta.json', tries=1).get('sx', '')
    except Exception:
        on_pages = ''
    if on_pages == ref['sx']:
        return None
    t = f"{ref.get('stock_date', '')} {ref.get('stock_time', '')}".strip()
    if not re.match(r'^\d{4}-\d\d-\d\d \d\d:\d\d$', t) or not qm:
        return None
    print(f'no newer stock yet: publishing the morning stock of {t} for the new build')
    return t, sorted({it for _, it in qm}), sorted({si for si, _ in qm}), dict(qm)


def alloc_lines(ref, qn, qm, spm, in_file):
    """Live quantity of every planned transfer line, per scope. Returns {si: {"<scope>|<partner si>:<item>": [qty, why]}}
    only for lines now smaller than planned (why: c = receiver covered / has enough, s = sender has no spare, l = less)."""
    PN, PR, PS = ref.get('pn', {}), ref.get('pr', {}), ref.get('ps', {})
    lines = [x for x in ref.get('pl', []) if len(x) == 6]
    dlt = lambda si, it: (qn.get((si, it), 0) - qm.get((si, it), 0)) if si in in_file else 0
    snd, rcv = {}, {}                                   # pools per scope: planned total and kinds
    for sc, S, R, it, q, kind in lines:
        snd.setdefault((sc, S, it), 0); snd[(sc, S, it)] += q
        r = rcv.setdefault((sc, R, it), [0, set()]); r[0] += q; r[1].add(kind)
    A = {}
    for (sc, S, it), tot in snd.items():                # sender: spare now, never below what the plan used
        d = dlt(S, it)
        if not d:
            A[(sc, S, it)] = float('inf'); continue
        base = spm.get((S, it))
        if base is None:
            base = PS.get(str(S), {}).get(it, tot)
        A[(sc, S, it)] = max(0, max(base, tot) + d)
    C = {}
    for (sc, R, it), (tot, kinds) in rcv.items():       # receiver: need now (shortage) or room now (dead / overstock)
        d = dlt(R, it)
        if not d:
            C[(sc, R, it)] = float('inf'); continue
        n = PN.get(str(R), {}).get(it)
        room = PR.get(str(R), {}).get(it)
        q = qn.get((R, it), 0)
        if n is not None:
            dem, soh, ordm, need = n
            ordn = max(0, ordm - max(0, q - soh)); pos = q + ordn; pos0 = soh + ordm
            need_now = 0 if pos >= 0.5 * dem else max(1, int(round(need + (pos0 - pos))))
            if 'r' in kinds:                            # sender's dead / overstock: up to 2 months' room
                room0 = room if room is not None else int(2 * dem - pos0)
                room_now = room0 - (pos - pos0)
                C[(sc, R, it)] = max(0, max(room0, tot) + min(0, room_now - room0), need_now)
            else:
                C[(sc, R, it)] = max(0, max(need, tot) + (need_now - need)) if need_now else 0
        elif room is not None:
            C[(sc, R, it)] = max(0, max(room, tot) - max(0, d))
        else:
            C[(sc, R, it)] = max(0, tot - max(0, d))
    pc = {}
    for sc, S, R, it, q, kind in sorted(lines, key=lambda x: (x[0], x[3], -x[4], x[1], x[2])):
        a, c = A[(sc, S, it)], C[(sc, R, it)]
        n = int(max(0, min(q, a, c)))
        if a != float('inf'):
            A[(sc, S, it)] = a - n
        if c != float('inf'):
            C[(sc, R, it)] = c - n
        if n >= q or S not in in_file or R not in in_file:
            continue
        why = 'l' if n else ('s' if a <= c else 'c')
        v = [n, why]
        pc.setdefault(S, {})[f'{sc}|{R}:{it}'] = v
        pc.setdefault(R, {})[f'{sc}|{S}:{it}'] = v
    return pc

def main():
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'OFF')):
        return publish_off('live/OFF is present')
    url = os.environ['STOCK_URL'].strip()
    key, lrk = live_names()
    print(f'::add-mask::{key}'); print(f'::add-mask::{lrk}'); print(f'::add-mask::{urllib.parse.urlparse(url).hostname}')
    ref = json.load(open('ref.json')) if os.path.exists('ref.json') else get_json(f'{SITE}lr_{lrk}.json')
    sx, codes, BR = ref['sx'], ref['codes'], ref['br']
    print(f'::add-mask::{sx}')
    si_of = {c: i for i, c in enumerate(codes)}
    print('build of', ref.get('built'), 'morning stock', ref.get('stock_date'), ref.get('stock_time'), '|', len(BR), 'branches')

    # morning stock per (si, item) from the morning Find Item files (cached for this build)
    mdir = f'morning/{sx}'
    os.makedirs(mdir, exist_ok=True)
    qm, spm = {}, {}
    for k in range(100):
        f = f'{mdir}/{k:02d}.json'
        if not os.path.exists(f):
            json.dump(get_json(f'{SITE}x_{sx}_{k:02d}.json'), open(f, 'w'))
        for it, L in json.load(open(f)).items():
            for si, q, sp in L:
                qm[(si, it)] = q
                if sp:
                    spm[(si, it)] = sp
    print('morning stock lines', len(qm))

    got = download(url, 'stock.xlsx')
    src = 'web'
    if got is not None:
        t0, path = got
        tstr = t0.strftime('%Y-%m-%d %H:%M')
        wb = CalamineWorkbook.from_path(path)
        r = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
        hdr = [str(x).strip() for x in r[0]]
        cols = [j for j, h in enumerate(hdr) if re.match(r'^\d{5}-\d{4}$', h) and h in si_of]   # branches only (no WAH warehouses)
        items = [code(row[0]) for row in r[2:]]
        A = np.array([[row[j] if isinstance(row[j], (int, float)) else 0 for j in cols] for row in r[2:]], dtype=float)
        A = np.rint(np.nan_to_num(A)).astype(int)
        sis = [si_of[hdr[j]] for j in cols]
        qn = {}
        nz = np.nonzero(A)
        for a, b in zip(*nz):
            qn[(sis[b], items[a])] = int(A[a, b])
    else:
        lap, src = laptop_stock(key, ref, si_of), 'pc'
        if lap is None:
            if not os.environ.get('LOCAL_SITE') and carry_over(url, key, ref):
                return
            lap, src = morning_as_live(key, ref, qm), 'morning'
            if lap is None:
                mark(False, 'stock website did not answer and the laptop has no newer stock - nothing published this time')
        tstr, items, sis, qn = lap
        cols = sis
    print(f'stock rows {len(items)}, catalog branches in the file {len(cols)} of {len(codes)}')
    if src != 'morning' and (len(items) < 20000 or len(cols) < 0.8 * len(codes)):
        mark(False, 'stock file looks incomplete - nothing published this time')
    in_file = set(sis)
    tm, tn = {}, {}
    for (si, _), q in qm.items():
        tm[si] = tm.get(si, 0) + q
    for (si, _), q in qn.items():
        tn[si] = tn.get(si, 0) + max(q, 0)
    bad = sorted(si for si in in_file if tm.get(si, 0) >= 50 and tn.get(si, 0) < 0.2 * tm[si])
    if bad:
        print('branch columns that look empty or broken, kept on the morning stock:', ', '.join(codes[i] for i in bad))
        in_file -= set(bad)
        qn = {k_: v for k_, v in qn.items() if k_[0] in in_file}
    dup = len(items) - len(set(items))
    if dup:
        print('duplicate item rows in the file:', dup)

    # 7 Dec 2026: the store website sometimes stops updating its own stock for 30-60 minutes (seen around 7 AM,
    # 10 AM, noon and 9 PM) and keeps giving the same file. Publishing that again under the new download time made
    # branch pages say "Live stock <new time>" for old numbers. So: when the branch stock is exactly the same as the
    # stock already on the branch pages (same morning build), publish nothing. Pages then keep the time of that stock
    # and show "Not updated since" once it is over 75 minutes old; the stale alert and the Claude watch see it too.
    fp = hashlib.sha256(('|'.join(map(str, sorted(in_file))) + '#' + '\n'.join(
        f'{si}:{it}:{q}' for (si, it), q in sorted(qn.items()) if q)).encode()).hexdigest()[:20]
    if src != 'morning':
        # 11 Dec 2026: the website sometimes gives a file no newer than the stock the morning build was made from
        # (its own stock stalled). Identical to the morning stock = nothing new: publish nothing (a first run after a
        # new build carries the morning stock over, so pages never show 'not available').
        fpm = hashlib.sha256(('|'.join(map(str, sorted(in_file))) + '#' + '\n'.join(
            f'{si}:{it}:{q}' for (si, it), q in sorted(qm.items()) if q and si in in_file)).encode()).hexdigest()[:20]
        if fp == fpm:
            lap = None if os.environ.get('LOCAL_SITE') else morning_as_live(key, ref, qm)   # None once the pages carry this build
            if lap is not None:
                tstr, items, sis, qn = lap
                src = 'morning'
            else:
                open('same.flag', 'w').write(str(ref.get('stock_time', '')))
                mark(False, f"website stock identical to the morning stock ({ref.get('stock_time')}) - nothing published "
                            f"this time (pages keep the stock they have)")
        prev = {}
        if not os.environ.get('LOCAL_SITE') or os.path.exists(os.path.join(os.environ['LOCAL_SITE'], 'meta.json')):
            try:
                prev = get_json(f'{PAGES}{key}/meta.json', tries=2)
            except Exception:
                prev = {}
        if prev.get('sx') == sx and prev.get('fp') == fp:
            open('same.flag', 'w').write(str(prev.get('t', '')))
            print(f'same branch stock as the stock already on the branch pages ({prev.get("t")}): the store website '
                  f'has not updated its stock since then')
            mark(False, f'website stock unchanged - nothing published this time (pages keep the stock of {prev.get("t")})')

    # changes since the morning, per branch (si): {item: new - morning}
    chg = {}
    for k_ in set(qm) | set(qn):
        if k_[0] not in in_file:          # branch missing from this file: keep its morning stock
            continue
        dq = qn.get(k_, 0) - qm.get(k_, 0)
        if dq:
            chg.setdefault(k_[0], {})[k_[1]] = dq
    os.makedirs(f'{OUT}/{key}/b', exist_ok=True); os.makedirs(f'{OUT}/{key}/i', exist_ok=True)

    # transfer lines, per scope: share out what each sender still has spare and what each receiver still needs
    # (or has room for) over that pool's lines, so the same units are never promised twice. Morning plan = the
    # starting point: a pool only shrinks by what changed since the morning, so with no change nothing moves.
    # Lines with a branch missing from this file keep the morning plan on both sides.
    pc = alloc_lines(ref, qn, qm, spm, in_file)
    print(f'transfer lines checked {len(ref.get("pl", []))}, smaller now {sum(len(v) for v in pc.values()) // 2}')
    for c, v in BR.items():
        me, its = v['me'], set(v['it'])
        own = {it: qn.get((me, it), 0) for it in chg.get(me, {})}
        dd = {}
        for p in v['P']:
            x = {it: dq for it, dq in chg.get(p, {}).items() if it in its}
            if x:
                dd[str(p)] = x
        json.dump({'t': tstr, 'sx': sx, 'o': own, 'd': dd, 'pc': pc.get(me, {}), 'v': 2}, open(f'{OUT}/{key}/b/{c}.json', 'w'), separators=(',', ':'))
    so, na = {}, []
    for c, v in BR.items():
        if v['me'] in in_file:
            its = set(v['it'])
            so[c] = {it: qn.get((v['me'], it), 0) for it in chg.get(v['me'], {}) if it in its}
        else:
            na.append(c)
    json.dump({'t': tstr, 'sx': sx, 'o': so, 'na': sorted(na)}, open(f'{OUT}/{key}/s.json', 'w'), separators=(',', ':'))
    sh = {}
    for (si, it), q in qn.items():
        if q >= 1:
            sh.setdefault(it[-2:].zfill(2), {}).setdefault(it, []).append([si, q])
    for k in range(100):
        s = sh.get(f'{k:02d}', {})
        for it in s:
            s[it].sort(key=lambda z: -z[1])
        json.dump(s, open(f'{OUT}/{key}/i/{k:02d}.json', 'w'), separators=(',', ':'))
    miss = sorted(set(range(len(codes))) - in_file)        # branches missing from this file keep their morning stock on the site
    json.dump({'t': tstr, 'sx': sx, 'src': src, 'rows': len(items), 'branches': len(cols), 'miss': miss, 'changed': sum(len(v) for v in chg.values()), 'fp': fp},
              open(f'{OUT}/{key}/meta.json', 'w'))
    open(f'{OUT}/index.html', 'w').write('<!doctype html><title>.</title>')
    open(f'{OUT}/robots.txt', 'w').write('User-agent: *\nDisallow: /\n')
    open(f'{OUT}/.nojekyll', 'w').write('')
    print(f'published stock of {tstr}: {len(BR)} branch files, {sum(len(v) for v in chg.values())} changed lines since the morning')
    mark(True, t=tstr)


if __name__ == '__main__':
    main()
