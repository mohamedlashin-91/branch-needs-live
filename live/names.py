"""Names of the live folder on GitHub Pages and of the link file on the site.
They come from the LIVE_SALT repository secret (a long random value), not from anything that can be guessed.
Nothing here is printed: callers mask both names in the logs."""
import hashlib, os


def live_names():
    salt = os.environ.get('LIVE_SALT', '').strip()
    if len(salt) < 16:
        raise SystemExit('LIVE_SALT repository secret is missing or too short')
    key = hashlib.sha256((salt + '|bn-live-3').encode()).hexdigest()[:24]   # live folder
    lrk = hashlib.sha256((salt + '|bn-lr-3').encode()).hexdigest()[:24]     # link file on the site (data/lr_<lrk>.json)
    return key, lrk
